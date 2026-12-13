"""Local video files. Files are read in place, never copied."""

from __future__ import annotations

from pathlib import Path

from ..config import Settings
from ..security import resolve_local_path
from . import ResolvedSource, content_hash

SIDE_CAR_EXT = (".vtt", ".srt")


class LocalFileAdapter:
    name = "local_file"

    def matches(self, source: str) -> bool:
        return not source.lower().startswith(("http://", "https://"))

    def stable_id(self, source: str) -> str | None:
        return None

    def resolve(self, source: str, settings: Settings, video_dir_for) -> ResolvedSource:
        path = resolve_local_path(source.removeprefix("file://"), settings.effective_roots())
        video_id = content_hash(path, "v_")
        captions = []
        # Sidecar captions: movie.vtt, movie.en.vtt, movie.srt next to the file.
        for cand in sorted(path.parent.glob(path.stem + "*")):
            if cand.suffix.lower() in SIDE_CAR_EXT and cand.is_file():
                middle = cand.name[len(path.stem):-len(cand.suffix)].strip(".")
                captions.append((cand, middle or "und", "sidecar_captions"))
        return ResolvedSource(video_id=video_id, kind=self.name, ref=path.name, path=path, owns_file=False,
                              title=path.stem, caption_files=captions)


def is_probably_local(source: str) -> bool:
    return Path(source).expanduser().exists()
