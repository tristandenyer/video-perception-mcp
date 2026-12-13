"""1.4.0: Loom share links. Downloads only when the owner allows them. No network needed."""

from __future__ import annotations

import pytest

from video_perception_mcp.config import load_settings
from video_perception_mcp.security import SourceError
from video_perception_mcp.sources import get_adapters
from video_perception_mcp.sources import loom as lm

LID = "9458bcbf79784162aa62ffb8dd66201b"


def test_loom_links_are_recognised():
    assert lm.loom_id(f"https://www.loom.com/share/{LID}") == LID
    assert lm.loom_id(f"https://loom.com/embed/{LID}?sid=abc") == LID
    assert lm.loom_id(f"https://www.loom.com/share/{LID}/") == LID
    assert lm.loom_id("https://www.loom.com/share/folder/abc") is None
    assert lm.loom_id(f"https://evil.example/share/{LID}") is None
    assert lm.loom_id(f"https://www.loom.com.evil.example/share/{LID}") is None
    first = next(a for a in get_adapters() if a.matches(f"https://www.loom.com/share/{LID}"))
    assert first.name == "loom" and first.stable_id(f"https://www.loom.com/share/{LID}") == f"loom_{LID}"


@pytest.mark.parametrize("metadata, allowed, words", [
    ({"__typename": "RegularUserVideo", "download_enabled": True}, True, "ok"),
    ({"__typename": "RegularUserVideo", "download_enabled": False}, False, "turned off downloads"),
    ({"__typename": "RegularUserVideo"}, False, "Could not confirm"),
    ({}, False, "Could not confirm"),
    ({"__typename": "VideoPasswordMissingOrIncorrect"}, False, "password-protected"),
    ({"__typename": "RegularUserVideo", "needs_password": True, "download_enabled": True}, False, "password"),
    ({"__typename": "PrivateVideo"}, False, "private to its workspace"),
])
def test_download_permission(metadata, allowed, words):
    ok, why = lm.download_allowed(metadata)
    assert ok is allowed and words in why


def test_refused_loom_leaves_nothing_and_explains(tmp_path, monkeypatch):
    import yt_dlp

    dest = tmp_path / "videos" / f"loom_{LID}"

    class RefusingYDL:
        def __init__(self, opts):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def add_info_extractor(self, ie):
            pass

        def extract_info(self, url, download=True, ie_key=None):
            assert ie_key == "VpmLoom"  # the checked extractor, never the stock one
            raise yt_dlp.utils.DownloadError("ERROR: [vpm:loom] x: The owner of this Loom has turned off downloads")

    monkeypatch.setattr(yt_dlp, "YoutubeDL", RefusingYDL)
    monkeypatch.setattr(lm, "validate_url", lambda url, allow_private=False: url)

    def video_dir_for(vid):
        dest.mkdir(parents=True, exist_ok=True)
        return dest

    with pytest.raises(SourceError, match="turned off downloads"):
        lm.LoomAdapter().resolve(f"https://www.loom.com/share/{LID}", load_settings(data_dir=tmp_path / "d"),
                                 video_dir_for)
    assert not dest.exists()


def test_remote_sources_switch_also_covers_loom(tmp_path):
    s = load_settings(data_dir=tmp_path / "d", allow_remote_sources=False)
    with pytest.raises(SourceError, match="Remote sources are disabled"):
        lm.LoomAdapter().resolve(f"https://www.loom.com/share/{LID}", s, lambda v: tmp_path)
