"""Loom share links via yt-dlp.

Only videos the owner allows viewers to download are fetched: Loom has a per-video
"allow downloads" setting, and this adapter reads it first and refuses when it is off or
cannot be confirmed. Password-protected and private (workspace-only) videos are refused.
No cookies, logins or passwords are ever sent. Loom's own transcript is used as captions
when it exists. Users are responsible for complying with Loom's terms.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from ..config import Settings
from ..security import SourceError, validate_url
from . import ResolvedSource
from .platform import caption_lang, ytdlp_fetch

LOOM_HOSTS = {"loom.com", "www.loom.com"}
LOOM_ID = re.compile(r"^/(?:share|embed)/([0-9a-f]{32})(?:/|$)")


def loom_id(url: str) -> str | None:
    p = urlparse(url)
    if (p.hostname or "").lower() not in LOOM_HOSTS:
        return None
    m = LOOM_ID.match(p.path)
    return m.group(1) if m else None


def download_allowed(metadata: dict) -> tuple[bool, str]:
    """Decide from Loom's video metadata whether the owner allows downloads."""
    kind = metadata.get("__typename")
    if kind == "VideoPasswordMissingOrIncorrect" or metadata.get("needs_password"):
        return False, "This Loom is password-protected. Password-protected Looms are not supported."
    if kind == "PrivateVideo":
        return False, "This Loom is private to its workspace. Only Looms shared publicly can be read."
    if metadata.get("download_enabled") is True:
        return True, "ok"
    if metadata.get("download_enabled") is False:
        return False, ("The owner of this Loom has turned off downloads, so it will not be fetched. Ask the "
                       "owner to allow downloads, or to send you the video file.")
    return False, ("Could not confirm that the owner of this Loom allows downloads, so it was not fetched. "
                   "Download it from Loom yourself if you are allowed to, and give the file instead.")


def _checked_loom_ie():
    """yt-dlp's Loom extractor, with the owner's download setting checked before anything is fetched."""
    from yt_dlp.extractor.loom import LoomIE
    from yt_dlp.utils import ExtractorError, traverse_obj

    class VpmLoomIE(LoomIE):
        IE_NAME = "vpm:loom"

        def _real_extract(self, url):
            video_id = self._match_id(url)
            metadata = traverse_obj(
                self._call_graphql_api("GetVideoSSR", video_id, "Checking download permission", fatal=False),
                ("data", "getVideo", {dict})) or {}
            ok, why = download_allowed(metadata)
            if not ok:
                raise ExtractorError(why, expected=True)
            return super()._real_extract(url)

    return VpmLoomIE


class LoomAdapter:
    name = "loom"

    def matches(self, source: str) -> bool:
        return source.lower().startswith(("http://", "https://")) and \
            (urlparse(source).hostname or "").lower() in LOOM_HOSTS

    def stable_id(self, source: str) -> str | None:
        lid = loom_id(source)
        return f"loom_{lid}" if lid else None

    def resolve(self, source: str, settings: Settings, video_dir_for) -> ResolvedSource:
        if not settings.allow_remote_sources:
            raise SourceError("Remote sources are disabled (VIDEO_PERCEPTION_ALLOW_REMOTE_SOURCES=0).")
        lid = loom_id(source)
        if not lid:
            raise SourceError("Could not find a Loom video id. Use a loom.com/share/... link.")
        canonical = f"https://www.loom.com/share/{lid}"
        validate_url(canonical, settings.allow_private_network_urls)
        video_id = f"loom_{lid}"
        info, video_path, caps = ytdlp_fetch(canonical, video_id, "Loom", settings, video_dir_for,
                                             _checked_loom_ie())
        return ResolvedSource(
            video_id=video_id, kind=self.name, ref=canonical, path=video_path, owns_file=True,
            title=info.get("title"), caption_files=[(p, caption_lang(p), "automatic_captions") for p in caps],
            extra={"loom_id": lid, "uploader": info.get("uploader")},
        )
