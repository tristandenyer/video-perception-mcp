"""Runtime configuration.

All settings come from environment variables prefixed with ``VIDEO_PERCEPTION_`` (or an
optional ``.env``-style file passed explicitly). Nothing here reaches the network.
"""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, Field


def _env(name: str, default: str | None = None) -> str | None:
    return os.environ.get(f"VIDEO_PERCEPTION_{name}", default)


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    return int(raw) if raw not in (None, "") else default


def _env_float(name: str, default: float) -> float:
    raw = _env(name)
    return float(raw) if raw not in (None, "") else default


def _env_days(name: str, default: float) -> float | None:
    """A number of days. ``off``, ``none``, ``never`` or 0 means no limit (None)."""
    raw = (_env(name) or "").strip().lower()
    if not raw:
        return default
    if raw in {"off", "none", "never", "no", "false"}:
        return None
    days = float(raw)
    return days if days > 0 else None


def _env_paths(name: str) -> list[Path]:
    raw = _env(name)
    if not raw:
        return []
    return [Path(p).expanduser().resolve() for p in raw.split(os.pathsep) if p.strip()]


DEFAULT_CACHE_MAX_AGE_DAYS = 7.0


class Settings(BaseModel):
    """Server settings. Construct with :func:`load_settings`."""

    data_dir: Path = Field(description="Where the SQLite index and media artifacts live.")
    allowed_roots: list[Path] = Field(
        default_factory=list,
        description="Local directories the server may read videos from. Empty list = only the "
        "user's home directory.",
    )
    allow_remote_sources: bool = Field(True, description="Allow http(s) and YouTube sources.")
    allow_private_network_urls: bool = Field(
        False, description="Allow URLs that resolve to private/loopback addresses (SSRF guard)."
    )
    max_download_bytes: int = Field(2 * 1024**3, description="Hard cap for a downloaded source.")
    max_video_duration_s: float = Field(4 * 3600, description="Reject longer sources.")
    youtube_max_height: int = Field(720, description="Highest video resolution yt-dlp may fetch.")
    network_timeout_s: float = Field(30.0)
    cache_limit_bytes: int = Field(20 * 1024**3, description="Evict least-recently-used videos above this.")
    cache_max_age_days: float | None = Field(
        DEFAULT_CACHE_MAX_AGE_DAYS, description="Delete downloaded videos not used for this many days. None = never.")
    cache_max_age_includes_local: bool = Field(
        False, description="Also delete saved analysis of local files by age. On when the user sets the age limit "
        "themselves. The local files are never deleted.")
    max_frames_per_call: int = Field(48)
    max_image_width: int = Field(1920, description="Largest width a frame may be returned at unless original=True.")
    default_frame_width: int = Field(768)
    max_response_image_bytes: int = Field(12 * 1024 * 1024, description="Total encoded image bytes per tool result.")
    jpeg_quality: int = Field(85)
    max_concurrent_jobs: int = Field(2)
    whisper_model: str = Field("small", description="faster-whisper model size or path.")
    whisper_device: str = Field("auto")
    whisper_compute_type: str = Field("int8")
    allow_cloud: bool = Field(False, description="Master switch for any external provider call.")
    gemini_model: str = Field("gemini-flash-latest")
    gemini_input_usd_per_mtok: float | None = Field(None, description="Optional price for cost estimates.")
    gemini_output_usd_per_mtok: float | None = Field(None)
    cloud_budget_usd: float | None = Field(None, description="Refuse provider calls once estimated spend exceeds this.")
    http_host: str = Field("127.0.0.1")
    http_port: int = Field(8765)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "index.sqlite3"

    @property
    def videos_dir(self) -> Path:
        return self.data_dir / "videos"

    def effective_roots(self) -> list[Path]:
        """Folders local videos may be read from.

        Default: the usual video folders in the home directory (Movies, Videos, Downloads,
        Desktop, and Documents/Zoom for Zoom recordings), not the whole home directory. The data folder is always allowed so the
        generated test videos work.
        """
        roots = list(self.allowed_roots) or [p.resolve() for p in default_video_roots() if p.is_dir()]
        data = self.data_dir.resolve()
        return roots if data in roots else [*roots, data]


def default_video_roots() -> list[Path]:
    home = Path.home()
    # Documents/Zoom is where Zoom saves local meeting recordings on macOS and Windows.
    return [home / name for name in ("Movies", "Videos", "Downloads", "Desktop")] + [home / "Documents" / "Zoom"]


def default_data_dir() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "video-perception-mcp"


def load_settings(**overrides: object) -> Settings:
    data_dir = Path(_env("DATA_DIR") or default_data_dir()).expanduser().resolve()
    values: dict[str, object] = dict(
        data_dir=data_dir,
        allowed_roots=_env_paths("ALLOWED_ROOTS"),
        allow_remote_sources=_env_bool("ALLOW_REMOTE_SOURCES", True),
        allow_private_network_urls=_env_bool("ALLOW_PRIVATE_NETWORK_URLS", False),
        max_download_bytes=_env_int("MAX_DOWNLOAD_BYTES", 2 * 1024**3),
        max_video_duration_s=_env_float("MAX_VIDEO_DURATION_S", 4 * 3600),
        youtube_max_height=_env_int("YOUTUBE_MAX_HEIGHT", 720),
        network_timeout_s=_env_float("NETWORK_TIMEOUT_S", 30.0),
        cache_limit_bytes=_env_int("CACHE_LIMIT_BYTES", 20 * 1024**3),
        max_frames_per_call=_env_int("MAX_FRAMES_PER_CALL", 48),
        max_image_width=_env_int("MAX_IMAGE_WIDTH", 1920),
        default_frame_width=_env_int("DEFAULT_FRAME_WIDTH", 768),
        max_response_image_bytes=_env_int("MAX_RESPONSE_IMAGE_BYTES", 12 * 1024 * 1024),
        jpeg_quality=_env_int("JPEG_QUALITY", 85),
        max_concurrent_jobs=_env_int("MAX_CONCURRENT_JOBS", 2),
        whisper_model=_env("WHISPER_MODEL", "small"),
        whisper_device=_env("WHISPER_DEVICE", "auto"),
        whisper_compute_type=_env("WHISPER_COMPUTE_TYPE", "int8"),
        allow_cloud=_env_bool("ALLOW_CLOUD", False),
        gemini_model=_env("GEMINI_MODEL", "gemini-flash-latest"),
        gemini_input_usd_per_mtok=float(v) if (v := _env("GEMINI_INPUT_USD_PER_MTOK")) else None,
        gemini_output_usd_per_mtok=float(v) if (v := _env("GEMINI_OUTPUT_USD_PER_MTOK")) else None,
        cloud_budget_usd=float(v) if (v := _env("CLOUD_BUDGET_USD")) else None,
        cache_max_age_days=_env_days("CACHE_MAX_AGE_DAYS", DEFAULT_CACHE_MAX_AGE_DAYS),
        cache_max_age_includes_local=bool((_env("CACHE_MAX_AGE_DAYS") or "").strip()),
        http_host=_env("HTTP_HOST", "127.0.0.1"),
        http_port=_env_int("HTTP_PORT", 8765),
    )
    values.update(overrides)
    settings = Settings(**values)  # type: ignore[arg-type]
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.videos_dir.mkdir(parents=True, exist_ok=True)
    return settings
