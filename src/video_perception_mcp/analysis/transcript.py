"""Caption parsing (WebVTT / SRT) and optional local speech transcription.

Provenance values:
    published_captions   captions uploaded by the video's author (YouTube "subtitles")
    automatic_captions   the platform's automatic speech recognition
    sidecar_captions     a .vtt/.srt file next to a local video
    local_transcription  produced on this machine by faster-whisper
"""

from __future__ import annotations

import hashlib
import html
import re
from pathlib import Path
from typing import Any

import numpy as np

TS = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{3})")
TAG = re.compile(r"<[^>]+>")


def _ts(s: str) -> int:
    m = TS.search(s)
    if not m:
        raise ValueError(s)
    h, mi, se, ms = m.groups()
    return ((int(h or 0) * 60 + int(mi)) * 60 + int(se)) * 1000 + int(ms)


def parse_captions(text: str) -> list[tuple[int, int, str]]:
    """Parse WebVTT or SRT into (start_ms, end_ms, text). Removes markup and rolling duplicates."""
    cues: list[tuple[int, int, str]] = []
    blocks = re.split(r"\r?\n\r?\n+", text.replace("﻿", ""))
    for block in blocks:
        lines = [ln for ln in block.strip().splitlines() if ln.strip()]
        for idx, ln in enumerate(lines):
            if "-->" in ln:
                a, b = ln.split("-->", 1)
                try:
                    start, end = _ts(a), _ts(b)
                except ValueError:
                    break
                body = " ".join(TAG.sub("", html.unescape(x)).strip() for x in lines[idx + 1:])
                body = re.sub(r"\s+", " ", body).strip()
                if body:
                    cues.append((start, end, body))
                break
    # YouTube automatic captions repeat the previous line in the next cue ("rolling" captions).
    cleaned: list[tuple[int, int, str]] = []
    for start, end, body in cues:
        if end - start <= 20:
            continue
        if cleaned:
            ps, pe, pb = cleaned[-1]
            if body == pb:
                cleaned[-1] = (ps, max(pe, end), pb)
                continue
            if body.startswith(pb + " "):
                body = body[len(pb):].strip()
        cleaned.append((start, end, body))
    return cleaned


def segments_from_captions(video_id: str, path: Path, lang: str, provenance: str) -> list[dict[str, Any]]:
    cues = parse_captions(path.read_text(encoding="utf-8", errors="replace"))
    return [_segment(video_id, provenance, s, e, txt, lang, None) for s, e, txt in cues]


def _segment(video_id: str, source: str, start: int, end: int, text: str, lang: str | None, model: str | None,
             words: list | None = None, avg_logprob: float | None = None) -> dict[str, Any]:
    sid = hashlib.sha1(f"{video_id}|{source}|{start}|{text}".encode()).hexdigest()[:12]
    return {"segment_id": f"t_{sid}", "start_ms": start, "end_ms": end, "text": text, "source": source,
            "language": lang, "model": model, "words": words, "avg_logprob": avg_logprob, "untrusted": True}


def whisper_available() -> bool:
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        return False
    return True


def transcribe(video_id: str, pcm16k: np.ndarray, offset_ms: float, model_name: str, device: str,
               compute_type: str, language: str | None = None, progress=None) -> tuple[list[dict], dict]:
    """Run faster-whisper locally on 16 kHz mono float32 audio."""
    from faster_whisper import WhisperModel

    model = WhisperModel(model_name, device=device, compute_type=compute_type)
    seg_iter, info = model.transcribe(pcm16k, language=language, word_timestamps=True, vad_filter=True,
                                      beam_size=5, condition_on_previous_text=False)
    total = max(1.0, len(pcm16k) / 16000)
    out = []
    model_id = f"faster-whisper:{model_name}"
    for s in seg_iter:
        words = [{"start_ms": int(w.start * 1000 + offset_ms), "end_ms": int(w.end * 1000 + offset_ms),
                  "word": w.word, "probability": round(w.probability, 3)} for w in (s.words or [])]
        out.append(_segment(video_id, "local_transcription", int(s.start * 1000 + offset_ms),
                            int(s.end * 1000 + offset_ms), s.text.strip(), info.language, model_id, words,
                            round(s.avg_logprob, 3)))
        if progress:
            progress(min(0.99, s.end / total))
    return out, {"language": info.language, "language_probability": round(info.language_probability, 3),
                 "model": model_id}
