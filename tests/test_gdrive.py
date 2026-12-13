"""1.5.0: Google Drive links. Only Drive's real download is used; no network needed."""

from __future__ import annotations

import pytest

from video_perception_mcp.sources import gdrive as gd
from video_perception_mcp.sources import get_adapters

FID = "0ByeS4oOUV-49Zzh4R1J6R09zazQ"


@pytest.mark.parametrize("url", [
    f"https://drive.google.com/file/d/{FID}/view?usp=sharing",
    f"https://drive.google.com/file/d/{FID}/edit",
    f"https://drive.google.com/open?id={FID}",
    f"https://drive.google.com/uc?id={FID}&export=download",
    f"https://docs.google.com/file/d/{FID}/preview",
    f"https://drive.google.com/a/example.com/file/d/{FID}/view",
])
def test_drive_links_are_recognised(url):
    assert gd.drive_id(url) == FID
    first = next(a for a in get_adapters() if a.matches(url))
    assert first.name == "google_drive" and first.stable_id(url) == f"gdrive_{FID}"


@pytest.mark.parametrize("url", [
    "https://drive.google.com/drive/folders/1AbCdEfGhIjKlMnOpQrStUvWxYz012345",
    f"https://evil.example/file/d/{FID}/view",
    f"https://drive.google.com.evil.example/file/d/{FID}/view",
    "https://drive.google.com/file/d/short/view",
])
def test_non_file_links_are_not_drive_files(url):
    assert gd.drive_id(url) is None


def _run_checked(monkeypatch, formats):
    from yt_dlp.extractor.googledrive import GoogleDriveIE

    monkeypatch.setattr(GoogleDriveIE, "_real_extract",
                        lambda self, url: {"id": FID, "title": "t", "formats": formats})
    ie = gd._checked_drive_ie()()
    return ie._real_extract(f"https://drive.google.com/file/d/{FID}/view")


def test_playback_stream_alone_is_refused(monkeypatch):
    from yt_dlp.utils import ExtractorError

    with pytest.raises(ExtractorError, match="would not let this file be downloaded"):
        _run_checked(monkeypatch, [{"format_id": "18", "url": "https://example.invalid/stream"}])


def test_only_the_real_download_is_kept(monkeypatch):
    out = _run_checked(monkeypatch, [{"format_id": "18", "url": "https://example.invalid/stream"},
                                     {"format_id": "source", "url": "https://example.invalid/file"}])
    assert [f["format_id"] for f in out["formats"]] == ["source"]
