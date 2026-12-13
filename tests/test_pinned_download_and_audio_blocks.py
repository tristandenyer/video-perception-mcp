"""Version 1.1.0: downloads connect to the checked address; audio analysis runs in blocks."""

from __future__ import annotations

import http.server
import socket
import socketserver
import threading
from pathlib import Path

import numpy as np
import pytest

from video_perception_mcp.analysis import audio
from video_perception_mcp.config import Settings
from video_perception_mcp.security import SecurityError, checked_addresses
from video_perception_mcp.sources import http_file

BODY = b"\x00\x00\x00\x18ftypmp42" + b"x" * 5000


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - http.server API
        if self.path == "/old.mp4":
            self.send_response(302)
            self.send_header("Location", "/clip.mp4")
            self.end_headers()
        elif self.path == "/clip.mp4":
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(len(BODY)))
            self.end_headers()
            self.wfile.write(BODY)
        elif self.path == "/page.mp4":
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<html></html>")
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args):
        pass


class _Server(http.server.ThreadingHTTPServer):
    server_bind = socketserver.TCPServer.server_bind  # skip the slow reverse-DNS lookup


@pytest.fixture
def server():
    srv = _Server(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def _settings(tmp_path: Path, allow_private: bool) -> Settings:
    s = Settings(data_dir=tmp_path)
    s.allow_private_network_urls = allow_private
    return s


def test_download_follows_redirect_and_saves_file(server, tmp_path):
    dest = tmp_path / "out.mp4"
    final = http_file.download(f"http://localhost:{server}/old.mp4", dest, _settings(tmp_path, True))
    assert final.endswith("/clip.mp4")
    assert dest.read_bytes() == BODY


def test_download_rejects_non_video_and_http_errors(server, tmp_path):
    s = _settings(tmp_path, True)
    with pytest.raises(Exception, match="did not return a video"):
        http_file.download(f"http://127.0.0.1:{server}/page.mp4", tmp_path / "a.mp4", s)
    with pytest.raises(Exception, match="HTTP 404"):
        http_file.download(f"http://127.0.0.1:{server}/missing.mp4", tmp_path / "b.mp4", s)


def test_private_address_blocked_without_opt_in(server, tmp_path):
    with pytest.raises(SecurityError):
        http_file.download(f"http://localhost:{server}/clip.mp4", tmp_path / "c.mp4", _settings(tmp_path, False))


def test_dns_rebinding_cannot_redirect_the_connection(server, tmp_path, monkeypatch):
    """The name resolves to a public address once (checked), then to 127.0.0.1.

    The download must connect to the checked public address and never resolve again.
    """
    real_getaddrinfo = socket.getaddrinfo
    lookups: list[str] = []
    connects: list[tuple] = []

    def fake_getaddrinfo(host, port, *a, **kw):
        if host == "rebind.example":
            lookups.append(host)
            ip = "93.184.216.34" if len(lookups) == 1 else "127.0.0.1"
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]
        return real_getaddrinfo(host, port, *a, **kw)

    def fake_create_connection(address, *a, **kw):
        connects.append(address)
        raise OSError("blocked in test")

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(socket, "create_connection", fake_create_connection)
    with pytest.raises(Exception, match="Download failed"):
        http_file.download(f"http://rebind.example:{server}/clip.mp4", tmp_path / "d.mp4",
                           _settings(tmp_path, False))
    assert lookups == ["rebind.example"]          # resolved exactly once
    assert connects == [("93.184.216.34", server)]  # connected only to the checked address


def test_checked_addresses_rejects_any_private_answer(monkeypatch):
    def fake(host, port, *a, **kw):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake)
    with pytest.raises(SecurityError):
        checked_addresses("https://mixed.example/v.mp4")


def test_audio_blocks_match_single_pass(monkeypatch):
    rng = np.random.default_rng(3)
    pcm = (rng.standard_normal(16000 * 9 + 77) * 0.1).astype(np.float32)
    pcm[40000:40400] += 0.9
    pcm[90000:110000] *= 0.01
    monkeypatch.setattr(audio, "CHUNK_HOPS", 10**9)  # one block = the single-pass result
    env1, spec1, res1 = audio.envelope(pcm), audio._spectral(pcm), audio.analyse_audio(pcm)
    levels1 = audio.level_series(pcm, 1500, 8000, 0)
    monkeypatch.setattr(audio, "CHUNK_HOPS", 37)  # many block boundaries
    env2, spec2, res2 = audio.envelope(pcm), audio._spectral(pcm), audio.analyse_audio(pcm)
    assert np.array_equal(env1, env2)
    for a, b in zip(spec1, spec2):
        assert np.allclose(a, b, rtol=1e-4, atol=1e-3)
    assert [(e["kind"], e["start_ms"]) for e in res1["events"]] == \
        [(e["kind"], e["start_ms"]) for e in res2["events"]]
    assert levels1 == audio.level_series(pcm, 1500, 8000, 0)


def test_level_series_reads_only_the_requested_slice(monkeypatch):
    pcm = np.zeros(16000 * 60, dtype=np.float32)
    seen: list[int] = []
    real = audio.envelope
    monkeypatch.setattr(audio, "envelope", lambda x: (seen.append(len(x)), real(x))[1])
    out = audio.level_series(pcm, 10_000, 12_000, 0)
    assert len(out) == 20
    assert seen == [2 * 16000]
