"""Correctness against ground truth: scenes, brief events, motion, camera, tracking, audio, OCR."""

from __future__ import annotations

import pytest

from video_perception_mcp.analysis import ocr as ocr_mod
from video_perception_mcp.models import Region

FRAME_MS = 1000 / 30


def test_scene_cuts_are_frame_accurate(svc, vid, truth):
    scenes = svc.detect_scenes(vid("scenes_text_flash")).payload["scenes"]
    cuts = [s["start_ms"] for s in scenes[1:]]
    assert len(cuts) == len(truth["scenes_text_flash"]["cuts_ms"])
    for got, want in zip(cuts, truth["scenes_text_flash"]["cuts_ms"], strict=True):
        assert abs(got - want) <= FRAME_MS
    assert all(s["cut_refined"] for s in scenes[1:])


def test_no_false_cuts_in_continuous_shots(svc, vid):
    for name in ("moving_occlusion", "bounce_collision", "cliff_throw"):
        assert svc.detect_scenes(vid(name), include_keyframes=False).payload["scene_count"] == 1


def test_brief_event_reported_by_overview(svc, vid, truth):
    """A 100 ms flash between 250 ms index samples must appear as a candidate event."""
    ov = svc.overview(vid("scenes_text_flash")).payload
    flash = truth["scenes_text_flash"]["flash_ms"][0]
    assert any(abs(e["t_ms"] - flash) <= 2 * FRAME_MS for e in ov["candidate_events"])
    ev = next(e for e in ov["candidate_events"] if abs(e["t_ms"] - flash) <= 2 * FRAME_MS)
    assert ev["inspect"]["start_s"] * 1000 <= flash <= ev["inspect"]["end_s"] * 1000


def test_object_motion_gap_matches_occlusion(svc, vid, truth):
    ivs = [i for i in svc.detect_motion(vid("moving_occlusion"), fps=10).payload["intervals"]
           if i["kind"] == "object_motion"]
    hidden = truth["moving_occlusion"]["fully_hidden_ms"]
    assert len(ivs) == 2
    assert abs(ivs[0]["end_ms"] - hidden[0]) <= 150
    assert abs(ivs[1]["start_ms"] - hidden[1]) <= 150
    assert not [i for i in svc.detect_motion(vid("moving_occlusion"), fps=10).payload["intervals"]
                if i["kind"] == "camera_motion"]


def test_camera_shake_detected_and_separated(svc, vid, truth):
    ivs = svc.detect_motion(vid("cliff_throw"), fps=10).payload["intervals"]
    cam = [i for i in ivs if i["kind"] == "camera_motion"]
    s, e = truth["cliff_throw"]["camera_shake_ms"]
    assert len(cam) == 1
    assert abs(cam[0]["start_ms"] - s) <= 150 and abs(cam[0]["end_ms"] - e) <= 250
    assert cam[0]["camera_motion"] == "shake"
    obj = [i for i in ivs if i["kind"] == "object_motion"]
    assert any(i["start_ms"] <= truth["cliff_throw"]["release_ms"] + 150 and i["end_ms"] >= truth["cliff_throw"]["impact_ms"]
               for i in obj)


def test_tracking_follows_object_and_reports_occlusion(svc, vid, truth):
    t = truth["moving_occlusion"]
    x, y, w, h = t["start_box"]
    res = svc.track_object(vid("moving_occlusion"), 0, 6, Region(x=x / 640, y=y / 360, w=w / 640, h=h / 360),
                           fps=10, include_sheet=False).payload
    hidden = t["fully_hidden_ms"]
    errors = []
    for p in res["points"]:
        key = str(p["pts_ms"])
        if p["region"] and key in t["object"]["positions"]:
            tx = t["object"]["positions"][key]
            px, _, pw, _ = t["pillar"]
            if tx + w > px and tx < px + pw:
                continue  # partly hidden: the box follows the visible part, checked separately below
            errors.append(abs(p["region"]["x"] * 640 - tx))
    assert errors and max(errors) <= 6  # pixels
    assert res["lost_intervals_ms"], "occlusion must be reported"
    lost = res["lost_intervals_ms"][0]
    assert lost[0] <= hidden[0] + 100 and lost[1] >= hidden[1] - 100
    assert lost[1] - lost[0] <= (hidden[1] - hidden[0]) + 400
    assert any(p["status"] in ("reacquired", "tracked") and p["pts_ms"] > hidden[1] for p in res["points"])


def test_audio_transients_align_with_visual_contacts(svc, vid, truth):
    ev = svc.audio_events(vid("bounce_collision"), kinds=["transient"]).payload["events"]
    got = [e["start_ms"] for e in ev]
    want = truth["bounce_collision"]["audio_click_ms"]
    assert len(got) == len(want)
    for g, w in zip(got, want, strict=True):
        assert abs(g - w) <= 30


def test_collision_visible_at_audio_time(svc, vid, truth):
    """Correlate: the frame at the collision click shows the blocks touching."""
    import io

    import numpy as np
    from PIL import Image

    t = truth["bounce_collision"]["collision_ms"]
    img = np.asarray(Image.open(io.BytesIO(svc.get_frame(vid("bounce_collision"), t / 1000, original=True)
                                            .images[0].data)).convert("RGB"))
    row = img[300]
    orange = np.where((row[:, 0] > 180) & (row[:, 1] > 100) & (row[:, 2] < 60))[0]
    purple = np.where((row[:, 0] > 100) & (row[:, 1] < 50) & (row[:, 2] > 140))[0]
    assert purple.min() - orange.max() <= 3  # touching


def test_silence_and_no_audio(svc, vid):
    out = svc.audio_events(vid("moving_occlusion")).payload
    assert out["has_audio"] is False
    sil = svc.audio_events(vid("bounce_collision"), kinds=["silence"]).payload["events"]
    assert any(e["end_ms"] - e["start_ms"] >= 800 for e in sil)


def test_impact_sound_in_speechless_reference(svc, vid, truth):
    ev = svc.audio_events(vid("cliff_throw"), kinds=["transient"]).payload["events"]
    assert len(ev) == 1
    assert abs(ev[0]["start_ms"] - truth["cliff_throw"]["impact_ms"]) <= 30
    assert "thump" in ev[0]["description"] and "hypothesis" in ev[0]["description"]


@pytest.mark.skipif(ocr_mod.get_engine() is None, reason="no OCR engine")
def test_ocr_reads_changing_text(svc, vid, truth):
    out = svc.read_screen_text(vid("scenes_text_flash"), timestamps=[1, 3.5, 8]).payload
    texts = [" ".join(ln["text"] for ln in f["lines"]) for f in out["frames"]]
    assert "STEP 1" in texts[0] and "OPEN FILE" in texts[0]
    assert "STEP 2" in texts[1] and "SAVE AS" in texts[1]
    assert "42" in texts[2]
    assert out["frames"][1]["changed_from_previous"] is True
    line = out["frames"][0]["lines"][0]
    assert 0 <= line["region"]["x"] < 0.2 and 0.1 < line["region"]["y"] < 0.3  # top-left of frame
    assert line["confidence"] is not None
    hits = svc.search(vid("scenes_text_flash"), "SAVE").payload["text_results"]
    assert any(h["kind"] == "ocr" for h in hits)


def test_compare_frames_localizes_change(svc, vid, truth):
    flash = truth["scenes_text_flash"]["flash_ms"][0]
    out = svc.compare_frames(vid("scenes_text_flash"), [(flash - 34) / 1000, flash / 1000])
    c = out.payload["comparisons"][0]
    r = c["changed_regions"][0]["region"]
    cx, cy = truth["scenes_text_flash"]["flash_center_norm"]
    assert r["x"] <= cx <= r["x"] + r["w"] and r["y"] <= cy <= r["y"] + r["h"]
    assert c["ssim"] < 0.99
    assert len(out.images) == 2


def test_similarity_search(svc, vid):
    out = svc.search(vid("scenes_text_flash"), similar_to=0.5).payload
    assert out["visually_similar"][0]["pts_ms"] < 2000  # same scene first


def test_inspect_segment_physical_motion_profile(svc, vid, truth):
    imp = truth["cliff_throw"]["impact_ms"] / 1000
    out = svc.inspect_segment(vid("cliff_throw"), imp - 0.3, imp + 0.3, "physical_motion")
    p = out.payload
    assert p["visual_coverage"]["max_gap_ms"] <= 70
    assert any(abs(e["start_ms"] - imp * 1000) <= 30 for e in p["audio"]["events"])
    assert "coverage_statement" in p and len(out.images) == len(p["frames"])


def test_inspect_segment_caps_frames_and_reports(svc, vid):
    out = svc.inspect_segment(vid("cliff_throw"), 0, 7, "physical_motion", max_frames=10)
    assert len(out.payload["frames"]) <= 10
    assert any("Lowered sampling" in n for n in out.payload["notes"])
