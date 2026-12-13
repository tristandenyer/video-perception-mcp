"""Ingestion, caching, interrupted jobs, error handling and security boundaries."""

from __future__ import annotations

import os

import pytest

from video_perception_mcp.analysis.transcript import parse_captions
from video_perception_mcp.config import load_settings
from video_perception_mcp.engine import ToolError, VideoService
from video_perception_mcp.security import SecurityError, SourceError, is_public_ip, validate_url, validate_video_id
from video_perception_mcp.sources.youtube import youtube_id
from video_perception_mcp.store import Store


def test_inspect_and_cache_reuse(svc, media_dir):
    first = svc.inspect(str(media_dir / "bounce_collision.mp4")).payload
    second = svc.inspect(str(media_dir / "bounce_collision.mp4")).payload
    assert first["video_id"] == second["video_id"]
    assert second["cache_hit"] is True
    jobs = svc.store.jobs_for(first["video_id"])
    assert sum(j["kind"] == "visual_index" for j in jobs) == 1  # index built once
    m = second["metadata"]
    assert m["has_audio"] and m["fps"] == 30 and m["duration_s"] == pytest.approx(6.0, abs=0.05)
    assert str(media_dir) not in m["source_ref"]  # absolute paths are not exposed


def test_identical_content_same_id(svc, media_dir, tmp_path):
    copy = media_dir / "copy_of_bounce.mp4"
    copy.write_bytes((media_dir / "bounce_collision.mp4").read_bytes())
    try:
        a = svc.inspect(str(media_dir / "bounce_collision.mp4")).payload["video_id"]
        b = svc.inspect(str(copy)).payload["video_id"]
        assert a == b
    finally:
        copy.unlink()


def test_motion_results_cached(svc, vid):
    v = vid("cliff_throw")
    svc.detect_motion(v, 0, 2, fps=5)
    n = svc.store.artifact_kinds(v)["motion"]
    svc.detect_motion(v, 0, 2, fps=5)
    assert svc.store.artifact_kinds(v)["motion"] == n


def test_sidecar_captions_provenance(svc, vid, media_dir):
    if not (media_dir / "narration_contradiction.mp4").exists():
        pytest.skip("macOS 'say' unavailable")
    out = svc.get_transcript(vid("narration_contradiction"), format="json").payload
    assert out["source"] == "sidecar_captions"
    assert "red ball" in out["segments"][0]["text"]
    assert out["segments"][0]["untrusted"] is True
    assert "not visual evidence" in out["reminder"]


def test_no_transcript_for_silent_video(svc, vid):
    out = svc.get_transcript(vid("moving_occlusion"), format="json").payload
    assert out["segments"] == [] and "no audio" in out["note"].lower()


@pytest.mark.parametrize("name,msg", [
    ("not_a_video.txt", "Unsupported file type"),
    ("corrupted.mp4", "Cannot decode"),
    ("missing.mp4", "File not found"),
])
def test_bad_inputs(svc, media_dir, name, msg):
    with pytest.raises(ToolError, match=msg):
        svc.inspect(str(media_dir / name))


def test_path_outside_allowed_roots(svc, tmp_path):
    outside = tmp_path / "x.mp4"
    outside.write_bytes(b"0")
    with pytest.raises(ToolError, match="outside the allowed directories"):
        svc.inspect(str(outside))


def test_symlink_escape_blocked(svc, media_dir, tmp_path):
    target = tmp_path / "secret.mp4"
    target.write_bytes(b"0")
    link = media_dir / "link.mp4"
    link.symlink_to(target)
    try:
        with pytest.raises(ToolError, match="outside the allowed directories"):
            svc.inspect(str(link))
    finally:
        link.unlink()


def test_traversal_in_path(svc, media_dir):
    with pytest.raises(ToolError):
        svc.inspect(str(media_dir / ".." / ".." / ".." / "etc" / "passwd"))


@pytest.mark.parametrize("bad", ["../etc", "a/b", "", "x" * 200, "v_1; DROP TABLE videos"])
def test_video_id_validation(bad):
    with pytest.raises(SecurityError):
        validate_video_id(bad)


@pytest.mark.parametrize("url", [
    "file:///etc/passwd", "ftp://example.com/a.mp4", "http://127.0.0.1/a.mp4", "http://localhost/a.mp4",
    "http://169.254.169.254/latest/meta-data", "http://10.0.0.5/v.mp4", "http://[::1]/v.mp4",
    "http://user:pw@example.com/v.mp4", "http://0.0.0.0/v.mp4",
])
def test_url_validation_blocks(url):
    with pytest.raises((SecurityError, SourceError)):
        validate_url(url)


def test_public_ip_rules():
    assert is_public_ip("8.8.8.8")
    assert not is_public_ip("100.64.1.1")
    assert not is_public_ip("::ffff:127.0.0.1")


def test_remote_url_to_private_host_rejected(svc):
    with pytest.raises(ToolError, match="non-public|Private"):
        svc.inspect("http://127.0.0.1:9/clip.mp4")


def test_unknown_video_id(svc):
    with pytest.raises(ToolError, match="Unknown video_id"):
        svc.get_frame("v_doesnotexist", 1)


def test_fts_query_injection_is_inert(svc, vid):
    v = vid("scenes_text_flash")
    for q in ['" OR 1=1 --', "NEAR(a b)", "*", "text:secret", "a AND"]:
        assert isinstance(svc.search(v, q).payload["text_results"], list)


def test_youtube_id_parsing():
    assert youtube_id("https://www.youtube.com/watch?v=jNQXAC9IVRw&t=3") == "jNQXAC9IVRw"
    assert youtube_id("https://youtu.be/jNQXAC9IVRw") == "jNQXAC9IVRw"
    assert youtube_id("https://youtube.com/shorts/jNQXAC9IVRw") == "jNQXAC9IVRw"
    assert youtube_id("https://evil.com/watch?v=jNQXAC9IVRw") is None
    assert youtube_id("https://www.youtube.com/watch?v=bad") is None


def test_interrupted_jobs_marked_on_restart(tmp_path):
    s = Store(tmp_path / "db.sqlite3", tmp_path / "videos")
    jid = s.create_job("v_abc", "transcription")
    s.update_job(jid, status="running")
    s2 = Store(tmp_path / "db.sqlite3", tmp_path / "videos")  # simulates a restart after a crash
    assert s2.jobs_for("v_abc")[0]["status"] == "interrupted"
    assert s2.active_job("v_abc", "transcription") is None  # can be rerun


def test_clear_and_evict(media_dir, tmp_path):
    settings = load_settings(data_dir=tmp_path / "d", allowed_roots=[media_dir.resolve()])
    svc = VideoService(settings)
    a = svc.inspect(str(media_dir / "bounce_collision.mp4")).payload["video_id"]
    svc.audio_events(a)  # creates an audio cache file
    assert svc.store.disk_usage(a) > 0
    out = svc.clear_cache(a).payload
    assert out["deleted"][0]["freed_bytes"] > 0
    assert (media_dir / "bounce_collision.mp4").exists()  # local sources are never deleted
    with pytest.raises(ToolError):
        svc.get_frame(a, 1)
    b = svc.inspect(str(media_dir / "cliff_throw.mp4")).payload["video_id"]
    svc.audio_events(b)
    c = svc.inspect(str(media_dir / "bounce_collision.mp4")).payload["video_id"]
    svc.audio_events(c)
    evicted = svc.store.evict_to_limit(1, protect=c)
    assert b in evicted and c not in evicted
    svc.executor.shutdown()


def test_duration_limit(media_dir, tmp_path):
    settings = load_settings(data_dir=tmp_path / "d", allowed_roots=[media_dir.resolve()], max_video_duration_s=3)
    svc = VideoService(settings)
    with pytest.raises(ToolError, match="limit"):
        svc.inspect(str(media_dir / "cliff_throw.mp4"))
    svc.executor.shutdown()


def test_frame_count_limit(media_dir, tmp_path):
    settings = load_settings(data_dir=tmp_path / "d", allowed_roots=[media_dir.resolve()], max_frames_per_call=4)
    svc = VideoService(settings)
    v = svc.inspect(str(media_dir / "cliff_throw.mp4")).payload["video_id"]
    assert len(svc.get_frames(v, 0, 5, fps=10, max_frames=48).images) == 4
    svc.executor.shutdown()


def test_response_byte_budget(media_dir, tmp_path):
    settings = load_settings(data_dir=tmp_path / "d", allowed_roots=[media_dir.resolve()],
                             max_response_image_bytes=60_000)
    svc = VideoService(settings)
    v = svc.inspect(str(media_dir / "cliff_throw.mp4")).payload["video_id"]
    out = svc.get_frames(v, 0, 5, fps=5, max_frames=20, image_format="png")
    assert sum(len(i.data) for i in out.images) <= 60_000 or len(out.images) == 1
    assert "response size limit" in out.payload["warning"]
    svc.executor.shutdown()


def test_caption_parser_handles_rolling_autocaptions():
    vtt = """WEBVTT

00:00:01.000 --> 00:00:02.000 align:start position:0%
hello<00:00:01.500><c> world</c>

00:00:02.000 --> 00:00:02.010
hello world

00:00:02.010 --> 00:00:03.000
hello world
this is new
"""
    cues = parse_captions(vtt)
    assert cues[0] == (1000, 2000, "hello world")
    assert cues[-1][2] == "this is new"
    srt = "1\n00:00:01,000 --> 00:00:02,500\nHi &amp; bye\n\n2\n00:00:03,000 --> 00:00:04,000\nNext\n"
    assert parse_captions(srt) == [(1000, 2500, "Hi & bye"), (3000, 4000, "Next")]


def test_custom_profile(tmp_path, media_dir):
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "profiles.json").write_text('{"slowmo": {"base": "physical_motion", "segment_fps": 30}}')
    settings = load_settings(data_dir=tmp_path / "d", allowed_roots=[media_dir.resolve()])
    svc = VideoService(settings)
    assert svc.profiles["slowmo"].segment_fps == 30
    assert svc.profiles["slowmo"].focus == svc.profiles["physical_motion"].focus
    svc.executor.shutdown()


def test_env_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("VIDEO_PERCEPTION_DATA_DIR", str(tmp_path / "x"))
    monkeypatch.setenv("VIDEO_PERCEPTION_ALLOWED_ROOTS", f"{tmp_path}{os.pathsep}/tmp")
    s = load_settings()
    assert s.data_dir == (tmp_path / "x").resolve() and len(s.allowed_roots) == 2
    assert s.allow_cloud is False  # privacy default


def test_cached_local_video_rechecks_allowed_roots(media_dir, tmp_path):
    settings = load_settings(data_dir=tmp_path / "d", allowed_roots=[media_dir.resolve()])
    svc = VideoService(settings)
    svc.inspect(str(media_dir / "bounce_collision.mp4"))
    svc.settings.allowed_roots = [tmp_path.resolve()]  # folder no longer allowed
    with pytest.raises(ToolError, match="outside the allowed directories"):
        svc.inspect(str(media_dir / "bounce_collision.mp4"))
    svc.executor.shutdown()


def test_moved_data_folder_still_finds_downloads(tmp_path):
    from video_perception_mcp.models import VideoMetadata

    a = tmp_path / "old"
    a.mkdir()
    st = Store(a / "index.sqlite3", a / "videos")
    src = st.video_dir("yt_abcdefghijk") / "source.mp4"
    src.write_bytes(b"x")
    meta = VideoMetadata(video_id="yt_abcdefghijk", source_kind="youtube", source_ref="https://youtu.be/abcdefghijk",
                         duration_s=1.0, width=2, height=2, has_audio=False)
    st.upsert_video(meta, src, owns_source=True)
    st._local.c.close()
    b = tmp_path / "new"
    a.rename(b)
    got = Store(b / "index.sqlite3", b / "videos").get_video("yt_abcdefghijk")
    assert got is not None and got[1] == b / "videos" / "yt_abcdefghijk" / "source.mp4" and got[1].exists()
