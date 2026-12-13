"""Metadata, timestamp accuracy, frame retrieval and sampling (no fabricated frames)."""

from __future__ import annotations

import io
import shutil
import subprocess

import numpy as np
import pytest
from PIL import Image

from video_perception_mcp.engine import ToolError, parse_ts
from video_perception_mcp.media import VideoDecoder, probe
from video_perception_mcp.models import Region

FRAME_MS = 1000 / 30


def test_probe_metadata(media_dir):
    p = probe(media_dir / "scenes_text_flash.mp4")
    assert p["duration_s"] == pytest.approx(9.0, abs=0.05)
    assert (p["width"], p["height"]) == (640, 360)
    assert p["fps"] == pytest.approx(30.0)
    assert len(p["audio_streams"]) == 1
    assert probe(media_dir / "moving_occlusion.mp4")["audio_streams"] == []


@pytest.mark.parametrize("t_ms", [0, 1000, 2000, 4467, 5733, 8967])
def test_frame_timestamps_exact(media_dir, t_ms):
    with VideoDecoder(media_dir / "scenes_text_flash.mp4") as d:
        f = d.frame_at(t_ms)
    assert abs(f.pts_ms - t_ms) <= 1


def test_nearest_frame_rule(media_dir):
    with VideoDecoder(media_dir / "scenes_text_flash.mp4") as d:
        assert d.frame_at(5745).pts_ms == 5733  # closer to 5733 than to 5767
        assert d.frame_at(5755).pts_ms == 5767
        assert d.frame_at(99_000).pts_ms == pytest.approx(8967, abs=1)  # past end -> last frame


def test_brief_flash_is_in_the_actual_frames(media_dir, truth):
    """The flash lasts 3 frames; it must be visible at those timestamps and absent next to them."""
    t = truth["scenes_text_flash"]
    cx, cy = t["flash_center_norm"]
    with VideoDecoder(media_dir / "scenes_text_flash.mp4") as d:
        frames = d.frames_between(t["flash_ms"][0] - 100, t["flash_ms"][1] + 100, None, 20)
    lit = [f.pts_ms for f in frames if f.image[int(cy * 360), int(cx * 640)].mean() > 240]
    assert lit[0] == t["flash_ms"][0] and lit[-1] == t["flash_ms"][1]
    assert len(lit) == 3


def test_sparse_sampling_can_miss_the_flash_but_native_finds_it(svc, vid, truth):
    v = vid("scenes_text_flash")
    one_fps = svc.get_frames(v, 5, 7, fps=1, max_frames=10)
    assert [f["pts_ms"] for f in one_fps.payload["frames"]] == [5000, 6000, 7000]
    native = svc.get_frames(v, 5.6, 5.9, fps=0, max_frames=48)
    pts = [f["pts_ms"] for f in native.payload["frames"]]
    assert truth["scenes_text_flash"]["flash_ms"][0] in pts


def test_requested_rate_above_source_returns_native_without_duplicates(svc, vid):
    out = svc.get_frames(vid("bounce_collision"), 1, 1.5, fps=120, max_frames=48)
    pts = [f["pts_ms"] for f in out.payload["frames"]]
    assert len(pts) == len(set(pts)) == 16
    assert "exceeds" in out.payload["warning"]
    assert all(b - a == pytest.approx(FRAME_MS, abs=1) for a, b in zip(pts, pts[1:], strict=False))


@pytest.mark.parametrize("fps,expected", [(0.1, 1), (0.5, 3), (1, 5), (2, 9), (5, 21), (10, 41)])
def test_sampling_rates(svc, vid, fps, expected):
    out = svc.get_frames(vid("cliff_throw"), 0, 4, fps=fps, max_frames=48)
    pts = [f["pts_ms"] for f in out.payload["frames"]]
    assert len(pts) == expected
    if len(pts) > 1:
        assert np.median(np.diff(pts)) == pytest.approx(1000 / fps, abs=FRAME_MS)
    assert pts == sorted(pts)


def test_frame_limit_and_warning(svc, vid):
    out = svc.get_frames(vid("cliff_throw"), 0, 6, fps=30, max_frames=5)
    assert len(out.images) == 5
    assert "returning the first 5" in out.payload["warning"]


def test_get_frame_returns_real_image_and_crop(svc, vid):
    v = vid("scenes_text_flash")
    out = svc.get_frame(v, "0:05.733", width=320)
    img = Image.open(io.BytesIO(out.images[0].data))
    assert img.size == (320, 180) and out.images[0].mime == "image/jpeg"
    assert out.payload["pts_ms"] == 5733
    crop = svc.get_frame(v, 5.733, crop=Region(x=0.65, y=0.3, w=0.2, h=0.4), image_format="png")
    cimg = np.asarray(Image.open(io.BytesIO(crop.images[0].data)).convert("RGB"))
    assert cimg.shape[:2] == (144, 128)  # cut at source resolution, not upscaled
    assert cimg[72, 64].mean() > 240  # the flash centre
    orig = svc.get_frame(v, 1, original=True)
    assert Image.open(io.BytesIO(orig.images[0].data)).size == (640, 360)
    assert orig.images[0].mime == "image/png"


def test_contact_sheet(svc, vid):
    out = svc.contact_sheet(vid("scenes_text_flash"), count=9, selection="scenes")
    assert len(out.images) == 1
    assert {c["label"] for c in out.payload["cells"]} >= {"scene 0", "scene 1", "scene 2", "scene 3"}
    uni = svc.contact_sheet(vid("scenes_text_flash"), count=6, selection="uniform")
    assert len(uni.payload["cells"]) == 6


def test_parse_ts():
    assert parse_ts(12.5) == 12500
    assert parse_ts("1:02.5") == 62500
    assert parse_ts("1:00:00") == 3_600_000
    assert parse_ts("3s") == 3000
    with pytest.raises(ToolError):
        parse_ts("abc")
    with pytest.raises(ToolError):
        parse_ts(-1)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg CLI needed to write rotation metadata")
def test_rotation_metadata_is_applied(media_dir, tmp_path):
    rotated = tmp_path / "rot.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-display_rotation", "90", "-i",
                    str(media_dir / "moving_occlusion.mp4"), "-c", "copy", str(rotated)], check=True)
    p = probe(rotated)
    assert (p["width"], p["height"]) == (360, 640)
    with VideoDecoder(rotated) as d:
        assert d.frame_at(0).image.shape[:2] == (640, 360)


def test_range_at_end_of_video_returns_last_real_frame(svc, vid):
    out = svc.get_frames(vid("cliff_throw"), 30, 33, fps=10)  # past the end; clamped to duration
    assert len(out.images) == 1
    assert out.payload["frames"][0]["pts_ms"] == pytest.approx(6967, abs=1)
