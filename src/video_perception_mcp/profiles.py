"""Inspection profiles: named parameter sets so agents need not tune every knob.

Custom profiles: put a JSON object in ``<data_dir>/profiles.json`` mapping a name to
any subset of :class:`Profile` fields; ``"base": "<profile>"`` inherits from another.
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, Field


class Profile(BaseModel):
    name: str
    description: str
    focus: list[str] = Field(default_factory=list)
    segment_fps: float | None = Field(2.0, description="Frame rate inspect_segment samples at. None = native.")
    max_segment_frames: int = 16
    frame_width: int = 768
    image_format: str = "jpeg"  # jpeg | png
    motion_fps: float | None = 10.0
    motion_width: int = 320
    ocr: bool = False
    ocr_upscale: float = 1.0
    include_audio_events: bool = True
    include_motion: bool = True
    include_transcript: bool = True
    contact_sheet_selection: str = "adaptive"
    minimal_transforms: bool = False


BUILTIN: dict[str, Profile] = {
    p.name: p
    for p in [
        Profile(name="general", description="Balanced inspection for ordinary video.",
                focus=["scene content", "actions", "speech"]),
        Profile(name="lecture", description="Speech, slides, diagrams, whiteboards and slide transitions.",
                focus=["speech", "slides", "diagrams", "on-screen text", "slide transitions"],
                segment_fps=0.5, max_segment_frames=10, frame_width=1280, motion_fps=2.0, ocr=True,
                contact_sheet_selection="scenes"),
        Profile(name="software_tutorial", description="UI changes, cursor, menus, code, terminal output, small text.",
                focus=["interface changes", "cursor movement", "menu selections", "code", "terminal output"],
                segment_fps=2.0, max_segment_frames=16, frame_width=1600, image_format="png", motion_fps=5.0,
                ocr=True, ocr_upscale=2.0, contact_sheet_selection="scenes"),
        Profile(name="physical_motion", description="Trajectories, rotation, collisions, deformation, cause and effect.",
                focus=["trajectories", "rotation", "acceleration", "collisions", "deformation",
                       "environmental reactions", "cause and effect"],
                segment_fps=15.0, max_segment_frames=24, frame_width=640, motion_fps=None,
                contact_sheet_selection="motion"),
        Profile(name="gameplay", description="Camera, player interaction, movement, physics, VFX, HUD/interface.",
                focus=["camera perspective", "player interaction", "movement mechanics", "physics", "animation",
                       "visual effects", "HUD", "feedback loops"],
                segment_fps=5.0, max_segment_frames=20, frame_width=960, motion_fps=15.0, ocr=True,
                contact_sheet_selection="motion"),
        Profile(name="visual_design", description="Composition, color, materials, lighting, typography, transitions.",
                focus=["composition", "colors", "materials", "lighting", "spatial relationships", "typography"],
                segment_fps=1.0, max_segment_frames=12, frame_width=1600, image_format="png", motion_fps=5.0,
                ocr=True, contact_sheet_selection="scenes"),
        Profile(name="forensic", description="Original frames, native frame rate, exact timestamps, no resizing.",
                focus=["original frame fidelity", "exact timestamps", "evidence preservation", "uncertainty"],
                segment_fps=None, max_segment_frames=30, frame_width=0, image_format="png", motion_fps=None,
                motion_width=480, ocr=True, minimal_transforms=True, contact_sheet_selection="uniform"),
    ]
}


def load_profiles(data_dir: Path) -> dict[str, Profile]:
    profiles = dict(BUILTIN)
    custom = data_dir / "profiles.json"
    if custom.exists():
        raw = json.loads(custom.read_text())
        for name, fields in raw.items():
            base = profiles.get(fields.pop("base", "general"), BUILTIN["general"])
            profiles[name] = base.model_copy(update={**fields, "name": name})
    return profiles
