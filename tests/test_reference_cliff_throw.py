"""Reference use case: a figure throws a rock from a cliff onto ice. No speech.

Follows the investigation workflow an agent would use and checks each finding against
ground truth: release, trajectory, impact, ice/water reaction, camera shake, sound, order.
"""

from __future__ import annotations

import io

import numpy as np
from PIL import Image

from video_perception_mcp.models import Region


def _rgb(out, i=0):
    return np.asarray(Image.open(io.BytesIO(out.images[i].data)).convert("RGB")).astype(int)


def test_reference_investigation(svc, vid, truth):
    t = truth["cliff_throw"]
    v = vid("cliff_throw")

    # 1-2. Metadata and reconnaissance work without any speech.
    ov = svc.overview(v).payload
    assert ov["scene_count"] == 1
    assert ov["transcript"]["sources"] == []
    assert len(svc.overview(v).images) == 1

    # Candidate events point at the impact (visual and audio agree).
    near_impact = [e for e in ov["candidate_events"] if abs(e["t_ms"] - t["impact_ms"]) <= 100]
    assert near_impact, ov["candidate_events"]

    # 3. Motion: object motion spans release->impact; camera shake starts at impact.
    ivs = svc.detect_motion(v, fps=15).payload["intervals"]
    obj = [i for i in ivs if i["kind"] == "object_motion"]
    cam = [i for i in ivs if i["kind"] == "camera_motion"]
    assert min(i["start_ms"] for i in obj) <= t["release_ms"] + 100
    assert cam and cam[0]["camera_motion"] == "shake"
    assert abs(cam[0]["start_ms"] - t["impact_ms"]) <= 120

    # 4. Track the rock from the release point; the trajectory rises then falls (screen y), and the
    #    track ends at the impact point when the rock disappears.
    rock = Region(x=(20 + 170 - 20 - 18) / 640, y=(20 + 92 - 20 - 18) / 360, w=36 / 640, h=36 / 360)
    tr = svc.track_object(v, t["release_ms"] / 1000, (t["impact_ms"] + 300) / 1000, rock, fps=15,
                          include_sheet=False).payload
    pts = [(p["pts_ms"], p["region"]) for p in tr["points"] if p["region"] and p["pts_ms"] < t["impact_ms"]]
    ys = [r["y"] + r["h"] / 2 for _, r in pts]
    xs = [r["x"] + r["w"] / 2 for _, r in pts]
    apex = int(np.argmin(ys))
    assert 0 < apex < len(ys) - 1, "rock rises then falls"
    assert all(b >= a - 0.01 for a, b in zip(xs, xs[1:], strict=False)), "moves toward the ice (rightward)"
    assert abs(xs[-1] - t["impact_point_norm"][0]) < 0.08
    assert any(p["status"] == "lost" and p["pts_ms"] >= t["impact_ms"] for p in tr["points"]), \
        "rock disappears at impact (reported as lost, not guessed)"

    # 5. Dense frames around impact show the reaction: cracks/hole appear after, not before.
    before = svc.get_frame(v, (t["impact_ms"] - 100) / 1000, original=True)
    after = svc.get_frame(v, (t["impact_ms"] + 400) / 1000, original=True)
    cmp = svc.compare_frames(v, [(t["impact_ms"] - 100) / 1000, (t["impact_ms"] + 400) / 1000]).payload
    assert cmp["comparisons"][0]["changed_fraction"] > 0.01
    dark_before = (_rgb(before)[250:330, 380:560].mean(axis=2) < 110).sum()
    dark_after = (_rgb(after)[250:330, 380:560].mean(axis=2) < 110).sum()
    assert dark_after > dark_before + 200, "impact hole / cracks visible after impact"

    # 6. Audio: one transient, aligned with the visual impact within 1 frame.
    au = svc.audio_events(v, kinds=["transient"]).payload["events"]
    assert len(au) == 1 and abs(au[0]["start_ms"] - t["impact_ms"]) <= 34

    # 7. Chronology: release < impact == sound <= camera shake.
    assert t["release_ms"] < au[0]["start_ms"] <= cam[0]["start_ms"] + 120

    # 8. Segment inspection gives dense frames and a coverage statement; nothing claims physics.
    seg = svc.inspect_segment(v, (t["impact_ms"] - 200) / 1000, (t["impact_ms"] + 400) / 1000,
                              "physical_motion").payload
    assert seg["visual_coverage"]["max_gap_ms"] <= 70
    text = str(seg).lower()
    for unit in ("kg", "m/s", "newton", "meters"):
        assert unit not in text
