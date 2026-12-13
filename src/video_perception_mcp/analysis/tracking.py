"""Single-object tracking from an agent-supplied bounding box.

Two cues, both deterministic:

* appearance  normalized cross-correlation (NCC) of a template, at three scales, inside a
              search window centred on a constant-velocity prediction. The template is the
              object box itself when it has texture, or the box plus a margin of context when
              the object is a flat colour (a flat patch has nothing for NCC to lock onto).
* motion+colour  pixels that changed since the previous analysed frame *and* have the
              object's colour, grouped into blobs; the blob nearest the prediction with a
              plausible size is taken. This follows fast, rotating or blurred objects where
              the template stops matching.

Each point says which cue located it. ``match_score`` is the NCC value (appearance) and is
``None`` for motion+colour points; it measures similarity to the template, not the
probability that the track is right. When neither cue finds the object it is reported as
``lost`` (occluded, out of frame, or changed appearance: the tracker cannot tell which),
and later frames are searched globally to reacquire it.
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from ..media import VideoDecoder
from ..models import Region


def _best_ncc(gray: np.ndarray, tmpl: np.ndarray, window: tuple[int, int, int, int]) -> tuple[float, tuple]:
    wx0, wy0, wx1, wy1 = window
    region = gray[wy0:wy1, wx0:wx1]
    best = (-2.0, (0, 0, tmpl.shape[1], tmpl.shape[0]))
    for s in (0.9, 1.0, 1.1):
        tw, th = max(4, int(round(tmpl.shape[1] * s))), max(4, int(round(tmpl.shape[0] * s)))
        if region.shape[0] < th or region.shape[1] < tw:
            continue
        t = cv2.resize(tmpl, (tw, th))
        if float(t.std()) < 1e-3:
            continue
        res = cv2.matchTemplate(region, t, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(res)
        if mx > best[0]:
            best = (float(mx), (wx0 + loc[0], wy0 + loc[1], tw, th))
    return best


def track(path: Path, offset_ms: int, start_ms: int, end_ms: int, init: Region, fps: float | None,
          width: int = 640, lost_threshold: float = 0.55, max_points: int = 600) -> dict:
    interval = None if not fps else 1000.0 / fps
    points: list[dict] = []
    state: dict = {}
    shape = (0, 0)
    with VideoDecoder(path, offset_ms) as dec:
        for pts, rgb in dec.iter_frames(start_ms, end_ms, interval, width):
            gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
            H, W = gray.shape
            shape = (W, H)
            if not state:
                x0, y0, x1, y1 = init.to_pixels(W, H)
                w, h = x1 - x0, y1 - y0
                inner = gray[y0:y1, x0:x1]
                textured = float(inner.std()) >= 12
                pad = 0 if textured else max(6, int(0.25 * max(w, h)))
                px0, py0, px1, py1 = max(0, x0 - pad), max(0, y0 - pad), min(W, x1 + pad), min(H, y1 + pad)
                cx0, cy0 = x0 + w // 4, y0 + h // 4
                core = rgb[cy0:max(cy0 + 1, y1 - h // 4), cx0:max(cx0 + 1, x1 - w // 4)].reshape(-1, 3)
                state = {
                    "tmpl": gray[py0:py1, px0:px1].copy(), "orig": gray[py0:py1, px0:px1].copy(),
                    "inner_off": (x0 - px0, y0 - py0), "size": (w, h), "box": (x0, y0, w, h),
                    "color": np.median(core, axis=0).astype(np.float32), "vel": (0.0, 0.0), "lost": False,
                    "prev_rgb": rgb, "prev_gray": gray, "last_t": pts,
                }
                points.append({"pts_ms": pts, "region": init.model_dump(), "match_score": 1.0, "status": "tracked",
                               "cue": "initial"})
                continue
            w, h = state["size"]
            bx, by = state["box"][0], state["box"][1]
            vx, vy = state["vel"]
            pcx, pcy = bx + w / 2 + vx, by + h / 2 + vy  # predicted centre
            speed = float(np.hypot(vx, vy))
            ox, oy = state["inner_off"]
            th, tw = state["tmpl"].shape
            if state["lost"]:
                window = (0, 0, W, H)
            else:
                rx, ry = max(tw, 24) * 1.2 + abs(vx) * 1.5, max(th, 24) * 1.2 + abs(vy) * 1.5
                window = (int(max(0, pcx - ox - w / 2 - rx)), int(max(0, pcy - oy - h / 2 - ry)),
                          int(min(W, pcx - ox - w / 2 + tw + rx)), int(min(H, pcy - oy - h / 2 + th + ry)))
            a1 = _best_ncc(gray, state["tmpl"], window)
            a2 = _best_ncc(gray, state["orig"], window)
            score, (mx, my, mw, mh) = max(a1, a2, key=lambda a: a[0])
            sx, sy = mw / tw, mh / th
            app_box = (mx + ox * sx, my + oy * sy, w * sx, h * sy)

            # Motion + colour cue.
            diff = np.abs(rgb.astype(np.int16) - state["prev_rgb"].astype(np.int16)).max(axis=2) > 25
            cdist = np.linalg.norm(rgb.astype(np.float32) - state["color"], axis=2)
            mask = (diff & (cdist < 28)).astype(np.uint8)
            mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
            n, _, stats, cents = cv2.connectedComponentsWithStats(mask, 8)
            area0 = w * h
            reach = (max(w, h) * 2 + speed * 2) if not state["lost"] else max(W, H)
            blob = None
            for i in range(1, n):
                bxs, bys, bws, bhs, area = stats[i]
                if area < 0.15 * area0 or area > 4 * area0:
                    continue
                d = float(np.hypot(cents[i][0] - pcx, cents[i][1] - pcy))
                if d <= reach and (blob is None or d < blob[0]):
                    blob = (d, cents[i])
            app_dist = float(np.hypot(app_box[0] + app_box[2] / 2 - pcx, app_box[1] + app_box[3] / 2 - pcy))

            status, cue, box = None, None, None
            if state["lost"] and score < 0.8:
                score_ok = False  # reacquiring after a loss needs a strong appearance match
            else:
                score_ok = score >= 0.8 or (score >= lost_threshold and blob is None)
            if score_ok:
                status = ("reacquired" if state["lost"] else ("tracked" if score >= 0.75 else "low_confidence"))
                cue, box = "appearance", app_box
            elif blob is not None and (score < 0.8 or app_dist > max(w, h)):
                cx, cy = blob[1]
                status = "reacquired" if state["lost"] else "tracked_by_motion"
                cue, box, score = "motion_color", (cx - w / 2, cy - h / 2, w, h), None
            if box is None:
                state["lost"] = True
                points.append({"pts_ms": pts, "region": None, "match_score": round(score, 3), "status": "lost",
                               "cue": None})
            else:
                x, y, bw, bh = box
                x, y = float(np.clip(x, 0, W - 1)), float(np.clip(y, 0, H - 1))
                ncx, ncy = x + bw / 2, y + bh / 2
                if not state["lost"]:
                    state["vel"] = (0.6 * (ncx - (bx + w / 2)) + 0.4 * vx, 0.6 * (ncy - (by + h / 2)) + 0.4 * vy)
                else:
                    state["vel"] = (0.0, 0.0)
                state["box"], state["lost"] = (x, y, w, h), False
                if cue == "appearance" and score is not None and score >= 0.9:
                    ix, iy = int(round(x - ox * sx)), int(round(y - oy * sy))
                    patch = gray[max(0, iy):max(0, iy) + th, max(0, ix):max(0, ix) + tw]
                    if patch.shape == state["tmpl"].shape:
                        state["tmpl"] = 0.85 * state["tmpl"] + 0.15 * patch
                reg = Region(x=min(x / W, 0.999), y=min(y / H, 0.999), w=max(1.0, min(bw, W - x)) / W,
                             h=max(1.0, min(bh, H - y)) / H)
                points.append({"pts_ms": pts, "region": reg.model_dump(),
                               "match_score": None if score is None else round(score, 3), "status": status,
                               "cue": cue})
            state["prev_rgb"], state["prev_gray"] = rgb, gray
            if len(points) >= max_points:
                break

    lost_spans: list[list[int]] = []
    cur = None
    for p in points:
        if p["status"] == "lost":
            cur = [p["pts_ms"], p["pts_ms"]] if cur is None else [cur[0], p["pts_ms"]]
        elif cur is not None:
            lost_spans.append(cur)
            cur = None
    if cur is not None:
        lost_spans.append(cur)
    vel = []
    prev = None
    for p in points:
        if p["region"] is None:
            prev = None
            continue
        r = p["region"]
        c = (r["x"] + r["w"] / 2, r["y"] + r["h"] / 2)
        if prev is not None and p["pts_ms"] > prev[0]:
            dt = (p["pts_ms"] - prev[0]) / 1000
            vel.append({"t_ms": p["pts_ms"], "vx_norm_per_s": round((c[0] - prev[1][0]) / dt, 4),
                        "vy_norm_per_s": round((c[1] - prev[1][1]) / dt, 4)})
        prev = (p["pts_ms"], c)
    return {
        "points": points,
        "lost_intervals_ms": lost_spans,
        "velocity": vel,
        "analysis_size": shape,
        "method": "ncc_template (multiscale, velocity-predicted window) + motion/colour blob fallback",
        "confidence_kind": "match_score = NCC appearance similarity (-1..1), not a probability; null for "
                           "motion_color points",
        "notes": ["'lost' means neither cue found the object: it may be occluded, out of frame, blurred or "
                  "changed in appearance. The tracker cannot tell which.",
                  "'tracked_by_motion' points follow a moving blob of the object's colour; verify with frames.",
                  "When the object is partly hidden, the box follows the visible part, so its centre shifts.",
                  "Velocities are in image coordinates (fraction of frame per second), not physical units."],
    }
