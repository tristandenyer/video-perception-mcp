"""MCP protocol behaviour (in-process and over real stdio) and provider privacy controls."""

from __future__ import annotations

import base64
import io
import json
import os
import sys

import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from PIL import Image

from video_perception_mcp.engine import ToolError
from video_perception_mcp.providers import ProviderError
from video_perception_mcp.server import _bearer_middleware, build_server

EXPECTED_TOOLS = {
    "inspect_video", "get_video_overview", "get_frame", "get_frames", "get_contact_sheet", "get_transcript",
    "transcribe_audio", "detect_scenes", "detect_motion", "get_audio_events", "inspect_segment",
    "read_screen_text", "compare_frames", "track_object", "search_video", "record_observation", "analyze_video",
    "get_processing_status", "list_cached_videos", "clear_video_cache", "attach_transcript",
}


@pytest.fixture(scope="module")
def server(settings):
    mcp, svc = build_server(settings)
    yield mcp
    svc.executor.shutdown()


async def test_tools_and_prompt_listed(server):
    async with Client(server) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
        assert EXPECTED_TOOLS <= set(tools)
        schema = tools["get_frame"].input_schema
        assert "timestamp" in schema["properties"] and "crop" in schema["properties"]
        assert tools["get_frame"].annotations.read_only_hint is True
        prompt = await c.get_prompt("investigate_video", {"source": "x.mp4", "question": "what happens?"})
        text = prompt.messages[0].content.text
        assert "Never say you watched the video" in text and "coverage report" in text


async def test_frame_tool_returns_image_content(server, media_dir):
    async with Client(server) as c:
        r = await c.call_tool("inspect_video", {"source": str(media_dir / "scenes_text_flash.mp4")})
        assert not r.is_error
        vid = json.loads(r.content[0].text)["video_id"]
        r = await c.call_tool("get_frame", {"video_id": vid, "timestamp": "0:05.733", "width": 320})
        assert not r.is_error
        kinds = [b.type for b in r.content]
        assert kinds[0] == "text" and "image" in kinds
        img_block = next(b for b in r.content if b.type == "image")
        assert img_block.mime_type == "image/jpeg"
        img = Image.open(io.BytesIO(base64.b64decode(img_block.data)))
        assert img.size == (320, 180)
        meta = json.loads(r.content[0].text)
        assert meta["pts_ms"] == 5733 and meta["frame_id"] == f"{vid}@5733"

        r = await c.call_tool("get_frames", {"video_id": vid, "start": 5.6, "end": 5.9, "fps": 0, "max_frames": 20})
        images = [b for b in r.content if b.type == "image"]
        captions = [b.text for b in r.content if b.type == "text"][1:]
        assert len(images) == len(captions) == 10
        assert captions[0].startswith("[image] 00:05.600")

        r = await c.call_tool("get_video_overview", {"video_id": vid})
        assert sum(b.type == "image" for b in r.content) == 1  # one contact sheet, not N images


async def test_errors_are_tool_errors(server):
    async with Client(server) as c:
        r = await c.call_tool("get_frame", {"video_id": "v_nope000", "timestamp": 1})
        assert r.is_error and "inspect_video" in r.content[0].text
        r = await c.call_tool("inspect_video", {"source": "/etc/passwd"})
        assert r.is_error


async def test_record_and_search_observation(server, media_dir):
    async with Client(server) as c:
        r = await c.call_tool("inspect_video", {"source": str(media_dir / "cliff_throw.mp4")})
        vid = json.loads(r.content[0].text)["video_id"]
        r = await c.call_tool("record_observation", {
            "video_id": vid, "start": 3.2, "end": 3.6, "description": "Ice cracks radially from the impact point",
            "observation_type": "deformation", "inference_level": "direct_observation",
            "evidence_frame_ids": [f"{vid}@3233", "other@1"]})
        rec = json.loads(r.content[0].text)["recorded"]
        assert rec["evidence_frame_ids"] == [f"{vid}@3233"] and rec["confidence"] is None
        r = await c.call_tool("search_video", {"video_id": vid, "query": "cracks"})
        assert json.loads(r.content[0].text)["text_results"][0]["kind"].startswith("observation")


async def test_stdio_transport_end_to_end(settings, media_dir):
    """Launch the real server as a subprocess over stdio, as Claude Code or Codex would."""
    env = dict(os.environ, VIDEO_PERCEPTION_DATA_DIR=str(settings.data_dir),
               VIDEO_PERCEPTION_ALLOWED_ROOTS=str(media_dir.resolve()), VIDEO_PERCEPTION_LOG_LEVEL="WARNING")
    params = StdioServerParameters(command=sys.executable, args=["-m", "video_perception_mcp.cli", "serve"], env=env)
    async with Client(params) as c:
        r = await c.call_tool("inspect_video", {"source": str(media_dir / "bounce_collision.mp4")})
        assert not r.is_error, r.content[0].text
        vid = json.loads(r.content[0].text)["video_id"]
        r = await c.call_tool("get_contact_sheet", {"video_id": vid, "count": 6})
        assert any(b.type == "image" for b in r.content)


async def test_http_bearer_middleware():
    calls = []

    async def app(scope, receive, send):
        calls.append(scope["path"])

    sent = []

    async def send(msg):
        sent.append(msg)

    wrapped = _bearer_middleware(app, "s3cret")
    await wrapped({"type": "http", "path": "/mcp", "headers": [(b"authorization", b"Bearer wrong")]}, None, send)
    assert sent[0]["status"] == 401 and not calls
    await wrapped({"type": "http", "path": "/mcp", "headers": [(b"authorization", b"Bearer s3cret")]}, None, send)
    assert calls == ["/mcp"]


# ------------------------------------------------------------------ providers / privacy

def test_gemini_disabled_by_default(svc, vid, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    with pytest.raises(ToolError, match="Not sent to any external service"):
        svc.analyze(vid("cliff_throw"), "what happens?")


def test_gemini_local_upload_requires_authorization(svc, vid, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-real")
    monkeypatch.setattr(svc.settings, "allow_cloud", True)
    calls = []

    import video_perception_mcp.providers.gemini as g

    monkeypatch.setattr(g.GeminiProvider, "_client", lambda self: calls.append("client") or FakeClient())
    with pytest.raises(ToolError, match="authorize_upload"):
        svc.analyze(vid("cliff_throw"), "what happens?")
    assert FakeClient.uploads == 0  # nothing left the machine


def test_gemini_failure_is_reported_and_recorded(svc, vid, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-real")
    monkeypatch.setattr(svc.settings, "allow_cloud", True)
    import video_perception_mcp.providers.gemini as g

    def boom(self, req):
        raise ProviderError("Gemini API error 503: overloaded")

    monkeypatch.setattr(g.GeminiProvider, "analyze", boom)
    with pytest.raises(ToolError, match="503"):
        svc.analyze(vid("cliff_throw"), "q?", authorize_upload=True)
    with svc.store.conn() as c:
        notes = [r["note"] for r in c.execute("SELECT note FROM provider_usage WHERE note LIKE 'error:%'")]
    assert any("503" in n for n in notes)


def test_gemini_success_path_with_fake_client(svc, vid, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-real")
    monkeypatch.setattr(svc.settings, "allow_cloud", True)
    monkeypatch.setattr(svc.settings, "gemini_input_usd_per_mtok", 1.0)
    monkeypatch.setattr(svc.settings, "gemini_output_usd_per_mtok", 2.0)
    import video_perception_mcp.providers.gemini as g

    FakeClient.uploads = 0
    monkeypatch.setattr(g.GeminiProvider, "_client", lambda self: FakeClient())
    out = svc.analyze(vid("cliff_throw"), "Describe the impact", start=3, end=4, authorize_upload=True).payload
    assert out["provider"] == "gemini" and out["usage"]["input_tokens"] == 1000
    assert out["usage"]["estimated_cost_usd"] == pytest.approx(1000 / 1e6 + 2 * 200 / 1e6)
    o = out["observations"][0]
    assert o["inference_level"] == "model_interpretation"  # model claims are never 'direct observation'
    assert o["provider"] == "gemini" and o["model"] == "fake-model"
    assert "Uploaded" in out["data_sent"] and FakeClient.deleted == 1
    again = svc.analyze(vid("cliff_throw"), "Describe the impact", start=3, end=4, authorize_upload=True).payload
    assert again["cache_hit"] is True and FakeClient.uploads == 1


class _Usage:
    prompt_token_count = 1000
    candidates_token_count = 200


class _Resp:
    text = json.dumps({"summary": "A rock hits ice.", "observations": [
        {"start_s": 3.2, "end_s": 3.4, "description": "Rock strikes ice", "modality": "visual",
         "inference_level": "direct_observation"}]})
    usage_metadata = _Usage()
    model_version = "fake-model"


class _State:
    name = "ACTIVE"


class _File:
    name = "files/1"
    uri = "https://example/files/1"
    mime_type = "video/mp4"
    state = _State()


class FakeClient:
    uploads = 0
    deleted = 0

    def __init__(self):
        outer = self

        class Files:
            def upload(self, file):
                FakeClient.uploads += 1
                return _File()

            def get(self, name):
                return _File()

            def delete(self, name):
                FakeClient.deleted += 1

        class Models:
            def generate_content(self, model, contents, config):
                return _Resp()

        outer.files = Files()
        outer.models = Models()


async def test_streamable_http_transport_with_token(settings, media_dir):
    """Run the real HTTP server on a free localhost port; require the bearer token."""
    import asyncio
    import socket
    import subprocess
    import urllib.error
    import urllib.request

    import httpx2
    from mcp.client.streamable_http import streamable_http_client

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = dict(os.environ, VIDEO_PERCEPTION_DATA_DIR=str(settings.data_dir), VIDEO_PERCEPTION_HTTP_TOKEN="tok-test",
               VIDEO_PERCEPTION_ALLOWED_ROOTS=str(media_dir.resolve()), VIDEO_PERCEPTION_LOG_LEVEL="WARNING")
    proc = subprocess.Popen([sys.executable, "-m", "video_perception_mcp.cli", "serve", "--http", "--port", str(port)],
                            env=env, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}/mcp"
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(urllib.request.Request(url, method="POST", data=b"{}"), timeout=1)
            except urllib.error.HTTPError as e:
                assert e.code == 401  # up, and rejecting requests without the token
                break
            except OSError:
                await asyncio.sleep(0.1)
        else:
            raise AssertionError("server did not start")
        http = httpx2.AsyncClient(headers={"Authorization": "Bearer tok-test"})
        async with Client(streamable_http_client(url, http_client=http)) as c:
            r = await c.call_tool("inspect_video", {"source": str(media_dir / "cliff_throw.mp4")})
            vid = json.loads(r.content[0].text)["video_id"]
            r = await c.call_tool("get_frame", {"video_id": vid, "timestamp": 3.2})
            assert not r.is_error and r.content[-1].type == "image"
    finally:
        proc.terminate()
        proc.wait(timeout=10)
