"""Screen-change analysis and speech cues for the descriptive transcript.

Everything here is computed locally from pixels and caption text. Nothing here names
objects: it finds *where* and *when* something on screen changed, so the calling agent
(or a recorded description) can say *what* it is.

Change kinds between two sampled frames (after masking areas that change constantly,
such as a webcam inset or a live price ticker):

- ``view_change``: a large part of the screen changed (new slide, new chart, cut).
- ``view_moved``: the picture shifted as a whole (scroll or pan); region x/y hold the shift.
- ``mark_added``: new strongly coloured pixels appeared in a bounded area (a drawn circle,
  arrow, highlight box) — the typical "look here" annotation.
- ``mark_removed``: strongly coloured pixels disappeared.
- ``pointer``: a small blob that moved (mouse pointer or a laser dot).
- ``local_update``: any other bounded change.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

import cv2
import numpy as np

ANALYSIS_WIDTH = 480
GRID_W, GRID_H = 32, 18
ACTIVE_CELL_FREQ = 0.3          # a cell changing in >30% of frame pairs is "always moving"
VIEW_CHANGE_FRAC = 0.25         # >25% of the unmasked screen changed -> new view
REDRAW_FRAC = 0.04              # >4% changed and spread over half the width -> redrawn view
POINTER_MAX_FRAC = 0.002        # blobs up to 0.2% of the frame can be a pointer
MARK_MIN_FRAC = 0.0004
SAT_MIN, VAL_MIN = 110, 90      # HSV thresholds for "strongly coloured" pixels


@dataclass
class Change:
    t_ms: int                   # time of the later frame of the pair
    kind: str
    region: tuple[float, float, float, float]  # normalized x, y, w, h
    area_frac: float
    color: str | None = None

    def as_dict(self) -> dict:
        x, y, w, h = self.region
        d = {"t_ms": self.t_ms, "kind": self.kind,
             "region": {"x": round(x, 4), "y": round(y, 4), "w": round(w, 4), "h": round(h, 4)},
             "area_frac": round(self.area_frac, 5)}
        if self.color:
            d["color"] = self.color
        return d


@dataclass
class ScreenAnalysis:
    start_ms: int
    end_ms: int
    interval_ms: int
    frames: int
    changes: list[Change] = field(default_factory=list)
    masked_regions: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"start_ms": self.start_ms, "end_ms": self.end_ms, "interval_ms": self.interval_ms,
                "frames": self.frames, "changes": [c.as_dict() for c in self.changes],
                "masked_regions": self.masked_regions}

    @classmethod
    def from_dict(cls, d: dict) -> ScreenAnalysis:
        ch = [Change(c["t_ms"], c["kind"], (c["region"]["x"], c["region"]["y"], c["region"]["w"], c["region"]["h"]),
                     c["area_frac"], c.get("color")) for c in d["changes"]]
        return cls(d["start_ms"], d["end_ms"], d["interval_ms"], d["frames"], ch, d["masked_regions"])


def color_name(hue_deg: float) -> str:
    h = hue_deg % 360
    for limit, name in ((15, "red"), (45, "orange"), (70, "yellow"), (165, "green"), (195, "cyan"),
                        (255, "blue"), (290, "purple"), (335, "magenta"), (360, "red")):
        if h < limit:
            return name
    return "red"


def _strong_color(hsv: np.ndarray) -> np.ndarray:
    return (hsv[..., 1] >= SAT_MIN) & (hsv[..., 2] >= VAL_MIN)


@dataclass
class _Blob:
    box: tuple[int, int, int, int]  # x, y, w, h in analysis pixels
    area: int
    cells: frozenset[int]
    color_new: float                # fraction of blob pixels that became strongly coloured
    color_gone: float
    hue: float | None


def _pair_blobs(a: np.ndarray, b: np.ndarray, ha: np.ndarray, hb: np.ndarray) -> tuple[list[_Blob], np.ndarray]:
    h, w = a.shape[:2]
    diff = np.abs(a.astype(np.int16) - b.astype(np.int16)).max(axis=2) > 30
    mask = cv2.morphologyEx(diff.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    ca, cb = _strong_color(ha), _strong_color(hb)
    appeared = cb & ~ca
    gone = ca & ~cb
    cell_of = (np.arange(h)[:, None] * GRID_H // h) * GRID_W + (np.arange(w)[None, :] * GRID_W // w)
    blobs = []
    for i in range(1, n):
        x, y, bw, bh, area = (int(v) for v in stats[i])
        if area < 3:
            continue
        sel = labels[y:y + bh, x:x + bw] == i
        app = appeared[y:y + bh, x:x + bw][sel]
        gon = gone[y:y + bh, x:x + bw][sel]
        hue = None
        if app.any():
            hues = hb[y:y + bh, x:x + bw, 0][sel][app].astype(np.float64) * 2.0  # OpenCV hue is 0..179
            ang = np.deg2rad(hues)
            hue = float(np.rad2deg(np.arctan2(np.sin(ang).mean(), np.cos(ang).mean())) % 360)
        cells = frozenset(np.unique(cell_of[y:y + bh, x:x + bw][sel]).tolist())
        blobs.append(_Blob((x, y, bw, bh), area, cells, float(app.mean()), float(gon.mean()), hue))
    return blobs, mask.astype(bool)


def analyse_frames(frames: list[tuple[int, np.ndarray]], interval_ms: int) -> ScreenAnalysis:
    """``frames``: chronological (pts_ms, RGB image at ANALYSIS_WIDTH)."""
    if not frames:
        return ScreenAnalysis(0, 0, interval_ms, 0)
    h, w = frames[0][1].shape[:2]
    total = float(h * w)
    hsv = [cv2.cvtColor(img, cv2.COLOR_RGB2HSV) for _, img in frames]
    pairs: list[tuple[int, list[_Blob], int]] = []
    shifts: list[tuple[float, float, float] | None] = []
    cell_hits = np.zeros(GRID_W * GRID_H, np.int32)
    for k in range(1, len(frames)):
        blobs, mask = _pair_blobs(frames[k - 1][1], frames[k][1], hsv[k - 1], hsv[k])
        changed = int(mask.sum())
        pairs.append((frames[k][0], blobs, changed))
        shift = _content_shift(frames[k - 1][1], frames[k][1], mask) if changed / total >= 0.003 else None
        shifts.append(shift)
        # A view change or scroll touches everything; do not let it mark cells as "always moving".
        if changed / total < VIEW_CHANGE_FRAC and shift is None:
            for c in set().union(*[b.cells for b in blobs]) if blobs else ():
                cell_hits[c] += 1
    n_pairs = max(1, len(pairs))
    active = set(np.nonzero(cell_hits >= max(3, ACTIVE_CELL_FREQ * n_pairs))[0].tolist())
    cell_area = total / (GRID_W * GRID_H)
    usable = max(1.0, total - len(active) * cell_area)

    out = ScreenAnalysis(frames[0][0], frames[-1][0], interval_ms, len(frames),
                         masked_regions=_cells_to_regions(active))
    for (t, blobs, _changed), shift in zip(pairs, shifts, strict=True):
        if shift is not None:
            out.changes.append(Change(t, "view_moved", (shift[0], shift[1], 1.0, 1.0), shift[2]))
            continue
        kept = [b for b in blobs if not b.cells or len(b.cells & active) / len(b.cells) < 0.5]
        moved = sum(b.area for b in kept)
        spread = 0.0
        if kept:
            spread = (max(b.box[0] + b.box[2] for b in kept) - min(b.box[0] for b in kept)) / w
        # A large change, or a moderate one spread across the screen (chart rescaled or redrawn),
        # is a new view; its individual blobs are not marks or pointers.
        if moved / usable >= VIEW_CHANGE_FRAC or (moved / usable >= REDRAW_FRAC and spread >= 0.5):
            out.changes.append(Change(t, "view_change", (0.0, 0.0, 1.0, 1.0), moved / total))
            continue
        for b in kept:
            x, y, bw, bh = b.box
            frac = b.area / total
            region = (x / w, y / h, bw / w, bh / h)
            if frac >= MARK_MIN_FRAC and b.color_new >= 0.4 and b.hue is not None:
                out.changes.append(Change(t, "mark_added", region, frac, color_name(b.hue)))
            elif frac >= MARK_MIN_FRAC and b.color_gone >= 0.4:
                out.changes.append(Change(t, "mark_removed", region, frac))
            elif frac <= POINTER_MAX_FRAC and max(bw / w, bh / h) <= 0.08:
                out.changes.append(Change(t, "pointer", region, frac))
            elif frac >= MARK_MIN_FRAC:
                out.changes.append(Change(t, "local_update", region, frac))
    out.changes = _drop_pointer_noise(out.changes)
    return out


def _drop_pointer_noise(changes: list[Change]) -> list[Change]:
    """Remove "pointer" blobs that are not a moving pointer.

    - Static flicker: the same spot changes again and again (blinking text, live numbers).
    - Axis bands: many blobs share one column or one row while the other coordinate varies
      (labels that follow a crosshair along a chart axis).
    """
    ptr = [c for c in changes if c.kind == "pointer"]
    if not ptr:
        return changes
    centers = np.array([(c.region[0] + c.region[2] / 2, c.region[1] + c.region[3] / 2) for c in ptr])
    drop: set[int] = set()
    for i, (cx, cy) in enumerate(centers):
        dx = np.abs(centers[:, 0] - cx)
        dy = np.abs(centers[:, 1] - cy)
        same_spot = int(((dx < 0.01) & (dy < 0.01)).sum()) - 1
        col = (dx < 0.012) & (dy >= 0.03)
        row = (dy < 0.012) & (dx >= 0.03)
        if same_spot >= 2 or int(col.sum()) >= 6 or int(row.sum()) >= 6:
            drop.add(id(ptr[i]))
    return [c for c in changes if id(c) not in drop]


def _content_shift(a: np.ndarray, b: np.ndarray, mask: np.ndarray) -> tuple[float, float, float] | None:
    """Detect a scroll or pan: the whole picture shifted. Returns (dx, dy) as fractions of the frame
    (positive = content moved right/down) and the fraction of changed pixels the shift explains."""
    ga = cv2.cvtColor(a, cv2.COLOR_RGB2GRAY).astype(np.float32)
    gb = cv2.cvtColor(b, cv2.COLOR_RGB2GRAY).astype(np.float32)
    h, w = ga.shape
    win = cv2.createHanningWindow((w, h), cv2.CV_32F)
    (dx, dy), resp = cv2.phaseCorrelate(ga, gb, win)
    if resp < 0.08 or (abs(dx) < 1.5 and abs(dy) < 1.5):
        return None
    m = np.float32([[1, 0, dx], [0, 1, dy]])
    moved = cv2.warpAffine(ga, m, (w, h), borderMode=cv2.BORDER_REPLICATE)
    m_x, m_y = int(abs(dx)) + 2, int(abs(dy)) + 2
    inner = (slice(m_y, h - m_y), slice(m_x, w - m_x))
    raw = int((np.abs(ga - gb)[inner] > 30).sum())
    comp = int((np.abs(moved - gb)[inner] > 30).sum())
    if raw == 0 or comp > 0.5 * raw:
        return None
    return (dx / w, dy / h, 1.0 - comp / raw)


def merge_regions(regions: list[dict]) -> list[dict]:
    """Union overlapping normalized boxes (masked areas found separately in each chunk)."""
    boxes = [dict(r) for r in regions]
    merged = True
    while merged:
        merged = False
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                a, b = boxes[i], boxes[j]
                if (a["x"] <= b["x"] + b["w"] and b["x"] <= a["x"] + a["w"]
                        and a["y"] <= b["y"] + b["h"] and b["y"] <= a["y"] + a["h"]):
                    x0, y0 = min(a["x"], b["x"]), min(a["y"], b["y"])
                    x1 = max(a["x"] + a["w"], b["x"] + b["w"])
                    y1 = max(a["y"] + a["h"], b["y"] + b["h"])
                    boxes[i] = {"x": round(x0, 3), "y": round(y0, 3), "w": round(x1 - x0, 3), "h": round(y1 - y0, 3)}
                    del boxes[j]
                    merged = True
                    break
            if merged:
                break
    return sorted(boxes, key=lambda r: -r["w"] * r["h"])


def _cells_to_regions(cells: set[int]) -> list[dict]:
    """Bounding boxes of connected groups of masked grid cells (normalized)."""
    if not cells:
        return []
    grid = np.zeros((GRID_H, GRID_W), np.uint8)
    for c in cells:
        grid[c // GRID_W, c % GRID_W] = 1
    n, _, stats, _ = cv2.connectedComponentsWithStats(grid, connectivity=8)
    regions = []
    for i in range(1, n):
        x, y, bw, bh, _a = (int(v) for v in stats[i])
        regions.append({"x": round(x / GRID_W, 3), "y": round(y / GRID_H, 3),
                        "w": round(bw / GRID_W, 3), "h": round(bh / GRID_H, 3)})
    return regions


# ---------------------------------------------------------------------- speech cues

# Phrases where the speaker refers to something on screen rather than describing it in words.
DEICTIC = re.compile(
    r"\b(right here|over here|up here|down here|in here|this right here|that right there|right there|"
    r"(?:as )?you can see|you(?:'ll| will)? (?:see|notice)|look(?:ing)? at (?:this|that|these|here)|"
    r"see (?:this|that|these|here|how)|notice (?:how|that|this|these)|"
    r"this (?:one|line|area|level|candle|wick|box|part|zone|spot|move|point|bar|section|button|field|menu|icon)|"
    r"these (?:candles|wicks|lines|levels|ones|bars|points|areas|boxes|buttons)|"
    r"to (?:my|your|the) (?:left|right)|"
    r"(?<!out )(?<!from )\bhere\b(?! and there)(?!'s)(?! is)(?! we go))",
    re.IGNORECASE,
)


@dataclass
class Cue:
    t_ms: int
    phrase: str
    segment_text: str


def find_cues(segments: list[dict]) -> list[Cue]:
    """Deictic phrases with an estimated time.

    Uses word timestamps when present; otherwise interpolates by character position
    within the caption segment (accurate to roughly a second for typical captions).
    """
    cues = []
    for seg in segments:
        text = seg["text"]
        s, e = int(seg["start_ms"]), int(seg["end_ms"])
        words = seg.get("words") or []
        for m in DEICTIC.finditer(text):
            t = None
            if words:
                target = m.group(0).split()[0].lower().strip(".,?!")
                for wd in words:
                    if wd.get("word", "").lower().strip(" .,?!") == target and "start_ms" in wd:
                        t = int(wd["start_ms"])
                        break
            if t is None:
                frac = m.start() / max(1, len(text))
                t = int(s + frac * max(0, e - s))
            cues.append(Cue(t, m.group(0), text))
    return cues


# ---------------------------------------------------------------------- line merging

def merge_lines(segments: list[dict], max_ms: int = 20000, min_chars: int = 40,
                breaks: list[int] | None = None, pause_ms: int = 1000) -> list[dict]:
    """Join caption fragments into sentence-sized lines: [{start_ms, end_ms, text}].

    A line ends at sentence punctuation (once it has ``min_chars``), after ``max_ms``, or just
    before any time in ``breaks`` (so a screen change lands between lines, not inside one), or at a
    pause in speech longer than ``pause_ms``, or when the speaker changes. A line keeps the
    segment's ``speaker`` when the captions name one.
    """
    lines: list[dict] = []
    cur: dict | None = None
    brk = sorted(breaks or [])
    bi = 0
    for seg in segments:
        text = " ".join(seg["text"].split())
        if not text:
            continue
        s = int(seg["start_ms"])
        while bi < len(brk) and brk[bi] <= s:
            if cur is not None and cur["start_ms"] < brk[bi]:
                lines.append(cur)
                cur = None
            bi += 1
        spk = seg.get("speaker")
        if cur is not None and (s - cur["end_ms"] > pause_ms or cur.get("speaker") != spk):
            lines.append(cur)
            cur = None
        if cur is None:
            cur = {"start_ms": s, "end_ms": int(seg["end_ms"]), "text": text}
            if spk:
                cur["speaker"] = spk
        else:
            cur["text"] += " " + text
            cur["end_ms"] = int(seg["end_ms"])
        ends = cur["text"].rstrip().endswith((".", "?", "!"))
        if (ends and len(cur["text"]) >= min_chars) or cur["end_ms"] - cur["start_ms"] >= max_ms:
            lines.append(cur)
            cur = None
    if cur is not None:
        lines.append(cur)
    return lines


# ---------------------------------------------------------------------- pointer near a cue

def _in_regions(cx: float, cy: float, regions: list[dict]) -> bool:
    return any(r["x"] <= cx <= r["x"] + r["w"] and r["y"] <= cy <= r["y"] + r["h"] for r in regions)


def find_pointer(frames: list[tuple[int, np.ndarray]], masked: list[dict], t_ms: int) -> dict | None:
    """Find a moving pointer (mouse cursor, laser dot) in densely sampled frames around ``t_ms``.

    A pointer shows up as a small blob present in frame k but in neither neighbour (it moved
    away). Blobs from consecutive frames are linked into a path; the longest path of at least
    3 steps that is not confined to one row or column (axis labels following a crosshair) wins.
    Returns {"t_ms", "x", "y", "path": [[t, x, y], ...]} in normalized coordinates, or None.
    """
    if len(frames) < 3:
        return None
    grey = [cv2.cvtColor(img, cv2.COLOR_RGB2GRAY).astype(np.int16) for _, img in frames]
    h, w = grey[0].shape
    total = float(h * w)
    cands: list[list[tuple[int, float, float]]] = [[] for _ in frames]
    for k in range(1, len(frames) - 1):
        # Compare with neighbours 1 and 2 steps away: a slow pointer overlaps its own position
        # in the next frame, so the 2-step comparison is what catches it.
        found = []
        for gap in (1, 2):
            a, b = max(0, k - gap), min(len(frames) - 1, k + gap)
            if a == k or b == k:
                continue
            found.append((np.abs(grey[k] - grey[a]) > 40) & (np.abs(grey[k] - grey[b]) > 40))
        only_here = np.logical_or.reduce(found)
        mask = cv2.dilate(only_here.astype(np.uint8), np.ones((3, 3), np.uint8))
        n, _labels, stats, cents = cv2.connectedComponentsWithStats(mask, connectivity=8)
        for i in range(1, n):
            x, y, bw, bh, area = (int(v) for v in stats[i])
            if area < 6 or area / total > 0.0015 or max(bw / w, bh / h) > 0.08:
                continue
            cx, cy = float(cents[i][0] / w), float(cents[i][1] / h)
            if not _in_regions(cx, cy, masked):
                cands[k].append((frames[k][0], cx, cy))
    # Link into paths (greedy, nearest next candidate within 10% of the frame).
    paths: list[list[tuple[int, float, float]]] = []
    for k in range(1, len(frames) - 1):
        for start in cands[k]:
            path = [start]
            j = k + 1
            while j < len(frames) - 1:
                nxt = [c for c in cands[j] if math.hypot(c[1] - path[-1][1], c[2] - path[-1][2]) <= 0.10]
                if not nxt:
                    break
                path.append(min(nxt, key=lambda c: math.hypot(c[1] - path[-1][1], c[2] - path[-1][2])))
                j += 1
            if len(path) >= 3:
                paths.append(path)
    best: list[tuple[int, float, float]] = []
    for path in sorted(paths, key=len, reverse=True):
        xs = np.array([p[1] for p in path])
        ys = np.array([p[2] for p in path])
        # Robust spread (10th-90th percentile): one stray blob must not make a line look like a path.
        xr = float(np.percentile(xs, 90) - np.percentile(xs, 10))
        yr = float(np.percentile(ys, 90) - np.percentile(ys, 10))
        if max(xr, yr) < 0.01:
            continue  # not moving
        if (xr < 0.015 and xr < 0.25 * yr) or (yr < 0.015 and yr < 0.25 * xr):
            continue  # sliding along one line, like a label following a crosshair on a chart axis
        best = path
        break
    if not best:
        return None
    tx, ty, at_ms = _pointer_target(best, frames[-1][0], frames[1][0] - frames[0][0])
    return {"t_ms": at_ms, "x": round(tx, 3), "y": round(ty, 3),
            "path": [[p[0], round(p[1], 3), round(p[2], 3)] for p in best]}


def _pointer_target(path: list[tuple[int, float, float]], window_end_ms: int, step_ms: int,
                    radius: float = 0.05) -> tuple[float, float, int]:
    """Where the pointer settles: the place it circles or stops, not where it passes through.

    People often say "look at this" while still moving toward the target, then circle it or
    stop on it. Each path point scores the number of path points within ``radius`` (circling
    gives a dense cluster). A path that ends well before the window does means the pointer
    stopped (a still pointer is invisible to frame differences), so its last point gets a
    bonus for the frames it stayed there. Returns the cluster centre and a time inside it.
    """
    def near(p, q):
        return math.hypot(p[1] - q[1], p[2] - q[2]) <= radius

    scores = [sum(near(p, q) for q in path) for p in path]
    still_frames = max(0, (window_end_ms - path[-1][0]) // max(1, step_ms) - 1)
    scores[-1] += min(int(still_frames), 10)
    best_i = max(range(len(path)), key=lambda i: (scores[i], i))
    cluster = [q for q in path if near(path[best_i], q)]
    cx = float(np.mean([q[1] for q in cluster]))
    cy = float(np.mean([q[2] for q in cluster]))
    times = sorted(q[0] for q in cluster)
    return cx, cy, times[len(times) // 2]
