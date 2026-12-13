"""Motion measurement: frame differencing, optical flow and camera-motion estimation.

For each consecutive pair of analysed frames:

1. Track corner features with pyramidal Lucas-Kanade and fit a similarity transform
   (RANSAC). Its translation/scale/rotation is the *global* (camera) motion.
2. Warp the previous frame by that transform and difference it with the current one.
   Pixels that still differ belong to things moving *relative to the scene*.
3. Dense Farneback flow gives a mean flow magnitude for the pair.

All outputs are computed measurements, not interpretations.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from ..media import VideoDecoder
from ..models import MotionInterval, Region


@dataclass
class MotionStep:
    pts_ms: int
    changed_frac: float  # raw pixel change, includes camera motion
    object_frac: float  # change after compensating camera motion
    flow_mag: float
    cam_tx: float
    cam_ty: float
    cam_scale: float
    cam_rot_deg: float
    cam_inliers: float
    bbox: tuple[int, int, int, int] | None  # x, y, w, h of object motion at analysis width


def _global_motion(prev: np.ndarray, cur: np.ndarray) -> tuple[np.ndarray | None, float]:
    """Estimate camera motion. Returns (2x3 transform or None, support score 0..1).

    A similarity transform fitted to tracked corners is accepted only when its inliers are
    spread over the frame; otherwise a few features on one moving object could be mistaken
    for camera motion. Phase correlation on the whole frame is the fallback (translation only).
    """
    h, w = prev.shape
    pts = cv2.goodFeaturesToTrack(prev, maxCorners=400, qualityLevel=0.01, minDistance=7)
    if pts is not None and len(pts) >= 12:
        nxt, st, _ = cv2.calcOpticalFlowPyrLK(prev, cur, pts, None, winSize=(21, 21), maxLevel=3)
        good = st.reshape(-1) == 1
        if good.sum() >= 12:
            m, inl = cv2.estimateAffinePartial2D(pts[good], nxt[good], method=cv2.RANSAC, ransacReprojThreshold=1.5)
            if m is not None and inl is not None:
                ip = pts[good][inl.reshape(-1) == 1].reshape(-1, 2)
                if len(ip) >= 12:
                    spread_x = (np.percentile(ip[:, 0], 95) - np.percentile(ip[:, 0], 5)) / w
                    spread_y = (np.percentile(ip[:, 1], 95) - np.percentile(ip[:, 1], 5)) / h
                    if spread_x >= 0.4 and spread_y >= 0.25:
                        return m, float(inl.mean())
    win = cv2.createHanningWindow((w, h), cv2.CV_32F)
    (dx, dy), response = cv2.phaseCorrelate(prev.astype(np.float32), cur.astype(np.float32), win)
    if response >= 0.15 and (abs(dx) > 0.3 or abs(dy) > 0.3) and abs(dx) < w / 4 and abs(dy) < h / 4:
        return np.array([[1.0, 0.0, dx], [0.0, 1.0, dy]]), float(response)
    return None, float(response)


def analyse_pair(prev: np.ndarray, cur: np.ndarray, pix_thresh: int = 25) -> tuple:
    h, w = cur.shape
    raw = cv2.absdiff(prev, cur)
    changed = float((raw > pix_thresh).mean())
    m, inliers = _global_motion(prev, cur)
    tx = ty = rot = 0.0
    scale = 1.0
    obj_mask = raw > pix_thresh
    if m is not None:
        tx, ty = float(m[0, 2]), float(m[1, 2])
        scale = float(math.hypot(m[0, 0], m[1, 0]))
        rot = float(math.degrees(math.atan2(m[1, 0], m[0, 0])))
        if abs(tx) > 0.3 or abs(ty) > 0.3 or abs(scale - 1) > 0.003 or abs(rot) > 0.1:
            warped = cv2.warpAffine(prev, m, (w, h), borderMode=cv2.BORDER_REPLICATE)
            valid = cv2.warpAffine(np.full_like(prev, 255), m, (w, h)) > 0
            comp = cv2.absdiff(warped, cur)
            comp_mask = (comp > pix_thresh) & valid
            # Verify: real camera motion explains most of the change. If compensating does not
            # remove at least 40% of changed pixels, the estimate followed a moving object instead.
            if changed > 0 and comp_mask.mean() > 0.6 * changed:
                tx = ty = rot = 0.0
                scale = 1.0
            else:
                obj_mask = comp_mask
    obj_mask = cv2.morphologyEx(obj_mask.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    obj_frac = float(obj_mask.mean())
    bbox = None
    if obj_mask.any():
        ys, xs = np.nonzero(obj_mask)
        bbox = (int(xs.min()), int(ys.min()), int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1))
    small_prev = cv2.resize(prev, (max(2, w // 2), max(2, h // 2)))
    small_cur = cv2.resize(cur, (max(2, w // 2), max(2, h // 2)))
    flow = cv2.calcOpticalFlowFarneback(small_prev, small_cur, None, 0.5, 3, 15, 3, 5, 1.2, 0)
    flow_mag = float(np.linalg.norm(flow, axis=2).mean() * 2)  # back to analysis-width pixels
    return changed, obj_frac, flow_mag, tx, ty, scale, rot, inliers, bbox


def measure_motion(path: Path, offset_ms: int, start_ms: int, end_ms: int, fps: float | None,
                   width: int = 320) -> tuple[list[MotionStep], tuple[int, int]]:
    interval = None if not fps else 1000.0 / fps
    steps: list[MotionStep] = []
    prev = None
    shape = (0, 0)
    with VideoDecoder(path, offset_ms) as dec:
        for pts, gray in dec.iter_frames(start_ms, end_ms, interval, width, gray=True):
            gray = cv2.GaussianBlur(gray, (3, 3), 0)
            shape = (gray.shape[1], gray.shape[0])
            if prev is not None:
                c, o, f, tx, ty, sc, rot, inl, bbox = analyse_pair(prev, gray)
                steps.append(MotionStep(pts, c, o, f, tx, ty, sc, rot, inl, bbox))
            prev = gray
    return steps, shape


def classify_camera(tx: list[float], ty: list[float], sc: list[float], rot: list[float]) -> str:
    """Label global motion over an interval from per-step transforms (pixels at analysis width)."""
    if not tx:
        return "static"
    atx, aty = np.array(tx), np.array(ty)
    mean_t = math.hypot(atx.mean(), aty.mean())
    jitter = float(np.hypot(atx, aty).mean())
    zoom = abs(float(np.prod(sc)) - 1)
    rot_total = abs(float(np.sum(rot)))
    sign_changes = int((np.diff(np.sign(atx[np.abs(atx) > 0.3])) != 0).sum() +
                       (np.diff(np.sign(aty[np.abs(aty) > 0.3])) != 0).sum())
    if jitter < 0.3 and zoom < 0.02 and rot_total < 1.0:
        return "static"
    if jitter >= 0.8 and sign_changes >= max(2, len(tx) // 4) and mean_t < jitter * 0.5:
        return "shake"
    if zoom >= 0.03 and jitter < 2:
        return "zoom"
    if rot_total >= 3:
        return "rotate"
    if abs(atx.mean()) > 2 * abs(aty.mean()):
        return "pan"
    if abs(aty.mean()) > 2 * abs(atx.mean()):
        return "tilt"
    return "mixed"


def _group(steps: list[MotionStep], active: list[bool], gap_ms: int) -> list[list[MotionStep]]:
    groups: list[list[MotionStep]] = []
    cur: list[MotionStep] = []
    last_ms = None
    for s, a in zip(steps, active, strict=False):
        if a:
            if cur and last_ms is not None and s.pts_ms - last_ms > gap_ms:
                groups.append(cur)
                cur = []
            cur.append(s)
            last_ms = s.pts_ms
    if cur:
        groups.append(cur)
    return groups


def camera_is_moving(s: MotionStep) -> bool:
    return abs(s.cam_tx) > 0.6 or abs(s.cam_ty) > 0.6 or abs(s.cam_scale - 1) > 0.004 or abs(s.cam_rot_deg) > 0.2


def motion_intervals(steps: list[MotionStep], shape: tuple[int, int], fps: float | None,
                     min_frac: float = 0.001, gap_ms: int = 300) -> list[MotionInterval]:
    """Separate intervals for object motion (camera-compensated) and camera motion."""
    if not steps:
        return []
    w, h = shape
    step_ms = (steps[1].pts_ms - steps[0].pts_ms) if len(steps) > 1 else 33
    out: list[MotionInterval] = []
    obj_groups = _group(steps, [s.object_frac >= min_frac for s in steps], gap_ms)
    cam_groups = _group(steps, [camera_is_moving(s) for s in steps], gap_ms)
    for kind, groups in (("object_motion", obj_groups), ("camera_motion", cam_groups)):
        for g in groups:
            if kind == "camera_motion" and len(g) < 2:
                continue  # a single-step blip is not reported as camera motion
            boxes = [s.bbox for s in g if s.bbox]
            region = None
            if kind == "object_motion" and boxes and w and h:
                x0 = min(b[0] for b in boxes)
                y0 = min(b[1] for b in boxes)
                x1 = max(b[0] + b[2] for b in boxes)
                y1 = max(b[1] + b[3] for b in boxes)
                region = Region(x=min(x0 / w, 0.999), y=min(y0 / h, 0.999), w=max(1, x1 - x0) / w,
                                h=max(1, y1 - y0) / h)
            if kind == "object_motion":
                peak = max(g, key=lambda s: s.object_frac)
                peak_val = peak.object_frac
                mean_val = float(np.mean([s.object_frac for s in g]))
            else:
                peak = max(g, key=lambda s: math.hypot(s.cam_tx, s.cam_ty))
                peak_val = peak.changed_frac
                mean_val = float(np.mean([s.changed_frac for s in g]))
            cam = classify_camera([s.cam_tx for s in g], [s.cam_ty for s in g], [s.cam_scale for s in g],
                                  [s.cam_rot_deg for s in g])
            out.append(MotionInterval(
                kind=kind, start_ms=max(0, g[0].pts_ms - step_ms), end_ms=g[-1].pts_ms, peak_ms=peak.pts_ms,
                mean_intensity=round(mean_val, 5), peak_intensity=round(float(peak_val), 5),
                mean_flow_px=round(float(np.mean([s.flow_mag for s in g])), 3),
                region=region, camera_motion=cam,
                camera_translation_px=(round(float(np.sum([s.cam_tx for s in g])), 2),
                                       round(float(np.sum([s.cam_ty for s in g])), 2)),
                analysis_fps=round(fps, 3) if fps else round(1000.0 / step_ms, 3), analysis_width=w,
            ))
    out.sort(key=lambda iv: (iv.start_ms, iv.kind))
    return out
