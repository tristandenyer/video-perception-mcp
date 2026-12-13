"""Command-line interface: run the MCP server, check dependencies, and use every tool from a shell."""

from __future__ import annotations

import argparse
import json
import logging
import platform
import shutil
import sys
import time
from pathlib import Path

from .config import load_settings


def _svc():
    from .engine import VideoService

    return VideoService(load_settings())


def _emit(out, args, stem: str) -> None:
    from .engine import save_images

    payload = dict(out.payload)
    saved = [str(p) for p in save_images(out, Path(args.out).expanduser(), stem)] if out.images else []
    if "_text" in payload:
        print(payload["_text"])
        if saved:
            print("\nSaved images:\n" + "\n".join(saved))
        return
    if saved:
        payload["saved_images"] = saved
    print(json.dumps(payload, indent=2, default=str))


def _region(s: str | None):
    if not s:
        return None
    from .models import Region

    x, y, w, h = (float(v) for v in s.split(","))
    return Region(x=x, y=y, w=w, h=h)


def doctor() -> int:
    checks = []

    def add(name, ok, detail, required=True):
        checks.append((name, ok, detail, required))

    from . import __version__

    add("video-perception-mcp", True, __version__, False)
    add("python >= 3.12", sys.version_info >= (3, 12), sys.version.split()[0])
    add("platform", True, f"{platform.system()} {platform.machine()}", False)
    for mod, req in (("mcp", True), ("av", True), ("cv2", True), ("numpy", True), ("PIL", True), ("yt_dlp", True),
                     ("faster_whisper", False), ("google.genai", False)):
        try:
            m = __import__(mod, fromlist=["x"])
            add(f"python package {mod}", True, getattr(m, "__version__", "installed"), req)
        except Exception as exc:  # noqa: BLE001
            add(f"python package {mod}", False, str(exc)[:80], req)
    from .analysis import ocr

    eng = ocr.get_engine()
    add("OCR engine", eng is not None, eng.name if eng else (ocr.engine_error() or ""), False)
    add("ffmpeg CLI (yt-dlp merges YouTube audio+video)", bool(shutil.which("ffmpeg")),
        shutil.which("ffmpeg") or "missing: brew install ffmpeg", False)
    add("deno (yt-dlp JavaScript runtime for YouTube)", bool(shutil.which("deno")),
        shutil.which("deno") or "missing: brew install deno (some YouTube formats may fail without it)", False)
    s = load_settings()
    add("data dir writable", s.data_dir.exists(), str(s.data_dir))
    try:
        import av

        add("H.264 decoder", "h264" in av.codecs_available, "libavcodec h264")
        add("VideoToolbox (hardware) encoder present", "h264_videotoolbox" in av.codecs_available,
            "used only to confirm Apple media framework access", False)
    except Exception as exc:  # noqa: BLE001
        add("PyAV codecs", False, str(exc))
    width = max(len(c[0]) for c in checks)
    bad_required = 0
    for name, ok, detail, req in checks:
        mark = "ok  " if ok else ("FAIL" if req else "warn")
        bad_required += (not ok) and req
        print(f"[{mark}] {name.ljust(width)}  {detail}")
    print(f"\ncloud providers: {'ENABLED' if s.allow_cloud else 'disabled'} (VIDEO_PERCEPTION_ALLOW_CLOUD)")
    return 1 if bad_required else 0


def bench(media_dir: Path, iterations: int = 1) -> int:
    """Measure real timings on the synthetic media (or any directory of videos)."""
    import tempfile

    from .engine import VideoService

    with tempfile.TemporaryDirectory() as td:
        settings = load_settings(data_dir=Path(td), allowed_roots=[media_dir.resolve()])
        svc = VideoService(settings)
        rows = []
        for f in sorted(media_dir.glob("*.mp4")):
            if f.name.startswith("corrupted"):
                continue
            r = {"file": f.name}
            t = time.perf_counter()
            vid = svc.inspect(str(f)).payload["video_id"]
            r["inspect_cold_s"] = round(time.perf_counter() - t, 3)
            t = time.perf_counter()
            svc.inspect(str(f))
            r["inspect_cached_s"] = round(time.perf_counter() - t, 3)
            t = time.perf_counter()
            svc.get_frame(vid, 2.0)
            r["get_frame_s"] = round(time.perf_counter() - t, 3)
            t = time.perf_counter()
            svc.get_frames(vid, 0, 3, 10, 30)
            r["get_frames_30_s"] = round(time.perf_counter() - t, 3)
            t = time.perf_counter()
            svc.overview(vid)
            r["overview_s"] = round(time.perf_counter() - t, 3)
            t = time.perf_counter()
            svc.detect_motion(vid, None, None, 10)
            r["motion_10fps_s"] = round(time.perf_counter() - t, 3)
            rows.append(r)
        print(json.dumps({"machine": f"{platform.system()} {platform.machine()} {platform.processor()}",
                          "python": sys.version.split()[0], "results": rows}, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="video-perception-mcp", description="Video perception layer for AI agents.")
    from . import __version__

    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument("--out", default="./video-perception-mcp-out", help="Directory for images written by commands.")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("serve", help="Run the MCP server.")
    sp.add_argument("--http", action="store_true", help="Streamable HTTP instead of stdio.")
    sp.add_argument("--host")
    sp.add_argument("--port", type=int)
    sub.add_parser("doctor", help="Check dependencies.")
    sp = sub.add_parser("make-test-media", help="Generate synthetic test videos with ground truth.")
    sp.add_argument("dir", nargs="?", help="Default: <data folder>/test-media (always readable).")
    sp = sub.add_parser("bench", help="Benchmark on a directory of videos.")
    sp.add_argument("dir", nargs="?", help="Default: <data folder>/test-media.")

    sp = sub.add_parser("inspect")
    sp.add_argument("source")
    sp = sub.add_parser("overview")
    sp.add_argument("video_id")
    sp.add_argument("--frames", type=int, default=16)
    sp = sub.add_parser("frame")
    sp.add_argument("video_id")
    sp.add_argument("t")
    sp.add_argument("--width", type=int)
    sp.add_argument("--crop", help="x,y,w,h normalized")
    sp.add_argument("--original", action="store_true")
    sp = sub.add_parser("frames")
    sp.add_argument("video_id")
    sp.add_argument("start")
    sp.add_argument("end")
    sp.add_argument("--fps", type=float, default=1.0)
    sp.add_argument("--max", type=int, default=16)
    sp.add_argument("--width", type=int)
    sp.add_argument("--sheet", action="store_true")
    sp = sub.add_parser("sheet")
    sp.add_argument("video_id")
    sp.add_argument("--start")
    sp.add_argument("--end")
    sp.add_argument("--count", type=int, default=16)
    sp.add_argument("--selection", default="adaptive")
    sp = sub.add_parser("scenes")
    sp.add_argument("video_id")
    sp = sub.add_parser("motion")
    sp.add_argument("video_id")
    sp.add_argument("--start")
    sp.add_argument("--end")
    sp.add_argument("--fps", type=float, default=10.0)
    sp = sub.add_parser("audio")
    sp.add_argument("video_id")
    sp = sub.add_parser("transcribe")
    sp.add_argument("video_id")
    sp.add_argument("--model")
    sp.add_argument("--language")
    sp = sub.add_parser("transcript")
    sp.add_argument("video_id")
    sp.add_argument("--query")
    sp.add_argument("--start")
    sp.add_argument("--end")
    sp.add_argument("--format", choices=["text", "json"], default="text")
    sp = sub.add_parser("descriptive-transcript", help="Descriptive transcript: speech plus what was shown and pointed at.")
    sp.add_argument("video_id")
    sp.add_argument("--start")
    sp.add_argument("--end")
    sp.add_argument("--images", type=int, default=8)
    sp.add_argument("--format", choices=["text", "json"], default="text")
    sp = sub.add_parser("describe", help="Save a description for a descriptive transcript moment.")
    sp.add_argument("video_id")
    sp.add_argument("moment_id")
    sp.add_argument("description")
    sp = sub.add_parser("ocr")
    sp.add_argument("video_id")
    sp.add_argument("times", nargs="*")
    sp.add_argument("--crop")
    sp.add_argument("--upscale", type=float, default=1.0)
    sp = sub.add_parser("segment")
    sp.add_argument("video_id")
    sp.add_argument("start")
    sp.add_argument("end")
    sp.add_argument("--profile")
    sp = sub.add_parser("compare")
    sp.add_argument("video_id")
    sp.add_argument("times", nargs="+")
    sp = sub.add_parser("track")
    sp.add_argument("video_id")
    sp.add_argument("start")
    sp.add_argument("end")
    sp.add_argument("box", help="x,y,w,h normalized at start")
    sp.add_argument("--fps", type=float, default=10.0)
    sp = sub.add_parser("search")
    sp.add_argument("video_id")
    sp.add_argument("query", nargs="?")
    sp.add_argument("--similar-to")
    sp = sub.add_parser("status")
    sp.add_argument("video_id")
    sub.add_parser("list")
    sp = sub.add_parser("clear")
    sp.add_argument("video_id", nargs="?")
    sp.add_argument("--all", action="store_true")
    sp.add_argument("--keep-source", action="store_true")

    args = p.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    if args.cmd == "serve":
        from .server import run

        run("http" if args.http else "stdio", args.host, args.port)
        return 0
    if args.cmd == "doctor":
        return doctor()
    if args.cmd == "make-test-media":
        from .synth import make_all

        folder = Path(args.dir) if args.dir else load_settings().data_dir / "test-media"
        truths = make_all(folder)
        example = folder.resolve() / "scenes_text_flash.mp4"
        print(json.dumps({"folder": str(folder.resolve()),
                          "videos": {k: ("written" if v else "skipped") for k, v in truths.items()},
                          "try_next": f'video-perception-mcp inspect "{example}"'}, indent=2))
        return 0
    if args.cmd == "bench":
        return bench(Path(args.dir) if args.dir else load_settings().data_dir / "test-media")

    from .engine import ToolError

    svc = _svc()
    c = args.cmd
    try:
        if c == "inspect":
            _emit(svc.inspect(args.source), args, "inspect")
        elif c == "overview":
            _emit(svc.overview(args.video_id, args.frames), args, f"{args.video_id}_overview")
        elif c == "frame":
            _emit(svc.get_frame(args.video_id, args.t, args.width, _region(args.crop), args.original), args,
                  f"{args.video_id}_frame_{args.t}")
        elif c == "frames":
            _emit(svc.get_frames(args.video_id, args.start, args.end, args.fps, args.max, args.width,
                                 as_contact_sheet=args.sheet), args, f"{args.video_id}_frames")
        elif c == "sheet":
            _emit(svc.contact_sheet(args.video_id, args.start, args.end, args.count, None, 320, args.selection),
                  args, f"{args.video_id}_sheet")
        elif c == "scenes":
            _emit(svc.detect_scenes(args.video_id), args, f"{args.video_id}_scenes")
        elif c == "motion":
            _emit(svc.detect_motion(args.video_id, args.start, args.end, args.fps), args, "motion")
        elif c == "audio":
            _emit(svc.audio_events(args.video_id), args, "audio")
        elif c == "transcribe":
            _emit(svc.transcribe(args.video_id, args.language, args.model, wait=True), args, "transcribe")
        elif c == "transcript":
            _emit(svc.get_transcript(args.video_id, args.start, args.end, query=args.query, format=args.format),
                  args, "transcript")
        elif c == "descriptive-transcript":
            _emit(svc.descriptive_transcript(args.video_id, args.start, args.end, args.images, format=args.format), args,
                  f"{args.video_id}_descriptive")
        elif c == "describe":
            _emit(svc.describe_moments(args.video_id, [{"moment_id": args.moment_id,
                                                        "description": args.description}], author="cli"),
                  args, "describe")
        elif c == "ocr":
            _emit(svc.read_screen_text(args.video_id, args.times or None, crop=_region(args.crop),
                                       upscale=args.upscale), args, "ocr")
        elif c == "segment":
            _emit(svc.inspect_segment(args.video_id, args.start, args.end, args.profile), args,
                  f"{args.video_id}_segment")
        elif c == "compare":
            _emit(svc.compare_frames(args.video_id, args.times), args, f"{args.video_id}_compare")
        elif c == "track":
            _emit(svc.track_object(args.video_id, args.start, args.end, _region(args.box), args.fps), args,
                  f"{args.video_id}_track")
        elif c == "search":
            _emit(svc.search(args.video_id, args.query, similar_to=args.similar_to), args, "search")
        elif c == "status":
            _emit(svc.status(args.video_id), args, "status")
        elif c == "list":
            _emit(svc.list_cached(), args, "list")
        elif c == "clear":
            _emit(svc.clear_cache(args.video_id, args.all, args.keep_source), args, "clear")
    except ToolError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        svc.executor.shutdown(wait=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
