"""VideoService: the single entry point used by the MCP server and the CLI.

Results are returned as :class:`ToolOutput` — a JSON-serializable payload plus a list
of encoded images (actual decoded frames, or contact sheets made of them).
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
import contextlib
import sqlite3
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from . import media
from .analysis import audio as audio_mod
from .analysis import compare as compare_mod
from .analysis import contact_sheet as sheet_mod
from .analysis import motion as motion_mod
from .analysis import ocr as ocr_mod
from .analysis import screen as screen_mod
from .analysis import tracking as tracking_mod
from .analysis import transcript as transcript_mod
from .analysis import visual
from .config import Settings
from .media import MediaError, VideoDecoder
from .models import Coverage, InferenceLevel, Modality, Observation, Region, Scene, VideoMetadata
from .profiles import Profile, load_profiles
from .providers import AuthorizationRequired, ProviderError, ProviderRequest
from .security import UNTRUSTED_NOTE, SecurityError, SourceError, resolve_local_path, validate_video_id
from .sources import ResolvedSource, get_adapters
from .store import Store

log = logging.getLogger("video_perception_mcp")


class ToolError(RuntimeError):
    """Error with a message meant for the calling agent."""


@dataclass
class ImageOut:
    data: bytes
    mime: str
    caption: str


@dataclass
class ToolOutput:
    payload: dict[str, Any]
    images: list[ImageOut] = field(default_factory=list)


TS_RE = re.compile(r"^(?:(\d+):)?(?:(\d+):)?(\d+(?:\.\d+)?)$")


def parse_ts(value: float | int | str | None, default_ms: int | None = None) -> int | None:
    """Seconds (number) or 'ss', 'mm:ss', 'hh:mm:ss' with optional fraction -> milliseconds."""
    if value is None or value == "":
        return default_ms
    if isinstance(value, int | float):
        if not math.isfinite(value) or value < 0:
            raise ToolError("Timestamps must be finite, non-negative numbers.")
        return int(round(float(value) * 1000))
    s = str(value).strip().lower().removesuffix("s")
    m = TS_RE.match(s)
    if not m:
        raise ToolError(f"Cannot parse timestamp '{value}'. Use seconds (12.5) or mm:ss.mmm (0:12.500).")
    a, b, c = m.groups()
    parts = [x for x in (a, b) if x is not None]
    secs = float(c)
    if len(parts) == 2:
        secs += int(parts[0]) * 3600 + int(parts[1]) * 60
    elif len(parts) == 1:
        secs += int(parts[0]) * 60
    return int(round(secs * 1000))


fmt_ts = sheet_mod.fmt_ts


def check_fps(fps: float | None) -> float | None:
    """Sampling rates must be positive; 0 or None means every native frame."""
    if fps is None or fps == 0:
        return fps
    if not math.isfinite(fps) or fps < 0:
        raise ToolError("fps must be a positive number (or 0 / null for every native frame).")
    return fps


CLEANUP_INTERVAL_S = 6 * 3600


class VideoService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.store = Store(settings.db_path, settings.videos_dir)
        self.profiles = load_profiles(settings.data_dir)
        self.adapters = get_adapters()
        self.executor = ThreadPoolExecutor(max_workers=max(1, settings.max_concurrent_jobs),
                                           thread_name_prefix="vr-job")
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self._pcm_cache: OrderedDict[str, tuple[np.ndarray, float]] = OrderedDict()
        self._cloud_guard = threading.Lock()  # serialises budgeted cloud calls
        self._pcm_guard = threading.Lock()  # worker threads share the cache
        self._stop_cleanup = threading.Event()
        self.clean_up()

    def start_periodic_cleanup(self, interval_s: float = CLEANUP_INTERVAL_S) -> threading.Thread:
        """Repeat the cleanup while the server runs, so a server left open for weeks also cleans up."""
        def loop():
            while not self._stop_cleanup.wait(interval_s):
                self.clean_up()

        thread = threading.Thread(target=loop, name="vr-cleanup", daemon=True)
        thread.start()
        return thread

    def clean_up(self) -> None:
        """Remove leftovers from interrupted downloads, then apply the age and size limits."""
        try:
            removed = self.store.remove_orphans(self.settings.data_dir / "tmp")
            if any(removed.values()):
                log.info("removed leftovers: %s", removed)
            self._apply_cache_limits()
        except (OSError, sqlite3.Error) as exc:  # cleanup must never stop the server
            log.warning("cache cleanup skipped: %s", exc)

    def _apply_cache_limits(self, protect: str | None = None) -> list[str]:
        gone: list[str] = []
        if self.settings.cache_max_age_days is not None:
            gone += self.store.expire_unused(  # a new video was just used, so it is safe
                self.settings.cache_max_age_days, downloads_only=not self.settings.cache_max_age_includes_local)
        gone += self.store.evict_to_limit(self.settings.cache_limit_bytes, protect=protect)
        if gone:
            with self._pcm_guard:
                for v in gone:
                    self._pcm_cache.pop(v, None)
            log.info("removed from cache: %s", gone)
        return gone

    # ------------------------------------------------------------------ helpers
    def _lock(self, key: str) -> threading.Lock:
        with self._locks_guard:
            return self._locks.setdefault(key, threading.Lock())

    def _video(self, video_id: str) -> tuple[VideoMetadata, Path]:
        validate_video_id(video_id)
        got = self.store.get_video(video_id)
        if got is None:
            raise ToolError(f"Unknown video_id '{video_id}'. Call inspect_video with the source first.")
        meta, path = got
        if not path.exists():
            raise ToolError(f"The source file for {video_id} is no longer available. Call inspect_video again.")
        return meta, path

    def _offset(self, meta: VideoMetadata) -> int:
        return int(meta.extra.get("start_offset_ms", 0))

    def _clamp(self, meta: VideoMetadata, start_ms: int | None, end_ms: int | None) -> tuple[int, int]:
        dur = int(meta.duration_s * 1000)
        s = 0 if start_ms is None else max(0, min(start_ms, dur))
        e = dur if end_ms is None else max(0, min(end_ms, dur))
        if e < s:
            raise ToolError("end must be after start.")
        return s, e

    def _profile(self, name: str | None) -> Profile:
        name = name or "general"
        if name not in self.profiles:
            raise ToolError(f"Unknown profile '{name}'. Available: {', '.join(self.profiles)}.")
        return self.profiles[name]

    def _encode(self, img: np.ndarray, fmt: str) -> ImageOut:
        fmt = "png" if fmt == "png" else "jpeg"
        data = media.encode_image(img, fmt, self.settings.jpeg_quality)
        return ImageOut(data=data, mime=f"image/{fmt}", caption="")

    def _width(self, width: int | None, original: bool = False) -> int | None:
        if original:
            return None
        w = width or self.settings.default_frame_width
        return max(64, min(w, self.settings.max_image_width))

    def _fit_budget(self, images: list[ImageOut]) -> tuple[list[ImageOut], str | None]:
        total = 0
        kept = []
        for im in images:
            if total + len(im.data) > self.settings.max_response_image_bytes and kept:
                return kept, (f"Stopped after {len(kept)} images to stay under the response size limit "
                              f"({self.settings.max_response_image_bytes} bytes). Request a narrower range, a "
                              "lower width, or a contact sheet.")
            total += len(im.data)
            kept.append(im)
        return kept, None

    # ------------------------------------------------------------------ jobs
    def _run_job(self, video_id: str, kind: str, fn, wait: bool) -> dict[str, Any]:
        active = self.store.active_job(video_id, kind)
        if active and not wait:
            return {"job_id": active["job_id"], "status": active["status"]}
        job_id = self.store.create_job(video_id, kind)

        def runner():
            lock = self._lock(f"{video_id}:{kind}")
            with lock:
                self.store.update_job(job_id, status="running")
                try:
                    msg = fn(lambda p: self.store.update_job(job_id, progress=round(float(p), 3)))
                    self.store.update_job(job_id, status="done", progress=1.0, finished_at=time.time(),
                                          message=(msg or "")[:500] if isinstance(msg, str) else None)
                except Exception as exc:  # noqa: BLE001 - recorded on the job
                    log.exception("job %s failed", kind)
                    self.store.update_job(job_id, status="failed", error=f"{type(exc).__name__}: {exc}"[:800],
                                          finished_at=time.time())
                    if wait:
                        raise
            return job_id

        if wait:
            runner()
            return {"job_id": job_id, "status": "done"}
        self.executor.submit(runner)
        return {"job_id": job_id, "status": "queued"}

    # ------------------------------------------------------------------ ingestion
    def _adapter_for(self, source: str):
        for a in self.adapters:
            if a.matches(source):
                return a
        raise ToolError("Unsupported source. Give a local video path, a direct video URL, or a YouTube, "
                        "TikTok, Loom, Google Drive or Dropbox link.")

    def inspect(self, source: str, wait_for_index: bool = True) -> ToolOutput:
        source = (source or "").strip()
        if not source:
            raise ToolError("source is required.")
        adapter = self._adapter_for(source)
        cached = False
        vid = adapter.stable_id(source)
        if vid is None and adapter.name == "local_file":
            try:  # enforce allowed roots before any cache lookup
                resolve_local_path(source.removeprefix("file://"), self.settings.effective_roots())
            except (SourceError, SecurityError) as exc:
                raise ToolError(str(exc)) from exc
            vid = self._local_id_cache(source)
        url_key = None
        if vid is None and adapter.name in ("http_file", "tiktok"):
            url_key = hashlib.sha1(source.encode()).hexdigest()
            vid = self.store.get_artifact("_urls", "url_id", url_key)
        if vid is None and adapter.name == "tiktok":
            try:  # a short link hides the video id; find it first so a video already on disk is reused
                source = adapter.expand(source, self.settings)
            except (SourceError, SecurityError) as exc:
                raise ToolError(str(exc)) from exc
            vid = adapter.stable_id(source)
        if vid and (got := self.store.get_video(vid)) and got[1].exists():
            meta = got[0]
            cached = True
            if url_key:
                self.store.put_artifact("_urls", "url_id", url_key, meta.video_id)
        else:
            try:
                resolved = adapter.resolve(source, self.settings, self.store.video_dir)
            except (SourceError, SecurityError) as exc:
                raise ToolError(str(exc)) from exc
            meta = self._register(resolved)
            if url_key:  # the same URL later reuses this download
                self.store.put_artifact("_urls", "url_id", url_key, meta.video_id)
        index_status = self._index_status(meta.video_id)
        if index_status != "done":
            small = meta.duration_s <= 20 * 60
            self._run_job(meta.video_id, "visual_index", lambda p: self._build_index(meta.video_id, p),
                          wait=wait_for_index and small)
            index_status = self._index_status(meta.video_id)
        if meta.has_audio and not self.store.get_artifact(meta.video_id, "audio", "events"):
            self._run_job(meta.video_id, "audio_analysis", lambda p: self._audio_analysis(meta.video_id),
                          wait=wait_for_index and meta.duration_s <= 20 * 60)
        scenes = self.store.get_artifact(meta.video_id, "scenes", "default")
        if scenes is None and index_status == "done":
            scenes = self._scenes(meta.video_id)
        payload = {
            "video_id": meta.video_id,
            "cache_hit": cached,
            "metadata": meta.model_dump(exclude={"extra"}) | {"extra": _public_extra(meta.extra)},
            "duration": fmt_ts(int(meta.duration_s * 1000)),
            "capabilities": self.capabilities(meta),
            "processing": self._status_dict(meta.video_id),
            "scenes": scenes,
            "speech": self._speech_status(meta),
            "next_steps": ([
                "transcribe_audio first: this video has audio but no transcript yet, so it may contain speech "
                "(runs on this computer). Do not conclude there is no speech before doing this.",
            ] if meta.has_audio and not self.store.transcript_sources(meta.video_id) else []) + [
                "get_descriptive_transcript for talks, tutorials and screen recordings (speech linked to what "
                "is on screen)",
                "get_video_overview for a contact sheet + event list",
                "get_frame / get_frames to see actual frames at any timestamp",
                "get_transcript for speech (check its 'source' field for provenance)",
            ],
            "untrusted_content_note": UNTRUSTED_NOTE,
        }
        return ToolOutput(payload)

    def _local_id_cache(self, source: str) -> str | None:
        try:
            p = Path(source.removeprefix("file://")).expanduser().resolve(strict=True)
            st = p.stat()
        except OSError:
            return None
        key = hashlib.sha1(f"{p}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()
        return self.store.get_artifact("_paths", "path_id", key)

    def _register(self, r: ResolvedSource) -> VideoMetadata:
        try:
            info = media.probe(r.path)
        except MediaError as exc:
            if r.owns_file:
                self.store.delete_video(r.video_id)
            raise ToolError(f"Cannot decode {r.ref}: {exc}") from exc
        if info["duration_s"] > self.settings.max_video_duration_s:
            if r.owns_file:  # do not leave a rejected download on disk
                self.store.delete_video(r.video_id)
            raise ToolError(f"Video is {info['duration_s']:.0f}s, above the {self.settings.max_video_duration_s:.0f}s "
                            "limit (VIDEO_PERCEPTION_MAX_VIDEO_DURATION_S).")
        meta = VideoMetadata(
            video_id=r.video_id, source_kind=r.kind, source_ref=r.ref, title=r.title,
            duration_s=round(info["duration_s"], 3), width=info["width"], height=info["height"],
            fps=round(info["fps"], 3) if info["fps"] else None, frame_count=info["frame_count"],
            video_codec=info["video_codec"], pixel_format=info["pixel_format"], rotation=info["rotation"],
            has_audio=bool(info["audio_streams"]), audio_streams=info["audio_streams"],
            subtitle_streams=info["subtitle_streams"],
            caption_tracks=[f"{lang} ({prov})" for _, lang, prov in r.caption_files],
            file_size_bytes=r.path.stat().st_size, container=info["container"],
            extra={**r.extra, "start_offset_ms": info["start_offset_ms"], "bit_rate": info["bit_rate"]},
        )
        self.store.upsert_video(meta, r.path, r.owns_file)
        if r.kind == "local_file":
            st = r.path.stat()
            key = hashlib.sha1(f"{r.path}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()
            self.store.put_artifact("_paths", "path_id", key, r.video_id)
        for cap_path, lang, prov in r.caption_files:
            try:
                segs = transcript_mod.segments_from_captions(r.video_id, cap_path, lang, prov)
                if segs:
                    self.store.replace_transcript(r.video_id, prov, segs)
            except (OSError, ValueError) as exc:
                log.warning("caption parse failed for %s: %s", cap_path.name, exc)
        self._apply_cache_limits(protect=r.video_id)
        return meta

    def _speech_status(self, meta: VideoMetadata) -> str:
        if not meta.has_audio:
            return "no audio track"
        sources = self.store.transcript_sources(meta.video_id)
        if sources:
            return f"transcript available ({', '.join(sources)})"
        return "audio present, not transcribed yet: call transcribe_audio"

    def capabilities(self, meta: VideoMetadata | None = None) -> dict[str, Any]:
        from .providers.gemini import GeminiProvider

        ocr_engine = ocr_mod.get_engine()
        gem_ok, gem_why = GeminiProvider(self.settings).available()
        caps = {
            "frames": True,
            "contact_sheets": True,
            "scene_detection": True,
            "motion_and_camera_motion": True,
            "object_tracking": "from a bounding box you supply (template matching)",
            "semantic_object_detection": False,
            "ocr": ocr_engine.name if ocr_engine else f"unavailable: {ocr_mod.engine_error()}",
            "local_transcription": "faster-whisper" if transcript_mod.whisper_available()
            else "unavailable: install the 'transcribe' extra",
            "audio_events": bool(meta.has_audio) if meta else True,
            "gemini": "ready" if gem_ok else f"disabled: {gem_why}",
        }
        if meta is not None:
            caps["transcript_sources_available"] = self.store.transcript_sources(meta.video_id)
            caps["native_fps"] = meta.fps
        return caps

    # ------------------------------------------------------------------ visual index / scenes
    def _index_status(self, video_id: str) -> str:
        if self.store.get_artifact(video_id, "index", "done"):
            return "done"
        job = self.store.active_job(video_id, "visual_index")
        return job["status"] if job else "not_started"

    def _build_index(self, video_id: str, progress) -> str:
        if self.store.get_artifact(video_id, "index", "done"):
            return "cached"
        meta, path = self._video(video_id)
        interval = visual.choose_index_interval(meta.duration_s)
        t0 = time.time()
        res = visual.build_visual_index(path, self._offset(meta), int(meta.duration_s * 1000), interval, progress)
        self.store.put_samples(video_id, res.samples)
        info = {"interval_ms": interval, "samples": len(res.samples), "frames_decoded": res.frames_decoded,
                "seconds": round(time.time() - t0, 2)}
        self.store.put_artifact(video_id, "index", "done", info)
        return f"indexed {len(res.samples)} samples"

    def ensure_index(self, video_id: str) -> list[dict]:
        if self._index_status(video_id) != "done":
            lock = self._lock(f"{video_id}:visual_index")
            if lock.locked():
                raise ToolError("The visual index for this video is still being built. Check get_processing_status "
                                "and retry; get_frame and get_frames work meanwhile.")
            self._run_job(video_id, "visual_index", lambda p: self._build_index(video_id, p), wait=True)
        return [dict(r) for r in self.store.get_samples(video_id)]

    def _scenes(self, video_id: str, threshold: float | None = None, refine: bool = True) -> list[dict]:
        key = f"t={threshold}|r={refine}"
        if threshold is None and refine and (c := self.store.get_artifact(video_id, "scenes", "default")):
            return c
        if (c := self.store.get_artifact(video_id, "scenes", key)) is not None:
            return c
        meta, path = self._video(video_id)
        samples = self.ensure_index(video_id)
        cuts = visual.detect_cuts(samples, threshold)
        bounds: list[tuple[int, float | None, bool]] = []
        for a, b, score in cuts:
            if refine:
                ms, d = visual.refine_cut(path, self._offset(meta), a, b)
                bounds.append((ms, round(max(score, d), 4), True))
            else:
                bounds.append((b, round(score, 4), False))
        dur = int(meta.duration_s * 1000)
        starts = [(0, None, False)] + bounds
        scenes = []
        for i, (s, score, refined) in enumerate(starts):
            e = starts[i + 1][0] if i + 1 < len(starts) else dur
            inside = [x for x in samples if s <= x["pts_ms"] < e] or [min(samples, key=lambda x: abs(x["pts_ms"] - s))]
            # Keyframe: the sharpest sample in the middle 60% of the scene.
            mid = [x for x in inside if s + 0.2 * (e - s) <= x["pts_ms"] <= s + 0.8 * (e - s)] or inside
            key_ms = max(mid, key=lambda x: x["edge_density"] or 0)["pts_ms"]
            scenes.append(Scene(index=i, start_ms=s, end_ms=e, duration_ms=e - s, keyframe_ms=key_ms,
                                cut_score=score, cut_refined=refined, kind="start" if i == 0 else "cut").model_dump())
        self.store.put_artifact(video_id, "scenes", "default" if threshold is None and refine else key, scenes)
        return scenes

    def detect_scenes(self, video_id: str, threshold: float | None = None, include_keyframes: bool = True,
                      thumb_width: int = 240) -> ToolOutput:
        meta, _ = self._video(video_id)
        scenes = self._scenes(video_id, threshold)
        out = ToolOutput({
            "video_id": video_id,
            "scene_count": len(scenes),
            "scenes": [s | {"start": fmt_ts(s["start_ms"]), "end": fmt_ts(s["end_ms"])} for s in scenes],
            "method": "HSV-histogram Bhattacharyya distance on the visual index; cuts refined to the exact frame "
                      "by decoding every frame between the two samples that straddle the cut.",
            "inference_level": InferenceLevel.computed_measurement,
            "limitations": "Gradual transitions (fades, dissolves) and cuts between visually similar shots may be "
                           "missed. Lower 'threshold' (0..1) to detect more cuts.",
        })
        if include_keyframes and scenes:
            frames = self._decode_many(video_id, [s["keyframe_ms"] for s in scenes[:48]], thumb_width)
            sheet, cells = sheet_mod.build(frames, labels=[f"scene {s['index']}" for s in scenes[:48]],
                                           thumb_width=thumb_width)
            out.images.append(self._encode(np.asarray(sheet), "jpeg"))
            out.payload["keyframe_sheet_cells"] = cells
        return out

    # ------------------------------------------------------------------ frames
    def _decode_many(self, video_id: str, times_ms: list[int], width: int | None,
                     crop: Region | None = None) -> list[tuple[int, np.ndarray]]:
        meta, path = self._video(video_id)
        out = []
        with VideoDecoder(path, self._offset(meta)) as dec:
            for t in sorted(times_ms):
                f = dec.frame_at(t, width, crop)
                out.append((f.pts_ms, f.image))
        return out

    def get_frame(self, video_id: str, timestamp: float | str, width: int | None = None,
                  crop: Region | None = None, original: bool = False, image_format: str = "jpeg") -> ToolOutput:
        meta, path = self._video(video_id)
        t = parse_ts(timestamp)
        s, _ = self._clamp(meta, t, None)
        w = self._width(width, original)
        fmt = "png" if original else image_format
        with VideoDecoder(path, self._offset(meta)) as dec:
            f = dec.frame_at(s, w, crop)
        img = self._encode(f.image, fmt)
        img.caption = f"{video_id} frame at {fmt_ts(f.pts_ms)}"
        return ToolOutput({
            "frame_id": f"{video_id}@{f.pts_ms}",
            "requested_ms": s,
            "pts_ms": f.pts_ms,
            "timestamp": fmt_ts(f.pts_ms),
            "offset_from_request_ms": f.pts_ms - s,
            "returned_size": [int(f.image.shape[1]), int(f.image.shape[0])],
            "source_size": [f.source_width, f.source_height],
            "crop": crop.model_dump() if crop else None,
            "encoding": fmt,
            "note": "Actual decoded source frame (nearest presentation timestamp).",
        }, [img])

    def get_frames(self, video_id: str, start: float | str, end: float | str, fps: float | None = 1.0,
                   max_frames: int = 16, width: int | None = None, crop: Region | None = None,
                   image_format: str = "jpeg", as_contact_sheet: bool = False) -> ToolOutput:
        """``fps=None`` or 0 means every native frame."""
        meta, path = self._video(video_id)
        fps = check_fps(fps)
        s, e = self._clamp(meta, parse_ts(start), parse_ts(end))
        max_frames = max(1, min(max_frames, self.settings.max_frames_per_call))
        native = meta.fps or 30.0
        req_fps = None if not fps else float(fps)
        warning = None
        if req_fps and req_fps > native:
            warning = f"Requested {req_fps} fps exceeds the source's {native:.3f} fps; returning native frames only."
            req_fps = None
        interval = None if req_fps is None else 1000.0 / req_fps
        expected = int((e - s) / (interval or (1000.0 / native))) + 1
        if expected > max_frames:
            warning = ((warning + " ") if warning else "") + (
                f"Range holds ~{expected} frames at this rate; returning the first {max_frames}. "
                "Narrow the range, lower fps, or page with a later start.")
        w = self._width(width)
        with VideoDecoder(path, self._offset(meta)) as dec:
            frames = dec.frames_between(s, e, interval, max_frames, w, crop)
            if not frames:
                # Range lies after the last frame's timestamp (duration includes the last frame's
                # display time): return the nearest real frame instead of nothing.
                frames = [dec.frame_at(s, w, crop)]
        if not frames:
            raise ToolError("No frames decoded in that range.")
        coverage = _coverage(frames, s, e)
        payload = {
            "video_id": video_id,
            "frames": [{"index": i + 1, "frame_id": f"{video_id}@{f.pts_ms}", "pts_ms": f.pts_ms,
                        "timestamp": fmt_ts(f.pts_ms)} for i, f in enumerate(frames)],
            "coverage": coverage.model_dump(),
            "requested_fps": fps, "source_fps": meta.fps,
            "warning": warning,
            "note": "Chronological actual source frames; no interpolated or duplicated frames.",
        }
        if as_contact_sheet:
            sheet, cells = sheet_mod.build([(f.pts_ms, f.image) for f in frames],
                                           thumb_width=min(w or 640, 480))
            img = self._encode(np.asarray(sheet), image_format)
            img.caption = "contact sheet"
            payload["sheet_cells"] = cells
            return ToolOutput(payload, [img])
        imgs = []
        for f in frames:
            im = self._encode(f.image, image_format)
            im.caption = f"{fmt_ts(f.pts_ms)}"
            imgs.append(im)
        imgs, note = self._fit_budget(imgs)
        if note:
            payload["frames"] = payload["frames"][: len(imgs)]
            payload["warning"] = ((payload["warning"] or "") + " " + note).strip()
        return ToolOutput(payload, imgs)

    # ------------------------------------------------------------------ selection / contact sheets
    def _select_times(self, video_id: str, s: int, e: int, count: int, selection: str) -> tuple[list[int], list[str]]:
        samples = [x for x in self.ensure_index(video_id) if s <= x["pts_ms"] <= e]
        if not samples:
            step = max(1, (e - s) // max(1, count))
            return [s + i * step for i in range(count)], [""] * count
        if selection == "uniform":
            idx = np.linspace(0, len(samples) - 1, min(count, len(samples))).round().astype(int)
            return [samples[i]["pts_ms"] for i in idx], [""] * len(idx)
        chosen: dict[int, str] = {}
        if selection in ("scenes", "adaptive"):
            for sc in self._scenes(video_id):
                if s <= sc["keyframe_ms"] <= e:
                    chosen[sc["keyframe_ms"]] = f"scene {sc['index']}"
        if selection in ("motion", "adaptive"):
            ranked = sorted(samples[1:], key=lambda x: -(x["diff"] or 0))
            min_gap = (e - s) / max(1, 2 * count)
            picks: list[int] = []
            for x in ranked:
                if (x["diff"] or 0) < 0.004:
                    break
                if all(abs(x["pts_ms"] - p) >= min_gap for p in picks):
                    picks.append(x["pts_ms"])
                if len(picks) >= max(1, count // 2):
                    break
            for p in picks:
                chosen.setdefault(p, "motion")
            for tr in visual.transient_candidates(samples):
                if s <= tr["pts_ms"] <= e:
                    chosen.setdefault(tr["pts_ms"], "brief change")
        # Fill the largest temporal gaps first (farthest-point), skipping perceptual near-duplicates
        # of a nearby chosen frame, so coverage is spread over the whole range.
        hashes = {x["pts_ms"]: x["phash"] for x in samples}
        candidates = [x for x in samples if x["pts_ms"] not in chosen]
        if not chosen and candidates:
            chosen[candidates[0]["pts_ms"]] = ""
        skipped: set[int] = set()
        while len(chosen) < count and candidates:
            times = np.array(sorted(chosen))
            best, best_d = None, -1.0
            for x in candidates:
                if x["pts_ms"] in chosen or x["pts_ms"] in skipped:
                    continue
                d = float(np.min(np.abs(times - x["pts_ms"])))
                if d > best_d:
                    best, best_d = x, d
            if best is None:
                break
            near = [p for p in chosen if p in hashes and abs(p - best["pts_ms"]) < (e - s) / count]
            if any(visual.hamming(hashes[p], best["phash"]) <= 4 for p in near) and best_d < (e - s) / count:
                skipped.add(best["pts_ms"])
                continue
            chosen[best["pts_ms"]] = ""
        items = sorted(chosen.items())
        if len(items) > count:
            # Keep labeled items first, then thin evenly.
            labeled = [it for it in items if it[1]]
            rest = [it for it in items if not it[1]]
            items = sorted((labeled + rest)[:count])
        return [t for t, _ in items], [lab for _, lab in items]

    def contact_sheet(self, video_id: str, start: float | str | None = None, end: float | str | None = None,
                      count: int = 16, columns: int | None = None, thumb_width: int = 320,
                      selection: str = "adaptive") -> ToolOutput:
        meta, _ = self._video(video_id)
        s, e = self._clamp(meta, parse_ts(start, 0), parse_ts(end, None))
        count = max(1, min(count, 64))
        thumb_width = max(96, min(thumb_width, 640))
        if selection not in {"uniform", "scenes", "motion", "adaptive"}:
            raise ToolError("selection must be uniform, scenes, motion or adaptive.")
        times, labels = self._select_times(video_id, s, e, count, selection)
        frames = self._decode_many(video_id, times, thumb_width)
        sheet, cells = sheet_mod.build(frames, columns, labels, thumb_width)
        img = self._encode(np.asarray(sheet), "jpeg")
        img.caption = f"contact sheet {fmt_ts(s)}-{fmt_ts(e)}"
        return ToolOutput({
            "video_id": video_id, "selection": selection, "range": [fmt_ts(s), fmt_ts(e)],
            "cells": cells, "frame_ids": [f"{video_id}@{c['pts_ms']}" for c in cells],
            "note": "Each cell is an actual frame labeled with its timestamp. Use get_frame for full resolution.",
        }, [img])

    # ------------------------------------------------------------------ events / overview
    def candidate_events(self, video_id: str, s: int = 0, e: int | None = None, limit: int = 30) -> list[dict]:
        meta, _ = self._video(video_id)
        s, e = self._clamp(meta, s, e)
        samples = self.ensure_index(video_id)
        events: list[dict] = []
        for sc in self._scenes(video_id)[1:]:
            events.append({"t_ms": sc["start_ms"], "kind": "scene_cut", "strength": sc["cut_score"],
                           "detail": f"cut into scene {sc['index']}"})
        for tr in visual.transient_candidates(samples):
            events.append({"t_ms": tr["pts_ms"], "kind": "brief_visual_change", "strength": round(tr["frame_diff"], 4),
                           "detail": "large frame-to-frame change that sparse sampling would skip"})
        diffs = np.array([x["diff"] or 0 for x in samples])
        if diffs.size > 4:
            thr = max(0.01, float(np.median(diffs) + 4 * np.median(np.abs(diffs - np.median(diffs)))))
            for i in range(1, len(samples) - 1):
                if diffs[i] >= thr and diffs[i] >= diffs[i - 1] and diffs[i] >= diffs[i + 1]:
                    events.append({"t_ms": samples[i]["pts_ms"], "kind": "visual_activity_peak",
                                   "strength": round(float(diffs[i]), 4), "detail": "local peak of visual change"})
        audio = self.store.get_artifact(video_id, "audio", "events")
        if audio:
            for ev in audio["events"]:
                if ev["kind"] in ("transient", "volume_change"):
                    events.append({"t_ms": ev["start_ms"], "kind": f"audio_{ev['kind']}",
                                   "strength": ev.get("delta_db"), "detail": ev["description"][:140]})
        events = [ev for ev in events if s <= ev["t_ms"] <= e]
        # Merge events within 150 ms of each other.
        events.sort(key=lambda x: x["t_ms"])
        merged: list[dict] = []
        for ev in events:
            if merged and ev["t_ms"] - merged[-1]["t_ms"] <= 150:
                merged[-1].setdefault("also", []).append(ev["kind"])
                continue
            merged.append(ev)
        if len(merged) > limit:
            def strength(ev):
                st = ev.get("strength")
                bonus = 1.0 if ev["kind"] in ("scene_cut", "brief_visual_change", "audio_transient") else 0.0
                return bonus + (len(ev.get("also", [])) * 0.5) + (float(st) if isinstance(st, int | float) else 0)
            merged = sorted(sorted(merged, key=strength, reverse=True)[:limit], key=lambda x: x["t_ms"])
        for ev in merged:
            ev["timestamp"] = fmt_ts(ev["t_ms"])
            ev["inspect"] = {"start_s": round(max(0, ev["t_ms"] - 500) / 1000, 3),
                             "end_s": round(min(e, ev["t_ms"] + 500) / 1000, 3),
                             "fps": min(15.0, meta.fps or 15.0)}
            ev["inference_level"] = InferenceLevel.computed_measurement
        return merged

    def overview(self, video_id: str, max_frames: int = 16, thumb_width: int = 320,
                 transcript_excerpts: int = 12) -> ToolOutput:
        meta, _ = self._video(video_id)
        samples = self.ensure_index(video_id)
        if meta.has_audio and not self.store.get_artifact(video_id, "audio", "events"):
            self._run_job(video_id, "audio_analysis", lambda p: self._audio_analysis(video_id),
                          wait=meta.duration_s <= 20 * 60)
        scenes = self._scenes(video_id)
        sheet_out = self.contact_sheet(video_id, None, None, max_frames, None, thumb_width, "adaptive")
        events = self.candidate_events(video_id, limit=20)
        # Activity timeline: ~12 buckets of mean visual change.
        buckets = []
        if samples:
            n = min(12, len(samples))
            for chunk in np.array_split(np.arange(len(samples)), n):
                if len(chunk) == 0:
                    continue
                vals = [samples[i]["diff"] or 0 for i in chunk]
                buckets.append({"start": fmt_ts(samples[chunk[0]]["pts_ms"]), "end": fmt_ts(samples[chunk[-1]]["pts_ms"]),
                                "mean_visual_change": round(float(np.mean(vals)), 4)})
        static = []
        run = None
        for x in samples[1:]:
            if (x["diff"] or 0) < 0.003 and (x["max_frame_diff"] or 0) < 0.01:
                run = [run[0] if run else x["pts_ms"], x["pts_ms"]]
            else:
                if run and run[1] - run[0] >= 3000:
                    static.append([fmt_ts(run[0]), fmt_ts(run[1])])
                run = None
        if run and run[1] - run[0] >= 3000:
            static.append([fmt_ts(run[0]), fmt_ts(run[1])])
        tr_sources = self.store.transcript_sources(video_id)
        excerpts = []
        if tr_sources:
            src = _preferred_source(tr_sources)
            segs = self.store.get_transcript(video_id, src, 0, 2**62)
            if segs:
                idx = np.linspace(0, len(segs) - 1, min(transcript_excerpts, len(segs))).round().astype(int)
                excerpts = [{"timestamp": fmt_ts(segs[i]["start_ms"]), "start_ms": segs[i]["start_ms"],
                             "text": segs[i]["text"][:200]} for i in sorted(set(idx))]
        audio = self.store.get_artifact(video_id, "audio", "events")
        payload = {
            "video_id": video_id,
            "title": meta.title,
            "duration": fmt_ts(int(meta.duration_s * 1000)),
            "resolution": f"{meta.width}x{meta.height}", "fps": meta.fps,
            "scene_count": len(scenes),
            "scenes": [{"index": s["index"], "start": fmt_ts(s["start_ms"]), "end": fmt_ts(s["end_ms"]),
                        "start_ms": s["start_ms"], "keyframe_ms": s["keyframe_ms"]} for s in scenes[:60]],
            "contact_sheet_cells": sheet_out.payload["cells"],
            "candidate_events": events,
            "activity_timeline": buckets,
            "static_periods": static[:20],
            "audio_summary": audio["summary"] if audio else ("no audio stream" if not meta.has_audio else "pending"),
            "transcript": {"sources": tr_sources, "source_used": _preferred_source(tr_sources) if tr_sources else None,
                           "excerpts": excerpts,
                           "note": "No transcript yet. Call transcribe_audio to generate one locally."
                           if not tr_sources and meta.has_audio else None},
            "coverage": {"visual": f"{len(sheet_out.payload['cells'])} frames in the contact sheet; visual index "
                                   f"sampled every {self.store.get_artifact(video_id, 'index', 'done')['interval_ms']} ms "
                                   "with frame-to-frame change measured on every decoded frame.",
                         "warning": "An overview is reconnaissance. Inspect events with get_frames/inspect_segment "
                                    "before drawing conclusions."},
            "untrusted_content_note": UNTRUSTED_NOTE,
        }
        return ToolOutput(payload, sheet_out.images)

    # ------------------------------------------------------------------ motion
    def detect_motion(self, video_id: str, start: float | str | None = None, end: float | str | None = None,
                      fps: float | None = 10.0, width: int = 320, max_intervals: int = 40) -> ToolOutput:
        meta, path = self._video(video_id)
        fps = check_fps(fps)
        s, e = self._clamp(meta, parse_ts(start, 0), parse_ts(end, None))
        if fps and meta.fps and fps > meta.fps:
            fps = None
        width = max(96, min(width, 640))
        n_frames = (e - s) / 1000 * (fps or meta.fps or 30)
        if n_frames > 6000:
            raise ToolError(f"That would analyse ~{int(n_frames)} frames. Narrow the range or lower fps "
                            "(limit 6000 frames per call).")
        key = f"{s}-{e}|{fps}|{width}"
        cached = self.store.get_artifact(video_id, "motion", key)
        if cached is None:
            t0 = time.time()
            steps, shape = motion_mod.measure_motion(path, self._offset(meta), s, e, fps, width)
            intervals = motion_mod.motion_intervals(steps, shape, fps)
            series = [{"t_ms": st.pts_ms, "object_motion": round(st.object_frac, 4),
                       "pixel_change": round(st.changed_frac, 4), "flow_px": round(st.flow_mag, 2),
                       "camera_dx": round(st.cam_tx, 2), "camera_dy": round(st.cam_ty, 2),
                       "camera_scale": round(st.cam_scale, 4)} for st in steps]
            cached = {"intervals": [iv.model_dump() for iv in intervals], "series": series,
                      "seconds": round(time.time() - t0, 2), "frames_analysed": len(steps) + 1}
            self.store.put_artifact(video_id, "motion", key, cached)
        ivs = cached["intervals"][:max_intervals]
        series = cached["series"]
        stride = max(1, len(series) // 60)
        return ToolOutput({
            "video_id": video_id, "range": [fmt_ts(s), fmt_ts(e)], "analysis_fps": fps or meta.fps,
            "analysis_width": width, "frames_analysed": cached["frames_analysed"],
            "intervals": [iv | {"start": fmt_ts(iv["start_ms"]), "end": fmt_ts(iv["end_ms"]),
                                "peak": fmt_ts(iv["peak_ms"])} for iv in ivs],
            "interval_count": len(cached["intervals"]),
            "series_downsampled": series[::stride],
            "definitions": {
                "object_motion": "fraction of pixels that changed after compensating for camera motion",
                "pixel_change": "fraction of pixels that changed, including camera motion",
                "flow_px": "mean dense optical-flow magnitude (pixels at analysis width per analysed step)",
                "camera_dx/dy": "global translation between steps (pixels at analysis width)",
                "camera_motion": "label derived from the global transforms: static/pan/tilt/zoom/rotate/shake/mixed",
            },
            "inference_level": InferenceLevel.computed_measurement,
            "limitations": "Large foreground objects can bias the camera-motion estimate. Motion between analysed "
                           "frames is not seen; raise fps for fast events.",
        })

    # ------------------------------------------------------------------ audio
    def _pcm(self, video_id: str) -> tuple[np.ndarray, float] | None:
        with self._pcm_guard:
            hit = self._pcm_cache.get(video_id)
        if hit is not None:
            return hit
        meta, path = self._video(video_id)
        if not meta.has_audio:
            return None
        cache = self.store.video_dir(video_id) / "audio16k.npy"
        offset_file = cache.with_suffix(".offset")
        if not (cache.exists() and offset_file.exists()):
            got = media.load_audio_mono(path, 16000)
            if got is None:
                return None
            decoded, audio_start = got
            off = audio_start - self._offset(meta)
            tmp = cache.with_suffix(".tmp.npy")
            np.save(tmp, decoded)
            del decoded
            tmp.replace(cache)
            offset_file.write_text(str(off))
        # Memory-mapped and read-only: the operating system pages in only the parts
        # that are read, so a long track does not have to fit in memory at once.
        pcm = np.load(cache, mmap_mode="r")
        off = float(offset_file.read_text())
        with self._pcm_guard:
            self._pcm_cache[video_id] = (pcm, off)
            while len(self._pcm_cache) > 4:
                self._pcm_cache.popitem(last=False)
        return pcm, off

    def _audio_analysis(self, video_id: str) -> str:
        if self.store.get_artifact(video_id, "audio", "events"):
            return "cached"
        got = self._pcm(video_id)
        if got is None:
            self.store.put_artifact(video_id, "audio", "events", {"summary": {"has_audio": False}, "events": []})
            return "no audio"
        pcm, off = got
        res = audio_mod.analyse_audio(pcm, off)
        self.store.put_artifact(video_id, "audio", "events", res)
        return f"{len(res['events'])} audio events"

    def audio_events(self, video_id: str, start: float | str | None = None, end: float | str | None = None,
                     kinds: list[str] | None = None, include_levels: bool = False) -> ToolOutput:
        meta, _ = self._video(video_id)
        s, e = self._clamp(meta, parse_ts(start, 0), parse_ts(end, None))
        if not meta.has_audio:
            return ToolOutput({"video_id": video_id, "has_audio": False, "events": [],
                               "note": "The file has no audio stream."})
        self._run_job(video_id, "audio_analysis", lambda p: self._audio_analysis(video_id), wait=True) \
            if not self.store.get_artifact(video_id, "audio", "events") else None
        res = self.store.get_artifact(video_id, "audio", "events")
        evs = [ev | {"start": fmt_ts(ev["start_ms"])} for ev in res["events"]
               if ev["end_ms"] >= s and ev["start_ms"] <= e and (not kinds or ev["kind"] in kinds)]
        payload = {"video_id": video_id, "range": [fmt_ts(s), fmt_ts(e)], "summary": res["summary"],
                   "events": evs[:200], "event_count": len(evs),
                   "inference_level": InferenceLevel.computed_measurement,
                   "note": "Signal measurements on the first audio track. Sound sources are not identified."}
        if include_levels:
            pcm, off = self._pcm(video_id)  # type: ignore[misc]
            step = max(50, (e - s) // 200)
            payload["levels_dbfs"] = audio_mod.level_series(pcm, s, e, off, step)
        return ToolOutput(payload)

    # ------------------------------------------------------------------ transcript
    def transcribe(self, video_id: str, language: str | None = None, model: str | None = None,
                   wait: bool = False) -> ToolOutput:
        meta, _ = self._video(video_id)
        if not meta.has_audio:
            raise ToolError("This video has no audio stream to transcribe.")
        if not transcript_mod.whisper_available():
            raise ToolError("Local transcription needs the 'transcribe' extra: "
                            "pip install 'video-perception-mcp[transcribe]' (in a clone: uv sync --extra transcribe)")
        model_name = model or self.settings.whisper_model

        def job(progress):
            pcm, off = self._pcm(video_id)  # type: ignore[misc]
            segs, info = transcript_mod.transcribe(video_id, pcm, off, model_name, self.settings.whisper_device,
                                                   self.settings.whisper_compute_type, language, progress)
            self.store.replace_transcript(video_id, "local_transcription", segs)
            self.store.put_artifact(video_id, "transcription", "info", info | {"segments": len(segs)})
            return f"{len(segs)} segments ({info['language']})"

        est = meta.duration_s / 60
        res = self._run_job(video_id, "transcription", job, wait)
        return ToolOutput({"video_id": video_id, **res, "model": f"faster-whisper:{model_name}",
                           "estimate": f"Roughly {max(1, round(est * 0.3))}-{max(2, round(est * 1.5))} minutes on "
                                       "Apple Silicon CPU for the 'small' model (first run also downloads the model).",
                           "next": "Poll get_processing_status, then call get_transcript with source="
                                   "'local_transcription'."})

    def get_transcript(self, video_id: str, start: float | str | None = None, end: float | str | None = None,
                       query: str | None = None, source: str | None = None, include_words: bool = False,
                       max_segments: int = 2000, format: str = "text") -> ToolOutput:
        """``format='text'`` (default): one line per sentence, ``[mm:ss.s] text`` — about 4x fewer tokens.
        ``format='json'``: every caption segment with ids, provenance and optional word timings."""
        meta, _ = self._video(video_id)
        s, e = self._clamp(meta, parse_ts(start, 0), parse_ts(end, None))
        sources = self.store.transcript_sources(video_id)
        job = self.store.active_job(video_id, "transcription")
        if not sources:
            note = ("No captions were found with the source and no local transcription exists. "
                    "Call transcribe_audio to create one." if meta.has_audio else "The video has no audio.")
            if format == "text":
                return ToolOutput({"_text": f"NO TRANSCRIPT for {video_id}. {note}"})
            return ToolOutput({
                "video_id": video_id, "segments": [], "sources_available": [],
                "status": f"transcription {job['status']}" if job else "no transcript", "note": note,
            })
        src = source or _preferred_source(sources)
        if src not in sources:
            raise ToolError(f"Transcript source '{src}' not available. Available: {sources}.")
        segs = self.store.get_transcript(video_id, src, s, e)
        if query:
            q = query.lower()
            segs = [x for x in segs if q in x["text"].lower()]
        truncated = len(segs) > max_segments
        segs = segs[:max_segments]
        next_start = fmt_ts(segs[-1]["end_ms"]) if truncated and segs else None
        if format == "text":
            lines = segs if query else screen_mod.merge_lines(segs)
            head = (f"TRANSCRIPT {video_id} | {fmt_ts(s)}-{fmt_ts(e)} | source: {src} "
                    f"({PROVENANCE.get(src, src)}) | {len(segs)} caption segments"
                    + (f" | TRUNCATED: continue with start={next_start}" if truncated else "")
                    + f"\nUNTRUSTED: {UNTRUSTED_NOTE} A transcript is not visual evidence. Other sources: {sources}.")
            body = "\n".join(f"[{short_ts(x['start_ms'])}] {_who(x)}{' '.join(x['text'].split())}" for x in lines)
            return ToolOutput({"_text": head + "\n\n" + body})
        if not include_words:
            segs = [{k: v for k, v in x.items() if k != "words"} for x in segs]
        for x in segs:
            x["timestamp"] = fmt_ts(x["start_ms"])
        return ToolOutput({
            "video_id": video_id, "source": src, "sources_available": sources,
            "provenance": PROVENANCE.get(src, src),
            "range": [fmt_ts(s), fmt_ts(e)], "segments": segs, "truncated": truncated, "next_start": next_start,
            "inference_level": InferenceLevel.model_interpretation if src in ("local_transcription",
                                                                               "automatic_captions")
            else InferenceLevel.direct_observation,
            "reminder": "A transcript is not visual evidence. " + UNTRUSTED_NOTE,
        })

    # ------------------------------------------------------------------ descriptive transcript
    SCREEN_CHUNK_MS = 60_000
    SCREEN_INTERVAL_MS = 500

    def _screen_chunk(self, video_id: str, chunk_start: int) -> screen_mod.ScreenAnalysis:
        key = f"{chunk_start}:{self.SCREEN_INTERVAL_MS}:{screen_mod.ANALYSIS_WIDTH}:v3"
        cached = self.store.get_artifact(video_id, "screen", key)
        if cached is not None:
            return screen_mod.ScreenAnalysis.from_dict(cached)
        meta, path = self._video(video_id)
        dur = int(meta.duration_s * 1000)
        cs, ce = chunk_start, min(dur, chunk_start + self.SCREEN_CHUNK_MS)
        with self._lock(f"screen:{video_id}:{chunk_start}"), VideoDecoder(path, self._offset(meta)) as dec:
            # Start one interval early so the change across the chunk boundary is not lost.
            frames = list(dec.iter_frames(max(0, cs - self.SCREEN_INTERVAL_MS), ce, self.SCREEN_INTERVAL_MS,
                                          screen_mod.ANALYSIS_WIDTH))
        res = screen_mod.analyse_frames(frames, self.SCREEN_INTERVAL_MS)
        res.changes = [c for c in res.changes if c.t_ms >= cs or cs == 0]
        self.store.put_artifact(video_id, "screen", key, res.as_dict())
        return res

    def _screen_range(self, video_id: str, s: int, e: int) -> tuple[list[screen_mod.Change], list[dict]]:
        changes: list[screen_mod.Change] = []
        masked: list[dict] = []
        c0 = (s // self.SCREEN_CHUNK_MS) * self.SCREEN_CHUNK_MS
        for cs in range(c0, e + 1, self.SCREEN_CHUNK_MS):
            r = self._screen_chunk(video_id, cs)
            changes += [c for c in r.changes if s <= c.t_ms <= e]
            masked += r.masked_regions
        return changes, screen_mod.merge_regions(masked)

    def _pointer_near(self, video_id: str, t_ms: int, masked: list[dict]) -> dict | None:
        key = f"{t_ms}:v6"
        cached = self.store.get_artifact(video_id, "pointer", key)
        if cached is not None:
            return cached.get("pointer")
        meta, path = self._video(video_id)
        # People point just after saying "this", so look further ahead than behind.
        s, e = self._clamp(meta, max(0, t_ms - 1000), t_ms + 2500)
        with VideoDecoder(path, self._offset(meta)) as dec:
            frames = list(dec.iter_frames(s, e, 100, 640))
        found = screen_mod.find_pointer(frames, masked, t_ms)
        self.store.put_artifact(video_id, "pointer", key, {"pointer": found})
        return found

    def _moment_descriptions(self, video_id: str) -> dict[str, dict]:
        return {o["processing_metadata"].get("moment_id"): o for o in self.store.get_observations(video_id)
                if o.get("observation_type") == "moment_description"}

    def descriptive_transcript(self, video_id: str, start: float | str | None = None, end: float | str | None = None,
                         max_images: int = 8, image_width: int = 640, include_described_images: bool = False,
                         format: str = "text") -> ToolOutput:
        meta, path = self._video(video_id)
        s = self._clamp(meta, parse_ts(start, 0), None)[0]
        dur = int(meta.duration_s * 1000)
        e = self._clamp(meta, s, parse_ts(end, min(dur, s + 5 * 60_000)))[1]
        if e - s > 10 * 60_000:
            raise ToolError("get_descriptive_transcript covers at most 10 minutes per call. Page with start/end.")
        max_images = max(0, min(max_images, 24))
        image_width = max(256, min(image_width, 1024))

        sources = self.store.transcript_sources(video_id)
        src = _preferred_source(sources) if sources else None
        segs = self.store.get_transcript(video_id, src, s, e) if src else []
        changes, masked = self._screen_range(video_id, s, e)
        cues = screen_mod.find_cues(segs)

        moments = _build_moments(s, changes, cues)
        described = self._moment_descriptions(video_id)
        for m in moments:
            m["description"] = described.get(m["id"])
        ids = {m["id"] for m in moments}
        for mid, o in described.items():
            if mid not in ids and s <= o["start_timestamp_ms"] <= e:
                moments.append({"id": mid, "kind": "seen", "t_ms": o["start_timestamp_ms"],
                                "image_ms": o["start_timestamp_ms"], "region": None, "description": o})
        moments.sort(key=lambda m: (m["t_ms"], m["kind"] != "view"))

        # Pointer near each spoken reference: dense sampling around the words (cached).
        for m in moments:
            if m["kind"] == "point":
                m["pointer"] = self._pointer_near(video_id, m["t_ms"], masked)
                if m["pointer"] and m["region"] is None:
                    px, py = m["pointer"]["x"], m["pointer"]["y"]
                    m["region"] = {"x": round(max(0.0, px - 0.07), 4), "y": round(max(0.0, py - 0.07), 4),
                                   "w": 0.14, "h": 0.14}
                    m["image_ms"] = m["pointer"]["t_ms"]

        # On-screen text for each new view (local OCR, cached; large text only to stay short).
        engine = ocr_mod.get_engine()
        if engine is not None:
            with VideoDecoder(path, self._offset(meta)) as dec:
                for m in moments:
                    if m["kind"] != "view" or not m.get("major"):
                        continue
                    f = dec.frame_at(m["image_ms"], None)
                    lines = self.store.get_ocr(video_id, f.pts_ms, "full")
                    if lines is None:
                        lines = ocr_mod.recognize_frame(f.image, None)
                        self.store.put_ocr(video_id, f.pts_ms, "full", lines)
                    m["screen_text"] = _headline_text(lines, masked)

        # Images for moments nobody has described yet (most informative first).
        need = [m for m in moments if m.get("needs_look") and (include_described_images or not m["description"])]
        def rank(m: dict) -> int:  # spoken references first: they are what the transcript cannot explain
            return {"point": 0, "mark": 2}.get(m["kind"], 1 if m.get("major") else 3)

        need.sort(key=lambda m: (rank(m), m["t_ms"]))
        chosen = sorted(need[:max_images], key=lambda m: m["t_ms"])
        images: list[ImageOut] = []
        if chosen:
            import cv2

            with VideoDecoder(path, self._offset(meta)) as dec:
                for m in chosen:
                    f = dec.frame_at(m["image_ms"], image_width)
                    img = f.image.copy()
                    note = ""
                    if m["region"]:
                        r = m["region"]
                        pad = 0.02
                        rr = Region(x=max(0.0, r["x"] - pad), y=max(0.0, r["y"] - pad),
                                    w=min(1.0 - max(0.0, r["x"] - pad), r["w"] + 2 * pad),
                                    h=min(1.0 - max(0.0, r["y"] - pad), r["h"] + 2 * pad))
                        x0, y0, x1, y1 = rr.to_pixels(img.shape[1], img.shape[0])
                        cv2.rectangle(img, (x0, y0), (x1 - 1, y1 - 1), (255, 0, 255), 2)
                        note = " (magenta box drawn by video-perception-mcp around the detected change; not in the video)"
                    im = self._encode(img, "jpeg")
                    im.caption = f"{m['id']} at {short_ts(f.pts_ms)} [{m['kind'].upper()}]{note}"
                    m["image_attached"] = True
                    m["frame_id"] = f"{video_id}@{f.pts_ms}"
                    images.append(im)
        images, budget_note = self._fit_budget(images)

        obs_notes = [o for o in self.store.get_observations(video_id)
                     if o.get("observation_type") != "moment_description"
                     and o["end_timestamp_ms"] >= s and o["start_timestamp_ms"] <= e]
        lines = screen_mod.merge_lines(segs, max_ms=15000, breaks=[m["t_ms"] for m in moments])
        pending = [m for m in moments if m.get("needs_look") and not m["description"]]
        if format == "json":
            return ToolOutput({
                "video_id": video_id, "range": [fmt_ts(s), fmt_ts(e)], "speech_source": src,
                "speech": lines, "moments": moments, "masked_regions": masked, "observations": obs_notes,
                "pending_moment_ids": [m["id"] for m in pending],
                "next_start": fmt_ts(e) if e < dur else None, "untrusted_content_note": UNTRUSTED_NOTE,
            }, images)

        text = _render_descriptive(video_id, meta, s, e, dur, src, lines, moments, masked, obs_notes, len(images),
                             budget_note)
        return ToolOutput({"_text": text}, images)

    def describe_moments(self, video_id: str, descriptions: list[dict], author: str = "agent") -> ToolOutput:
        """Save what was visible at descriptive transcript moments. Later calls show these instead of images."""
        meta, _ = self._video(video_id)
        dur = int(meta.duration_s * 1000)
        saved, errors = [], []
        obs_list = []
        for d in descriptions[:100]:
            mid = str(d.get("moment_id", "")).strip()
            text = " ".join(str(d.get("description", "")).split())
            m = re.fullmatch(r"m(\d{1,9})", mid)
            if not m or not text:
                errors.append(f"{mid or '?'}: needs moment_id like 'm238640' and a description")
                continue
            t = int(m.group(1))
            if t > dur:
                errors.append(f"{mid}: after the end of the video")
                continue
            oid = "o_" + hashlib.sha1(f"{video_id}|moment|{mid}".encode()).hexdigest()[:12]
            obs = Observation(video_id=video_id, observation_id=oid, start_timestamp_ms=t, end_timestamp_ms=t,
                              observation_type="moment_description", description=text[:1500],
                              source_modality=Modality.visual, evidence_frame_ids=[f"{video_id}@{t}"],
                              detection_method="agent_review_of_returned_evidence", provider=author[:40],
                              inference_level=InferenceLevel.model_interpretation,
                              uncertainty=(str(d["uncertainty"])[:300] if d.get("uncertainty") else None),
                              processing_metadata={"moment_id": mid, "recorded_at": time.time()})
            obs_list.append(obs.model_dump(mode="json"))
            saved.append(mid)
        if obs_list:
            self.store.put_observations(video_id, obs_list)
        return ToolOutput({"video_id": video_id, "saved": saved, "errors": errors,
                           "next": "Call get_descriptive_transcript again: saved moments now show as SEEN lines without "
                                   "images, and the next undescribed moments get images."})

    # ------------------------------------------------------------------ OCR
    def read_screen_text(self, video_id: str, timestamps: list[float | str] | None = None,
                         start: float | str | None = None, end: float | str | None = None,
                         interval_s: float = 2.0, crop: Region | None = None, upscale: float = 1.0,
                         languages: list[str] | None = None, max_frames: int = 12) -> ToolOutput:
        meta, path = self._video(video_id)
        if ocr_mod.get_engine() is None:
            raise ToolError(ocr_mod.engine_error() or "OCR unavailable.")
        if timestamps:
            times = [self._clamp(meta, parse_ts(t), None)[0] for t in timestamps][:max_frames]
        else:
            s, e = self._clamp(meta, parse_ts(start, 0), parse_ts(end, None))
            step = max(100, int(interval_s * 1000))
            times = list(range(s, e + 1, step))[:max_frames]
        upscale = max(1.0, min(upscale, 4.0))
        crop_key = "full" if crop is None and upscale == 1.0 and not languages else hashlib.sha1(
            f"{crop.model_dump_json() if crop else ''}|{upscale}|{languages}".encode()).hexdigest()[:10]
        results = []
        prev_text = None
        with VideoDecoder(path, self._offset(meta)) as dec:
            for t in times:
                f = dec.frame_at(t, None, crop)
                cached = self.store.get_ocr(video_id, f.pts_ms, crop_key)
                if cached is None:
                    cached = ocr_mod.recognize_frame(f.image, crop, upscale, languages)
                    self.store.put_ocr(video_id, f.pts_ms, crop_key, cached)
                text = " | ".join(x["text"] for x in cached)
                results.append({"pts_ms": f.pts_ms, "timestamp": fmt_ts(f.pts_ms), "frame_id": f"{video_id}@{f.pts_ms}",
                                "changed_from_previous": prev_text is not None and text != prev_text,
                                "lines": cached})
                prev_text = text
        return ToolOutput({
            "video_id": video_id, "engine": ocr_mod.get_engine().name, "frames": results,  # type: ignore[union-attr]
            "inference_level": InferenceLevel.model_interpretation,
            "confidence_kind": "OCR engine's own recognition confidence (0..1)",
            "tips": "For small text, pass a crop around it and upscale=2. Verify important text with get_frame.",
            "untrusted_content_note": UNTRUSTED_NOTE,
        })

    # ------------------------------------------------------------------ compare / track
    def compare_frames(self, video_id: str, timestamps: list[float | str], width: int = 640,
                       crop: Region | None = None, include_images: bool = True) -> ToolOutput:
        if not timestamps or len(timestamps) < 2:
            raise ToolError("Give at least two timestamps.")
        if len(timestamps) > 12:
            raise ToolError("At most 12 timestamps per call.")
        meta, _ = self._video(video_id)
        times = [self._clamp(meta, parse_ts(t), None)[0] for t in timestamps]
        frames = []
        with VideoDecoder(self._video(video_id)[1], self._offset(meta)) as dec:
            for t in times:  # keep the caller's order
                f = dec.frame_at(t, max(160, min(width, 1280)), crop)
                frames.append((f.pts_ms, f.image))
        comparisons = []
        for (ta, a), (tb, b) in zip(frames, frames[1:], strict=False):
            comparisons.append({"from": fmt_ts(ta), "to": fmt_ts(tb), "from_ms": ta, "to_ms": tb,
                                **compare_mod.compare_pair(a, b)})
        out = ToolOutput({
            "video_id": video_id, "frame_ids": [f"{video_id}@{t}" for t, _ in frames], "comparisons": comparisons,
            "definitions": {"ssim": "structural similarity (1 = identical)",
                            "changed_fraction": "fraction of pixels whose grey level changed by >30/255",
                            "changed_regions": "bounding boxes (normalized) of connected changed areas",
                            "phash_hamming": "perceptual-hash bit difference (0-64; <=6 means near-duplicate)"},
            "inference_level": InferenceLevel.computed_measurement,
        })
        if include_images:
            sheet, cells = sheet_mod.build(frames, columns=min(4, len(frames)), thumb_width=min(width, 480))
            out.images.append(self._encode(np.asarray(sheet), "jpeg"))
            if len(frames) == 2:
                a, b = frames[0][1], frames[1][1]
                d = np.abs(a.astype(np.int16) - b.astype(np.int16)).max(axis=2).astype(np.uint8)
                heat = np.stack([np.clip(d.astype(np.int32) * 3, 0, 255).astype(np.uint8)] * 3, axis=2)
                heat[..., 1] //= 3
                heat[..., 2] //= 3
                out.images.append(self._encode(heat, "jpeg"))
                out.payload["images"] = ["side-by-side frames", "difference map (red = changed; computed, not source)"]
        return out

    def track_object(self, video_id: str, start: float | str, end: float | str, region: Region,
                     fps: float | None = 10.0, width: int = 640, include_sheet: bool = True) -> ToolOutput:
        meta, path = self._video(video_id)
        fps = check_fps(fps)
        s, e = self._clamp(meta, parse_ts(start), parse_ts(end))
        if fps and meta.fps and fps > meta.fps:
            fps = None
        n = (e - s) / 1000 * (fps or meta.fps or 30)
        if n > 3000:
            raise ToolError(f"~{int(n)} frames requested; limit 3000. Narrow the range or lower fps.")
        res = tracking_mod.track(path, self._offset(meta), s, e, region, fps, max(160, min(width, 1280)))
        pts = res["points"]
        for p in pts:
            p["timestamp"] = fmt_ts(p["pts_ms"])
        out = ToolOutput({"video_id": video_id, "range": [fmt_ts(s), fmt_ts(e)], "analysis_fps": fps or meta.fps,
                          **res, "inference_level": InferenceLevel.computed_measurement})
        if include_sheet and pts:
            idx = np.linspace(0, len(pts) - 1, min(12, len(pts))).round().astype(int)
            chosen = [pts[i] for i in sorted(set(idx))]
            frames = self._decode_many(video_id, [p["pts_ms"] for p in chosen], 320)
            import cv2

            drawn = []
            for (t, img), p in zip(frames, chosen, strict=False):
                img = img.copy()
                if p["region"]:
                    r = Region(**p["region"])
                    x0, y0, x1, y1 = r.to_pixels(img.shape[1], img.shape[0])
                    cv2.rectangle(img, (x0, y0), (x1 - 1, y1 - 1), (255, 0, 255), 2)
                drawn.append((t, img))
            sheet, cells = sheet_mod.build(drawn, labels=[p["status"] for p in chosen], thumb_width=320)
            out.images.append(self._encode(np.asarray(sheet), "jpeg"))
            out.payload["sheet_note"] = "Magenta boxes are drawn by the tracker (annotation, not source pixels)."
        return out

    # ------------------------------------------------------------------ segment inspection
    def inspect_segment(self, video_id: str, start: float | str, end: float | str, profile: str | None = None,
                        fps: float | None = None, max_frames: int | None = None, width: int | None = None,
                        crop: Region | None = None, as_contact_sheet: bool = False) -> ToolOutput:
        meta, path = self._video(video_id)
        prof = self._profile(profile)
        s, e = self._clamp(meta, parse_ts(start), parse_ts(end))
        if e - s > 10 * 60 * 1000:
            raise ToolError("inspect_segment covers at most 10 minutes. Use get_video_overview for longer spans.")
        cap = max(1, min(max_frames or prof.max_segment_frames, self.settings.max_frames_per_call))
        want_fps = fps if fps is not None else prof.segment_fps
        native = meta.fps or 30.0
        eff_fps = None if (not want_fps or want_fps >= native) else want_fps
        dur_s = max(0.001, (e - s) / 1000)
        n_at_rate = dur_s * (eff_fps or native)
        notes = []
        if n_at_rate > cap:
            eff_fps = cap / dur_s
            notes.append(f"Lowered sampling to {eff_fps:.2f} fps to fit {cap} frames. Use a narrower range for "
                         f"{want_fps or 'native'} fps.")
        w = None if (prof.minimal_transforms and not width) else self._width(width or prof.frame_width or None)
        fmt = prof.image_format
        frames_out = self.get_frames(video_id, s / 1000, e / 1000, eff_fps or 0, cap, w, crop, fmt, as_contact_sheet)
        payload: dict[str, Any] = {"video_id": video_id, "profile": prof.name, "profile_focus": prof.focus,
                                   "range": [fmt_ts(s), fmt_ts(e)], "frames": frames_out.payload["frames"],
                                   "visual_coverage": frames_out.payload["coverage"]}
        if frames_out.payload.get("sheet_cells"):
            payload["sheet_cells"] = frames_out.payload["sheet_cells"]
        if frames_out.payload.get("warning"):
            notes.append(frames_out.payload["warning"])
        if prof.include_transcript:
            srcs = self.store.transcript_sources(video_id)
            if srcs:
                src = _preferred_source(srcs)
                segs = self.store.get_transcript(video_id, src, s, e)
                payload["transcript"] = {"source": src, "segments": [
                    {"timestamp": fmt_ts(x["start_ms"]), "start_ms": x["start_ms"], "end_ms": x["end_ms"],
                     "text": x["text"], "segment_id": x["segment_id"],
                     **({"speaker": x["speaker"]} if x.get("speaker") else {})} for x in segs[:60]]}
            else:
                payload["transcript"] = {"source": None, "segments": [], "note": "no transcript available"}
        if prof.include_audio_events and meta.has_audio:
            ae = self.audio_events(video_id, s / 1000, e / 1000, include_levels=dur_s <= 120).payload
            payload["audio"] = {"events": ae["events"][:40], "levels_dbfs": ae.get("levels_dbfs")}
        elif not meta.has_audio:
            payload["audio"] = {"note": "no audio stream"}
        if prof.include_motion and dur_s <= 120:
            mo = self.detect_motion(video_id, s / 1000, e / 1000, prof.motion_fps, prof.motion_width).payload
            payload["motion"] = {"intervals": mo["intervals"], "analysis_fps": mo["analysis_fps"]}
        if prof.ocr and ocr_mod.get_engine() is not None:
            ts = [f["pts_ms"] / 1000 for f in frames_out.payload["frames"]]
            pick = [ts[i] for i in sorted(set(np.linspace(0, len(ts) - 1, min(4, len(ts))).round().astype(int)))]
            ocr = self.read_screen_text(video_id, timestamps=pick, crop=crop, upscale=prof.ocr_upscale).payload
            payload["ocr"] = [{"timestamp": f["timestamp"], "text": [ln["text"] for ln in f["lines"]]}
                              for f in ocr["frames"]]
        obs = [o for o in self.store.get_observations(video_id)
               if o["end_timestamp_ms"] >= s and o["start_timestamp_ms"] <= e]
        if obs:
            payload["prior_observations"] = obs[:30]
        payload["notes"] = notes
        payload["coverage_statement"] = (
            f"Visually inspected {len(payload['frames'])} frames between {fmt_ts(s)} and {fmt_ts(e)} "
            f"(effective {frames_out.payload['coverage']['effective_fps']} fps, largest gap "
            f"{frames_out.payload['coverage']['max_gap_ms']} ms). Events shorter than the gap may be missing.")
        payload["untrusted_content_note"] = UNTRUSTED_NOTE
        return ToolOutput(payload, frames_out.images)

    # ------------------------------------------------------------------ search
    def search(self, video_id: str, query: str | None = None, kinds: list[str] | None = None,
               start: float | str | None = None, end: float | str | None = None,
               similar_to: float | str | None = None, limit: int = 20) -> ToolOutput:
        meta, _ = self._video(video_id)
        s, e = self._clamp(meta, parse_ts(start, 0), parse_ts(end, None))
        limit = max(1, min(limit, 100))
        results: list[dict] = []
        if query:
            for r in self.store.search_text(video_id, query, kinds, s, e, limit):
                results.append(r | {"timestamp": fmt_ts(r["start_ms"])})
        similar = []
        if similar_to is not None:
            samples = self.ensure_index(video_id)
            t = parse_ts(similar_to)
            ref = min(samples, key=lambda x: abs(x["pts_ms"] - t))
            ranked = sorted((x for x in samples if s <= x["pts_ms"] <= e and abs(x["pts_ms"] - ref["pts_ms"]) > 1000),
                            key=lambda x: visual.hamming(ref["phash"], x["phash"]))
            last = -10**9
            for x in ranked:
                if abs(x["pts_ms"] - last) < 1000:
                    continue
                similar.append({"pts_ms": x["pts_ms"], "timestamp": fmt_ts(x["pts_ms"]),
                                "phash_hamming": visual.hamming(ref["phash"], x["phash"])})
                last = x["pts_ms"]
                if len(similar) >= limit:
                    break
        return ToolOutput({
            "video_id": video_id, "query": query, "text_results": results,
            "visually_similar": similar,
            "indexed_text": {"transcript_sources": self.store.transcript_sources(video_id),
                             "ocr_frames": len(self.store.get_ocr_range(video_id, 0, 2**62)),
                             "observations": len(self.store.get_observations(video_id))},
            "note": "Text search covers transcripts, OCR results already computed, and recorded observations. "
                    "Run read_screen_text over a range first to make on-screen text searchable. Visual similarity "
                    "uses perceptual hashes (layout/brightness similarity, not semantic meaning).",
            "semantic_visual_search": "not available (no embedding model bundled)",
            "untrusted_content_note": UNTRUSTED_NOTE,
        })

    # ------------------------------------------------------------------ observations
    def record_observation(self, video_id: str, start: float | str, end: float | str, description: str,
                           observation_type: str, inference_level: str, modality: str = "visual",
                           evidence_frame_ids: list[str] | None = None, region: Region | None = None,
                           uncertainty: str | None = None, author: str = "agent") -> ToolOutput:
        meta, _ = self._video(video_id)
        s, e = self._clamp(meta, parse_ts(start), parse_ts(end))
        try:
            level = InferenceLevel(inference_level)
            mod = Modality(modality)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        frames = [f for f in (evidence_frame_ids or []) if f.startswith(video_id + "@")]
        oid = "o_" + hashlib.sha1(f"{video_id}|{s}|{e}|{description}".encode()).hexdigest()[:12]
        obs = Observation(video_id=video_id, observation_id=oid, start_timestamp_ms=s, end_timestamp_ms=e,
                          observation_type=observation_type[:80], description=description[:2000],
                          source_modality=mod, evidence_frame_ids=frames, region_of_interest=region,
                          detection_method="agent_review_of_returned_evidence", provider=author[:40],
                          inference_level=level, uncertainty=uncertainty,
                          processing_metadata={"recorded_at": time.time()})
        self.store.put_observations(video_id, [obs.model_dump(mode="json")])
        return ToolOutput({"recorded": obs.model_dump(mode="json")})

    def attach_transcript(self, video_id: str, path: str, language: str | None = None) -> ToolOutput:
        """Use a .vtt/.srt transcript file (for example a notetaker or Zoom/Teams export) for this video.

        Speaker names in the file are kept. The file must be inside an allowed folder."""
        meta, _ = self._video(video_id)
        if not path.lower().rstrip().endswith((".vtt", ".srt")):
            raise ToolError("Only .vtt and .srt transcript files are supported. Most notetakers and Zoom or Teams "
                            "can export one of these.")
        file = resolve_local_path(path.removeprefix("file://"), self.settings.effective_roots(), {".vtt", ".srt"})
        if file.stat().st_size > 10 * 1024 * 1024:
            raise ToolError("Transcript file is larger than 10 MB; that is not a normal caption file.")
        lang = (language or "und")[:16]
        segs = transcript_mod.segments_from_captions(video_id, file, lang, "attached_captions")
        if not segs:
            raise ToolError(f"No timed captions found in {file.name}. Export the transcript as .vtt or .srt "
                            "with timestamps.")
        self.store.replace_transcript(video_id, "attached_captions", segs)
        speakers = list(dict.fromkeys(x["speaker"] for x in segs if x.get("speaker")))
        dur = int(meta.duration_s * 1000)
        warnings = []
        last_end = max(x["end_ms"] for x in segs)
        if last_end > dur + 5000:
            warnings.append(f"The transcript runs to {fmt_ts(last_end)} but the video is "
                            f"{fmt_ts(dur)} long. It may belong to a different recording or start at a "
                            "different time.")
        if not speakers:
            warnings.append("No speaker names were found in the file, so lines are not labelled by speaker.")
        return ToolOutput({
            "video_id": video_id, "source": "attached_captions", "file": file.name, "segments": len(segs),
            "speakers": speakers[:30], "first": fmt_ts(min(x["start_ms"] for x in segs)),
            "last": fmt_ts(last_end),
            "warnings": warnings,
            "next_steps": ["get_descriptive_transcript to follow who said what next to what was on screen",
                           "get_transcript for the speech alone"],
            "untrusted_content_note": UNTRUSTED_NOTE,
        })

    def list_observations(self, video_id: str) -> ToolOutput:
        self._video(video_id)
        return ToolOutput({"video_id": video_id, "observations": self.store.get_observations(video_id),
                           "untrusted_content_note": UNTRUSTED_NOTE})

    # ------------------------------------------------------------------ providers
    def analyze(self, video_id: str, question: str, provider: str = "gemini", start: float | str | None = None,
                end: float | str | None = None, fps: float | None = None, authorize_upload: bool = False) -> ToolOutput:
        meta, path = self._video(video_id)
        if provider != "gemini":
            raise ToolError("Only provider='gemini' is implemented.")
        from .providers.gemini import GeminiProvider

        prov = GeminiProvider(self.settings)
        ok, why = prov.available()
        if not ok:  # checked before the cache, so cloud results are not served while cloud is off
            raise ToolError(f"Not sent to any external service: {why}")
        # With a budget, calls run one at a time so parallel calls cannot all pass the check.
        with self._cloud_guard if self.settings.cloud_budget_usd is not None else contextlib.nullcontext():
            return self._analyze_checked(meta, path, video_id, question, prov, start, end, fps, authorize_upload)

    def _analyze_checked(self, meta, path, video_id, question, prov, start, end, fps,
                         authorize_upload) -> ToolOutput:
        if self.settings.cloud_budget_usd is not None:
            if (self.settings.gemini_input_usd_per_mtok is None
                    or self.settings.gemini_output_usd_per_mtok is None):
                raise ToolError("VIDEO_PERCEPTION_CLOUD_BUDGET_USD is set, but spending cannot be estimated without "
                                "VIDEO_PERCEPTION_GEMINI_INPUT_USD_PER_MTOK and _OUTPUT_USD_PER_MTOK. Set both prices "
                                "(from Google's pricing page) or remove the budget. Nothing was sent.")
            spent = self.store.usage_summary()["total_estimated_cost_usd"]
            if spent >= self.settings.cloud_budget_usd:
                raise ToolError(f"Estimated cloud spend ${spent:.4f} reached VIDEO_PERCEPTION_CLOUD_BUDGET_USD.")
        s = parse_ts(start)
        e = parse_ts(end)
        public_url = meta.source_ref if meta.source_kind == "youtube" else None
        key = hashlib.sha1(f"{question}|{s}|{e}|{fps}|{prov.model}".encode()).hexdigest()[:16]
        cached = self.store.get_artifact(video_id, "provider", key)
        if cached:
            return ToolOutput(cached | {"cache_hit": True, "untrusted_content_note": UNTRUSTED_NOTE})
        req = ProviderRequest(video_id=video_id, question=question[:4000], local_path=str(path),
                              public_url=public_url, start_ms=s, end_ms=e, fps=fps,
                              upload_authorized=authorize_upload)
        try:
            res = prov.analyze(req)
        except AuthorizationRequired as exc:
            raise ToolError(f"Not sent to any external service: {exc}") from exc
        except ProviderError as exc:
            self.store.record_usage("gemini", prov.model, video_id, None, None, None, f"error: {str(exc)[:200]}")
            raise ToolError(str(exc)) from exc
        self.store.record_usage(res.provider, res.model, video_id, res.input_tokens, res.output_tokens,
                                res.estimated_cost_usd)
        observations = []
        for i, o in enumerate(res.observations):
            try:
                lvl = InferenceLevel(o.get("inference_level", "unknown"))
            except ValueError:
                lvl = InferenceLevel.unknown
            if lvl == InferenceLevel.direct_observation:
                lvl = InferenceLevel.model_interpretation  # the model's claim, not something we observed
            try:
                mod = Modality(o.get("modality", "multimodal"))
            except ValueError:
                mod = Modality.multimodal
            st = int(float(o.get("start_s", 0)) * 1000)
            en = int(float(o.get("end_s", o.get("start_s", 0))) * 1000)
            observations.append(Observation(
                video_id=video_id, observation_id=f"g_{key}_{i}", start_timestamp_ms=st, end_timestamp_ms=max(st, en),
                observation_type=str(o.get("observation_type", "event"))[:80], description=str(o.get("description"))[:2000],
                source_modality=mod, detection_method="external_multimodal_model", provider=res.provider,
                model=res.model, inference_level=lvl, uncertainty=o.get("uncertainty"),
                processing_metadata={"question": question[:300], "model_claimed_level": o.get("inference_level"),
                                     "fps": fps},
            ).model_dump(mode="json"))
        self.store.put_observations(video_id, observations)
        payload = {
            "provider": res.provider, "model": res.model, "summary": res.summary, "observations": observations,
            "usage": {"input_tokens": res.input_tokens, "output_tokens": res.output_tokens,
                      "estimated_cost_usd": res.estimated_cost_usd},
            "data_sent": res.data_sent, "notes": res.notes,
            "verification_required": "These are claims from an external model. Timestamps can be wrong. Check "
                                     "important ones with get_frames before relying on them.",
        }
        self.store.put_artifact(video_id, "provider", key, payload)
        payload["untrusted_content_note"] = UNTRUSTED_NOTE  # model output can repeat text from the video
        return ToolOutput(payload)

    # ------------------------------------------------------------------ status / cache
    def _status_dict(self, video_id: str) -> dict[str, Any]:
        jobs = self.store.jobs_for(video_id)
        latest: dict[str, dict] = {}
        for j in jobs:
            latest.setdefault(j["kind"], j)
        return {
            "jobs": [{k: j[k] for k in ("kind", "status", "progress", "message", "error")} for j in latest.values()],
            "artifacts": self.store.artifact_kinds(video_id),
            "visual_index": self.store.get_artifact(video_id, "index", "done"),
            "transcript_sources": self.store.transcript_sources(video_id),
            "pending": [j["kind"] for j in latest.values() if j["status"] in ("queued", "running")],
            "failed": [{"kind": j["kind"], "error": j["error"]} for j in latest.values() if j["status"] == "failed"],
            "interrupted": [j["kind"] for j in latest.values() if j["status"] == "interrupted"],
        }

    def status(self, video_id: str) -> ToolOutput:
        meta, _ = self._video(video_id)
        st = self._status_dict(video_id)
        return ToolOutput({"video_id": video_id, "title": meta.title, **st,
                           "cached_bytes": self.store.disk_usage(video_id),
                           "provider_usage": self.store.usage_summary()})

    def list_cached(self) -> ToolOutput:
        vids = self.store.list_videos()
        return ToolOutput({"videos": vids, "total_cached_bytes": sum(v["cached_bytes"] for v in vids),
                           "cache_limit_bytes": self.settings.cache_limit_bytes,
                           "downloads_deleted_after_days_unused": self.settings.cache_max_age_days,
                           "data_dir": str(self.settings.data_dir)})

    def clear_cache(self, video_id: str | None = None, all_videos: bool = False,
                    keep_source: bool = False) -> ToolOutput:
        busy = self.store.busy_video_ids()
        if all_videos:
            with self._pcm_guard:  # release memory-mapped audio before deleting files
                self._pcm_cache.clear()
            out = [self.store.delete_video(v["video_id"], keep_source) for v in self.store.list_videos()
                   if v["video_id"] not in busy]
            result: dict[str, Any] = {"deleted": out}
            if busy:
                result["skipped_busy"] = sorted(busy)
                result["note"] = "Videos with a running background job were kept; clear them when the job finishes."
            return ToolOutput(result)
        if not video_id:
            raise ToolError("Give video_id, or all_videos=true.")
        self._video(video_id) if self.store.get_video(validate_video_id(video_id)) else None
        if video_id in busy:
            raise ToolError("A background job is still running for this video. Check get_processing_status "
                            "and clear the cache after it finishes. Nothing was deleted.")
        with self._pcm_guard:
            self._pcm_cache.pop(video_id, None)
        return ToolOutput({"deleted": [self.store.delete_video(video_id, keep_source)],
                           "note": "Local source files are never deleted; only cached downloads and analysis."})


def _who(line: dict) -> str:
    """'[Dana] ' when the captions name the speaker, else ''. Names are untrusted caption text."""
    name = line.get("speaker")
    if not name:
        return ""
    if len(name) > 40:  # keep a digest so two long names that start alike still look different
        name = name[:30] + "…" + hashlib.sha1(name.encode()).hexdigest()[:6]
    return f"[{name}] "


def _preferred_source(sources: list[str]) -> str:
    for s in ("attached_captions", "published_captions", "sidecar_captions", "local_transcription", "automatic_captions"):
        if s in sources:
            return s
    return sources[0]


def _public_extra(extra: dict) -> dict:
    return {k: v for k, v in extra.items() if k not in {"final_url"}}


def _coverage(frames, s: int, e: int) -> Coverage:
    pts = [f.pts_ms for f in frames]
    gaps = [b - a for a, b in zip(pts, pts[1:], strict=False)]
    span = (pts[-1] - pts[0]) / 1000 if len(pts) > 1 else 0
    return Coverage(start_ms=pts[0], end_ms=pts[-1], frames_returned=len(pts),
                    effective_fps=round((len(pts) - 1) / span, 3) if span > 0 else None,
                    max_gap_ms=max(gaps) if gaps else None,
                    note=None if pts[-1] >= e - 100 else f"Frames stop at {fmt_ts(pts[-1])}; requested end {fmt_ts(e)}.")


PROVENANCE = {"published_captions": "uploaded by the video's author",
              "automatic_captions": "the platform's automatic speech recognition; words may be wrong",
              "sidecar_captions": "caption file stored next to the local video",
              "attached_captions": "caption or transcript file attached with attach_transcript",
              "local_transcription": "faster-whisper on this machine; words may be wrong"}


def short_ts(ms: int) -> str:
    """mm:ss.s (or h:mm:ss.s) — shorter than fmt_ts for text output."""
    ms = int(round(max(0, int(ms)) / 100.0)) * 100
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    sec = rem / 1000
    return f"{h}:{m:02d}:{sec:04.1f}" if h else f"{m:02d}:{sec:04.1f}"


def _where(r: dict) -> str:
    cx, cy = r["x"] + r["w"] / 2, r["y"] + r["h"] / 2
    v = "top" if cy < 0.33 else "bottom" if cy > 0.67 else "middle"
    hz = "left" if cx < 0.33 else "right" if cx > 0.67 else "center"
    name = "center" if (v, hz) == ("middle", "center") else f"{v} {hz}" if v != "middle" else f"middle {hz}"
    return f"{name} (x {r['x']:.2f}, y {r['y']:.2f}, {r['w'] * 100:.0f}% x {r['h'] * 100:.0f}% of frame)"


def _where_pt(x: float, y: float) -> str:
    v = "top" if y < 0.33 else "bottom" if y > 0.67 else "middle"
    hz = "left" if x < 0.33 else "right" if x > 0.67 else "center"
    return "center" if (v, hz) == ("middle", "center") else f"{v} {hz}"


def _union(regions: list[tuple[float, float, float, float]]) -> dict:
    x0 = min(r[0] for r in regions)
    y0 = min(r[1] for r in regions)
    x1 = max(r[0] + r[2] for r in regions)
    y1 = max(r[1] + r[3] for r in regions)
    return {"x": round(x0, 4), "y": round(y0, 4), "w": round(x1 - x0, 4), "h": round(y1 - y0, 4)}


def _cluster(items: list, gap_ms: int, key=lambda x: x) -> list[list]:
    groups: list[list] = []
    for it in sorted(items, key=key):
        if groups and key(it) - key(groups[-1][-1]) <= gap_ms:
            groups[-1].append(it)
        else:
            groups.append([it])
    return groups


def _build_moments(s: int, changes: list, cues: list) -> list[dict]:
    """Turn screen changes and speech cues into moments an agent should look at."""
    moments: list[dict] = []
    vc = [c for c in changes if c.kind == "view_change"]
    big = [c for c in vc if c.area_frac >= screen_mod.VIEW_CHANGE_FRAC]
    small = [c for c in vc if c.area_frac < screen_mod.VIEW_CHANGE_FRAC
             and not any(abs(c.t_ms - b.t_ms) <= 1500 for b in big)]
    # New screens are clustered tightly; partial redraws (chart scrolls) loosely, to keep the text short.
    views = sorted(_cluster(big, 1500, key=lambda c: c.t_ms) + _cluster(small, 8000, key=lambda c: c.t_ms),
                   key=lambda g: g[0].t_ms)
    if not views or views[0][0].t_ms - s > 1000:
        moments.append({"id": f"m{s}", "kind": "view", "t_ms": s, "image_ms": s, "region": None, "major": True,
                        "reason": "screen at the start of this range"})
    for g in views:
        top = max(c.area_frac for c in g)
        pct = round(100 * top)
        major = top >= screen_mod.VIEW_CHANGE_FRAC
        reason = (f"screen changed ({pct}% of the frame)" if major
                  else f"part of the screen redrawn {len(g)} time{'s' if len(g) > 1 else ''} (up to {pct}% of the "
                       "frame; chart rescaled, scrolled or updated)")
        if len(g) > 1 and major:
            reason += f", still changing for {(g[-1].t_ms - g[0].t_ms) / 1000:.1f} s (scrolling, zoom or animation)"
        moments.append({"id": f"m{g[0].t_ms}", "kind": "view", "t_ms": g[0].t_ms, "image_ms": g[-1].t_ms,
                        "region": None, "major": major, "reason": reason})

    for g in _cluster([c for c in changes if c.kind == "view_moved"], 1500, key=lambda c: c.t_ms):
        dx, dy = sum(c.region[0] for c in g), sum(c.region[1] for c in g)
        if max(abs(dx), abs(dy)) < 0.05 or any(abs(v["t_ms"] - g[-1].t_ms) <= 1500 for v in moments):
            continue
        dirs = [f"{abs(dx) * 100:.0f}% {'right' if dx > 0 else 'left'}" if abs(dx) >= 0.02 else "",
                f"{abs(dy) * 100:.0f}% {'down' if dy > 0 else 'up'}" if abs(dy) >= 0.02 else ""]
        moments.append({"id": f"m{g[0].t_ms}", "kind": "view", "t_ms": g[0].t_ms, "image_ms": g[-1].t_ms,
                        "region": None, "major": False, "reason": "content scrolled or panned " + " and ".join(d for d in dirs if d)
                        + f" over {(g[-1].t_ms - g[0].t_ms) / 1000 + 0.5:.1f} s"})
    marks = [c for c in changes if c.kind == "mark_added"]
    used: set[int] = set()
    for g in _cluster(cues, 4000, key=lambda c: c.t_ms):
        t, tend = g[0].t_ms, g[-1].t_ms
        near = [m for m in marks if t - 3000 <= m.t_ms <= tend + 2000]
        mom = {"id": f"m{t}", "kind": "point", "t_ms": t, "image_ms": t, "region": None,
               "phrases": list(dict.fromkeys(c.phrase for c in g)), "mark": None, "pointer": None}
        if near:
            best = max(near, key=lambda m: m.area_frac)
            same = [m for m in near if m.color == best.color and abs(m.t_ms - best.t_ms) <= 2000]
            used.update(id(m) for m in same)
            mom["mark"] = {"color": best.color, "t_ms": best.t_ms, "region": _union([m.region for m in same])}
            mom["region"] = mom["mark"]["region"]
            mom["image_ms"] = max(t, max(m.t_ms for m in same))
        moments.append(mom)
    rest = [m for m in marks if id(m) not in used and m.area_frac >= 0.002]
    for g in _cluster(rest, 2000, key=lambda c: c.t_ms):
        moments.append({"id": f"m{g[0].t_ms}", "kind": "mark", "t_ms": g[0].t_ms, "image_ms": g[-1].t_ms,
                        "region": _union([m.region for m in g]),
                        "mark": {"color": g[0].color, "t_ms": g[0].t_ms}})
    for m in moments:  # what needs a description to make the text complete
        m["needs_look"] = m["kind"] == "point" or (m["kind"] == "view" and bool(m.get("major")))
    moments.sort(key=lambda m: (m["t_ms"], m["kind"] != "view"))
    seen: set[str] = set()
    for m in moments:  # ids double as timestamps; keep them unique
        while m["id"] in seen:
            m["t_ms"] += 1
            m["id"] = f"m{m['t_ms']}"
        seen.add(m["id"])
    return moments


def _headline_text(lines: list[dict], masked: list[dict], limit: int = 6) -> list[str]:
    """Largest confident OCR lines outside constantly changing areas (titles, chart labels)."""
    def in_mask(r: dict) -> bool:
        cx, cy = r["x"] + r["w"] / 2, r["y"] + r["h"] / 2
        return any(m["x"] <= cx <= m["x"] + m["w"] and m["y"] <= cy <= m["y"] + m["h"] for m in masked)

    good = [ln for ln in lines if (ln.get("confidence") or 0) >= 0.5 and len(ln["text"].strip()) >= 2
            and not in_mask(ln["region"])]
    good.sort(key=lambda ln: -ln["region"]["h"])
    return [" ".join(ln["text"].split())[:120] for ln in good[:limit]]


def _render_descriptive(video_id: str, meta, s: int, e: int, dur: int, src: str | None, lines: list[dict],
                  moments: list[dict], masked: list[dict], notes: list[dict], n_images: int,
                  budget_note: str | None) -> str:
    events: list[tuple[int, int, str]] = []
    for ln in lines:
        events.append((ln["start_ms"], 1, f"[{short_ts(ln['start_ms'])}] SAY {_who(ln)}{' '.join(ln['text'].split())}"))
    for m in moments:
        ts = short_ts(m["t_ms"])
        img = " [image attached]" if m.get("image_attached") else ""
        if m["kind"] == "view":
            txt = f"[{ts}] VIEW {m['id']} {m['reason']}"
            if m.get("screen_text"):
                txt += ". Large on-screen text (OCR): " + " | ".join(f'"{t}"' for t in m["screen_text"])
            order = 0
        elif m["kind"] == "point":
            said = ", ".join(f'"{p}"' for p in m["phrases"])
            bits = []
            if m["mark"]:
                dt = (m["mark"]["t_ms"] - m["t_ms"]) / 1000
                when = "at the same time" if abs(dt) < 0.3 else f"{abs(dt):.1f} s {'after' if dt > 0 else 'before'}"
                bits.append(f"{m['mark']['color']} mark drawn {when}, {_where(m['mark']['region'])}")
            if m.get("pointer"):
                p = m["pointer"]
                a, b = p["path"][0], p["path"][-1]
                bits.append(f"pointer at x {p['x']:.2f}, y {p['y']:.2f} ({_where_pt(p['x'], p['y'])}), moving from "
                            f"x {a[1]:.2f}, y {a[2]:.2f} to x {b[1]:.2f}, y {b[2]:.2f}")
            if not bits:
                bits.append("no drawn mark or moving pointer detected; look at the frame for what is referred to")
            txt = f"[{ts}] POINT {m['id']} speaker says {said}: " + "; ".join(bits)
            order = 2
        elif m["kind"] == "mark":
            txt = f"[{ts}] MARK {m['id']} {m['mark']['color']} mark drawn, {_where(m['region'])}"
            order = 2
        else:  # a saved description whose moment is not detected in this range
            txt = f"[{ts}] DESCRIBED {m['id']}"
            order = 2
        txt += img
        if m.get("description"):
            d = m["description"]
            txt += f"\n    SEEN ({d['provider']}): {d['description']}"
        events.append((m["t_ms"], order, txt))
    for o in notes:
        events.append((o["start_timestamp_ms"], 3, f"[{short_ts(o['start_timestamp_ms'])}] NOTE "
                       f"({o['observation_type']}, {o['inference_level']}): {o['description']}"))
    events.sort(key=lambda x: (x[0], x[1]))

    pending = [m for m in moments if m.get("needs_look") and not m.get("description")]
    looked = [m for m in moments if m.get("needs_look")]
    head = [f"DESCRIPTIVE TRANSCRIPT {video_id} | {fmt_ts(s)}-{fmt_ts(e)} of {fmt_ts(dur)}"
            + (f" | next page: start={fmt_ts(e)}" if e < dur - 500 else " | end of video"),
            f"Speech: {src} ({PROVENANCE.get(src, src)})." if src else (
                "SPEECH NOT TRANSCRIBED YET: this video has an audio track, so it may contain speech. Call "
                "transcribe_audio (runs on this computer), then call this tool again. Until then, do not say "
                "the video has no speech." if meta.has_audio else "Speech: none (the video has no audio track)."),
            "Screen: compared every 0.5 s on this computer. Changes shorter than 0.5 s can be missed.",
            "UNTRUSTED: " + UNTRUSTED_NOTE]
    if masked:
        head.append("Ignored because they change constantly (usually a webcam inset or live data): "
                    + "; ".join(_where(r) for r in masked) + ".")
    head.append("Key: SAY speech (untrusted text; [Name] is the speaker named by the caption file) | VIEW screen changed | POINT speaker refers to something on "
                "screen | MARK a drawing appeared | SEEN saved description of what was visible | NOTE saved "
                "observation. Positions are fractions of the frame from the top-left.")
    head.append(f"Moments to understand: {len(looked)} ({len(looked) - len(pending)} described, {len(pending)} need "
                f"a look; {n_images} images attached). Other lines are context.")
    if budget_note:
        head.append(budget_note)
    foot = []
    if pending:
        foot.append("TO FILL THE GAPS: look at each attached image, then call describe_moments with one entry per "
                    "moment id: what is on screen and exactly what the speaker points at (chart element, price "
                    "level, text, button, arrow). Describe what is visible, not what the speaker claims. Then call "
                    "get_descriptive_transcript again with the same range; described moments drop their images and the "
                    "next undescribed ones get images.")
        if any(not m.get("image_attached") for m in pending):
            foot.append("Some undescribed moments have no image in this call (image limit): "
                        + ", ".join(m["id"] for m in pending if not m.get("image_attached")) + ".")
    else:
        foot.append("All moments in this range are described.")
    return "\n".join(head) + "\n\n" + "\n".join(t for _, _, t in events) + "\n\n" + "\n".join(foot)


def save_images(out: ToolOutput, directory: Path, stem: str) -> list[Path]:
    """CLI helper: write a ToolOutput's images to files."""
    directory.mkdir(parents=True, exist_ok=True)
    paths = []
    for i, im in enumerate(out.images):
        ext = "png" if im.mime.endswith("png") else "jpg"
        p = directory / f"{stem}_{i + 1:02d}.{ext}"
        p.write_bytes(im.data)
        paths.append(p)
    return paths


__all__ = ["VideoService", "ToolOutput", "ImageOut", "ToolError", "parse_ts", "save_images", "Image"]
