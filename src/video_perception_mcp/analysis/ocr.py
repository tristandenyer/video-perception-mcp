"""On-screen text recognition.

Engines, in order of preference:
    apple_vision  macOS Vision framework (VNRecognizeTextRequest), local, no extra install on macOS
    tesseract     the ``tesseract`` command if installed (any OS)

Coordinates are returned normalized to the full frame, origin top-left.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from typing import Protocol

import numpy as np
from PIL import Image

from ..media import encode_image
from ..models import Region


class OCREngine(Protocol):
    name: str

    def recognize(self, img: np.ndarray, languages: list[str] | None = None) -> list[dict]: ...


class AppleVisionOCR:
    name = "apple_vision"

    def __init__(self) -> None:
        import Vision  # noqa: F401  (import check)

    def recognize(self, img: np.ndarray, languages: list[str] | None = None) -> list[dict]:
        import Vision
        from Foundation import NSData

        png = encode_image(img, "png")
        data = NSData.dataWithBytes_length_(png, len(png))
        handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(data, None)
        req = Vision.VNRecognizeTextRequest.alloc().init()
        req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        req.setUsesLanguageCorrection_(True)
        if languages:
            req.setRecognitionLanguages_(languages)
        ok, err = handler.performRequests_error_([req], None)
        if not ok:
            raise RuntimeError(f"Vision OCR failed: {err}")
        out = []
        for obs in req.results() or []:
            cands = obs.topCandidates_(1)
            if not cands:
                continue
            c = cands[0]
            bb = obs.boundingBox()
            x, y, w, h = bb.origin.x, bb.origin.y, bb.size.width, bb.size.height
            out.append({"text": str(c.string()), "confidence": round(float(c.confidence()), 3),
                        "box": (float(x), float(1 - y - h), float(w), float(h))})
        return out


class TesseractOCR:
    name = "tesseract"

    def __init__(self) -> None:
        self.bin = shutil.which("tesseract")
        if not self.bin:
            raise RuntimeError("tesseract not found")

    def recognize(self, img: np.ndarray, languages: list[str] | None = None) -> list[dict]:
        png = encode_image(img, "png")
        args = [self.bin, "stdin", "stdout", "--psm", "11", "tsv"]
        res = subprocess.run(args, input=png, capture_output=True, timeout=60, check=False)  # noqa: S603
        if res.returncode != 0:
            raise RuntimeError(res.stderr.decode(errors="replace")[:300])
        h, w = img.shape[:2]
        lines: dict[tuple, dict] = {}
        for row in res.stdout.decode(errors="replace").splitlines()[1:]:
            cols = row.split("\t")
            if len(cols) < 12 or not cols[11].strip() or float(cols[10]) < 0:
                continue
            key = (cols[2], cols[3], cols[4])
            left, top, ww, hh, conf = int(cols[6]), int(cols[7]), int(cols[8]), int(cols[9]), float(cols[10])
            ln = lines.setdefault(key, {"words": [], "x0": left, "y0": top, "x1": left + ww, "y1": top + hh, "c": []})
            ln["words"].append(cols[11])
            ln["x0"], ln["y0"] = min(ln["x0"], left), min(ln["y0"], top)
            ln["x1"], ln["y1"] = max(ln["x1"], left + ww), max(ln["y1"], top + hh)
            ln["c"].append(conf / 100)
        return [{"text": " ".join(v["words"]), "confidence": round(float(np.mean(v["c"])), 3),
                 "box": (v["x0"] / w, v["y0"] / h, (v["x1"] - v["x0"]) / w, (v["y1"] - v["y0"]) / h)}
                for v in lines.values()]


_ENGINE: OCREngine | None = None
_ENGINE_ERR: str | None = None


def get_engine() -> OCREngine | None:
    global _ENGINE, _ENGINE_ERR
    if _ENGINE is not None or _ENGINE_ERR is not None:
        return _ENGINE
    errors = []
    if sys.platform == "darwin":
        try:
            _ENGINE = AppleVisionOCR()
            return _ENGINE
        except Exception as exc:  # noqa: BLE001
            errors.append(f"apple_vision: {exc}")
    try:
        _ENGINE = TesseractOCR()
        return _ENGINE
    except Exception as exc:  # noqa: BLE001
        errors.append(f"tesseract: {exc}")
    _ENGINE_ERR = ("No OCR engine available. On macOS install the 'ocr' extra "
                   "(pip install 'video-perception-mcp[ocr]'; in a clone: uv sync --extra ocr); elsewhere install tesseract. Details: " + "; ".join(errors))
    return None


def engine_error() -> str | None:
    get_engine()
    return _ENGINE_ERR


def recognize_frame(img: np.ndarray, crop: Region | None, upscale: float = 1.0,
                    languages: list[str] | None = None) -> list[dict]:
    """OCR ``img`` (already cropped to ``crop`` if given); map boxes back to full-frame coordinates."""
    engine = get_engine()
    if engine is None:
        raise RuntimeError(engine_error())
    work = img
    if upscale and upscale > 1.0:
        h, w = img.shape[:2]
        work = np.asarray(Image.fromarray(img).resize((int(w * upscale), int(h * upscale)), Image.Resampling.LANCZOS))
    lines = engine.recognize(work, languages)
    out = []
    for ln in lines:
        x, y, w, h = ln["box"]
        if crop is not None:
            x, y, w, h = crop.x + x * crop.w, crop.y + y * crop.h, w * crop.w, h * crop.h
        x, y = min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0)
        w, h = max(1e-4, min(w, 1 - x)), max(1e-4, min(h, 1 - y))
        out.append({"text": ln["text"], "confidence": ln["confidence"],
                    "region": Region(x=x, y=y, w=w, h=h).model_dump(), "engine": engine.name})
    return out
