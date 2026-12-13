"""Frame and audio decoding with PyAV (libav bindings; no ffmpeg subprocess required).

Every frame returned here is an actual decoded source frame with its real
presentation timestamp. Nothing is interpolated or duplicated.
"""

from __future__ import annotations

import io
import math
from collections.abc import Iterator
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import av
import numpy as np
from PIL import Image

from .models import Region, StreamInfo

av.logging.set_level(av.logging.ERROR)


class MediaError(RuntimeError):
    """The file could not be decoded."""


@dataclass
class DecodedFrame:
    pts_ms: int
    image: np.ndarray  # HxWx3 RGB uint8, display orientation
    source_width: int
    source_height: int


def _rot_k(rotation: int | float | None) -> int:
    if not rotation:
        return 0
    return int(round(float(rotation) / 90.0)) % 4


def probe(path: Path) -> dict:
    """Read container/stream metadata. Raises MediaError for unreadable or video-less files."""
    try:
        with av.open(str(path), timeout=30) as c:
            vstreams = [s for s in c.streams if s.type == "video" and not _is_attached_pic(s)]
            if not vstreams:
                raise MediaError("The file has no video stream.")
            vs = vstreams[0]
            cc = vs.codec_context
            fps = float(vs.average_rate) if vs.average_rate else (float(vs.guessed_rate) if vs.guessed_rate else None)
            duration_s = None
            if vs.duration and vs.time_base:
                duration_s = float(vs.duration * vs.time_base)
            if (not duration_s) and c.duration:
                duration_s = c.duration / av.time_base
            rotation = 0
            width, height = cc.width, cc.height
            # Decode one frame to learn display rotation and confirm the stream decodes.
            first_pts_ms = None
            try:
                for frame in c.decode(vs):
                    rotation = int(round(frame.rotation or 0))
                    first_pts_ms = int(round((frame.time or 0.0) * 1000))
                    break
            except av.FFmpegError as exc:
                raise MediaError(f"Video stream cannot be decoded: {exc}") from exc
            if first_pts_ms is None:
                raise MediaError("The video stream contains no decodable frames.")
            if _rot_k(rotation) % 2 == 1:
                width, height = height, width
            if not duration_s:
                duration_s = _scan_duration(path)
            audio = [
                StreamInfo(index=s.index, kind="audio", codec=s.codec_context.name, language=s.language,
                           channels=s.codec_context.channels, sample_rate=s.codec_context.sample_rate)
                for s in c.streams.audio
            ]
            subs = [
                StreamInfo(index=s.index, kind="subtitle", codec=s.codec_context.name if s.codec_context else None,
                           language=s.language)
                for s in c.streams.subtitles
            ]
            frame_count = vs.frames or (int(round(duration_s * fps)) if fps and duration_s else None)
            return {
                "duration_s": float(duration_s or 0.0),
                "width": width,
                "height": height,
                "fps": fps,
                "frame_count": frame_count,
                "video_codec": cc.name,
                "pixel_format": cc.format.name if cc.format else None,
                "rotation": rotation,
                "audio_streams": audio,
                "subtitle_streams": subs,
                "container": c.format.name,
                "start_offset_ms": first_pts_ms,
                "bit_rate": c.bit_rate,
            }
    except MediaError:
        raise
    except (av.FFmpegError, OSError) as exc:
        raise MediaError(f"Unreadable or unsupported media: {type(exc).__name__}: {exc}") from exc


def _is_attached_pic(stream) -> bool:
    try:
        return bool(stream.disposition & av.stream.Disposition.attached_pic)
    except Exception:  # noqa: BLE001 - older PyAV without Disposition
        return False


def _scan_duration(path: Path) -> float:
    last = 0.0
    with av.open(str(path)) as c:
        for packet in c.demux(c.streams.video[0]):
            if packet.pts is not None and packet.time_base:
                last = max(last, float(packet.pts * packet.time_base))
    return last


class VideoDecoder:
    """Random access and sequential decoding of one file. Not thread-safe; open one per thread."""

    def __init__(self, path: Path, start_offset_ms: int = 0, threads: bool = True):
        self.path = path
        try:
            self.container = av.open(str(path), timeout=30)
        except (av.FFmpegError, OSError) as exc:
            raise MediaError(f"Cannot open media: {exc}") from exc
        vstreams = [s for s in self.container.streams.video if not _is_attached_pic(s)]
        if not vstreams:
            raise MediaError("The file has no video stream.")
        self.stream = vstreams[0]
        if threads:
            self.stream.codec_context.thread_type = "AUTO"
        self.time_base: Fraction = self.stream.time_base
        # Timeline zero = first decoded frame, so timestamps match what players display.
        self.offset_ms = start_offset_ms
        fps = self.stream.average_rate or self.stream.guessed_rate
        self.frame_ms = 1000.0 / float(fps) if fps else 33.3

    def close(self) -> None:
        self.container.close()

    def __enter__(self) -> VideoDecoder:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _seek(self, t_ms: float) -> None:
        target = int((t_ms + self.offset_ms) / 1000.0 / self.time_base)
        self.container.seek(max(target, 0), stream=self.stream, backward=True, any_frame=False)

    def _iter_from(self, t_ms: float) -> Iterator[tuple[float, av.VideoFrame]]:
        self._seek(t_ms)
        try:
            for frame in self.container.decode(self.stream):
                if frame.time is None:
                    continue
                yield frame.time * 1000.0 - self.offset_ms, frame
        except av.FFmpegError as exc:
            raise MediaError(f"Decoding failed near {int(t_ms)} ms: {exc}") from exc

    def frame_at(self, t_ms: float, width: int | None = None, crop: Region | None = None) -> DecodedFrame:
        """Return the decoded frame whose timestamp is nearest to ``t_ms``."""
        prev: tuple[float, av.VideoFrame] | None = None
        chosen: tuple[float, av.VideoFrame] | None = None
        for pts, frame in self._iter_from(t_ms):
            if pts >= t_ms - 0.5:
                if prev is not None and (t_ms - prev[0]) < (pts - t_ms):
                    chosen = prev
                else:
                    chosen = (pts, frame)
                break
            prev = (pts, frame)
        if chosen is None:
            chosen = prev  # past the last frame: use the final frame
        if chosen is None:
            raise MediaError(f"No frame could be decoded at {int(t_ms)} ms.")
        return self._convert(chosen[0], chosen[1], width, crop)

    def frames_between(
        self,
        start_ms: float,
        end_ms: float,
        interval_ms: float | None,
        max_frames: int,
        width: int | None = None,
        crop: Region | None = None,
    ) -> list[DecodedFrame]:
        """Actual source frames in [start, end], at most one per ``interval_ms`` grid slot.

        ``interval_ms=None`` means every native frame. If the requested rate exceeds the
        source frame rate, fewer frames are returned; frames are never repeated.
        """
        out: list[DecodedFrame] = []
        if end_ms < start_ms:
            return out
        tol = self.frame_ms / 2.0
        if interval_ms and interval_ms >= 1500 and (end_ms - start_ms) / interval_ms > 2:
            # Sparse: seek per target (cheaper than decoding everything in between).
            t = start_ms
            seen: set[int] = set()
            while t <= end_ms + 0.5 and len(out) < max_frames:
                f = self.frame_at(t, width, crop)
                if f.pts_ms not in seen:
                    seen.add(f.pts_ms)
                    out.append(f)
                t += interval_ms
            return out
        next_target = start_ms
        for pts, frame in self._iter_from(start_ms):
            if pts < start_ms - tol:
                continue
            if pts > end_ms + tol:
                break
            if interval_ms is None or pts >= next_target - tol:
                out.append(self._convert(pts, frame, width, crop))
                if len(out) >= max_frames:
                    break
                if interval_ms:
                    # Advance along a fixed grid so sampling does not drift.
                    k = math.floor((pts + tol - start_ms) / interval_ms) + 1
                    next_target = start_ms + k * interval_ms
        return out

    def iter_frames(self, start_ms: float, end_ms: float, interval_ms: float | None, width: int | None,
                    gray: bool = False) -> Iterator[tuple[int, np.ndarray]]:
        """Stream frames as (pts_ms, array) without keeping them; used by analysis passes."""
        tol = self.frame_ms / 2.0
        next_target = start_ms
        for pts, frame in self._iter_from(start_ms):
            if pts < start_ms - tol:
                continue
            if pts > end_ms + tol:
                break
            if interval_ms is None or pts >= next_target - tol:
                img = self._to_array(frame, width, "gray" if gray else "rgb24")
                yield int(round(pts)), img
                if interval_ms:
                    k = math.floor((pts + tol - start_ms) / interval_ms) + 1
                    next_target = start_ms + k * interval_ms

    def _to_array(self, frame: av.VideoFrame, width: int | None, fmt: str) -> np.ndarray:
        k = _rot_k(frame.rotation)
        src_w, src_h = frame.width, frame.height
        disp_w = src_h if k % 2 else src_w
        if width and width < disp_w:
            scale = width / disp_w
            tw, th = max(2, int(round(src_w * scale))), max(2, int(round(src_h * scale)))
            frame = frame.reformat(width=tw, height=th, format=fmt, interpolation="AREA")
        else:
            frame = frame.reformat(format=fmt)
        arr = frame.to_ndarray()
        if k:
            arr = np.ascontiguousarray(np.rot90(arr, k=k))
        return arr

    def _convert(self, pts: float, frame: av.VideoFrame, width: int | None, crop: Region | None) -> DecodedFrame:
        k = _rot_k(frame.rotation)
        sw, sh = (frame.height, frame.width) if k % 2 else (frame.width, frame.height)
        if crop is None:
            img = self._to_array(frame, width, "rgb24")
        else:
            full = self._to_array(frame, None, "rgb24")
            x0, y0, x1, y1 = crop.to_pixels(full.shape[1], full.shape[0])
            img = full[y0:y1, x0:x1]
            if width and img.shape[1] > width:
                h = max(1, int(round(img.shape[0] * width / img.shape[1])))
                img = np.asarray(Image.fromarray(img).resize((width, h), Image.Resampling.LANCZOS))
        return DecodedFrame(pts_ms=int(round(pts)), image=img, source_width=sw, source_height=sh)


def encode_image(img: np.ndarray, fmt: str = "jpeg", quality: int = 85) -> bytes:
    buf = io.BytesIO()
    pil = Image.fromarray(img)
    if fmt == "png":
        pil.save(buf, format="PNG", optimize=False)
    else:
        pil.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue()


def load_audio_mono(path: Path, sample_rate: int = 16000,
                    stream_index: int | None = None) -> tuple[np.ndarray, float] | None:
    """Decode the first (or given) audio stream to float32 mono at ``sample_rate``.

    Returns (samples, start_ms) where start_ms is the stream time of the first sample,
    or None if the file has no audio stream.
    """
    start_ms: float | None = None
    try:
        with av.open(str(path), timeout=30) as c:
            if not c.streams.audio:
                return None
            stream = c.streams.audio[0] if stream_index is None else c.streams[stream_index]
            resampler = av.AudioResampler(format="flt", layout="mono", rate=sample_rate)
            # Write into one growing buffer instead of a list of chunks plus a final
            # concatenate, which held two full copies of the track at once.
            est_s = float(c.duration / 1_000_000) if c.duration else 60.0
            buf = np.empty(int(est_s * sample_rate) + sample_rate, dtype=np.float32)
            n = 0

            def put(rf) -> None:
                nonlocal buf, n
                a = rf.to_ndarray().reshape(-1)
                if n + len(a) > len(buf):
                    grown = np.empty(max(n + len(a), int(len(buf) * 1.5)), dtype=np.float32)
                    grown[:n] = buf[:n]
                    buf = grown
                buf[n:n + len(a)] = a
                n += len(a)

            for frame in c.decode(stream):
                if start_ms is None and frame.time is not None:
                    start_ms = frame.time * 1000.0
                for rf in resampler.resample(frame):
                    put(rf)
            for rf in resampler.resample(None):
                put(rf)
    except (av.FFmpegError, OSError) as exc:
        raise MediaError(f"Audio decoding failed: {exc}") from exc
    if n == 0:
        return np.zeros(0, dtype=np.float32), 0.0
    return buf[:n], float(start_ms or 0.0)
