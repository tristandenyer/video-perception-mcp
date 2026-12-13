"""Synthetic test videos with known ground truth.

Each generator writes ``<name>.mp4`` and returns a ground-truth dict that is also
saved to ``<name>.truth.json``. Times are in milliseconds on the video timeline.
"""

from __future__ import annotations

import json
import math
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path

import av
import cv2
import numpy as np

FPS = 30
W, H = 640, 360
SR = 48000


def _write(path: Path, n_frames: int, draw: Callable[[int], np.ndarray], audio: np.ndarray | None,
           fps: int = FPS) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with av.open(str(path), "w") as out:
        vs = out.add_stream("libx264", rate=fps)
        vs.width, vs.height, vs.pix_fmt = W, H, "yuv420p"
        vs.options = {"crf": "18", "preset": "veryfast", "g": str(fps * 2)}
        as_ = None
        if audio is not None:
            as_ = out.add_stream("aac", rate=SR)
            as_.layout = "mono"
        for i in range(n_frames):
            frame = av.VideoFrame.from_ndarray(draw(i), format="rgb24")
            frame.pts = i
            frame.time_base = Fraction(1, fps)
            for p in vs.encode(frame):
                out.mux(p)
        for p in vs.encode():
            out.mux(p)
        if as_ is not None and audio is not None:
            pcm = np.clip(audio, -1, 1).astype(np.float32)
            chunk = 1024
            for start in range(0, len(pcm), chunk):
                seg = pcm[start:start + chunk]
                af = av.AudioFrame.from_ndarray(seg.reshape(1, -1), format="flt", layout="mono")
                af.sample_rate = SR
                af.pts = start
                af.time_base = Fraction(1, SR)
                for p in as_.encode(af):
                    out.mux(p)
            for p in as_.encode():
                out.mux(p)


def _click(audio: np.ndarray, t_ms: int, dur_ms: int = 30, amp: float = 0.8, low: bool = False,
           seed: int = 0) -> None:
    rng = np.random.default_rng(seed + t_ms)
    n = int(SR * dur_ms / 1000)
    s = int(SR * t_ms / 1000)
    env = np.exp(-np.linspace(0, 6, n))
    if low:
        tt = np.arange(n) / SR
        sig = np.sin(2 * math.pi * 70 * tt) * 0.7 + rng.normal(0, 0.3, n)
    else:
        sig = rng.normal(0, 0.5, n)
    audio[s:s + n] += (amp * env * sig)[: max(0, len(audio) - s)]


def _put_text(img: np.ndarray, text: str, org: tuple[int, int], scale: float = 1.4,
              color=(255, 255, 255), thick: int = 3) -> None:
    cv2.putText(img, text, org, cv2.FONT_HERSHEY_SIMPLEX, scale, color, thick, cv2.LINE_AA)


def moving_occlusion(out_dir: Path) -> dict:
    """Red square moves left to right at constant speed and passes behind a blue pillar."""
    n = 6 * FPS
    size = 40
    x0, x1 = 20, 580
    pillar = (290, 0, 80, H)  # x, y, w, h
    y = 160

    def pos(i: int) -> int:
        return int(round(x0 + (x1 - x0) * i / (n - 1)))

    def draw(i: int) -> np.ndarray:
        img = np.full((H, W, 3), 30, np.uint8)
        x = pos(i)
        cv2.rectangle(img, (x, y), (x + size, y + size), (220, 30, 30), -1)
        px, py, pw, ph = pillar
        cv2.rectangle(img, (px, py), (px + pw, py + ph), (40, 60, 200), -1)
        return img

    hidden = [i for i in range(n) if pos(i) >= pillar[0] and pos(i) + size <= pillar[0] + pillar[2]]
    _write(out_dir / "moving_occlusion.mp4", n, draw, None)
    return {
        "duration_ms": n * 1000 // FPS,
        "has_audio": False,
        "object": {"size_px": size, "y_px": y, "speed_px_per_s": (x1 - x0) / ((n - 1) / FPS),
                   "positions": {str(int(round(i * 1000 / FPS))): pos(i) for i in range(0, n, 15)}},
        "fully_hidden_ms": [int(round(hidden[0] * 1000 / FPS)), int(round(hidden[-1] * 1000 / FPS))],
        "pillar": pillar,
        "start_box": [x0, y, size, size],
    }


def bounce_collision(out_dir: Path) -> dict:
    """A ball bounces twice; two blocks collide at 4.0 s. Each contact has a click in the audio."""
    dur_s = 6.0
    n = int(dur_s * FPS)
    ground = 320
    r = 18
    bounce_ms = [1000, 2000]  # ball hits ground at these times (period 1 s, starts falling at 0)
    collide_ms = 4000

    def ball_y(t: float) -> float:
        if t >= 3.0:
            return ground - r
        phase = t % 1.0  # falls from top during first second, then bounces with 1 s period
        if t < 1.0:
            return 40 + (ground - r - 40) * (t ** 2)
        h = (ground - r - 60)
        u = (phase - 0.5) * 2  # -1..1
        return (ground - r) - h * (1 - u * u)

    def blocks(t: float) -> tuple[int, int]:
        # Left block moves right from x=380, right block stationary at x=560 until hit, then moves right.
        left_x = 380 + 100 * min(t - 3.0, 1.0) if t >= 3.0 else 380
        right_x = 520 if t < 4.0 else 520 + 100 * (t - 4.0)
        return int(left_x), int(min(right_x, W - 41))

    def draw(i: int) -> np.ndarray:
        t = i / FPS
        img = np.full((H, W, 3), 235, np.uint8)
        cv2.line(img, (0, ground), (W, ground), (60, 60, 60), 3)
        cv2.circle(img, (160, int(round(ball_y(t)))), r, (20, 140, 20), -1)
        lx, rx = blocks(t)
        cv2.rectangle(img, (lx, ground - 40), (lx + 40, ground), (200, 120, 20), -1)
        cv2.rectangle(img, (rx, ground - 40), (rx + 40, ground), (120, 20, 160), -1)
        return img

    audio = np.zeros(int(dur_s * SR), np.float32)
    for t in [*bounce_ms, collide_ms]:
        _click(audio, t)
    _write(out_dir / "bounce_collision.mp4", n, draw, audio)
    return {"duration_ms": int(dur_s * 1000), "has_audio": True, "bounce_ms": bounce_ms,
            "collision_ms": collide_ms, "audio_click_ms": [*bounce_ms, collide_ms]}


def scenes_text_flash(out_dir: Path) -> dict:
    """Four scenes with hard cuts, on-screen text that changes, and a 3-frame flash."""
    dur_s = 9.0
    n = int(dur_s * FPS)
    cuts_ms = [2000, 4500, 7000]
    flash_frames = list(range(172, 175))  # 5733-5800 ms, ~100 ms
    text_change_ms = 3000
    colors = [(30, 30, 90), (20, 100, 40), (120, 40, 40), (90, 90, 20)]

    def scene_of(i: int) -> int:
        t = i * 1000 / FPS
        return sum(t >= c for c in cuts_ms)

    def draw(i: int) -> np.ndarray:
        s = scene_of(i)
        img = np.zeros((H, W, 3), np.uint8)
        img[:] = colors[s]
        # Each scene has a distinct texture so histograms differ.
        for k in range(0, W, 40 + s * 15):
            cv2.line(img, (k, 0), (k, H), tuple(min(255, c + 60) for c in colors[s]), 2 + s)
        t = i * 1000 / FPS
        if s <= 1:
            _put_text(img, "STEP 1: OPEN FILE" if t < text_change_ms else "STEP 2: SAVE AS", (40, 80))
        if s == 3:
            _put_text(img, "TOTAL = 42", (40, 300), scale=1.6)
        if i in flash_frames:
            cv2.circle(img, (480, 180), 50, (255, 255, 255), -1)
        return img

    audio = np.zeros(int(dur_s * SR), np.float32)
    tt = np.arange(len(audio)) / SR
    audio += 0.05 * np.sin(2 * math.pi * 220 * tt)  # quiet tone so the file has a steady audio bed
    _write(out_dir / "scenes_text_flash.mp4", n, draw, audio)
    return {
        "duration_ms": int(dur_s * 1000),
        "has_audio": True,
        "cuts_ms": cuts_ms,
        "flash_ms": [int(round(flash_frames[0] * 1000 / FPS)), int(round(flash_frames[-1] * 1000 / FPS))],
        "flash_center_norm": [480 / W, 180 / H],
        "text": [{"start_ms": 0, "end_ms": text_change_ms, "text": "STEP 1: OPEN FILE"},
                 {"start_ms": text_change_ms, "end_ms": cuts_ms[1], "text": "STEP 2: SAVE AS"},
                 {"start_ms": cuts_ms[2], "end_ms": int(dur_s * 1000), "text": "TOTAL = 42"}],
    }


def narration_contradiction(out_dir: Path) -> dict | None:
    """Narration says a red ball moves left; the video shows a blue ball moving right.

    Needs macOS ``say`` for speech; returns None when it is unavailable.
    """
    say = shutil.which("say")
    if not say:
        return None
    sentence = "Watch the red ball as it rolls to the left side of the screen."
    with tempfile.TemporaryDirectory() as td:
        aiff = Path(td) / "n.aiff"
        subprocess.run([say, "-o", str(aiff), sentence], check=True, timeout=60)  # noqa: S603
        with av.open(str(aiff)) as c:
            res = av.AudioResampler(format="flt", layout="mono", rate=SR)
            parts = [f.to_ndarray().reshape(-1) for fr in c.decode(c.streams.audio[0]) for f in res.resample(fr)]
        speech = np.concatenate(parts)
    dur_s = max(5.0, len(speech) / SR + 1.0)
    n = int(dur_s * FPS)
    audio = np.zeros(int(dur_s * SR), np.float32)
    s0 = int(0.5 * SR)
    audio[s0:s0 + len(speech)] = speech[: len(audio) - s0]

    def draw(i: int) -> np.ndarray:
        img = np.full((H, W, 3), 245, np.uint8)
        x = int(60 + (W - 120) * i / (n - 1))
        cv2.circle(img, (x, 180), 30, (30, 60, 220), -1)  # blue in RGB
        return img

    _write(out_dir / "narration_contradiction.mp4", n, draw, audio)
    (out_dir / "narration_contradiction.en.vtt").write_text(
        "WEBVTT\n\n00:00:00.500 --> 00:00:04.000\n" + sentence + "\n", encoding="utf-8")
    return {"duration_ms": int(dur_s * 1000), "has_audio": True, "narration": sentence,
            "visual_truth": {"ball_color": "blue", "direction": "left_to_right"},
            "speech_start_ms": 500, "sidecar_captions": "narration_contradiction.en.vtt"}


def cliff_throw(out_dir: Path) -> dict:
    """Reference scene: a figure on a cliff throws a rock onto ice; impact, cracks, splash, camera shake.

    No speech. Impact sound is a low thump synchronized with the visual impact.
    """
    dur_s = 7.0
    n = int(dur_s * FPS)
    release_ms, impact_ms = 1500, 3200
    shake_ms = (impact_ms, impact_ms + 600)
    cliff_edge = (200, 150)  # top-right corner of the cliff
    ice_y = 300
    impact_x = 470

    def rock_pos(t_ms: float) -> tuple[float, float]:
        if t_ms < release_ms:
            # wind-up: rock held above the figure's head
            return 170.0, 92.0 - 6 * math.sin((t_ms / release_ms) * math.pi)
        u = min(1.0, (t_ms - release_ms) / (impact_ms - release_ms))
        x = 170 + (impact_x - 170) * u
        # parabola from y=92 up to apex ~60 then down to ice_y
        y = 92 - 120 * u + (ice_y - 92 + 120) * u * u
        return x, y

    rng = np.random.default_rng(7)
    splash = [(rng.uniform(-1, 1), rng.uniform(0.6, 1.4)) for _ in range(40)]
    cracks = [(rng.uniform(0, 2 * math.pi), rng.uniform(40, 110)) for _ in range(9)]

    def draw(i: int) -> np.ndarray:
        t = i * 1000 / FPS
        img = np.zeros((H + 40, W + 40, 3), np.uint8)
        img[:] = (150, 190, 230)  # sky
        ox, oy = 20, 20
        cv2.rectangle(img, (0, oy + ice_y), (W + 40, H + 40), (200, 225, 240), -1)  # ice
        cv2.rectangle(img, (0, oy + cliff_edge[1]), (ox + cliff_edge[0], H + 40), (90, 80, 70), -1)  # cliff
        # stick figure at x=150 standing on cliff
        fx, fy = ox + 150, oy + cliff_edge[1]
        cv2.line(img, (fx, fy), (fx, fy - 40), (20, 20, 20), 3)
        cv2.circle(img, (fx, fy - 50), 10, (20, 20, 20), -1)
        cv2.line(img, (fx, fy), (fx - 10, fy + 0), (20, 20, 20), 3)
        rx, ry = rock_pos(t)
        if t < release_ms:
            cv2.line(img, (fx, fy - 35), (ox + int(rx), oy + int(ry)), (20, 20, 20), 3)  # arm holding rock
        if t < impact_ms:
            ang = 0.0 if t < release_ms else (t - release_ms) / 1000 * 2 * math.pi * 1.5  # 1.5 rev/s
            pts = np.array([[math.cos(ang + k * 2 * math.pi / 5) * (14 + 3 * (k % 2)),
                             math.sin(ang + k * 2 * math.pi / 5) * (14 + 3 * (k % 2))] for k in range(5)])
            pts = (pts + [ox + rx, oy + ry]).astype(np.int32)
            cv2.fillPoly(img, [pts], (70, 70, 75))
        else:
            dt = (t - impact_ms) / 1000
            grow = min(1.0, dt / 0.4)
            for a, ln in cracks:
                ex = int(ox + impact_x + math.cos(a) * ln * grow)
                ey = int(oy + ice_y + abs(math.sin(a)) * ln * grow * 0.25)
                cv2.line(img, (ox + impact_x, oy + ice_y), (ex, ey), (60, 80, 100), 2)
            cv2.ellipse(img, (ox + impact_x, oy + ice_y), (int(25 * grow) + 5, 8), 0, 0, 360, (30, 60, 90), -1)
            if dt < 1.5:
                for k, (vx, vy) in enumerate(splash):
                    sx = ox + impact_x + vx * 90 * dt
                    sy = oy + ice_y - (vy * 260 * dt - 0.5 * 600 * dt * dt)
                    if sy < oy + ice_y:
                        cv2.circle(img, (int(sx), int(sy)), 3 + (k % 3), (235, 245, 255), -1)
        # camera: shake after impact, crop a W x H window from the larger canvas
        sx = sy = 20
        if shake_ms[0] <= t < shake_ms[1]:
            decay = 1 - (t - shake_ms[0]) / (shake_ms[1] - shake_ms[0])
            sx = int(20 + 14 * decay * math.sin(t / 25))
            sy = int(20 + 10 * decay * math.cos(t / 19))
        return np.ascontiguousarray(img[sy:sy + H, sx:sx + W])

    audio = np.zeros(int(dur_s * SR), np.float32)
    audio += np.random.default_rng(1).normal(0, 0.004, len(audio)).astype(np.float32)  # wind noise
    _click(audio, impact_ms, dur_ms=250, amp=0.9, low=True)
    _write(out_dir / "cliff_throw.mp4", n, draw, audio)
    return {"duration_ms": int(dur_s * 1000), "has_audio": True, "speech": False,
            "release_ms": release_ms, "impact_ms": impact_ms, "camera_shake_ms": list(shake_ms),
            "rock_rotation_rev_per_s": 1.5, "impact_point_norm": [(impact_x) / W, ice_y / H],
            "camera": "static, side view, then shakes after impact"}


def screen_tutorial(out_dir: Path) -> dict:
    """A screen recording: a webcam inset that never stops changing, a moving mouse pointer,
    an orange circle drawn while the narrator says "right here", then a cut to a new view.
    Sidecar captions provide the speech (no audio track)."""
    dur_s = 10
    n = dur_s * FPS
    rng = np.random.default_rng(7)
    cut_ms, circle_ms = 5000, 2500
    circle = (420, 150, 30)
    ptr_from, ptr_to, ptr_t = (150, 250), (300, 200), (1500, 3500)
    cam = (int(W * 0.84), 0, W, int(H * 0.22))

    def pointer_at(t_ms: float) -> tuple[int, int]:
        a = min(1.0, max(0.0, (t_ms - ptr_t[0]) / (ptr_t[1] - ptr_t[0])))
        return (int(ptr_from[0] + a * (ptr_to[0] - ptr_from[0])), int(ptr_from[1] + a * (ptr_to[1] - ptr_from[1])))

    def draw(i: int) -> np.ndarray:
        t = i * 1000 / FPS
        if t < cut_ms:
            img = np.full((H, W, 3), 22, np.uint8)
            for y in range(60, H, 60):
                cv2.line(img, (0, y), (int(W * 0.8), y), (50, 50, 50), 1)
            _put_text(img, "VIEW ONE", (40, 60), 1.2)
            cv2.rectangle(img, (380, 200), (520, 300), (60, 160, 80), -1)  # a static green "candle block"
            if t >= circle_ms:
                cv2.circle(img, circle[:2], circle[2], (255, 140, 0), 4)  # orange in RGB
            x, y = pointer_at(t)
            # A price label that follows the pointer up and down the chart's right axis (a decoy).
            cv2.rectangle(img, (500, y - 6), (530, y + 6), (200, 200, 200), -1)
            tri = np.array([[x, y], [x, y + 16], [x + 5, y + 12], [x + 11, y + 12]], np.int32)
            cv2.fillPoly(img, [tri], (255, 255, 255))
        else:
            img = np.full((H, W, 3), 235, np.uint8)
            _put_text(img, "VIEW TWO", (40, 200), 2.0, (20, 20, 20), 4)
        x0, y0, x1, y1 = cam
        img[y0:y1, x0:x1] = rng.integers(0, 255, (y1 - y0, x1 - x0, 3), dtype=np.uint8)
        return img

    _write(out_dir / "screen_tutorial.mp4", n, draw, None)
    (out_dir / "screen_tutorial.en.vtt").write_text(
        "WEBVTT\n\n"
        "00:00:00.500 --> 00:00:02.000\nWelcome to the demo.\n\n"
        "00:00:02.200 --> 00:00:04.000\nLook at this circle right here.\n\n"
        "00:00:05.200 --> 00:00:07.000\nNow we switch to the second view.\n\n"
        "00:00:07.500 --> 00:00:09.000\nThat is all.\n", encoding="utf-8")
    return {"duration_ms": dur_s * 1000, "has_audio": False, "cut_ms": cut_ms, "circle_drawn_ms": circle_ms,
            "circle_region": {"x": (circle[0] - circle[2]) / W, "y": (circle[1] - circle[2]) / H,
                              "w": 2 * circle[2] / W, "h": 2 * circle[2] / H},
            "circle_color": "orange", "pointer_path": {"from": [ptr_from[0] / W, ptr_from[1] / H],
                                                        "to": [ptr_to[0] / W, ptr_to[1] / H], "ms": list(ptr_t)},
            "webcam_region": {"x": cam[0] / W, "y": 0.0, "w": (cam[2] - cam[0]) / W, "h": cam[3] / H},
            "deictic_caption_ms": [2200, 4000], "sidecar_captions": "screen_tutorial.en.vtt"}


def corrupted(out_dir: Path, source: Path) -> Path:
    data = source.read_bytes()
    bad = out_dir / "corrupted.mp4"
    # Keep the header but destroy the rest.
    bad.write_bytes(data[:2000] + bytes(np.random.default_rng(3).integers(0, 255, 50000, dtype=np.uint8)))
    return bad


GENERATORS = {
    "moving_occlusion": moving_occlusion,
    "bounce_collision": bounce_collision,
    "scenes_text_flash": scenes_text_flash,
    "narration_contradiction": narration_contradiction,
    "cliff_throw": cliff_throw,
    "screen_tutorial": screen_tutorial,
}


def make_all(out_dir: Path) -> dict[str, dict | None]:
    out_dir.mkdir(parents=True, exist_ok=True)
    truths: dict[str, dict | None] = {}
    for name, gen in GENERATORS.items():
        truth = gen(out_dir)
        truths[name] = truth
        if truth is not None:
            (out_dir / f"{name}.truth.json").write_text(json.dumps(truth, indent=2))
    corrupted(out_dir, out_dir / "moving_occlusion.mp4")
    (out_dir / "not_a_video.txt").write_text("hello")
    return truths
