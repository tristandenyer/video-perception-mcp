"""Measured differences between frames."""

from __future__ import annotations

import cv2
import numpy as np

from .visual import hamming, hist_distance, hsv_hist, phash


def ssim(a: np.ndarray, b: np.ndarray) -> float:
    a = a.astype(np.float64)
    b = b.astype(np.float64)
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    mu_a, mu_b = cv2.GaussianBlur(a, (11, 11), 1.5), cv2.GaussianBlur(b, (11, 11), 1.5)
    sa = cv2.GaussianBlur(a * a, (11, 11), 1.5) - mu_a ** 2
    sb = cv2.GaussianBlur(b * b, (11, 11), 1.5) - mu_b ** 2
    sab = cv2.GaussianBlur(a * b, (11, 11), 1.5) - mu_a * mu_b
    m = ((2 * mu_a * mu_b + c1) * (2 * sab + c2)) / ((mu_a ** 2 + mu_b ** 2 + c1) * (sa + sb + c2))
    return float(m.mean())


def compare_pair(a: np.ndarray, b: np.ndarray, pix_thresh: int = 30, max_regions: int = 8) -> dict:
    """Compare two RGB frames of the same size."""
    if a.shape != b.shape:
        b = cv2.resize(b, (a.shape[1], a.shape[0]))
    ga, gb = cv2.cvtColor(a, cv2.COLOR_RGB2GRAY), cv2.cvtColor(b, cv2.COLOR_RGB2GRAY)
    diff = cv2.absdiff(ga, gb)
    mask = (diff > pix_thresh).astype(np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    n, labels, stats, cent = cv2.connectedComponentsWithStats(mask, 8)
    h, w = mask.shape
    regions = []
    for i in range(1, n):
        x, y, ww, hh, area = stats[i]
        if area < max(12, 0.0005 * h * w):
            continue
        regions.append({"region": {"x": x / w, "y": y / h, "w": ww / w, "h": hh / h},
                        "changed_pixels_frac_of_frame": round(area / (h * w), 5),
                        "mean_abs_diff": round(float(diff[labels == i].mean()) / 255, 4)})
    regions.sort(key=lambda r: -r["changed_pixels_frac_of_frame"])
    ma = cv2.moments(ga.astype(np.float32))
    mb = cv2.moments(gb.astype(np.float32))
    return {
        "ssim": round(ssim(ga, gb), 4),
        "mean_abs_diff": round(float(diff.mean()) / 255, 4),
        "changed_fraction": round(float(mask.mean()), 5),
        "hist_distance": round(hist_distance(hsv_hist(a), hsv_hist(b)), 4),
        "phash_hamming": hamming(phash(ga), phash(gb)),
        "brightness_delta": round(float(gb.mean() - ga.mean()) / 255, 4),
        "intensity_centroid_shift_norm": (
            round((mb["m10"] / mb["m00"] - ma["m10"] / ma["m00"]) / w, 4) if ma["m00"] and mb["m00"] else None,
            round((mb["m01"] / mb["m00"] - ma["m01"] / ma["m00"]) / h, 4) if ma["m00"] and mb["m00"] else None,
        ),
        "changed_regions": regions[:max_regions],
        "changed_regions_total": len(regions),
    }
