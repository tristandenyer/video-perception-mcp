"""Non-speech audio measurements: loudness envelope, silence, transients, level changes.

These are signal measurements. Labels such as "thump-like" are derived from the
spectral centroid and are marked as hypotheses, never as identified sound sources.
"""

from __future__ import annotations

import numpy as np

from ..models import AudioEvent, InferenceLevel

SR = 16000
HOP = 160  # 10 ms
WIN = 512


def _db(x: np.ndarray) -> np.ndarray:
    return 20 * np.log10(np.maximum(x, 1e-6))


CHUNK_HOPS = 4_000  # hops per block (40 s of audio): about 100 MB extra memory at any length


def envelope(pcm: np.ndarray) -> np.ndarray:
    """RMS level per 10 ms hop, in dBFS. Works block by block so memory stays bounded."""
    n = len(pcm) // HOP
    out = np.empty(n, dtype=np.float32)
    for a in range(0, n, CHUNK_HOPS):
        b = min(n, a + CHUNK_HOPS)
        frames = np.asarray(pcm[a * HOP: b * HOP], dtype=np.float32).reshape(b - a, HOP)
        out[a:b] = _db(np.sqrt((frames * frames).mean(axis=1)))
    return out


def _spectral(pcm: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Spectral flux, centroid and share of power below 300 Hz, per hop.

    Computed in blocks of CHUNK_HOPS windows; the last log-magnitude row of each block is
    carried over so flux is identical to a single pass.
    """
    n = max(0, (len(pcm) - WIN) // HOP + 1)
    flux = np.zeros(n, dtype=np.float32)
    centroid = np.zeros(n, dtype=np.float32)
    low = np.zeros(n, dtype=np.float32)
    if n == 0:
        return flux, centroid, low
    window = np.hanning(WIN).astype(np.float32)
    freqs = np.fft.rfftfreq(WIN, 1 / SR).astype(np.float32)
    low_bins = freqs < 300
    prev: np.ndarray | None = None
    for a in range(0, n, CHUNK_HOPS):
        b = min(n, a + CHUNK_HOPS)
        seg = np.asarray(pcm[a * HOP: (b - 1) * HOP + WIN], dtype=np.float32)
        frames = np.lib.stride_tricks.sliding_window_view(seg, WIN)[::HOP] * window
        mag = np.abs(np.fft.rfft(frames, axis=1)).astype(np.float32)
        total = mag.sum(axis=1)
        centroid[a:b] = (mag * freqs).sum(axis=1) / np.maximum(total, 1e-9)
        power = mag * mag
        low[a:b] = power[:, low_bins].sum(axis=1) / np.maximum(power.sum(axis=1), 1e-12)
        logmag = np.log1p(mag)
        rows = logmag if prev is None else np.vstack([prev[None, :], logmag])
        diff = np.maximum(np.diff(rows, axis=0), 0).sum(axis=1)
        if prev is None:
            flux[a] = 0.0
            flux[a + 1:b] = diff
        else:
            flux[a:b] = diff
        prev = logmag[-1].copy()
    return flux, centroid, low


def analyse_audio(pcm: np.ndarray, start_offset_ms: float = 0.0, silence_db: float = -45.0,
                  min_silence_ms: int = 400) -> dict:
    """Return levels summary and events. ``start_offset_ms`` maps sample 0 onto the video timeline."""
    env = envelope(pcm)
    if env.size == 0:
        return {"events": [], "summary": {"duration_ms": 0}}
    flux, centroid, low_share = _spectral(pcm)
    events: list[AudioEvent] = []

    def t(i: int) -> int:
        return int(round(i * HOP * 1000 / SR + start_offset_ms))

    noise_floor = float(np.percentile(env, 10))
    peak = float(env.max())

    # Silence: runs below threshold.
    quiet = env < max(silence_db, noise_floor + 3 if noise_floor > silence_db else silence_db)
    i = 0
    while i < len(quiet):
        if quiet[i]:
            j = i
            while j < len(quiet) and quiet[j]:
                j += 1
            if (j - i) * 10 >= min_silence_ms:
                events.append(AudioEvent(start_ms=t(i), end_ms=t(j), kind="silence", peak_dbfs=float(env[i:j].max()),
                                         description=f"Level below {silence_db:.0f} dBFS for {(j - i) * 10} ms."))
            i = j
        else:
            i += 1

    # Transients: sharp level rise within 30 ms that also shows a spectral-flux peak.
    if flux.size:
        fmed = float(np.median(flux))
        fmad = float(np.median(np.abs(flux - fmed))) or 1e-6
        fthr = fmed + 10 * fmad
        last = -1000
        for k in range(3, min(len(env), len(flux))):
            rise = env[k] - env[max(0, k - 3):k].min()
            if flux[k] >= fthr and rise >= 12 and env[k] > max(noise_floor + 15, -50) and k - last > 15:
                # peak within the next 100 ms
                seg = env[k:k + 10]
                pk = int(k + seg.argmax())
                end = pk
                while end < len(env) - 1 and env[end] > env[pk] - 20 and end - pk < 200:
                    end += 1
                c = float(np.median(centroid[k:min(len(centroid), k + 10)]))
                lo = float(np.median(low_share[k:min(len(low_share), k + 10)]))
                tone = ("low-frequency heavy (thump-like)" if lo >= 0.4 else
                        "broadband/high-frequency (click- or crack-like)" if c > 2500 else "mid-frequency")
                events.append(AudioEvent(
                    start_ms=t(k), end_ms=t(end), kind="transient", peak_dbfs=round(float(env[pk]), 1),
                    delta_db=round(float(rise), 1), spectral_centroid_hz=round(c, 0),
                    description=f"Sharp onset: +{rise:.0f} dB within 30 ms, peak {env[pk]:.0f} dBFS, {lo:.0%} of power "
                                f"below 300 Hz; spectrum {tone} "
                                "(label is a hypothesis from the spectral centroid, not a source identification).",
                ))
                last = k

    # Sustained level changes: compare 1 s windows.
    win = 100
    if len(env) > 2 * win:
        lev = np.convolve(env, np.ones(win) / win, mode="valid")
        k = win
        while k < len(lev) - win:
            delta = lev[k + win // 2] - lev[k - win // 2]
            if abs(delta) >= 10:
                events.append(AudioEvent(
                    start_ms=t(k), end_ms=t(k + win), kind="volume_change", delta_db=round(float(delta), 1),
                    description=f"Average level {'rises' if delta > 0 else 'falls'} by {abs(delta):.0f} dB "
                                "between consecutive 1 s windows."))
                k += win
            else:
                k += 10

    events.sort(key=lambda e: e.start_ms)
    return {
        "summary": {
            "duration_ms": t(len(env)) - int(start_offset_ms),
            "peak_dbfs": round(peak, 1),
            "noise_floor_dbfs": round(noise_floor, 1),
            "mean_dbfs": round(float(env.mean()), 1),
        },
        "events": [e.model_dump() for e in events],
        "inference_level": InferenceLevel.computed_measurement.value,
    }


def level_series(pcm: np.ndarray, start_ms: int, end_ms: int, offset_ms: float, step_ms: int = 100) -> list[dict]:
    """Compact loudness curve for an interval (dBFS per step)."""
    per = max(1, step_ms // 10)
    i0 = max(0, int((start_ms - offset_ms) / 10))
    i1 = min(len(pcm) // HOP, int((end_ms - offset_ms) / 10))
    if i1 <= i0:
        return []
    env = envelope(pcm[i0 * HOP: i1 * HOP])  # only the requested interval
    out = []
    for k in range(0, i1 - i0, per):
        out.append({"t_ms": int((i0 + k) * 10 + offset_ms), "dbfs": round(float(env[k:k + per].max()), 1)})
    return out
