"""Regression tests for problems found in the 1.0.1 review."""

from __future__ import annotations

import asyncio
import math
import shutil
from pathlib import Path

import pytest

from video_perception_mcp.config import load_settings
from video_perception_mcp.engine import ToolError, VideoService, parse_ts
from video_perception_mcp.models import VideoMetadata
from video_perception_mcp.server import _bearer_middleware
from video_perception_mcp.sources import ResolvedSource
from video_perception_mcp.store import Store


def _meta(vid: str) -> VideoMetadata:
    return VideoMetadata(video_id=vid, source_kind="youtube", source_ref="x", duration_s=600.0, width=2, height=2,
                         has_audio=False)


def test_search_time_range_is_applied_before_the_limit(tmp_path, media_dir):
    svc = VideoService(load_settings(data_dir=tmp_path / "data", allowed_roots=[media_dir.resolve()]))
    try:
        v = svc.inspect(str(media_dir / "screen_tutorial.mp4"), wait_for_index=False).payload["video_id"]
        # Many strong matches early in the video, one weak match late.
        for i in range(30):
            svc.record_observation(v, 0.1 + i / 100, 0.2 + i / 100, "zebra zebra zebra", "t", "inference")
        svc.record_observation(v, 9.0, 9.1, "a zebra among other words", "t", "inference")
        res = svc.search(v, "zebra", start=8.5, end=10, limit=2).payload
        assert [r["start_ms"] for r in res["text_results"]] == [9000]
        assert "untrusted" in res["untrusted_content_note"].lower()
        assert svc.search(v, "zebra", kinds=["transcript"]).payload["text_results"] == []
        assert len(svc.search(v, "zebra", kinds=["observation"], limit=50).payload["text_results"]) == 31
    finally:
        svc.executor.shutdown(wait=True)


def test_descriptive_transcript_text_carries_untrusted_note(svc, vid):
    text = svc.descriptive_transcript(vid("screen_tutorial"), max_images=0).payload["_text"]
    assert "UNTRUSTED:" in text.split("\n\n")[0]


def test_negative_or_infinite_values_are_rejected(svc, vid):
    v = vid("screen_tutorial")
    with pytest.raises(ToolError):
        svc.get_frames(v, 0, 1, fps=-5)
    with pytest.raises(ToolError):
        svc.detect_motion(v, 0, 1, fps=-5)
    with pytest.raises(ToolError):
        parse_ts(math.inf)
    assert svc.get_frames(v, 0, 0.2, fps=0).payload["frames"]  # 0 still means every native frame


def test_bearer_check_rejects_non_ascii_header_without_crashing():
    sent = []

    async def app(scope, receive, send):  # pragma: no cover - must not be reached
        raise AssertionError("request should have been rejected")

    async def send(msg):
        sent.append(msg)

    wrapped = _bearer_middleware(app, "secret")
    scope = {"type": "http", "headers": [(b"authorization", "Bearer sécret".encode("latin-1"))]}
    asyncio.run(wrapped(scope, None, send))
    assert sent[0]["status"] == 401


def test_cache_cleanup_skips_videos_with_running_jobs(tmp_path):
    st = Store(tmp_path / "i.sqlite3", tmp_path / "videos")
    for v in ("yt_busyvideo01", "yt_idlevideo01"):
        (st.video_dir(v) / "source.mp4").write_bytes(b"x" * 1000)
        st.upsert_video(_meta(v), st.video_dir(v) / "source.mp4", owns_source=True)
    st.create_job("yt_busyvideo01", "visual_index")  # queued counts as busy
    evicted = st.evict_to_limit(0)
    assert evicted == ["yt_idlevideo01"]
    assert (tmp_path / "videos" / "yt_busyvideo01" / "source.mp4").exists()


def test_rejected_download_is_removed(tmp_path, media_dir):
    s = load_settings(data_dir=tmp_path / "data", allowed_roots=[media_dir.resolve()], max_video_duration_s=1)
    svc = VideoService(s)
    try:
        d = svc.store.video_dir("u_toolong000001")
        dest = d / "source.mp4"
        shutil.copy(media_dir / "screen_tutorial.mp4", dest)
        r = ResolvedSource(video_id="u_toolong000001", kind="http_file", ref="https://example.com/v.mp4",
                           path=dest, owns_file=True)
        with pytest.raises(ToolError, match="limit"):
            svc._register(r)  # noqa: SLF001
        assert not d.exists()
    finally:
        svc.executor.shutdown(wait=True)


def test_same_direct_url_is_downloaded_once(tmp_path, media_dir, monkeypatch):
    from video_perception_mcp.sources import http_file

    s = load_settings(data_dir=tmp_path / "data", allowed_roots=[media_dir.resolve()])
    svc = VideoService(s)
    calls = []

    def fake_resolve(self, source, settings, video_dir_for):
        calls.append(source)
        dest = video_dir_for("u_fakeurl000001") / "source.mp4"
        shutil.copy(media_dir / "scenes_text_flash.mp4", dest)
        return ResolvedSource(video_id="u_fakeurl000001", kind="http_file", ref=source, path=dest, owns_file=True)

    monkeypatch.setattr(http_file.HttpFileAdapter, "resolve", fake_resolve)
    try:
        url = "https://example.com/clip.mp4"
        first = svc.inspect(url, wait_for_index=False).payload
        second = svc.inspect(url, wait_for_index=False).payload
        assert len(calls) == 1 and second["cache_hit"] is True and first["video_id"] == second["video_id"]
    finally:
        svc.executor.shutdown(wait=True)


def test_budget_without_prices_refuses_before_sending(tmp_path, media_dir, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-real")
    s = load_settings(data_dir=tmp_path / "data", allowed_roots=[media_dir.resolve()], allow_cloud=True,
                      cloud_budget_usd=1.0)
    svc = VideoService(s)
    try:
        v = svc.inspect(str(media_dir / "scenes_text_flash.mp4"), wait_for_index=False).payload["video_id"]
        with pytest.raises(ToolError, match="Nothing was sent"):
            svc.analyze(v, "what happens?", authorize_upload=True)
    finally:
        svc.executor.shutdown(wait=True)


def test_default_folders_are_video_folders_not_the_whole_home(tmp_path):
    s = load_settings(data_dir=tmp_path / "data")
    roots = s.effective_roots()
    assert Path.home().resolve() not in roots
    assert (tmp_path / "data").resolve() in roots
    assert all(r.name in {"Movies", "Videos", "Downloads", "Desktop", "Zoom"} for r in roots
               if r != (tmp_path / "data").resolve())


def test_zoom_recordings_folder_is_a_default_when_it_exists(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "Documents" / "Zoom").mkdir(parents=True)
    (home / "Movies").mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    roots = load_settings(data_dir=tmp_path / "data").effective_roots()
    assert (home / "Documents" / "Zoom").resolve() in roots
    assert (home / "Documents").resolve() not in roots  # only the Zoom folder, not all documents
    assert (home / "Movies").resolve() in roots and (home / "Videos").resolve() not in roots
