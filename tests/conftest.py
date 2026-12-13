from __future__ import annotations

import json
from pathlib import Path

import pytest

from video_perception_mcp.config import load_settings
from video_perception_mcp.engine import VideoService
from video_perception_mcp.synth import make_all


@pytest.fixture(scope="session")
def media_dir(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("media")
    make_all(d)
    return d


@pytest.fixture(scope="session")
def truth(media_dir) -> dict:
    return {p.name.removesuffix(".truth.json"): json.loads(p.read_text()) for p in media_dir.glob("*.truth.json")}


@pytest.fixture(scope="session")
def settings(tmp_path_factory, media_dir):
    data = tmp_path_factory.mktemp("data")
    return load_settings(data_dir=data, allowed_roots=[media_dir.resolve()])


@pytest.fixture(scope="session")
def svc(settings):
    s = VideoService(settings)
    yield s
    s.executor.shutdown(wait=True)


@pytest.fixture(scope="session")
def vid(svc, media_dir):
    """Map synthetic video name -> video_id (ingested once per session)."""
    cache: dict[str, str] = {}

    def get(name: str) -> str:
        if name not in cache:
            cache[name] = svc.inspect(str(media_dir / f"{name}.mp4")).payload["video_id"]
        return cache[name]

    return get
