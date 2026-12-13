"""1.2.0: the pointer is reported where it settles; untranscribed speech is flagged."""

from __future__ import annotations

import math

from video_perception_mcp.analysis.screen import _pointer_target
from video_perception_mcp.config import load_settings
from video_perception_mcp.engine import VideoService


def test_pointer_target_is_the_circled_spot_not_the_path_through():
    # Travels left to right across the frame, then circles a spot at (0.9, 0.45).
    path = [(1000 + i * 100, 0.15 + i * 0.07, 0.55 - i * 0.01) for i in range(11)]
    t = path[-1][0]
    for i in range(1, 13):
        a = i / 12 * 2 * math.pi
        path.append((t + i * 100, 0.9 + 0.03 * math.cos(a), 0.45 + 0.02 * math.sin(a)))
    x, y, at = _pointer_target(path, window_end_ms=path[-1][0], step_ms=100)
    assert abs(x - 0.9) < 0.03 and abs(y - 0.45) < 0.03
    assert at > t  # the image is taken while circling, not while travelling


def test_pointer_that_stops_is_reported_where_it_stopped():
    # Moves to (0.7, 0.3), then stays still (still pointers are invisible to frame differences).
    path = [(1000 + i * 100, 0.1 + i * 0.1, 0.3) for i in range(7)]
    x, y, at = _pointer_target(path, window_end_ms=path[-1][0] + 2000, step_ms=100)
    assert abs(x - 0.7) < 0.06 and at >= path[-2][0]


def test_untranscribed_audio_is_flagged(tmp_path, media_dir):
    svc = VideoService(load_settings(data_dir=tmp_path / "data", allowed_roots=[media_dir.resolve()]))
    try:
        out = svc.inspect(str(media_dir / "cliff_throw.mp4"), wait_for_index=False).payload
        assert out["speech"].startswith("audio present, not transcribed")
        assert out["next_steps"][0].startswith("transcribe_audio first")
        text = svc.descriptive_transcript(out["video_id"]).payload["_text"]
        assert "SPEECH NOT TRANSCRIBED YET" in text and "do not say the video has no speech" in text
    finally:
        svc.executor.shutdown(wait=True)
