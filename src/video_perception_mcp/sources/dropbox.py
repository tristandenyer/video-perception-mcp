"""Dropbox video files shared by link, via yt-dlp.

Only files whose owner lets anyone with the link download them are fetched. A Dropbox
share page says whether anonymous downloads are allowed, and yt-dlp offers the original
file (Dropbox's real download link) only when it is. Its stock extractor also requests
and offers the playback stream, which works even when the owner turned downloads off;
this adapter never requests it and refuses the file instead. Direct
dropboxusercontent.com links skip that check, so they are refused, and so are plain URLs
that redirect to Dropbox (see ``http_file.download``). Password-protected links and
folders are refused. No cookies or credentials are ever sent. Users are responsible for
complying with Dropbox's terms.
"""

from __future__ import annotations

import hashlib
import re
from urllib.parse import parse_qs, quote, unquote, urlparse

from ..config import Settings
from ..security import SourceError, validate_url
from . import ResolvedSource
from .platform import caption_lang, ytdlp_fetch

SHARE_HOSTS = {"dropbox.com", "www.dropbox.com"}
_ID = re.compile(r"^[A-Za-z0-9]{8,64}$")
_RLKEY = re.compile(r"^[A-Za-z0-9]{8,64}$")


def _host(url_or_host: str) -> str:
    """Lower-case host without the DNS root dot, so 'www.dropbox.com.' is treated as Dropbox."""
    host = urlparse(url_or_host).hostname if "://" in url_or_host else url_or_host
    return (host or "").lower().rstrip(".")


def is_dropbox_host(host: str) -> bool:
    host = _host(host)
    return host in SHARE_HOSTS or host == "dropboxusercontent.com" or host.endswith(".dropboxusercontent.com")


def _safe_name(name: str) -> bool:
    return bool(name) and "/" not in name and "\\" not in name and name not in (".", "..")


def dropbox_link(url: str) -> tuple[str, str] | None:
    """Return (video_id, canonical share URL) for a single shared Dropbox file, else None.

    The id includes a digest of the link's access key, so a cached copy is only found
    again with the same working link, not with the file id and a guessed key.
    """
    p = urlparse(url)
    if _host(url) not in SHARE_HOSTS:
        return None
    parts = [unquote(s) for s in p.path.split("/") if s]
    if parts[:1] == ["e"]:
        parts = parts[1:]  # embed form: /e/scl/fi/...
    if parts[:2] == ["scl", "fi"] and len(parts) == 4:  # /scl/fi/<id>/<name>?rlkey=<key>
        fid, name = parts[2], parts[3]
        rlkey = parse_qs(p.query).get("rlkey", [""])[0]
        if not (_ID.match(fid) and _RLKEY.match(rlkey) and _safe_name(name)):
            return None
        key = hashlib.sha256(rlkey.encode()).hexdigest()[:10]
        return (f"dropbox_{fid}_{key}",
                f"https://www.dropbox.com/scl/fi/{fid}/{quote(name, safe='')}?rlkey={rlkey}&dl=0")
    if parts[:1] == ["s"] and len(parts) == 3:  # older links: /s/<id>/<name>; the id is the key
        fid, name = parts[1], parts[2]
        if not (_ID.match(fid) and _safe_name(name)):
            return None
        return f"dropbox_s_{fid}", f"https://www.dropbox.com/s/{fid}/{quote(name, safe='')}?dl=0"
    return None


NOT_DOWNLOADABLE = ("Dropbox would not let this file be downloaded. The owner may have turned off downloads "
                    "for this link. Ask the owner to allow downloads, or download it yourself if you are "
                    "allowed to and give the file instead.")
PASSWORD = ("This Dropbox link is password-protected, which is not supported. Ask the owner for a link "
            "without a password, or download the file yourself and give the file instead.")


def _checked_dropbox_ie():
    from yt_dlp.extractor.dropbox import DropboxIE
    from yt_dlp.utils import ExtractorError

    class VpmDropboxIE(DropboxIE):
        IE_NAME = "vpm:dropbox"

        def _extract_m3u8_formats_and_subtitles(self, *args, **kwargs):
            return [], {}  # never request the playback stream

        def _real_extract(self, url):
            try:
                info = super()._real_extract(url)
            except ExtractorError as exc:
                if "Password protected" in str(exc):
                    raise ExtractorError(PASSWORD, expected=True) from None
                raise
            original = [f for f in info.get("formats") or [] if f.get("format_id") == "original"]
            if not original:
                raise ExtractorError(NOT_DOWNLOADABLE, expected=True)
            return {**info, "formats": original, "subtitles": {}}

    return VpmDropboxIE


class DropboxAdapter:
    name = "dropbox"

    def matches(self, source: str) -> bool:
        return source.lower().startswith(("http://", "https://")) and is_dropbox_host(source)

    def stable_id(self, source: str) -> str | None:
        link = dropbox_link(source)
        return link[0] if link else None

    def resolve(self, source: str, settings: Settings, video_dir_for) -> ResolvedSource:
        if not settings.allow_remote_sources:
            raise SourceError("Remote sources are disabled (VIDEO_PERCEPTION_ALLOW_REMOTE_SOURCES=0).")
        if _host(source) not in SHARE_HOSTS:
            raise SourceError("Direct dropboxusercontent.com links are not supported because they skip the "
                              "owner's download setting. Use the file's share link (dropbox.com/scl/fi/...).")
        link = dropbox_link(source)
        if not link:
            raise SourceError("Use a share link to a single Dropbox file, such as "
                              "dropbox.com/scl/fi/<id>/<name>?rlkey=<key>. Folders are not supported.")
        video_id, canonical = link
        validate_url(canonical, settings.allow_private_network_urls)
        info, video_path, caps = ytdlp_fetch(canonical, video_id, "Dropbox", settings, video_dir_for,
                                             _checked_dropbox_ie(), {"format": "original"})
        return ResolvedSource(
            video_id=video_id, kind=self.name, ref=canonical, path=video_path, owns_file=True,
            title=info.get("title"), caption_files=[(p, caption_lang(p), "published_captions") for p in caps],
            extra={"dropbox_id": video_id.removeprefix("dropbox_")},
        )
