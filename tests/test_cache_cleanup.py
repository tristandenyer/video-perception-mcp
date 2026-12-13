"""1.3.0: leftovers from interrupted downloads are removed; optional age limit; limits apply at start."""

from __future__ import annotations

import os
import time

import pytest

from video_perception_mcp.config import load_settings
from video_perception_mcp.engine import VideoService
from video_perception_mcp.models import VideoMetadata
from video_perception_mcp.security import SourceError
from video_perception_mcp.sources import youtube as yt
from video_perception_mcp.store import Store

DAY = 86400


def _age(path, seconds):
    t = time.time() - seconds
    os.utime(path, (t, t))


def _add(st: Store, vid: str, size: int = 1000) -> None:
    src = st.video_dir(vid) / "source.mp4"
    src.write_bytes(b"x" * size)
    meta = VideoMetadata(video_id=vid, source_kind="youtube", source_ref="x", duration_s=10.0, width=2, height=2,
                         has_audio=False)
    st.upsert_video(meta, src, owns_source=True)


def _set_last_access(st: Store, vid: str, when: float) -> None:
    with st.conn() as c:
        c.execute("UPDATE videos SET last_access=? WHERE video_id=?", (when, vid))


def test_old_leftovers_removed_recent_ones_kept(tmp_path):
    st = Store(tmp_path / "i.sqlite3", tmp_path / "videos")
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    old_tmp, new_tmp = tmp / "old.mp4", tmp / "new.mp4"
    old_tmp.write_bytes(b"x")
    new_tmp.write_bytes(b"x")
    _age(old_tmp, 2 * DAY)
    _add(st, "yt_knownvideo1")
    for p in [st.videos_dir / "yt_knownvideo1", *(st.videos_dir / "yt_knownvideo1").iterdir()]:
        _age(p, 30 * DAY)  # an old folder with a database row must stay
    orphan_old = st.videos_dir / "yt_interrupted"
    (orphan_old / "source.mp4.part").parent.mkdir(parents=True)
    (orphan_old / "source.mp4.part").write_bytes(b"x")
    for p in [orphan_old / "source.mp4.part", orphan_old]:
        _age(p, 2 * DAY)
    orphan_new = st.videos_dir / "yt_downloading"  # another server may be downloading right now
    orphan_new.mkdir()
    (orphan_new / "source.mp4.part").write_bytes(b"x")

    removed = st.remove_orphans(tmp)
    assert removed == {"tmp_files": 1, "orphan_folders": 1}
    assert not old_tmp.exists() and new_tmp.exists()
    assert not orphan_old.exists() and orphan_new.exists()
    assert (st.videos_dir / "yt_knownvideo1" / "source.mp4").exists()


def test_age_limit_removes_unused_videos_but_not_busy_ones(tmp_path):
    st = Store(tmp_path / "i.sqlite3", tmp_path / "videos")
    for v in ("yt_oldunused01", "yt_oldbusy0001", "yt_recentvid01"):
        _add(st, v)
    _set_last_access(st, "yt_oldunused01", time.time() - 40 * DAY)
    _set_last_access(st, "yt_oldbusy0001", time.time() - 40 * DAY)
    st.create_job("yt_oldbusy0001", "visual_index")
    assert st.expire_unused(30) == ["yt_oldunused01"]
    assert st.get_video("yt_oldbusy0001") is not None and st.get_video("yt_recentvid01") is not None


def test_limits_apply_when_the_server_starts(tmp_path):
    data = tmp_path / "data"
    s = load_settings(data_dir=data, cache_max_age_days=30, cache_limit_bytes=1500)
    data.mkdir(exist_ok=True)
    st = Store(s.db_path, s.videos_dir)
    for v in ("yt_aaaaaaaaaa1", "yt_bbbbbbbbbb1", "yt_cccccccccc1"):
        _add(st, v, size=1000)
    _set_last_access(st, "yt_aaaaaaaaaa1", time.time() - 50 * DAY)
    _set_last_access(st, "yt_bbbbbbbbbb1", time.time() - 2 * DAY)
    # Age limit removes a; size limit (about one video) then removes b, the least recently used.
    svc = VideoService(s)
    try:
        assert [v["video_id"] for v in svc.store.list_videos()] == ["yt_cccccccccc1"]
    finally:
        svc.executor.shutdown(wait=True)


def test_failed_youtube_download_leaves_nothing(tmp_path, monkeypatch):
    import yt_dlp

    dest = tmp_path / "videos" / "yt_dQw4w9WgXcQ"

    class FailingYDL:
        def __init__(self, opts):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download=True):
            (dest / "source.f137.mp4.part").write_bytes(b"partial")
            (dest / "source.en.vtt").write_text("WEBVTT")
            raise yt_dlp.utils.DownloadError("connection reset")

    monkeypatch.setattr(yt_dlp, "YoutubeDL", FailingYDL)
    monkeypatch.setattr(yt, "validate_url", lambda url, allow_private=False: url)

    def video_dir_for(vid):
        dest.mkdir(parents=True, exist_ok=True)
        return dest

    s = load_settings(data_dir=tmp_path / "data")
    with pytest.raises(SourceError, match="YouTube download failed"):
        yt.YouTubeAdapter().resolve("https://www.youtube.com/watch?v=dQw4w9WgXcQ", s, video_dir_for)
    assert not dest.exists()
