"""Source adapters turn a user-supplied reference into a local, decodable file.

To add a platform, implement :class:`SourceAdapter` and register it in ``ADAPTERS``.
Adapters must use permitted access methods only; they never bypass DRM, logins or
paywalls, and they raise :class:`~video_perception_mcp.security.SourceError` with an
actionable message when a source cannot be fetched.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from ..config import Settings


@dataclass
class ResolvedSource:
    video_id: str
    kind: str  # local_file | http_file | youtube | loom | google_drive | dropbox | tiktok
    ref: str  # what we show to agents (URL or file name)
    path: Path  # local file to decode
    owns_file: bool  # True if the file lives in our cache and may be deleted
    title: str | None = None
    caption_files: list[tuple[Path, str, str]] = field(default_factory=list)  # (path, lang, provenance)
    extra: dict = field(default_factory=dict)


class SourceAdapter(Protocol):
    name: str

    def matches(self, source: str) -> bool: ...

    def stable_id(self, source: str) -> str | None:
        """Return the video_id without downloading when the platform gives a stable id."""

    def resolve(self, source: str, settings: Settings, video_dir_for) -> ResolvedSource: ...


def content_hash(path: Path, prefix: str) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(4 * 1024 * 1024):
            h.update(chunk)
    return f"{prefix}{h.hexdigest()[:20]}"


def get_adapters() -> list[SourceAdapter]:
    from .http_file import HttpFileAdapter
    from .dropbox import DropboxAdapter
    from .gdrive import GoogleDriveAdapter
    from .local import LocalFileAdapter
    from .loom import LoomAdapter
    from .tiktok import TikTokAdapter
    from .youtube import YouTubeAdapter

    return [YouTubeAdapter(), LoomAdapter(), GoogleDriveAdapter(), DropboxAdapter(),
            TikTokAdapter(), HttpFileAdapter(), LocalFileAdapter()]
