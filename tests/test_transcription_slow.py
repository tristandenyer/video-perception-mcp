"""Local speech transcription and narration-vs-visual contradiction (downloads a whisper model once)."""

from __future__ import annotations

import io

import numpy as np
import pytest
from PIL import Image

from video_perception_mcp.analysis.transcript import whisper_available

pytestmark = [pytest.mark.slow, pytest.mark.skipif(not whisper_available(), reason="faster-whisper not installed")]


def test_local_transcription_and_contradiction(svc, vid, media_dir, truth):
    if "narration_contradiction" not in truth:
        pytest.skip("macOS 'say' unavailable")
    v = vid("narration_contradiction")
    out = svc.transcribe(v, language="en", model="tiny", wait=True).payload
    assert out["status"] == "done"
    tr = svc.get_transcript(v, source="local_transcription", include_words=True, format="json").payload
    text = " ".join(s["text"] for s in tr["segments"]).lower()
    assert "red ball" in text and "left" in text
    first = tr["segments"][0]
    assert abs(first["start_ms"] - truth["narration_contradiction"]["speech_start_ms"]) <= 700
    assert first["words"] and first["model"] == "faster-whisper:tiny"
    assert tr["inference_level"] == "model_interpretation"

    # The visual evidence contradicts the narration: the ball is blue and moves left-to-right.
    frames = svc.get_frames(v, 0.5, 4.0, fps=1, max_frames=5, image_format="png", width=640)
    xs = []
    for im in frames.images:
        a = np.asarray(Image.open(io.BytesIO(im.data)).convert("RGB")).astype(int)
        mask = (a[..., 2] > 150) & (a[..., 0] < 100)  # blue pixels
        assert mask.sum() > 500, "ball must be blue"
        red = (a[..., 0] > 150) & (a[..., 2] < 100) & (a[..., 1] < 100)
        assert red.sum() == 0, "no red ball anywhere"
        xs.append(np.nonzero(mask)[1].mean())
    assert all(b > a for a, b in zip(xs, xs[1:], strict=False)), "moves left-to-right"
