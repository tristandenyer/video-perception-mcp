"""External (or local) video-understanding model providers.

A provider receives a question and a video reference and returns structured,
timestamped observations. Core perception never depends on a provider.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


class ProviderError(RuntimeError):
    pass


class AuthorizationRequired(ProviderError):
    """Raised when sending data to an external service has not been explicitly authorized."""


@dataclass
class ProviderRequest:
    video_id: str
    question: str
    local_path: str | None
    public_url: str | None  # e.g. a public YouTube URL the provider can fetch itself
    start_ms: int | None = None
    end_ms: int | None = None
    fps: float | None = None
    upload_authorized: bool = False


@dataclass
class ProviderResult:
    provider: str
    model: str
    observations: list[dict[str, Any]]
    summary: str | None
    raw_text: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    estimated_cost_usd: float | None = None
    data_sent: str = ""  # human-readable statement of what left the machine
    notes: list[str] = field(default_factory=list)


class VideoProvider(Protocol):
    name: str
    is_external: bool

    def available(self) -> tuple[bool, str]: ...

    def analyze(self, req: ProviderRequest) -> ProviderResult: ...


OBSERVATION_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "observations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "start_s": {"type": "number"},
                    "end_s": {"type": "number"},
                    "observation_type": {"type": "string"},
                    "description": {"type": "string"},
                    "modality": {"type": "string", "enum": ["visual", "audio", "speech", "text_overlay", "multimodal"]},
                    "inference_level": {"type": "string",
                                        "enum": ["direct_observation", "inference", "hypothesis", "unknown"]},
                    "uncertainty": {"type": "string"},
                },
                "required": ["start_s", "end_s", "description", "modality", "inference_level"],
            },
        },
    },
    "required": ["observations"],
}
