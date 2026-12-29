"""Shared download path for hosted-video platforms fetched with yt-dlp (Loom, Google Drive, Dropbox, TikTok).

Each platform adapter supplies a yt-dlp extractor that checks the owner's download setting
before anything is fetched. This module runs it with the project's limits (duration, size,
timeouts), never passes cookies or credentials, and removes everything on failure.
"""

from __future__ import annotations

from pathlib import Path

from ..config import Settings
from ..security import SourceError
from .youtube import _Logger, _remove_partial

VIDEO_SUFFIXES = {".mp4", ".webm", ".mkv", ".mov"}


def ytdlp_fetch(canonical: str, video_id: str, label: str, settings: Settings, video_dir_for, ie_cls,
                extra_opts: dict | None = None) -> tuple[dict, Path, list[Path]]:
    """Download ``canonical`` with the checked extractor ``ie_cls``.

    Returns (info, video_path, caption_paths). Raises SourceError with the platform's
    reason (for example "downloads are turned off") and leaves no files behind.
    """
    if not settings.allow_remote_sources:
        raise SourceError("Remote sources are disabled (VIDEO_PERCEPTION_ALLOW_REMOTE_SOURCES=0).")
    import yt_dlp

    dest_dir: Path = video_dir_for(video_id)

    def match_filter(info, *, incomplete=False):  # noqa: ANN001
        dur = info.get("duration")
        if dur and dur > settings.max_video_duration_s:
            return (f"Video is {dur:.0f}s long, above VIDEO_PERCEPTION_MAX_VIDEO_DURATION_S="
                    f"{settings.max_video_duration_s:.0f}.")
        return None

    opts = {
        "outtmpl": str(dest_dir / "source.%(ext)s"),
        "merge_output_format": "mp4",
        "noplaylist": True,
        "quiet": True,
        "noprogress": True,
        "logger": _Logger(),
        "writesubtitles": True,
        "subtitleslangs": ["en.*", "en"],
        "max_filesize": settings.max_download_bytes,
        "socket_timeout": settings.network_timeout_s,
        "match_filter": match_filter,
        "restrictfilenames": True,
        "cachedir": False,
        **(extra_opts or {}),
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.add_info_extractor(ie_cls())
            info = ydl.extract_info(canonical, download=True, ie_key=ie_cls.ie_key())
    except yt_dlp.utils.DownloadError as exc:
        _remove_partial(dest_dir)
        msg = str(exc).replace("ERROR: ", "").strip()
        raise SourceError(f"{label} download failed: {msg[:400]}") from exc
    if info is None:
        _remove_partial(dest_dir)
        raise SourceError(f"{label} download was rejected by a filter (too long or too large).")

    files = [p for p in dest_dir.glob("source.*") if p.suffix.lower() in VIDEO_SUFFIXES]
    if not files:
        _remove_partial(dest_dir)
        raise SourceError("yt-dlp finished but produced no video file (it may exceed the size limit).")
    total = sum(p.stat().st_size for p in dest_dir.glob("source.*"))
    if total > settings.max_download_bytes:
        _remove_partial(dest_dir)
        raise SourceError(f"Downloaded files total {total} bytes, above the {settings.max_download_bytes}-byte "
                          "limit (VIDEO_PERCEPTION_MAX_DOWNLOAD_BYTES). They were deleted.")
    video_path = max(files, key=lambda p: p.stat().st_size)
    captions = [p for p in sorted(dest_dir.glob("source.*")) if p.suffix.lower() in {".vtt", ".srt"}]
    return info, video_path, captions


def caption_lang(path: Path) -> str:
    """'source.en-x-autogen.vtt' -> 'en-x-autogen'."""
    return path.name[len("source."):].rsplit(".", 1)[0]
