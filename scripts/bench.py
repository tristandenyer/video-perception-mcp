"""Benchmark the main operations on real video files: uv run python scripts/bench.py FILE [FILE...]"""

import json, time, sys, tempfile, platform, subprocess
from pathlib import Path
from video_perception_mcp.config import load_settings
from video_perception_mcp.engine import VideoService
files = [Path(p) for p in sys.argv[1:]]
with tempfile.TemporaryDirectory() as td:
    svc = VideoService(load_settings(data_dir=Path(td), allowed_roots=[f.parent.resolve() for f in files]))
    rows = []
    for f in files:
        r = {"file": f.name}
        def tm(k, fn):
            t = time.perf_counter(); out = fn(); r[k] = round(time.perf_counter() - t, 3); return out
        v = tm("inspect_cold_incl_index_and_audio_s", lambda: svc.inspect(str(f)).payload["video_id"])
        tm("inspect_cached_s", lambda: svc.inspect(str(f)))
        tm("get_frame_768_s", lambda: svc.get_frame(v, 61.3))
        tm("get_frame_original_png_s", lambda: svc.get_frame(v, 61.3, original=True))
        tm("get_frames_30_at_10fps_s", lambda: svc.get_frames(v, 30, 33, 10, 30))
        tm("contact_sheet_16_s", lambda: svc.contact_sheet(v))
        tm("overview_s", lambda: svc.overview(v))
        tm("detect_motion_60s_at_10fps_s", lambda: svc.detect_motion(v, 0, 60, 10))
        tm("detect_motion_cached_s", lambda: svc.detect_motion(v, 0, 60, 10))
        tm("inspect_segment_10s_general_s", lambda: svc.inspect_segment(v, 10, 20))
        tm("ocr_1_frame_s", lambda: svc.read_screen_text(v, timestamps=[5]))
        r["index_info"] = svc.store.get_artifact(v, "index", "done")
        rows.append(r)
    svc.executor.shutdown()
chip = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True).stdout.strip()
print(json.dumps({"machine": chip, "os": platform.platform(), "results": rows}, indent=1))
