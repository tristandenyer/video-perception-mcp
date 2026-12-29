"""1.8.0: TikTok links. Downloads only when the creator allows them. No network needed."""

from __future__ import annotations

import pytest

from video_perception_mcp.config import load_settings
from video_perception_mcp.engine import ToolError
from video_perception_mcp.security import SourceError
from video_perception_mcp.sources import get_adapters
from video_perception_mcp.sources import tiktok as tt

TID = "7724059511874473230"
FULL = f"https://www.tiktok.com/@some.user_1/video/{TID}"
SHORT = "https://www.tiktok.com/t/ZPFsyP7Re/"
ALLOWED = {"author": {"downloadSetting": 0, "privateAccount": False}, "privateItem": False,
           "video": {"downloadAddr": "https://v16.tiktokcdn.example/x"}}


@pytest.mark.parametrize("url, expected", [
    (FULL, TID),
    (FULL + "?_r=1&_t=abc", TID),
    (f"https://m.tiktok.com/v/{TID}.html", TID),
    (f"https://www.tiktok.com/embed/v2/{TID}", TID),
    (f"https://www.tiktok.com/@/video/{TID}", TID),
    (SHORT, None),
    ("https://www.tiktok.com/@some.user_1", None),
    (f"https://www.tiktok.com/@a/photo/{TID}", None),
    (f"https://evil.example/@a/video/{TID}", None),
    (f"https://www.tiktok.com.evil.example/@a/video/{TID}", None),
])
def test_video_ids(url, expected):
    assert tt.tiktok_id(url) == expected


def test_links_go_to_the_tiktok_adapter():
    for url in (FULL, SHORT, "https://vm.tiktok.com/ZMabc123/", "https://vt.tiktok.com/ZSe4FqkKd"):
        assert next(a for a in get_adapters() if a.matches(url)).name == "tiktok"
    assert tt.TikTokAdapter().stable_id(FULL) == f"tt_{TID}"
    assert not tt.TikTokAdapter().matches(f"https://www.tiktok.com.evil.example/@a/video/{TID}")


@pytest.mark.parametrize("change, allowed, words", [
    ({}, True, "ok"),
    ({"author": {"downloadSetting": 3}}, False, "turned off downloads"),
    ({"author": {"downloadSetting": 1}}, False, "turned off downloads"),
    ({"author": {}}, False, "Could not confirm"),
    ({"author": "name"}, False, "Could not confirm"),
    ({"author": {"downloadSetting": False}}, False, "Could not confirm"),
    ({"video": {}}, False, "Could not confirm"),
    ({"privateItem": True}, False, "Only public videos"),
    ({"forFriend": True}, False, "Only public videos"),
    ({"author": {"downloadSetting": 0, "privateAccount": True}}, False, "Only public videos"),
    ({"imagePost": {"images": [1]}}, False, "photo post"),
])
def test_download_permission(change, allowed, words):
    ok, why = tt.download_allowed({**ALLOWED, **change})
    assert ok is allowed and words in why


def _run_extractor(monkeypatch, data, status=0):
    import yt_dlp

    ie_cls = tt._checked_tiktok_ie()
    parsed = []
    monkeypatch.setattr(ie_cls, "_extract_web_data_and_status", lambda self, url, vid, fatal=True: (data, status))
    monkeypatch.setattr(ie_cls, "_parse_aweme_video_web", lambda self, d, url, vid: parsed.append(vid) or {
        "id": vid, "formats": [{"format_id": "a", "format_note": None}, {"format_id": "b", "format_note": "UNPLAYABLE"}]})
    ie = ie_cls(yt_dlp.YoutubeDL({"quiet": True}))
    return ie, parsed


def test_extractor_checks_permission_before_reading_formats(monkeypatch):
    from yt_dlp.utils import ExtractorError

    canonical = f"https://www.tiktok.com/@_/video/{TID}"
    ie, parsed = _run_extractor(monkeypatch, ALLOWED)
    assert [f["format_id"] for f in ie._real_extract(canonical)["formats"]] == ["a"] and parsed == [TID]
    for data, status, words in [
        ({**ALLOWED, "author": {"downloadSetting": 3}}, 0, "turned off downloads"),
        ({}, 10216, "Only public videos"), ({}, 10222, "Only public videos"),
        ({}, 10204, "does not exist"), ({}, 10231, "not available"),
    ]:
        ie, parsed = _run_extractor(monkeypatch, data, status)
        with pytest.raises(ExtractorError, match=words):
            ie._real_extract(canonical)
        assert parsed == []


def test_login_message_never_suggests_cookies():
    import yt_dlp
    from yt_dlp.utils import ExtractorError

    with pytest.raises(ExtractorError) as err:
        tt._checked_tiktok_ie()(yt_dlp.YoutubeDL({"quiet": True})).raise_login_required("Log in")
    assert "cookies" not in str(err.value).lower() and "Only public videos" in str(err.value)


class _Resp:
    def __init__(self, status, location=None):
        self.status, self._location = status, location

    def getheader(self, name):
        return self._location if name == "Location" else None


class _Conn:
    def close(self):
        pass


def _redirects(monkeypatch, hops):
    asked = []

    def fake_open(url, ips, timeout):
        asked.append(url)
        return _Conn(), _Resp(301, hops[url]) if url in hops else _Resp(200)

    monkeypatch.setattr(tt, "_open", fake_open)
    monkeypatch.setattr(tt, "checked_addresses", lambda url, allow_private=False: ["203.0.113.1"])
    return asked


def test_short_link_is_followed_to_the_video(tmp_path, monkeypatch):
    s = load_settings(data_dir=tmp_path / "d")
    asked = _redirects(monkeypatch, {SHORT: "/t/second/", "https://www.tiktok.com/t/second/": FULL})
    assert tt.TikTokAdapter().expand(SHORT, s) == FULL
    assert asked == [SHORT, "https://www.tiktok.com/t/second/"]  # the video page itself is not requested here
    assert tt.TikTokAdapter().expand(FULL, s) == FULL and len(asked) == 2


@pytest.mark.parametrize("target", ["https://evil.example/@a/video/" + TID, "http://127.0.0.1/", "file:///etc/passwd",
                                    "https://www.tiktok.com/", SHORT])
def test_short_link_never_leaves_tiktok(tmp_path, monkeypatch, target):
    asked = _redirects(monkeypatch, {SHORT: target})
    with pytest.raises(SourceError, match="did not lead to a video"):
        tt.TikTokAdapter().expand(SHORT, load_settings(data_dir=tmp_path / "d"))
    assert all("tiktok.com/" in u for u in asked) and len(asked) <= 4


def test_wrong_kinds_of_link_are_explained(tmp_path):
    s = load_settings(data_dir=tmp_path / "d")
    with pytest.raises(SourceError, match="photo post"):
        tt.TikTokAdapter().resolve(f"https://www.tiktok.com/@a/photo/{TID}", s, lambda v: tmp_path)
    with pytest.raises(SourceError, match="single TikTok video"):
        tt.TikTokAdapter().resolve("https://www.tiktok.com/@a", s, lambda v: tmp_path)


def test_remote_sources_switch_also_covers_tiktok(tmp_path):
    s = load_settings(data_dir=tmp_path / "d", allow_remote_sources=False)
    for call in (lambda: tt.TikTokAdapter().resolve(FULL, s, lambda v: tmp_path),
                 lambda: tt.TikTokAdapter().expand(SHORT, s)):
        with pytest.raises(SourceError, match="Remote sources are disabled"):
            call()


def test_two_short_links_to_one_video_download_it_once(svc, media_dir, monkeypatch):
    import shutil

    other = "https://vm.tiktok.com/ZMother1/"
    asked = _redirects(monkeypatch, {SHORT: FULL, other: FULL})
    fetched = []

    def fake_fetch(canonical, video_id, label, settings, video_dir_for, ie_cls, extra_opts=None):
        fetched.append(canonical)
        dest = video_dir_for(video_id) / "source.mp4"
        shutil.copy(next(media_dir.glob("*.mp4")), dest)
        return {"title": "t", "uploader": "some.user_1", "description": "d"}, dest, []

    monkeypatch.setattr(tt, "ytdlp_fetch", fake_fetch)
    monkeypatch.setattr(tt, "validate_url", lambda url, allow_private=False: url)
    results = [svc.inspect(u).payload for u in (SHORT, SHORT, other, other, FULL)]
    assert {r["video_id"] for r in results} == {f"tt_{TID}"}
    assert [r["cache_hit"] for r in results] == [False, True, True, True, True]
    assert len(fetched) == 1 and asked == [SHORT, other]
    assert results[0]["metadata"]["source_ref"] == FULL


def test_bad_short_link_is_a_clean_tool_error(svc, monkeypatch):
    _redirects(monkeypatch, {})
    with pytest.raises(ToolError, match="did not lead to a video"):
        svc.inspect("https://vm.tiktok.com/ZMgone000/")
