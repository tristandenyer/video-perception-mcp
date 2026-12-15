"""1.6.0: Dropbox share links. Only Dropbox's real download is used; no network needed."""

from __future__ import annotations

import pytest

from video_perception_mcp.config import Settings
from video_perception_mcp.security import SourceError
from video_perception_mcp.sources import dropbox as dbx
from video_perception_mcp.sources import get_adapters

FID = "l2sm1zyk6pydtosk3ovwo"
KEY = "qjb34b0b7wgjbs5xj9vn4yevt"
CANON = f"https://www.dropbox.com/scl/fi/{FID}/get-started.mp4?rlkey={KEY}&dl=0"


@pytest.mark.parametrize("url", [
    f"https://www.dropbox.com/scl/fi/{FID}/get-started.mp4?rlkey={KEY}&dl=0",
    f"https://www.dropbox.com/scl/fi/{FID}/get-started.mp4?rlkey={KEY}&st=abc123&dl=1",
    f"https://dropbox.com/scl/fi/{FID}/get-started.mp4?raw=1&rlkey={KEY}",
    f"https://www.dropbox.com/e/scl/fi/{FID}/get-started.mp4?rlkey={KEY}",
])
def test_share_links_are_recognised(url):
    assert dbx.dropbox_link(url) == (f"dropbox_{FID}", CANON)
    first = next(a for a in get_adapters() if a.matches(url))
    assert first.name == "dropbox" and first.stable_id(url) == f"dropbox_{FID}"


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
])
def test_non_file_links_are_not_dropbox_files(url):
    assert dbx.dropbox_link(url) is None


def test_direct_usercontent_links_are_refused(tmp_path):
    url = "https://uc123.dl.dropboxusercontent.com/cd/0/inline/ABC/file"
    adapter = next(a for a in get_adapters() if a.matches(url))
    assert adapter.name == "dropbox"  # not the plain-URL adapter, which would skip the owner's setting
    with pytest.raises(SourceError, match="skip the owner's download setting"):
        adapter.resolve(url, Settings(data_dir=tmp_path), lambda vid: tmp_path / vid)


def test_folder_link_gets_a_clear_error(tmp_path):
    adapter = dbx.DropboxAdapter()
    with pytest.raises(SourceError, match="Folders are not supported"):
        adapter.resolve(f"https://www.dropbox.com/scl/fo/{FID}/f?rlkey={KEY}", Settings(data_dir=tmp_path),
                        lambda vid: tmp_path / vid)


def _run_checked(monkeypatch, formats):
    from yt_dlp.extractor.dropbox import DropboxIE

    monkeypatch.setattr(DropboxIE, "_real_extract",
                        lambda self, url: {"id": FID, "title": "t", "formats": formats,
                                           "subtitles": {"en": [{"url": "https://example.invalid/s.vtt"}]}})
    return dbx._checked_dropbox_ie()()._real_extract(CANON)


def test_playback_stream_alone_is_refused(monkeypatch):
    from yt_dlp.utils import ExtractorError

    with pytest.raises(ExtractorError, match="would not let this file be downloaded"):
        _run_checked(monkeypatch, [{"format_id": "720p", "url": "https://example.invalid/p.m3u8"}])


def test_only_the_original_file_is_kept(monkeypatch):
    out = _run_checked(monkeypatch, [{"format_id": "720p", "url": "https://example.invalid/p.m3u8"},
                                     {"format_id": "original", "url": CANON.replace("dl=0", "dl=1")}])
    assert [f["format_id"] for f in out["formats"]] == ["original"]
    assert out["subtitles"] == {}
