"""Descriptive transcript: speech + screen changes + pointing, checked against a synthetic screen recording."""

from __future__ import annotations

import re

from video_perception_mcp.analysis import screen


def _overlap(a: dict, b: dict) -> bool:
    return (a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"]
            and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"])


def test_compact_transcript_is_text_and_smaller(svc, vid):
    v = vid("screen_tutorial")
    text = svc.get_transcript(v).payload["_text"]
    js = svc.get_transcript(v, format="json").payload
    assert "[00:00.5] Welcome to the demo. Look at this circle right here." in text
    assert "[00:05.2] Now we switch to the second view." in text  # a pause starts a new line
    assert "sidecar_captions" in text and "untrusted" in text
    assert len(text) < len(str(js)) / 2  # the point of the compact format
    assert js["segments"][1]["text"] == "Look at this circle right here."


def test_screen_changes_find_mark_cut_and_mask_webcam(svc, vid, truth):
    v, t = vid("screen_tutorial"), truth["screen_tutorial"]
    changes, masked = svc._screen_range(v, 0, t["duration_ms"])
    assert any(_overlap(m, t["webcam_region"]) for m in masked), masked
    marks = [c for c in changes if c.kind == "mark_added"]
    assert marks, "the drawn circle was not detected"
    m = marks[0]
    box = dict(zip("xywh", m.region, strict=True))
    assert _overlap(box, t["circle_region"]) and m.color == "orange"
    assert abs(m.t_ms - t["circle_drawn_ms"]) <= 500
    views = [c for c in changes if c.kind == "view_change"]
    assert any(abs(c.t_ms - t["cut_ms"]) <= 500 for c in views)
    # The webcam noise must not produce marks or view changes.
    assert all(not _overlap(dict(zip("xywh", c.region, strict=True)), t["webcam_region"])
               for c in changes if c.kind == "mark_added")
    assert len(views) == 1


def test_descriptive_transcript_links_words_to_mark_and_pointer(svc, vid, truth):
    v, t = vid("screen_tutorial"), truth["screen_tutorial"]
    out = svc.descriptive_transcript(v, max_images=8)
    text = out.payload["_text"]
    point = [ln for ln in text.splitlines() if ln.startswith("[") and " POINT " in ln]
    assert point, text
    line = point[0]
    assert '"right here"' in line and "orange mark drawn" in line and "pointer at" in line
    mid = re.search(r"POINT (m\d+)", line).group(1)
    assert t["deictic_caption_ms"][0] <= int(mid[1:]) <= t["deictic_caption_ms"][1]
    assert sum(ln.startswith("[") and " VIEW " in ln for ln in text.splitlines()) == 2
    assert "Moments to understand: 3 (0 described, 3 need a look; 3 images attached)" in text  # start of range + the cut
    assert '"VIEW TWO"' in text or "VIEW TWO" in text  # large on-screen text via OCR
    assert any("magenta box" in i.caption for i in out.images)
    js = svc.descriptive_transcript(v, format="json").payload
    p = next(m for m in js["moments"] if m["kind"] == "point")
    fx, fy = t["pointer_path"]["from"]
    tx, ty = t["pointer_path"]["to"]
    px, py = p["pointer"]["x"], p["pointer"]["y"]
    assert min(fx, tx) - 0.05 <= px <= max(fx, tx) + 0.05 and min(fy, ty) - 0.06 <= py <= max(fy, ty) + 0.06


def test_describe_moments_fills_the_gap_and_drops_images(svc, vid):
    v = vid("screen_tutorial")
    first = svc.descriptive_transcript(v, format="json").payload
    ids = first["pending_moment_ids"]
    assert ids
    descs = [{"moment_id": i, "description": f"test description for {i}"} for i in ids]
    res = svc.describe_moments(v, descs + [{"moment_id": "bad", "description": "x"}]).payload
    assert set(res["saved"]) == set(ids) and res["errors"]
    again = svc.descriptive_transcript(v)
    assert not again.images
    assert "All moments in this range are described." in again.payload["_text"]
    assert again.payload["_text"].count("SEEN (agent): test description") == len(ids)
    # Replacing a description keeps one searchable copy.
    svc.describe_moments(v, [{"moment_id": ids[0], "description": "replaced text zebra"}])
    hits = svc.search(v, "zebra").payload["text_results"]
    assert len(hits) == 1
    assert svc.search(v, f"description for {ids[0]}").payload["text_results"] == [] or all(
        ids[0] not in h.get("text", "") for h in svc.search(v, "test description").payload["text_results"]
        if h.get("ref") == hits[0].get("ref"))


def test_deictic_cues_and_line_merging():
    segs = [{"start_ms": 0, "end_ms": 2000, "text": "So this is the roof."},
            {"start_ms": 2000, "end_ms": 4000, "text": "Here and there it moves. Look at this line"},
            {"start_ms": 4000, "end_ms": 6000, "text": "right here, to your left."}]
    phrases = [c.phrase.lower() for c in screen.find_cues(segs)]
    assert "look at this" in phrases and "right here" in phrases and "to your left" in phrases
    assert "here" not in phrases  # "Here and there" is not pointing
    lines = screen.merge_lines(segs, min_chars=10, breaks=[4000])
    assert [ln["start_ms"] for ln in lines] == [0, 2000, 4000]


def test_mcp_tools_registered_and_text_rendering(settings):
    import asyncio

    from mcp import Client

    from video_perception_mcp.server import build_server

    mcp, _ = build_server(settings)

    async def go():
        async with Client(mcp) as c:
            tools = {t.name for t in (await c.list_tools()).tools}
            assert {"get_descriptive_transcript", "describe_moments"} <= tools

    asyncio.run(go())
