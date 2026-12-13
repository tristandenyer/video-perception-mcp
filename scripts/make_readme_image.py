"""Build docs/assets/overview.png: a collage of real tool output for the README.

Every frame, timestamp and transcript line comes from this project's own tools run on a
cached video. The presenter's webcam inset is blurred.

    uv run python scripts/make_readme_image.py [video_id] [out.png]

The video must already be cached (inspect_video) and its moments described (describe_moments).
"""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from video_perception_mcp.analysis.contact_sheet import fmt_ts
from video_perception_mcp.config import load_settings
from video_perception_mcp.engine import VideoService, short_ts
from video_perception_mcp.media import VideoDecoder

VIDEO = sys.argv[1] if len(sys.argv) > 1 else "yt_pyx5-AgyMLw"
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else "docs/assets/overview.png")
POINT_MS = 239_302                     # the moment shown large
RANGE = (234.0, 290.0)                 # transcript excerpt
SHEET_TIMES = [30, 182, 512, 887, 1280, 1440]
WEBCAM = (0.84, 0.0, 0.16, 0.30)       # blurred (normalized x, y, w, h)

W, H = 1800, 1080
TEAL = (14, 124, 107)
GREY = (90, 104, 120)
INK = (33, 41, 52)
MAGENTA = (255, 0, 255)


def font(size: int, mono: bool = False, bold: bool = False) -> ImageFont.FreeTypeFont:
    names = (["SFNSMono.ttf", "Menlo.ttc", "DejaVuSansMono.ttf"] if mono
             else (["SFNS.ttf", "Helvetica.ttc", "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"]))
    for n in names:
        for d in ("/System/Library/Fonts", "/usr/share/fonts/truetype/dejavu", ""):
            try:
                f = ImageFont.truetype(str(Path(d) / n) if d else n, size)
                if bold and not mono:
                    try:
                        f.set_variation_by_name("Bold")
                    except Exception:  # noqa: BLE001 - font has no variations
                        pass
                return f
            except OSError:
                continue
    return ImageFont.load_default(size)


def blur_webcam(img: np.ndarray) -> np.ndarray:
    h, w = img.shape[:2]
    x, y, bw, bh = WEBCAM
    x0, y0, x1, y1 = int(x * w), int(y * h), int((x + bw) * w), int((y + bh) * h)
    out = img.copy()
    region = out[y0:y1, x0:x1]
    # Pixelate to a 4-block-wide mosaic, then soften: no face is recognizable at any size.
    small = cv2.resize(region, (4, max(1, round(4 * region.shape[0] / region.shape[1]))),
                       interpolation=cv2.INTER_AREA)
    big = cv2.resize(small, (region.shape[1], region.shape[0]), interpolation=cv2.INTER_NEAREST)
    k = max(5, (region.shape[1] // 6) | 1)
    out[y0:y1, x0:x1] = cv2.GaussianBlur(big, (k, k), 0)
    return out


def shadow(canvas: Image.Image, box: tuple[int, int, int, int], radius: int = 18) -> None:
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    x0, y0, x1, y1 = box
    d.rounded_rectangle((x0 + 6, y0 + 14, x1 + 6, y1 + 14), radius, fill=(20, 30, 40, 70))
    canvas.alpha_composite(layer.filter(ImageFilter.GaussianBlur(18)))


def window(canvas: Image.Image, box: tuple[int, int, int, int], title: str, dark: bool = False) -> tuple[int, int]:
    """Draw an app window; returns the top-left of its content area."""
    shadow(canvas, box)
    d = ImageDraw.Draw(canvas)
    x0, y0, x1, y1 = box
    body = (24, 28, 34) if dark else (255, 255, 255)
    bar = (44, 49, 57) if dark else (236, 239, 242)
    d.rounded_rectangle(box, 14, fill=body)
    d.rounded_rectangle((x0, y0, x1, y0 + 40), 14, fill=bar)
    d.rectangle((x0, y0 + 26, x1, y0 + 40), fill=bar)
    for i, c in enumerate(((255, 95, 87), (254, 188, 46), (40, 200, 64))):
        d.ellipse((x0 + 16 + i * 22, y0 + 14, x0 + 28 + i * 22, y0 + 26), fill=c)
    d.text((x0 + 92, y0 + 10), title, font=font(19), fill=(200, 206, 214) if dark else GREY)
    return x0, y0 + 40


def main() -> None:
    svc = VideoService(load_settings())
    meta, path = svc._video(VIDEO)  # noqa: SLF001 - script uses the service directly
    dur_ms = int(meta.duration_s * 1000)
    js = svc.descriptive_transcript(VIDEO, POINT_MS / 1000 - 1, POINT_MS / 1000 + 1, max_images=0,
                                    format="json").payload
    moment = next(m for m in js["moments"] if m["id"] == f"m{POINT_MS}")
    text = svc.descriptive_transcript(VIDEO, *RANGE, max_images=0).payload["_text"]
    lines = [ln for ln in text.splitlines() if ln.startswith("[") or ln.startswith("    SEEN")]

    with VideoDecoder(path) as dec:
        main_frame = blur_webcam(dec.frame_at(moment["image_ms"], 1000).image)
        thumbs = [(t * 1000, blur_webcam(dec.frame_at(t * 1000, 400).image)) for t in SHEET_TIMES]

    canvas = Image.new("RGBA", (W, H))
    grad = np.linspace(0, 1, H)[:, None, None]
    bg = (np.array([243, 247, 247]) * (1 - grad) + np.array([222, 236, 233]) * grad).astype(np.uint8)
    canvas.paste(Image.fromarray(np.repeat(bg, W, axis=1)).convert("RGBA"))

    # 1. The video, with the moment the narrator points at.
    fh, fw = main_frame.shape[:2]
    bx = (40, 40, 40 + fw + 24, 40 + 40 + fh + 64)
    cx, cy = window(canvas, bx, f"youtube.com/watch?v={VIDEO.removeprefix('yt_')}")
    cx, cy = cx + 12, cy + 12
    canvas.paste(Image.fromarray(main_frame), (cx, cy))
    d = ImageDraw.Draw(canvas)
    r = moment["region"]
    rx0, ry0 = cx + int(r["x"] * fw), cy + int(r["y"] * fh)
    rx1, ry1 = cx + int((r["x"] + r["w"]) * fw), cy + int((r["y"] + r["h"]) * fh)
    d.rectangle((rx0, ry0, rx1, ry1), outline=MAGENTA, width=4)
    tag = f' POINT  "right here"  {short_ts(moment["t_ms"])} '
    tf = font(20, mono=True)
    tw = d.textlength(tag, font=tf)
    d.rectangle((rx0, ry0 - 32, rx0 + tw, ry0 - 4), fill=MAGENTA)
    d.text((rx0, ry0 - 30), tag, font=tf, fill=(255, 255, 255))
    py = cy + fh + 26  # progress bar
    d.rounded_rectangle((cx, py, cx + fw, py + 8), 4, fill=(220, 224, 228))
    px = cx + int(fw * moment["t_ms"] / dur_ms)
    d.rounded_rectangle((cx, py, px, py + 8), 4, fill=(230, 33, 23))
    d.ellipse((px - 9, py - 5, px + 9, py + 13), fill=(230, 33, 23))

    # 2. The descriptive transcript (real output).
    tb = (930, 150, 1760, 690)
    tx, ty = window(canvas, tb, "get_descriptive_transcript", dark=True)
    mono = font(18, mono=True)
    colors = {"SAY": (170, 178, 189), "VIEW": (110, 170, 255), "POINT": (255, 110, 255), "SEEN": (95, 215, 160)}
    y = ty + 16
    for ln in lines:
        kind = next((k for k in colors if f" {k} " in ln[:16] or ln.strip().startswith(k)), "SAY")
        width_chars = 70
        wrapped = textwrap.wrap(ln.strip(), width_chars)[: (2 if kind == "SAY" else 3)]
        for i, part in enumerate(wrapped):
            if y > tb[3] - 34:
                break
            d.text((tx + 18 + (24 if i else 0), y), part, font=mono, fill=colors[kind])
            y += 25
        y += 6

    # 3. Overview contact sheet.
    sb = (70, 716, 900, 1050)
    sx, sy = window(canvas, sb, "get_video_overview")
    tw_, th_ = 254, 129
    for i, (t, im) in enumerate(thumbs):
        col, row = i % 3, i // 3
        x = sx + 20 + col * (tw_ + 14)
        yy = sy + 16 + row * (th_ + 14)
        canvas.paste(Image.fromarray(im).resize((tw_, th_), Image.Resampling.LANCZOS), (x, yy))
        lab = f" {fmt_ts(t)[:5]} "
        d.rectangle((x, yy, x + d.textlength(lab, font=font(17, mono=True)), yy + 24), fill=(0, 0, 0))
        d.text((x, yy + 2), lab, font=font(17, mono=True), fill=(255, 214, 10))

    # 4. The conversation.
    seen = next((ln.split("): ", 1)[1] for ln in lines if ln.strip().startswith("SEEN")), "")
    answer = ('At 3:59 the speaker says "that\'s what empty space looks like right here." ' + seen)
    wrapped = textwrap.wrap(answer, 56)[:6]
    cb = (1010, 740, 1760, 740 + 92 + 28 * len(wrapped) + 56)
    shadow(canvas, cb)
    d.rounded_rectangle(cb, 16, fill=(255, 255, 255))
    q = "What is the speaker pointing at around 4:00?"
    d.rounded_rectangle((cb[0] + 200, cb[1] + 22, cb[2] - 22, cb[1] + 72), 18, fill=TEAL)
    d.text((cb[0] + 222, cb[1] + 34), q, font=font(21), fill=(255, 255, 255))
    d.rounded_rectangle((cb[0] + 22, cb[1] + 92, cb[2] - 120, cb[3] - 22), 18, fill=(238, 242, 244))
    yy = cb[1] + 106
    for part in wrapped:
        d.text((cb[0] + 42, yy), part, font=font(20), fill=INK)
        yy += 28

    OUT.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(OUT, optimize=True)
    print(OUT, canvas.size, OUT.stat().st_size // 1024, "KB")


if __name__ == "__main__":
    main()
