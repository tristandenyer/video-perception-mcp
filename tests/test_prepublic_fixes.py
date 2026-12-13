"""Regression tests for the review before the repository went public (1.1.1)."""

from __future__ import annotations

import asyncio
import threading
import time

import pytest

from video_perception_mcp.config import load_settings
from video_perception_mcp.engine import ToolError, VideoService
from video_perception_mcp.server import _bearer_middleware


@pytest.fixture
def svc_and_video(tmp_path, media_dir, request):
    kw = getattr(request, "param", {})
    svc = VideoService(load_settings(data_dir=tmp_path / "data", allowed_roots=[media_dir.resolve()], **kw))
    v = svc.inspect(str(media_dir / "scenes_text_flash.mp4"), wait_for_index=False).payload["video_id"]
    yield svc, v
    svc.executor.shutdown(wait=True)


def test_clearing_cache_keeps_videos_with_running_jobs(svc_and_video):
    svc, v = svc_and_video
    svc.store.create_job(v, "visual_index")  # queued counts as busy
    with pytest.raises(ToolError, match="Nothing was deleted"):
        svc.clear_cache(v)
    out = svc.clear_cache(all_videos=True).payload
    assert out["deleted"] == [] and out["skipped_busy"] == [v]
    assert svc.store.get_video(v) is not None


def test_cached_cloud_answer_not_returned_when_cloud_is_off(svc_and_video, monkeypatch):
    svc, v = svc_and_video  # allow_cloud is off by default
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-real")
    import hashlib

    from video_perception_mcp.providers.gemini import GeminiProvider

    model = GeminiProvider(svc.settings).model
    key = hashlib.sha1(f"q|None|None|None|{model}".encode()).hexdigest()[:16]
    svc.store.put_artifact(v, "provider", key, {"answer": "old cloud answer"})
    with pytest.raises(ToolError, match="Not sent to any external service"):
        svc.analyze(v, "q")


@pytest.mark.parametrize("svc_and_video", [{"allow_cloud": True, "cloud_budget_usd": 1.0}], indirect=True)
def test_budgeted_cloud_calls_run_one_at_a_time(svc_and_video, monkeypatch):
    svc, v = svc_and_video
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-real")
    active, peak, lock = [0], [0], threading.Lock()

    def fake(self, *a, **kw):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.05)
        with lock:
            active[0] -= 1

    monkeypatch.setattr(VideoService, "_analyze_checked", fake)
    threads = [threading.Thread(target=svc.analyze, args=(v, f"q{i}")) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert peak[0] == 1


def test_bearer_check_requires_exactly_one_authorization_header():
    passed = []

    async def app(scope, receive, send):
        passed.append(True)

    sent = []

    async def send(msg):
        sent.append(msg)

    wrapped = _bearer_middleware(app, "secret")
    good, bad = (b"authorization", b"Bearer secret"), (b"authorization", b"Bearer wrong")
    asyncio.run(wrapped({"type": "http", "headers": [bad, good]}, None, send))
    asyncio.run(wrapped({"type": "http", "headers": [good, good]}, None, send))
    assert passed == [] and [m["status"] for m in sent if "status" in m] == [401, 401]
    asyncio.run(wrapped({"type": "http", "headers": [good]}, None, send))
    assert passed == [True]
