"""Typed data models shared by the pipeline, the store and the MCP tools.

Every result that describes the video carries provenance: how it was produced
(``detection_method``) and what kind of claim it is (``inference_level``).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class InferenceLevel(StrEnum):
    """What kind of claim a piece of information is."""

    direct_observation = "direct_observation"  # actual pixels / samples returned to the agent
    computed_measurement = "computed_measurement"  # deterministic algorithm output (diffs, flow, RMS)
    model_interpretation = "model_interpretation"  # ML model output (OCR, ASR, detectors, LLMs)
    inference = "inference"  # reasoning over evidence
    hypothesis = "hypothesis"  # plausible but unconfirmed
    unknown = "unknown"


class Modality(StrEnum):
    visual = "visual"
    audio = "audio"
    speech = "speech"
    text_overlay = "text_overlay"
    metadata = "metadata"
    multimodal = "multimodal"


class Region(BaseModel):
    """Region in normalized coordinates (0..1), origin at the top-left of the frame."""

    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    w: float = Field(gt=0, le=1)
    h: float = Field(gt=0, le=1)

    def to_pixels(self, width: int, height: int) -> tuple[int, int, int, int]:
        x0 = int(round(self.x * width))
        y0 = int(round(self.y * height))
        x1 = min(width, max(x0 + 1, int(round((self.x + self.w) * width))))
        y1 = min(height, max(y0 + 1, int(round((self.y + self.h) * height))))
        return x0, y0, x1, y1


class StreamInfo(BaseModel):
    index: int
    kind: str
    codec: str | None = None
    language: str | None = None
    channels: int | None = None
    sample_rate: int | None = None


class VideoMetadata(BaseModel):
    video_id: str
    source_kind: str
    source_ref: str = Field(description="URL or file name. Local absolute paths are not exposed.")
    title: str | None = None
    duration_s: float
    width: int
    height: int
    fps: float | None = Field(None, description="Average frame rate reported by the container.")
    frame_count: int | None = Field(None, description="Reported or estimated number of frames.")
    video_codec: str | None = None
    pixel_format: str | None = None
    rotation: int = 0
    has_audio: bool
    audio_streams: list[StreamInfo] = Field(default_factory=list)
    subtitle_streams: list[StreamInfo] = Field(default_factory=list)
    caption_tracks: list[str] = Field(default_factory=list, description="Caption files fetched with the source.")
    file_size_bytes: int | None = None
    container: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


class FrameRef(BaseModel):
    """An actual decoded frame. ``frame_id`` is ``<video_id>@<pts_ms>`` and is stable."""

    frame_id: str
    requested_ms: int | None = None
    pts_ms: int = Field(description="Presentation timestamp of the decoded source frame.")
    width: int
    height: int
    crop: Region | None = None
    scaled: bool = False


class Scene(BaseModel):
    index: int
    start_ms: int
    end_ms: int
    duration_ms: int
    keyframe_ms: int
    cut_score: float | None = Field(None, description="Histogram distance at the cut (0..1). Higher = sharper cut.")
    cut_refined: bool = Field(False, description="Boundary located at frame precision by dense decoding.")
    kind: str = Field("cut", description="'cut' or 'start'.")


class MotionInterval(BaseModel):
    kind: str = Field("object_motion", description="object_motion (camera-compensated) | camera_motion")
    start_ms: int
    end_ms: int
    peak_ms: int
    mean_intensity: float = Field(description="object_motion: mean fraction of pixels moving relative to the "
                                  "scene; camera_motion: mean fraction of pixels that changed.")
    peak_intensity: float
    mean_flow_px: float | None = Field(None, description="Mean optical-flow magnitude, pixels at analysis width.")
    region: Region | None = Field(None, description="Union of changed regions.")
    camera_motion: str | None = Field(None, description="static | pan | tilt | zoom | rotate | shake | mixed")
    camera_translation_px: tuple[float, float] | None = None
    analysis_fps: float
    analysis_width: int


class AudioEvent(BaseModel):
    start_ms: int
    end_ms: int
    kind: str = Field(description="transient | loud_onset | volume_change | silence")
    peak_dbfs: float | None = None
    delta_db: float | None = None
    spectral_centroid_hz: float | None = None
    description: str
    inference_level: InferenceLevel = InferenceLevel.computed_measurement


class TranscriptSegment(BaseModel):
    segment_id: str
    start_ms: int
    end_ms: int
    text: str
    source: str = Field(description="published_captions | automatic_captions | local_transcription | embedded_subtitles")
    language: str | None = None
    model: str | None = None
    words: list[dict[str, Any]] | None = None
    avg_logprob: float | None = None
    untrusted: bool = True


class OCRLine(BaseModel):
    pts_ms: int
    text: str
    confidence: float | None
    region: Region
    engine: str


class Observation(BaseModel):
    """Standard evidence record. Confidence is ``None`` unless a method produced a real score."""

    video_id: str
    observation_id: str
    start_timestamp_ms: int
    end_timestamp_ms: int
    observation_type: str
    description: str
    source_modality: Modality
    evidence_frame_ids: list[str] = Field(default_factory=list)
    evidence_audio_intervals: list[tuple[int, int]] = Field(default_factory=list)
    evidence_transcript_ids: list[str] = Field(default_factory=list)
    region_of_interest: Region | None = None
    detection_method: str
    provider: str = "local"
    model: str | None = None
    confidence: float | None = None
    confidence_kind: str | None = Field(None, description="What the confidence number is, e.g. 'ncc_match_score'.")
    uncertainty: str | None = None
    inference_level: InferenceLevel
    processing_metadata: dict[str, Any] = Field(default_factory=dict)


class TrackPoint(BaseModel):
    pts_ms: int
    region: Region | None
    match_score: float | None
    status: str = Field(description="tracked | low_confidence | lost | reacquired")


class Coverage(BaseModel):
    """Which part of the video the returned evidence actually covers."""

    start_ms: int
    end_ms: int
    frames_returned: int
    effective_fps: float | None
    max_gap_ms: int | None
    note: str | None = None
