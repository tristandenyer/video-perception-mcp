"""Caption parsing (WebVTT / SRT) and optional local speech transcription.

Provenance values:
    published_captions   captions uploaded by the video's author (YouTube "subtitles")
    automatic_captions   the platform's automatic speech recognition
    sidecar_captions     a .vtt/.srt file next to a local video
    attached_captions    a .vtt/.srt file attached with attach_transcript (e.g. a notetaker export)
    local_transcription  produced on this machine by faster-whisper
"""

from __future__ import annotations

import hashlib
import html
import re
import unicodedata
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


VOICE = re.compile(r"<v(?:\.[\w.-]+)?\s+([^>]+)>|</v\s*>", re.I)  # WebVTT voice tags: <v Dana>...</v> (Teams)
_LETTER = r"[^\W\d_]"
_WORD = rf"{_LETTER}[^\s:,;!?\"<>\[\]]*"  # then letters, accents, marks, ' . -
_PARTICLE = r"(?:van|von|der|den|de|da|di|du|del|della|la|le|bin|ibn|al|el)"
# "Dana Smith: text" (Zoom, many notetakers). A name is one to four words of letters (any
# script), starting with a letter that is not lower-case ASCII, with lower-case particles
# such as "van" allowed inside; or a generic label such as "Speaker 1".
LABEL = re.compile(
    rf"^((?:Speaker|SPEAKER)[ _]?\d{{1,3}}|(?![a-z]){_WORD}(?: (?:{_PARTICLE}|(?![a-z]){_WORD})){{0,3}}):\s+(\S.*)$")
GENERIC = re.compile(r"^(?:Speaker|SPEAKER)[ _]?\d{1,3}$")
# Common prefixes that are not names.
NOT_NAMES = {"note", "notes", "warning", "error", "tip", "step", "example", "update", "important", "question",
             "answer", "q", "a", "summary", "action", "action item", "todo", "re", "subject", "agenda",
             "caution", "info", "fyi", "ps", "edit", "source", "link", "url", "time", "date"}
_CTRL = re.compile(r"[\x00-\x1f\x7f]")
MAX_NAME = 120  # longer names are shortened with a digest of the full name, so they stay distinct


def _clean_speaker(name: str) -> str | None:
    """Untrusted name from the file: no control characters, no brackets (they frame names in output)."""
    name = " ".join(_CTRL.sub(" ", html.unescape(name)).split()).replace("[", "(").replace("]", ")")
    if len(name) > MAX_NAME:
        name = name[:MAX_NAME - 9] + "…" + hashlib.sha1(name.encode()).hexdigest()[:8]
    return name or None


def _voice_spans(body_lines: list[str]) -> list[tuple[str, str | None]]:
    """Split a cue's text at WebVTT voice tags: [(text, speaker)]. Text before any tag has no speaker."""
    joined = "\n".join(body_lines)
    spans: list[tuple[str, str | None]] = []
    pos, spk = 0, None
    for m in VOICE.finditer(joined):
        spans.append((joined[pos:m.start()], spk))
        pos, spk = m.end(), (_clean_speaker(m.group(1)) if m.group(1) else None)  # </v> ends the voice
    spans.append((joined[pos:], spk))
    out = []
    for txt, who in spans:
        txt = re.sub(r"\s+", " ", TAG.sub("", html.unescape(txt))).strip()
        if txt:
            out.append((txt, who))
    return out


def parse_speaker_captions(text: str) -> list[tuple[int, int, str, str | None]]:
    """Parse WebVTT or SRT into (start_ms, end_ms, text, speaker).

    Speaker names come from WebVTT voice tags (``<v Dana>``, used by Teams); a cue with two
    voices becomes two lines with the cue's time range. Names also come from
    "Name: text" prefixes (used by Zoom and many notetakers), but only in files where most
    cues (at least 3, and 60%) start with such a name; a generic "Speaker 2" always counts.
    Common prefixes such as "Note:" or "Warning:" are never names. Markup and rolling
    duplicates are removed. Names are untrusted text from the file.
    """
    raw: list[tuple[int, int, str, str | None]] = []
    text = unicodedata.normalize("NFC", text.replace("\ufeff", ""))
    blocks = re.split(r"\r?\n\r?\n+", text)
    for block in blocks:
        lines = [ln for ln in block.strip().splitlines() if ln.strip()]
        for idx, ln in enumerate(lines):
            if "-->" in ln:
                a, b = ln.split("-->", 1)
                try:
                    start, end = _ts(a), _ts(b)
                except ValueError:
                    break
                # Each voice keeps the cue's own time range: the file does not say when within
                # the cue each person spoke, so no split time is invented.
                for txt, who in _voice_spans(lines[idx + 1:]):
                    raw.append((start, end, txt, who))
                break

    def label(body: str, spk: str | None):
        m = None if spk else LABEL.match(body)
        return m if m and m.group(1).lower() not in NOT_NAMES else None

    labelled = [label(body, spk) for _, _, body, spk in raw]
    n = sum(1 for m in labelled if m)
    speaker_file = n >= 3 and n * 5 >= len(raw) * 3
    cues: list[tuple[int, int, str, str | None]] = []
    for (start, end, body, spk), m in zip(raw, labelled):
        if m and (speaker_file or GENERIC.match(m.group(1))):
            spk, body = _clean_speaker(m.group(1)), m.group(2).strip()
        cues.append((start, end, body, spk))
    # YouTube automatic captions repeat the previous line in the next cue ("rolling" captions).
    cleaned: list[tuple[int, int, str, str | None]] = []
    for start, end, body, spk in cues:
        if end - start <= 20:
            continue
        if cleaned:
            ps, pe, pb, pspk = cleaned[-1]
            if spk == pspk:
                if body == pb:
                    cleaned[-1] = (ps, max(pe, end), pb, pspk)
                    continue
                if body.startswith(pb + " "):
                    body = body[len(pb):].strip()
        cleaned.append((start, end, body, spk))
    return cleaned


def parse_captions(text: str) -> list[tuple[int, int, str]]:
    """Parse WebVTT or SRT into (start_ms, end_ms, text), without speaker names."""
    return [(s, e, t) for s, e, t, _ in parse_speaker_captions(text)]


def segments_from_captions(video_id: str, path: Path, lang: str, provenance: str) -> list[dict[str, Any]]:
    cues = parse_speaker_captions(path.read_text(encoding="utf-8", errors="replace"))
    segs = [_segment(video_id, provenance, s, e, txt, lang, None, speaker=spk) for s, e, txt, spk in cues]
    seen: dict[str, int] = {}
    for seg in segs:  # identical start, text and speaker: keep both lines with distinct ids
        n = seen.get(seg["segment_id"], 0)
        seen[seg["segment_id"]] = n + 1
        if n:
            seg["segment_id"] += f"_{n}"
    return segs


def _segment(video_id: str, source: str, start: int, end: int, text: str, lang: str | None, model: str | None,
             words: list | None = None, avg_logprob: float | None = None,
             speaker: str | None = None) -> dict[str, Any]:
    key = f"{video_id}|{source}|{start}|{text}" + (f"|{speaker}" if speaker else "")  # unchanged when no speaker
    sid = hashlib.sha1(key.encode()).hexdigest()[:12]
    seg = {"segment_id": f"t_{sid}", "start_ms": start, "end_ms": end, "text": text, "source": source,
           "language": lang, "model": model, "words": words, "avg_logprob": avg_logprob, "untrusted": True}
    if speaker:
        seg["speaker"] = speaker
    return seg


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
