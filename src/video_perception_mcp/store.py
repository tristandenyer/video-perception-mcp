"""SQLite metadata/index store plus a per-video artifact directory.

Layout::

    <data_dir>/index.sqlite3
    <data_dir>/videos/<video_id>/source.<ext>      (downloaded sources only)
    <data_dir>/videos/<video_id>/captions/*.vtt
    <data_dir>/videos/<video_id>/audio16k.f32       (cached mono PCM for audio analysis)

Local files are never copied; the store keeps their absolute path.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .models import VideoMetadata

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS videos (
    video_id TEXT PRIMARY KEY,
    source_kind TEXT NOT NULL,
    source_ref TEXT NOT NULL,
    source_path TEXT NOT NULL,
    owns_source INTEGER NOT NULL DEFAULT 0,
    metadata_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    last_access REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS samples (
    video_id TEXT NOT NULL,
    pts_ms INTEGER NOT NULL,
    diff REAL, hist_dist REAL, phash TEXT, brightness REAL, edge_density REAL,
    max_frame_diff REAL, max_frame_diff_ms INTEGER,
    PRIMARY KEY (video_id, pts_ms)
);
CREATE TABLE IF NOT EXISTS artifacts (
    video_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    key TEXT NOT NULL,
    json TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY (video_id, kind, key)
);
CREATE TABLE IF NOT EXISTS transcript_segments (
    segment_id TEXT PRIMARY KEY,
    video_id TEXT NOT NULL,
    source TEXT NOT NULL,
    start_ms INTEGER NOT NULL,
    end_ms INTEGER NOT NULL,
    text TEXT NOT NULL,
    json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ts_video ON transcript_segments(video_id, start_ms);
CREATE TABLE IF NOT EXISTS ocr_lines (
    video_id TEXT NOT NULL,
    pts_ms INTEGER NOT NULL,
    crop_key TEXT NOT NULL,
    json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ocr_video ON ocr_lines(video_id, pts_ms);
CREATE VIRTUAL TABLE IF NOT EXISTS text_index USING fts5(
    text, video_id UNINDEXED, kind UNINDEXED, start_ms UNINDEXED, end_ms UNINDEXED, ref UNINDEXED,
    tokenize = 'unicode61'
);
CREATE TABLE IF NOT EXISTS observations (
    observation_id TEXT PRIMARY KEY,
    video_id TEXT NOT NULL,
    start_ms INTEGER NOT NULL,
    json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    video_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    progress REAL NOT NULL DEFAULT 0,
    message TEXT,
    error TEXT,
    started_at REAL,
    finished_at REAL
);
CREATE TABLE IF NOT EXISTS provider_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    provider TEXT NOT NULL,
    model TEXT,
    video_id TEXT,
    input_tokens INTEGER,
    output_tokens INTEGER,
    estimated_cost_usd REAL,
    note TEXT
);
"""


class Store:
    def __init__(self, db_path: Path, videos_dir: Path):
        self.db_path = db_path
        self.videos_dir = videos_dir
        self._lock = threading.RLock()
        self._local = threading.local()
        init = sqlite3.connect(self.db_path, timeout=30)
        try:
            init.executescript(SCHEMA)  # executescript manages its own transactions
        finally:
            init.close()
        with self.conn() as c:
            # Jobs that were running when the process died are marked interrupted; they can be rerun.
            c.execute(
                "UPDATE jobs SET status='interrupted', finished_at=? WHERE status IN ('running','queued')",
                (time.time(),),
            )

    @contextmanager
    def conn(self) -> Iterator[sqlite3.Connection]:
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.db_path, timeout=30, isolation_level=None, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA busy_timeout=30000")
            self._local.c = c
        with self._lock:
            c.execute("BEGIN")
            try:
                yield c
            except BaseException:
                c.execute("ROLLBACK")
                raise
            else:
                c.execute("COMMIT")

    # ---- videos ---------------------------------------------------------------
    def video_dir(self, video_id: str) -> Path:
        d = self.videos_dir / video_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def upsert_video(self, meta: VideoMetadata, source_path: Path, owns_source: bool) -> None:
        now = time.time()
        with self.conn() as c:
            c.execute(
                """INSERT INTO videos(video_id, source_kind, source_ref, source_path, owns_source, metadata_json,
                   created_at, last_access) VALUES (?,?,?,?,?,?,?,?)
                   ON CONFLICT(video_id) DO UPDATE SET source_path=excluded.source_path,
                   metadata_json=excluded.metadata_json, last_access=excluded.last_access""",
                (meta.video_id, meta.source_kind, meta.source_ref, str(source_path), int(owns_source),
                 meta.model_dump_json(), now, now),
            )

    def get_video(self, video_id: str) -> tuple[VideoMetadata, Path] | None:
        with self.conn() as c:
            row = c.execute("SELECT * FROM videos WHERE video_id=?", (video_id,)).fetchone()
            if row is None:
                return None
            c.execute("UPDATE videos SET last_access=? WHERE video_id=?", (time.time(), video_id))
        path = Path(row["source_path"])
        if row["owns_source"] and not path.exists():
            # Downloads live in the data folder; if that folder was moved, look there.
            moved = self.videos_dir / video_id / path.name
            if moved.exists():
                path = moved
        return VideoMetadata.model_validate_json(row["metadata_json"]), path

    def list_videos(self) -> list[dict[str, Any]]:
        with self.conn() as c:
            rows = c.execute("SELECT * FROM videos ORDER BY last_access DESC").fetchall()
        out = []
        for r in rows:
            meta = VideoMetadata.model_validate_json(r["metadata_json"])
            out.append(
                {
                    "video_id": r["video_id"],
                    "source_kind": r["source_kind"],
                    "source_ref": r["source_ref"],
                    "title": meta.title,
                    "duration_s": meta.duration_s,
                    "resolution": f"{meta.width}x{meta.height}",
                    "cached_bytes": self.disk_usage(r["video_id"]),
                    "source_copied_into_cache": bool(r["owns_source"]),
                    "last_access": r["last_access"],
                }
            )
        return out

    def disk_usage(self, video_id: str) -> int:
        d = self.videos_dir / video_id
        if not d.exists():
            return 0
        return sum(p.stat().st_size for p in d.rglob("*") if p.is_file())

    def delete_video(self, video_id: str, keep_source: bool = False) -> dict[str, Any]:
        freed = self.disk_usage(video_id)
        with self.conn() as c:
            for table in ("samples", "artifacts", "transcript_segments", "ocr_lines", "observations", "jobs"):
                c.execute(f"DELETE FROM {table} WHERE video_id=?", (video_id,))  # noqa: S608 - fixed names
            c.execute("DELETE FROM text_index WHERE video_id=?", (video_id,))
            if not keep_source:
                c.execute("DELETE FROM videos WHERE video_id=?", (video_id,))
        d = self.videos_dir / video_id
        if d.exists():
            if keep_source:
                for p in d.iterdir():
                    if not p.name.startswith("source."):
                        shutil.rmtree(p) if p.is_dir() else p.unlink()
            else:
                shutil.rmtree(d)
        return {"video_id": video_id, "freed_bytes": freed, "source_kept": keep_source}

    def busy_video_ids(self) -> set[str]:
        """Videos with a queued or running background job (their files must not be deleted)."""
        with self.conn() as c:
            return {r["video_id"] for r in c.execute(
                "SELECT DISTINCT video_id FROM jobs WHERE status IN ('queued','running')").fetchall()}

    def expire_unused(self, max_age_days: float, downloads_only: bool = False) -> list[str]:
        """Delete cached videos whose last use is older than ``max_age_days`` (busy ones are kept).
        With ``downloads_only``, saved analysis of the user's local files is kept."""
        cutoff = time.time() - max_age_days * 86400
        with self.conn() as c:
            old = [r["video_id"] for r in c.execute(
                "SELECT video_id FROM videos WHERE last_access < ? AND (owns_source=1 OR ?=0)",
                (cutoff, int(downloads_only))).fetchall()]
        busy = self.busy_video_ids()
        return [self.delete_video(v)["video_id"] for v in old if v not in busy]

    def remove_orphans(self, tmp_dir: Path, min_age_s: float = 24 * 3600) -> dict[str, int]:
        """Delete leftovers that no database row points to: interrupted downloads in ``tmp_dir``
        and video folders without a row. Only items older than ``min_age_s`` are touched, so a
        download in progress in another server process (several clients can share one data
        folder) is left alone."""
        cutoff = time.time() - min_age_s
        removed = {"tmp_files": 0, "orphan_folders": 0}
        if tmp_dir.is_dir():
            for p in tmp_dir.iterdir():
                if p.is_file() and p.stat().st_mtime < cutoff:
                    p.unlink(missing_ok=True)
                    removed["tmp_files"] += 1
        with self.conn() as c:
            known = {r["video_id"] for r in c.execute("SELECT video_id FROM videos").fetchall()}
        if self.videos_dir.is_dir():
            for d in self.videos_dir.iterdir():
                if not d.is_dir() or d.name in known:
                    continue
                newest = max([d.stat().st_mtime] + [p.stat().st_mtime for p in d.rglob("*")])
                if newest < cutoff:
                    shutil.rmtree(d, ignore_errors=True)
                    removed["orphan_folders"] += 1
        return removed

    def evict_to_limit(self, limit_bytes: int, protect: str | None = None) -> list[str]:
        """Delete least-recently-used videos until the cache is under ``limit_bytes``."""
        with self.conn() as c:
            rows = c.execute("SELECT video_id FROM videos ORDER BY last_access ASC").fetchall()
        ids = [r["video_id"] for r in rows]
        total = sum(self.disk_usage(v) for v in ids)
        busy = self.busy_video_ids()
        evicted = []
        for vid in ids:
            if total <= limit_bytes:
                break
            if vid == protect or vid in busy:  # never delete files a running job is reading
                continue
            total -= self.delete_video(vid)["freed_bytes"]
            evicted.append(vid)
        return evicted

    # ---- generic artifacts ----------------------------------------------------
    def put_artifact(self, video_id: str, kind: str, key: str, value: Any) -> None:
        with self.conn() as c:
            c.execute(
                "INSERT OR REPLACE INTO artifacts(video_id, kind, key, json, created_at) VALUES (?,?,?,?,?)",
                (video_id, kind, key, json.dumps(value), time.time()),
            )

    def get_artifact(self, video_id: str, kind: str, key: str) -> Any | None:
        with self.conn() as c:
            row = c.execute(
                "SELECT json FROM artifacts WHERE video_id=? AND kind=? AND key=?", (video_id, kind, key)
            ).fetchone()
        return json.loads(row["json"]) if row else None

    def artifact_kinds(self, video_id: str) -> dict[str, int]:
        with self.conn() as c:
            rows = c.execute(
                "SELECT kind, COUNT(*) n FROM artifacts WHERE video_id=? GROUP BY kind", (video_id,)
            ).fetchall()
        return {r["kind"]: r["n"] for r in rows}

    # ---- visual index samples -------------------------------------------------
    def put_samples(self, video_id: str, rows: list[tuple]) -> None:
        with self.conn() as c:
            c.executemany(
                "INSERT OR REPLACE INTO samples(video_id, pts_ms, diff, hist_dist, phash, brightness, edge_density,"
                " max_frame_diff, max_frame_diff_ms) VALUES (?,?,?,?,?,?,?,?,?)",
                [(video_id, *r) for r in rows],
            )

    def get_samples(self, video_id: str, start_ms: int = 0, end_ms: int | None = None) -> list[sqlite3.Row]:
        with self.conn() as c:
            return c.execute(
                "SELECT * FROM samples WHERE video_id=? AND pts_ms>=? AND pts_ms<=? ORDER BY pts_ms",
                (video_id, start_ms, end_ms if end_ms is not None else 2**62),
            ).fetchall()

    # ---- text: transcripts and OCR -------------------------------------------
    def replace_transcript(self, video_id: str, source: str, segments: list[dict[str, Any]]) -> None:
        with self.conn() as c:
            c.execute("DELETE FROM transcript_segments WHERE video_id=? AND source=?", (video_id, source))
            c.execute("DELETE FROM text_index WHERE video_id=? AND kind=?", (video_id, f"transcript:{source}"))
            for s in segments:
                c.execute(
                    "INSERT OR REPLACE INTO transcript_segments VALUES (?,?,?,?,?,?,?)",
                    (s["segment_id"], video_id, source, s["start_ms"], s["end_ms"], s["text"], json.dumps(s)),
                )
                c.execute(
                    "INSERT INTO text_index(text, video_id, kind, start_ms, end_ms, ref) VALUES (?,?,?,?,?,?)",
                    (s["text"], video_id, f"transcript:{source}", s["start_ms"], s["end_ms"], s["segment_id"]),
                )

    def transcript_sources(self, video_id: str) -> list[str]:
        with self.conn() as c:
            rows = c.execute(
                "SELECT DISTINCT source FROM transcript_segments WHERE video_id=?", (video_id,)
            ).fetchall()
        return [r["source"] for r in rows]

    def get_transcript(self, video_id: str, source: str | None, start_ms: int, end_ms: int) -> list[dict[str, Any]]:
        q = "SELECT json FROM transcript_segments WHERE video_id=? AND end_ms>=? AND start_ms<=?"
        args: list[Any] = [video_id, start_ms, end_ms]
        if source:
            q += " AND source=?"
            args.append(source)
        with self.conn() as c:
            rows = c.execute(q + " ORDER BY start_ms", args).fetchall()
        return [json.loads(r["json"]) for r in rows]

    def put_ocr(self, video_id: str, pts_ms: int, crop_key: str, lines: list[dict[str, Any]]) -> None:
        with self.conn() as c:
            c.execute(
                "INSERT INTO ocr_lines(video_id, pts_ms, crop_key, json) VALUES (?,?,?,?)",
                (video_id, pts_ms, crop_key, json.dumps(lines)),
            )
            for ln in lines:
                c.execute(
                    "INSERT INTO text_index(text, video_id, kind, start_ms, end_ms, ref) VALUES (?,?,?,?,?,?)",
                    (ln["text"], video_id, "ocr", pts_ms, pts_ms, f"{video_id}@{pts_ms}"),
                )

    def get_ocr(self, video_id: str, pts_ms: int, crop_key: str) -> list[dict[str, Any]] | None:
        with self.conn() as c:
            row = c.execute(
                "SELECT json FROM ocr_lines WHERE video_id=? AND pts_ms=? AND crop_key=?", (video_id, pts_ms, crop_key)
            ).fetchone()
        return json.loads(row["json"]) if row else None

    def get_ocr_range(self, video_id: str, start_ms: int, end_ms: int) -> list[tuple[int, list[dict[str, Any]]]]:
        with self.conn() as c:
            rows = c.execute(
                "SELECT pts_ms, json FROM ocr_lines WHERE video_id=? AND pts_ms BETWEEN ? AND ? AND crop_key='full'"
                " ORDER BY pts_ms",
                (video_id, start_ms, end_ms),
            ).fetchall()
        return [(r["pts_ms"], json.loads(r["json"])) for r in rows]

    def search_text(self, video_id: str, query: str, kinds: list[str] | None, start_ms: int, end_ms: int,
                    limit: int) -> list[dict[str, Any]]:
        # Quote every term so user input cannot inject FTS5 syntax.
        terms = [t for t in query.replace('"', " ").split() if t]
        if not terms:
            return []
        fts = " ".join(f'"{t}"' for t in terms)
        # The time range and kinds are applied in SQL, before LIMIT, so matches inside the
        # requested range are never crowded out by better-scoring matches elsewhere.
        sql = ("SELECT text, kind, start_ms, end_ms, ref, bm25(text_index) score FROM text_index "
               "WHERE text_index MATCH ? AND video_id=? "
               "AND CAST(end_ms AS INTEGER) >= ? AND CAST(start_ms AS INTEGER) <= ?")
        args: list[Any] = [fts, video_id, start_ms, end_ms]
        if kinds:  # prefix match ("observation" matches "observation:agent"), no wildcards involved
            sql += " AND (" + " OR ".join("substr(kind, 1, length(?)) = ?" for _ in kinds) + ")"
            for k in kinds:
                args += [k, k]
        with self.conn() as c:
            rows = c.execute(sql + " ORDER BY score LIMIT ?", (*args, limit * 4)).fetchall()
        out = []
        for r in rows:
            kind = r["kind"]
            if kinds and not any(kind.startswith(k) for k in kinds):
                continue
            out.append({"kind": kind, "start_ms": int(r["start_ms"]), "end_ms": int(r["end_ms"]),
                        "text": r["text"], "ref": r["ref"]})
            if len(out) >= limit:
                break
        return out

    # ---- observations ---------------------------------------------------------
    def put_observations(self, video_id: str, observations: list[dict[str, Any]]) -> None:
        with self.conn() as c:
            for o in observations:
                # Replacing an observation must not leave its old text searchable.
                c.execute("DELETE FROM text_index WHERE video_id=? AND ref=?", (video_id, o["observation_id"]))
                c.execute(
                    "INSERT OR REPLACE INTO observations VALUES (?,?,?,?)",
                    (o["observation_id"], video_id, o["start_timestamp_ms"], json.dumps(o)),
                )
                c.execute(
                    "INSERT INTO text_index(text, video_id, kind, start_ms, end_ms, ref) VALUES (?,?,?,?,?,?)",
                    (o["description"], video_id, f"observation:{o['provider']}", o["start_timestamp_ms"],
                     o["end_timestamp_ms"], o["observation_id"]),
                )

    def get_observations(self, video_id: str) -> list[dict[str, Any]]:
        with self.conn() as c:
            rows = c.execute(
                "SELECT json FROM observations WHERE video_id=? ORDER BY start_ms", (video_id,)
            ).fetchall()
        return [json.loads(r["json"]) for r in rows]

    # ---- jobs -------------------------------------------------------------------
    def create_job(self, video_id: str, kind: str) -> str:
        job_id = uuid.uuid4().hex[:12]
        with self.conn() as c:
            c.execute(
                "INSERT INTO jobs(job_id, video_id, kind, status, progress, started_at) VALUES (?,?,?,?,?,?)",
                (job_id, video_id, kind, "queued", 0.0, time.time()),
            )
        return job_id

    def update_job(self, job_id: str, **fields: Any) -> None:
        if not fields:
            return
        allowed = {"status", "progress", "message", "error", "finished_at"}
        cols = [k for k in fields if k in allowed]
        with self.conn() as c:
            c.execute(
                f"UPDATE jobs SET {', '.join(f'{k}=?' for k in cols)} WHERE job_id=?",  # noqa: S608 - whitelisted
                [fields[k] for k in cols] + [job_id],
            )

    def jobs_for(self, video_id: str) -> list[dict[str, Any]]:
        with self.conn() as c:
            rows = c.execute(
                "SELECT * FROM jobs WHERE video_id=? ORDER BY started_at DESC", (video_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    def active_job(self, video_id: str, kind: str) -> dict[str, Any] | None:
        with self.conn() as c:
            row = c.execute(
                "SELECT * FROM jobs WHERE video_id=? AND kind=? AND status IN ('queued','running')",
                (video_id, kind),
            ).fetchone()
        return dict(row) if row else None

    # ---- provider usage -------------------------------------------------------
    def record_usage(self, provider: str, model: str | None, video_id: str | None, input_tokens: int | None,
                     output_tokens: int | None, cost: float | None, note: str | None = None) -> None:
        with self.conn() as c:
            c.execute(
                "INSERT INTO provider_usage(ts, provider, model, video_id, input_tokens, output_tokens,"
                " estimated_cost_usd, note) VALUES (?,?,?,?,?,?,?,?)",
                (time.time(), provider, model, video_id, input_tokens, output_tokens, cost, note),
            )

    def usage_summary(self) -> dict[str, Any]:
        with self.conn() as c:
            rows = c.execute(
                "SELECT provider, model, COUNT(*) calls, SUM(input_tokens) inp, SUM(output_tokens) outp,"
                " SUM(estimated_cost_usd) cost FROM provider_usage GROUP BY provider, model"
            ).fetchall()
        return {"by_model": [dict(r) for r in rows],
                "total_estimated_cost_usd": sum((r["cost"] or 0.0) for r in rows)}
