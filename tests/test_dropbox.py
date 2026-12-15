"""1.6.0: Dropbox share links. Only Dropbox's real download is used; no network needed."""

from __future__ import annotations

import base64
import hashlib

import pytest

from video_perception_mcp.config import Settings
from video_perception_mcp.security import SourceError
from video_perception_mcp.sources import dropbox as dbx
from video_perception_mcp.sources import get_adapters

FID = "l2sm1zyk6pydtosk3ovwo"
KEY = "qjb34b0b7wgjbs5xj9vn4yevt"
CANON = f"https://www.dropbox.com/scl/fi/{FID}/get-started.mp4?rlkey={KEY}&dl=0"
VID = f"dropbox_{FID}_{hashlib.sha256(KEY.encode()).hexdigest()[:10]}"


@pytest.mark.parametrize("url", [
    f"https://www.dropbox.com/scl/fi/{FID}/get-started.mp4?rlkey={KEY}&dl=0",
    f"https://www.dropbox.com/scl/fi/{FID}/get-started.mp4?rlkey={KEY}&st=abc123&dl=1",
    f"https://dropbox.com/scl/fi/{FID}/get-started.mp4?raw=1&rlkey={KEY}",
    f"https://www.dropbox.com/e/scl/fi/{FID}/get-started.mp4?rlkey={KEY}",
    f"https://WWW.DROPBOX.COM./scl/fi/{FID}/get-started.mp4?rlkey={KEY}",
])
def test_share_links_are_recognised(url):
    assert dbx.dropbox_link(url) == (VID, CANON)
    first = next(a for a in get_adapters() if a.matches(url))
    assert first.name == "dropbox" and first.stable_id(url) == VID


def test_a_different_access_key_is_a_different_cache_entry():
    other = dbx.dropbox_link(f"https://www.dropbox.com/scl/fi/{FID}/get-started.mp4?rlkey=zzzzzzzzzzzz")
    assert other[0] != VID


def test_older_s_links_are_recognised():
    vid, canon = dbx.dropbox_link("https://www.dropbox.com/s/abc123def456/My%20Call.mov?dl=0")
    assert vid == "dropbox_s_abc123def456"
    assert canon == "https://www.dropbox.com/s/abc123def456/My%20Call.mov?dl=0"


@pytest.mark.parametrize("url", [
    f"https://www.dropbox.com/scl/fi/{FID}/get-started.mp4",  # no rlkey: Dropbox refuses it anyway
    f"https://www.dropbox.com/scl/fo/{FID}/folder?rlkey={KEY}",  # folder
    "https://www.dropbox.com/sh/abc123def456/AAAbbb?dl=0",  # old folder link
    f"https://www.dropbox.com.evil.example/scl/fi/{FID}/x.mp4?rlkey={KEY}",
    f"https://evil.example/scl/fi/{FID}/x.mp4?rlkey={KEY}",
    f"https://www.dropbox.com/scl/fi/{FID}/x.mp4?rlkey=bad-key!",
    f"https://www.dropbox.com/scl/fi/abcdefgh/..%2Fijklmnop%2Fv.mp4?rlkey={KEY}",  # slash in the name
    f"https://www.dropbox.com/scl/fi/{FID}/..?rlkey={KEY}",
])
def test_non_file_links_are_not_dropbox_files(url):
    assert dbx.dropbox_link(url) is None


@pytest.mark.parametrize("url", [
    "https://uc123.dl.dropboxusercontent.com/cd/0/inline/ABC/file.mp4",
    "https://dl.dropboxusercontent.com./s/abc123def456/v.mp4",
    f"https://www.dropbox.com./scl/fi/{FID}/v.mp4?raw=1",  # trailing dot, no rlkey: still Dropbox's adapter
])
def test_direct_usercontent_links_are_refused(tmp_path, url):
    adapter = next(a for a in get_adapters() if a.matches(url))
    assert adapter.name == "dropbox"  # not the plain-URL adapter, which would skip the owner's setting
    with pytest.raises(SourceError, match="skip the owner's download setting|single Dropbox file"):
        adapter.resolve(url, Settings(data_dir=tmp_path), lambda vid: tmp_path / vid)


def test_plain_url_that_redirects_to_dropbox_is_refused(tmp_path, monkeypatch):
    from video_perception_mcp.sources import http_file

    class Resp:
        status = 302

        def getheader(self, name, default=None):
            return {"Location": f"https://www.dropbox.com/scl/fi/{FID}/v.mp4?rlkey={KEY}&raw=1"}.get(name, default)

    class Conn:
        def close(self):
            pass

    opened = []
    monkeypatch.setattr(http_file, "checked_addresses", lambda url, allow: ["93.184.216.34"])
    monkeypatch.setattr(http_file, "_open", lambda url, ips, t: (opened.append(url), (Conn(), Resp()))[1])
    with pytest.raises(SourceError, match="leads to Dropbox"):
        http_file.download("https://example.org/clip.mp4", tmp_path / "x.mp4", Settings(data_dir=tmp_path))
    assert opened == ["https://example.org/clip.mp4"]  # the Dropbox hop was never requested


def test_folder_link_gets_a_clear_error(tmp_path):
    adapter = dbx.DropboxAdapter()
    with pytest.raises(SourceError, match="Folders are not supported"):
        adapter.resolve(f"https://www.dropbox.com/scl/fo/{FID}/f?rlkey={KEY}", Settings(data_dir=tmp_path),
                        lambda vid: tmp_path / vid)


def _page(*parts: str) -> str:
    """A share page in the shape yt-dlp parses: base64 'streamed prefetch' parts."""
    return "".join(f'registerStreamedPrefetch("k", "{base64.b64encode(p.encode()).decode()}");' for p in parts)


def _extract(monkeypatch, page):
    from yt_dlp import YoutubeDL
    from yt_dlp.extractor.common import InfoExtractor

    requested = []
    monkeypatch.setattr(InfoExtractor, "_download_webpage", lambda self, url, *a, **k: (requested.append(url), page)[1])
    monkeypatch.setattr(InfoExtractor, "_request_webpage",
                        lambda self, *a, **k: pytest.fail("unexpected network request"))
    ie = dbx._checked_dropbox_ie()(YoutubeDL({"quiet": True}))
    return ie._real_extract(CANON), requested


PLAYBACK = "\nhttps://previews.dropboxusercontent.com/p/hls/x.m3u8"


def test_download_allowed_keeps_only_the_original_and_skips_playback(monkeypatch):
    info, requested = _extract(monkeypatch, _page("anonymous:\tanonymous" + PLAYBACK))
    assert [f["format_id"] for f in info["formats"]] == ["original"]
    assert "dl=1" in info["formats"][0]["url"] and info["subtitles"] == {}
    assert requested == [CANON]  # only the share page; the playback manifest was not requested


def test_download_turned_off_is_refused(monkeypatch):
    from yt_dlp.utils import ExtractorError

    with pytest.raises(ExtractorError, match="would not let this file be downloaded"):
        _extract(monkeypatch, _page(PLAYBACK))


def test_password_protected_link_is_refused_with_a_clear_message(monkeypatch):
    from yt_dlp.utils import ExtractorError

    with pytest.raises(ExtractorError, match="password-protected, which is not supported"):
        _extract(monkeypatch, _page("/sm/password?content_id=abc123"))
