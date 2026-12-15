"""Direct video file URLs (https://example.com/clip.mp4).

Downloads stream to a temporary file with a size cap. Every hop (including redirects) is
resolved once, checked by the SSRF guard, and connected to by that checked address.
HTTP proxy environment variables are not used for these downloads.
"""

from __future__ import annotations

import http.client
import os
import shutil
import socket
import ssl
import tempfile
from pathlib import Path
from urllib.parse import urljoin, urlparse

from ..config import Settings
from ..security import VIDEO_EXTENSIONS, SourceError, checked_addresses
from . import ResolvedSource, content_hash

VIDEO_MIME_PREFIXES = ("video/", "application/octet-stream", "binary/octet-stream")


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


class _PinnedHTTPConnection(http.client.HTTPConnection):
    """HTTP connection to an address chosen in advance (the one that passed the SSRF check)."""

    def __init__(self, host: str, port: int, ip: str, timeout: float):
        super().__init__(host, port, timeout=timeout)
        self._ip = ip

    def connect(self) -> None:
        self.sock = socket.create_connection((self._ip, self.port), self.timeout)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS to a checked address; the certificate is still verified against the host name."""

    def __init__(self, host: str, port: int, ip: str, timeout: float):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self._ip = ip

    def connect(self) -> None:
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def _open(url: str, ips: list[str], timeout: float) -> tuple[http.client.HTTPConnection, http.client.HTTPResponse]:
    parsed = urlparse(url)
    https = parsed.scheme == "https"
    port = parsed.port or (443 if https else 80)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    last: Exception | None = None
    for ip in ips:  # every address here passed the check; try them in order
        cls = _PinnedHTTPSConnection if https else _PinnedHTTPConnection
        conn = cls(parsed.hostname or "", port, ip, timeout)
        try:
            conn.request("GET", path, headers={"User-Agent": "video-perception-mcp", "Accept": "*/*"})
            return conn, conn.getresponse()
        except (OSError, http.client.HTTPException) as exc:
            conn.close()
            last = exc
    raise SourceError(f"Download failed: {last}")


def download(url: str, dest: Path, settings: Settings, max_redirects: int = 5) -> str:
    """Stream ``url`` to ``dest``. Each hop is resolved once, checked, and connected to by address."""
    from .dropbox import is_dropbox_host  # local import: dropbox imports this package

    current = url
    for _ in range(max_redirects + 1):
        if is_dropbox_host(urlparse(current).hostname or ""):
            # Dropbox links must go through the Dropbox adapter, which checks the owner's
            # download setting. A plain URL that redirects there would skip that check.
            raise SourceError("This URL leads to Dropbox. Paste the file's Dropbox share link "
                              "(dropbox.com/scl/fi/...) instead.")
        ips = checked_addresses(current, settings.allow_private_network_urls)
        conn, resp = _open(current, ips, settings.network_timeout_s)
        try:
            if resp.status in (301, 302, 303, 307, 308) and resp.getheader("Location"):
                current = urljoin(current, resp.getheader("Location"))
                continue
            if resp.status != 200:
                raise SourceError(f"Download failed: HTTP {resp.status}. Check that the URL is public.")
            ctype = (resp.getheader("Content-Type") or "").lower()
            if ctype and not ctype.startswith(VIDEO_MIME_PREFIXES):
                raise SourceError(f"URL did not return a video (Content-Type: {ctype}).")
            length = resp.getheader("Content-Length")
            if length and length.isdigit() and int(length) > settings.max_download_bytes:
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
        finally:
            conn.close()
    raise SourceError("Too many redirects.")
