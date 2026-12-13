"""Labeled grids of real frames, to show many moments in one image."""

from __future__ import annotations

import math

import numpy as np
from PIL import Image, ImageDraw, ImageFont


def fmt_ts(ms: int) -> str:
    s, ms_ = divmod(int(ms), 1000)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h:d}:{m:02d}:{s:02d}.{ms_:03d}" if h else f"{m:02d}:{s:02d}.{ms_:03d}"


def _font(size: int):
    for name in ("/System/Library/Fonts/Menlo.ttc", "/System/Library/Fonts/Supplemental/Arial.ttf",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def build(frames: list[tuple[int, np.ndarray]], columns: int | None = None, labels: list[str] | None = None,
          thumb_width: int = 320) -> tuple[Image.Image, list[dict]]:
    """Return the sheet and a cell map [{index,row,col,pts_ms,label}] for the agent."""
    if not frames:
        raise ValueError("No frames to place on a contact sheet.")
    n = len(frames)
    cols = columns or min(n, max(2, math.ceil(math.sqrt(n * 16 / 9 / (16 / 9)))))
    cols = max(1, min(cols, n))
    rows = math.ceil(n / cols)
    h0, w0 = frames[0][1].shape[:2]
    th = max(1, int(round(thumb_width * h0 / w0)))
    bar = max(16, thumb_width // 14)
    pad = 4
    sheet = Image.new("RGB", (cols * (thumb_width + pad) + pad, rows * (th + bar + pad) + pad), (16, 16, 16))
    draw = ImageDraw.Draw(sheet)
    font = _font(int(bar * 0.75))
    cells = []
    for i, (pts, img) in enumerate(frames):
        r, c = divmod(i, cols)
        x = pad + c * (thumb_width + pad)
        y = pad + r * (th + bar + pad)
        thumb = Image.fromarray(img).resize((thumb_width, th), Image.Resampling.LANCZOS)
        sheet.paste(thumb, (x, y + bar))
        label = f"#{i + 1} {fmt_ts(pts)}" + (f" {labels[i]}" if labels and labels[i] else "")
        draw.rectangle([x, y, x + thumb_width, y + bar], fill=(0, 0, 0))
        draw.text((x + 3, y + 1), label, fill=(255, 230, 0), font=font)
        cells.append({"cell": i + 1, "row": r + 1, "col": c + 1, "pts_ms": pts, "timestamp": fmt_ts(pts),
                      "label": labels[i] if labels else None})
    return sheet, cells
