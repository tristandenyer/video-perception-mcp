"""Direct video file URLs (https://example.com/clip.mp4).

Downloads stream to a temporary file with a size cap and are revalidated against the
SSRF guard on every redirect.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urljoin, urlparse

from ..config import Settings
from ..security import VIDEO_EXTENSIONS, SourceError, validate_url
from . import ResolvedSource, content_hash

VIDEO_MIME_PREFIXES = ("video/", "application/octet-stream", "binary/octet-stream")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # noqa: ANN002
        return None


class HttpFileAdapter:
    name = "http_file"

    def matches(self, source: str) -> bool:
        if not source.lower().startswith(("http://", "https://")):
            return False
        return Path(urlparse(source).path).suffix.lower() in VIDEO_EXTENSIONS

    def stable_id(self, source: str) -> str | None:
        return None

    def resolve(self, source: str, settings: Settings, video_dir_for) -> ResolvedSource:
        if not settings.allow_remote_sources:
            raise SourceError("Remote sources are disabled (VIDEO_PERCEPTION_ALLOW_REMOTE_SOURCES=0).")
        ext = Path(urlparse(source).path).suffix.lower()
        tmp_dir = settings.data_dir / "tmp"
        tmp_dir.mkdir(exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(suffix=ext, dir=tmp_dir)
        os.close(fd)
        tmp = Path(tmp_name)
        try:
            final_url = download(source, tmp, settings)
            video_id = content_hash(tmp, "u_")
            dest_dir = video_dir_for(video_id)
            dest = dest_dir / f"source{ext}"
            shutil.move(tmp, dest)
        finally:
            tmp.unlink(missing_ok=True)
        return ResolvedSource(video_id=video_id, kind=self.name, ref=source, path=dest, owns_file=True,
                              title=Path(urlparse(source).path).name, extra={"final_url": final_url})


def download(url: str, dest: Path, settings: Settings, max_redirects: int = 5) -> str:
    opener = urllib.request.build_opener(_NoRedirect)
    current = url
    for _ in range(max_redirects + 1):
        validate_url(current, settings.allow_private_network_urls)
        req = urllib.request.Request(current, headers={"User-Agent": "video-perception-mcp/0.1"})
        try:
            resp = opener.open(req, timeout=settings.network_timeout_s)  # noqa: S310 - scheme validated
        except urllib.error.HTTPError as exc:
            if exc.code in (301, 302, 303, 307, 308) and exc.headers.get("Location"):
                current = urljoin(current, exc.headers["Location"])
                continue
            raise SourceError(f"Download failed: HTTP {exc.code}. Check that the URL is public.") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise SourceError(f"Download failed: {exc}") from exc
        with resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if ctype and not ctype.startswith(VIDEO_MIME_PREFIXES):
                raise SourceError(f"URL did not return a video (Content-Type: {ctype}).")
            length = resp.headers.get("Content-Length")
            if length and int(length) > settings.max_download_bytes:
                raise SourceError(
                    f"File is {int(length)} bytes, above the {settings.max_download_bytes}-byte limit "
                    "(VIDEO_PERCEPTION_MAX_DOWNLOAD_BYTES)."
                )
            total = 0
            with dest.open("wb") as f:
                while chunk := resp.read(1024 * 1024):
                    total += len(chunk)
                    if total > settings.max_download_bytes:
                        raise SourceError("Download exceeded VIDEO_PERCEPTION_MAX_DOWNLOAD_BYTES; stopped.")
                    f.write(chunk)
        return current
    raise SourceError("Too many redirects.")
