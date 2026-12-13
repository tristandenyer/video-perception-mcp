"""Public YouTube videos via yt-dlp.

Only public, non-DRM videos that yt-dlp can fetch without logging in are supported.
No cookies or credentials are ever passed. Users are responsible for complying with
YouTube's terms and with copyright for the videos they analyze.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from ..config import Settings
from ..security import SourceError, validate_url
from . import ResolvedSource

log = logging.getLogger("video_perception_mcp.youtube")

YT_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be",
            "www.youtube-nocookie.com", "youtube-nocookie.com"}
YT_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


def youtube_id(url: str) -> str | None:
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if host not in YT_HOSTS:
        return None
    if host == "youtu.be":
        cand = p.path.strip("/").split("/")[0]
    elif p.path == "/watch":
        cand = parse_qs(p.query).get("v", [""])[0]
    else:
        parts = [x for x in p.path.split("/") if x]
        cand = parts[1] if len(parts) >= 2 and parts[0] in {"shorts", "embed", "live", "v"} else ""
    return cand if YT_ID.match(cand or "") else None


class _Logger:
    """Route yt-dlp output to logging (stderr). stdout must stay clean for MCP stdio."""

    def debug(self, msg: str) -> None:
        if not msg.startswith("[debug] "):
            log.info(msg)

    def info(self, msg: str) -> None:
        log.info(msg)

    def warning(self, msg: str) -> None:
        log.warning(msg)

    def error(self, msg: str) -> None:
        log.error(msg)


class YouTubeAdapter:
    name = "youtube"

    def matches(self, source: str) -> bool:
        return source.lower().startswith(("http://", "https://")) and (urlparse(source).hostname or "").lower() in YT_HOSTS

    def stable_id(self, source: str) -> str | None:
        yid = youtube_id(source)
        return f"yt_{yid}" if yid else None

    def resolve(self, source: str, settings: Settings, video_dir_for, caption_langs: list[str] | None = None) -> ResolvedSource:
        if not settings.allow_remote_sources:
            raise SourceError("Remote sources are disabled (VIDEO_PERCEPTION_ALLOW_REMOTE_SOURCES=0).")
        yid = youtube_id(source)
        if not yid:
            raise SourceError("Could not find a YouTube video id in the URL. Use a watch, youtu.be or shorts URL.")
        canonical = f"https://www.youtube.com/watch?v={yid}"
        validate_url(canonical, settings.allow_private_network_urls)
        try:
            import yt_dlp
        except ImportError as exc:  # pragma: no cover - dependency is required
            raise SourceError("yt-dlp is not installed.") from exc

        video_id = f"yt_{yid}"
        dest_dir: Path = video_dir_for(video_id)
        h = settings.youtube_max_height
        langs = caption_langs or ["en", "en-orig", "en-US", "en-GB"]

        def match_filter(info, *, incomplete=False):  # noqa: ANN001
            if info.get("is_live") or info.get("live_status") in {"is_live", "is_upcoming"}:
                return "Live streams and upcoming broadcasts are not supported yet."
            dur = info.get("duration")
            if dur and dur > settings.max_video_duration_s:
                return (f"Video is {dur:.0f}s long, above VIDEO_PERCEPTION_MAX_VIDEO_DURATION_S="
                        f"{settings.max_video_duration_s:.0f}.")
            return None

        opts = {
            "format": (f"bv*[height<={h}][ext=mp4]+ba[ext=m4a]/b[height<={h}][ext=mp4]/"
                       f"bv*[height<={h}]+ba/b[height<={h}]/b"),
            "merge_output_format": "mp4",
            "outtmpl": str(dest_dir / "source.%(ext)s"),
            "noplaylist": True,
            "quiet": True,
            "no_warnings": False,
            "noprogress": True,
            "logger": _Logger(),
            "writesubtitles": True,
            "writeautomaticsub": True,
            "subtitleslangs": langs,
            "subtitlesformat": "vtt",
            "max_filesize": settings.max_download_bytes,
            "socket_timeout": settings.network_timeout_s,
            "match_filter": match_filter,
            "restrictfilenames": True,
            "cachedir": False,
        }
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(canonical, download=True)
        except yt_dlp.utils.DownloadError as exc:
            _remove_partial(dest_dir)
            msg = str(exc)
            hint = ""
            low = msg.lower()
            if "sign in" in low or "private" in low or "members-only" in low or "age" in low:
                hint = " The video requires a login or is restricted; only public videos are supported."
            elif "drm" in low:
                hint = " The video is DRM-protected and cannot be processed."
            elif "not a bot" in low or "429" in low:
                hint = " YouTube is rate-limiting this machine; wait and retry later."
            elif "js runtime" in low or "javascript" in low or "challenge" in low:
                hint = " yt-dlp needs a JavaScript runtime for YouTube; install Deno (`brew install deno`)."
            raise SourceError(f"YouTube download failed: {msg.strip()[:400]}.{hint}") from exc
        if info is None:
            _remove_partial(dest_dir)
            raise SourceError("YouTube download was rejected by a filter (live, too long or too large).")

        files = [p for p in dest_dir.glob("source.*") if p.suffix.lower() in {".mp4", ".webm", ".mkv", ".mov"}]
        if not files:
            _remove_partial(dest_dir)
            raise SourceError("yt-dlp finished but produced no video file (it may exceed the size limit).")
        total = sum(p.stat().st_size for p in dest_dir.glob("source.*"))
        if total > settings.max_download_bytes:
            for p in dest_dir.glob("source.*"):
                p.unlink(missing_ok=True)
            raise SourceError(f"Downloaded files total {total} bytes, above the {settings.max_download_bytes}-byte "
                              "limit (VIDEO_PERCEPTION_MAX_DOWNLOAD_BYTES). They were deleted.")
        video_path = max(files, key=lambda p: p.stat().st_size)

        manual = set((info.get("subtitles") or {}).keys())
        captions: list[tuple[Path, str, str]] = []
        for vtt in sorted(dest_dir.glob("source.*.vtt")):
            lang = vtt.name[len("source."):-len(".vtt")]
            prov = "published_captions" if lang in manual else "automatic_captions"
            captions.append((vtt, lang, prov))

        return ResolvedSource(
            video_id=video_id, kind=self.name, ref=canonical, path=video_path, owns_file=True,
            title=info.get("title"), caption_files=captions,
            extra={
                "youtube_id": yid,
                "channel": info.get("channel"),
                "upload_date": info.get("upload_date"),
                "license": info.get("license"),
                "description_excerpt": (info.get("description") or "")[:500],
                "chapters": [{"start_s": c.get("start_time"), "title": c.get("title")}
                             for c in (info.get("chapters") or [])],
                "untrusted_fields": ["title", "channel", "description_excerpt", "chapters"],
            },
        )


def _remove_partial(dest_dir: Path) -> None:
    """Delete what a failed yt-dlp run left behind (partial and fragment files), and the folder
    if nothing else is in it. Runs only on failure, when no usable source file was written."""
    for p in dest_dir.glob("source.*"):
        if p.is_file():
            p.unlink(missing_ok=True)
    try:
        dest_dir.rmdir()  # only succeeds when empty
    except OSError:
        pass
