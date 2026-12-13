"""Deterministic visual measurements: the visual index, scene cuts, perceptual hashes.

The visual index decodes the video once, sequentially. For every decoded frame it
computes a tiny (32 px wide) grey difference to the previous frame, so a brief event
that falls between two index samples is still recorded (``max_frame_diff``). Full
features (histogram, perceptual hash, brightness, edges) are computed only at the
sample grid.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from ..media import VideoDecoder


def phash(gray: np.ndarray) -> str:
    """64-bit DCT perceptual hash as 16 hex chars."""
    small = cv2.resize(gray, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
    dct = cv2.dct(small)[:8, :8]
    med = np.median(dct[1:, 1:]) if dct.size > 1 else 0
    bits = (dct > med).flatten()
    return f"{int(''.join('1' if b else '0' for b in bits), 2):016x}"


def hamming(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def hsv_hist(rgb: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    h = cv2.calcHist([hsv], [0, 1, 2], None, [16, 4, 4], [0, 180, 0, 256, 0, 256])
    return cv2.normalize(h, h).flatten()


def hist_distance(a: np.ndarray, b: np.ndarray) -> float:
    return float(cv2.compareHist(a, b, cv2.HISTCMP_BHATTACHARYYA))


def edge_density(gray: np.ndarray) -> float:
    return float((cv2.Canny(gray, 80, 160) > 0).mean())


@dataclass
class IndexResult:
    interval_ms: int
    samples: list[tuple]  # rows for Store.put_samples
    frames_decoded: int


def choose_index_interval(duration_s: float) -> int:
    if duration_s <= 120:
        return 250
    if duration_s <= 1200:
        return 500
    if duration_s <= 3600:
        return 1000
    return 2000


def build_visual_index(path: Path, offset_ms: int, duration_ms: int, interval_ms: int,
                       progress=None) -> IndexResult:
    rows: list[tuple] = []
    prev_tiny: np.ndarray | None = None
    prev_sample_gray: np.ndarray | None = None
    prev_hist: np.ndarray | None = None
    run_max = 0.0
    run_max_ms = 0
    decoded = 0
    next_target = 0.0
    with VideoDecoder(path, offset_ms) as dec:
        tol = dec.frame_ms / 2
        for pts, frame in dec._iter_from(0):
            decoded += 1
            tiny = dec._to_array(frame, 32, "gray").astype(np.float32)
            if prev_tiny is not None and prev_tiny.shape == tiny.shape:
                d = float(np.abs(tiny - prev_tiny).mean() / 255.0)
                if d > run_max:
                    run_max, run_max_ms = d, int(round(pts))
            prev_tiny = tiny
            if pts >= next_target - tol:
                rgb = dec._to_array(frame, 160, "rgb24")
                gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
                hist = hsv_hist(rgb)
                diff = None if prev_sample_gray is None else float(
                    np.abs(gray.astype(np.int16) - prev_sample_gray.astype(np.int16)).mean() / 255.0)
                hd = None if prev_hist is None else hist_distance(prev_hist, hist)
                rows.append((int(round(pts)), diff, hd, phash(gray), float(gray.mean() / 255.0),
                             edge_density(gray), run_max, run_max_ms))
                prev_sample_gray, prev_hist = gray, hist
                run_max, run_max_ms = 0.0, int(round(pts))
                next_target = (int((pts + tol) // interval_ms) + 1) * interval_ms
                if progress and duration_ms:
                    progress(min(0.99, pts / duration_ms))
    return IndexResult(interval_ms=interval_ms, samples=rows, frames_decoded=decoded)


def detect_cuts(samples: list[dict], threshold: float | None = None) -> list[tuple[int, int, float]]:
    """Return (prev_sample_ms, sample_ms, score) where a cut happened between two samples.

    Score is the HSV-histogram Bhattacharyya distance (0 = identical, 1 = disjoint).
    The threshold adapts to the video: max(0.3, median + 8 * MAD) unless given.
    """
    dists = np.array([s["hist_dist"] for s in samples[1:] if s["hist_dist"] is not None], dtype=np.float64)
    if dists.size == 0:
        return []
    if threshold is None:
        med = float(np.median(dists))
        mad = float(np.median(np.abs(dists - med))) or 1e-3
        threshold = max(0.3, med + 8 * mad)
    cuts = []
    for prev, cur in zip(samples, samples[1:], strict=False):
        if cur["hist_dist"] is not None and cur["hist_dist"] >= threshold:
            cuts.append((prev["pts_ms"], cur["pts_ms"], float(cur["hist_dist"])))
    return cuts


def refine_cut(path: Path, offset_ms: int, a_ms: int, b_ms: int) -> tuple[int, float]:
    """Decode every frame in (a, b] and return the first frame of the new shot and its distance."""
    best_ms, best_d = b_ms, -1.0
    prev = None
    with VideoDecoder(path, offset_ms) as dec:
        for pts, img in dec.iter_frames(a_ms, b_ms, None, 160):
            h = hsv_hist(img)
            if prev is not None:
                d = hist_distance(prev, h)
                if d > best_d:
                    best_ms, best_d = pts, d
            prev = h
    return best_ms, best_d


def transient_candidates(samples: list[dict], ratio: float = 3.0, min_diff: float = 0.02) -> list[dict]:
    """Frame-to-frame spikes much larger than the change between the surrounding samples.

    These are events that sparse sampling would skip (flashes, brief objects, impacts).
    """
    out = []
    for s in samples[1:]:
        mfd = s["max_frame_diff"] or 0.0
        sample_diff = s["diff"] or 0.0
        if mfd >= min_diff and mfd >= ratio * max(sample_diff, 0.002):
            out.append({"pts_ms": s["max_frame_diff_ms"], "frame_diff": mfd, "sample_diff": sample_diff})
    return out
