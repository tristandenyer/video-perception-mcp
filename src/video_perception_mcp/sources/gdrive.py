"""Google Drive video files shared by link (for example Google Meet recordings) via yt-dlp.

Only files whose owner lets viewers download them are fetched. Drive enforces that
setting on its download link, so this adapter accepts only Drive's real download (the
"source" format) and refuses the file when Drive will not hand it over. yt-dlp's stock
Drive extractor would fall back to the playback stream, which is never used here. Files
shared only with specific people need a sign-in and are refused. No cookies or credentials
are ever sent. Users are responsible for complying with Google's terms.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

from ..config import Settings
from ..security import SourceError, validate_url
from . import ResolvedSource
from .platform import caption_lang, ytdlp_fetch

DRIVE_HOSTS = {"drive.google.com", "docs.google.com", "drive.usercontent.google.com"}
_FILE_ID = re.compile(r"^[A-Za-z0-9_-]{20,80}$")


def drive_id(url: str) -> str | None:
    p = urlparse(url)
    if (p.hostname or "").lower() not in DRIVE_HOSTS:
        return None
    m = re.match(r"^/(?:a/[^/]+/)?file/d/([^/]+)", p.path)
    cand = m.group(1) if m else parse_qs(p.query).get("id", [""])[0]
    return cand if _FILE_ID.match(cand or "") else None


NOT_DOWNLOADABLE = ("Google Drive would not let this file be downloaded. The owner may have turned off "
                    "downloading for viewers, or the file is not shared with \"Anyone with the link\". Ask the "
                    "owner to change the sharing settings, or download it yourself if you are allowed to and "
                    "give the file instead.")


def _checked_drive_ie():
    from yt_dlp.extractor.googledrive import GoogleDriveIE
    from yt_dlp.utils import ExtractorError

    class VpmGoogleDriveIE(GoogleDriveIE):
        IE_NAME = "vpm:googledrive"

        def _real_extract(self, url):
            info = super()._real_extract(url)
            source = [f for f in info.get("formats") or [] if f.get("format_id") == "source"]
            if not source:
                raise ExtractorError(NOT_DOWNLOADABLE, expected=True)
            return {**info, "formats": source}  # never the playback stream

    return VpmGoogleDriveIE


class GoogleDriveAdapter:
    name = "google_drive"

    def matches(self, source: str) -> bool:
        return source.lower().startswith(("http://", "https://")) and \
            (urlparse(source).hostname or "").lower() in DRIVE_HOSTS

    def stable_id(self, source: str) -> str | None:
        did = drive_id(source)
        return f"gdrive_{did}" if did else None

    def resolve(self, source: str, settings: Settings, video_dir_for) -> ResolvedSource:
        if not settings.allow_remote_sources:
            raise SourceError("Remote sources are disabled (VIDEO_PERCEPTION_ALLOW_REMOTE_SOURCES=0).")
        did = drive_id(source)
        if not did:
            raise SourceError("Use a link to a single Google Drive file, such as "
                              "drive.google.com/file/d/<id>/view. Folders are not supported.")
        canonical = f"https://drive.google.com/file/d/{did}/view"
        validate_url(canonical, settings.allow_private_network_urls)
        video_id = f"gdrive_{did}"
        info, video_path, caps = ytdlp_fetch(canonical, video_id, "Google Drive", settings, video_dir_for,
                                             _checked_drive_ie(), {"format": "source"})
        return ResolvedSource(
            video_id=video_id, kind=self.name, ref=canonical, path=video_path, owns_file=True,
            title=info.get("title"), caption_files=[(p, caption_lang(p), "published_captions") for p in caps],
            extra={"drive_id": did},
        )
