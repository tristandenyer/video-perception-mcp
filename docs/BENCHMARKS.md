# Benchmarks

## Measured

Machine: Apple M5, macOS 27.2.1, Python 3.12.14, PyAV 19.1.0, OpenCV 5.1.0.
Script: `uv run python scripts/bench.py FILE...`. Raw output:
`docs/benchmarks/2026-12-12-apple-m5.json` (HD) and `...-synthetic.json`.
Inputs: H.264 30 fps test patterns with audio (ffmpeg `testsrc2` + sine), generated locally.
Times are single runs, wall clock, seconds. A first run of the same script measured the
720p cold inspect at 3.18 s instead of 5.95 s, so expect variation of up to 2x from
background load.

| Operation | 720p, 5 min | 1080p, 2 min |
|---|---|---|
| `inspect_video`, first time (probe + visual index + audio analysis) | 5.95 | 3.39 |
| …of which visual index (frames decoded) | 4.72 (9,000) | 3.19 (3,600) |
| `inspect_video`, cached | 0.001 | 0.000 |
| `get_frame` at 768 px | 0.047 | 0.033 |
| `get_frame` original PNG | 0.037 | 0.049 |
| `get_frames`, 30 frames at 10 fps | 0.101 | 0.085 |
| `get_contact_sheet`, 16 frames | 0.294 | 0.416 |
| `get_video_overview` | 0.346 | 0.423 |
| `detect_motion`, 60 s at 10 fps (600 frame pairs) | 2.64 | 1.68 |
| `detect_motion`, same request again (cache) | 0.001 | 0.001 |
| `inspect_segment`, 10 s, general profile | 0.593 | 0.444 |
| OCR, one frame (Apple Vision) | 0.290 | 0.098 |

Decoder comparison, same 1080p file, decode every frame and downscale one in eight:

| Decoder | Frames/s |
|---|---|
| Software, multithreaded (default) | 2,674 |
| VideoToolbox hardware via PyAV | 339 |

Local transcription: the whole slow test (whisper `tiny` on CPU, int8, a 5 s clip, model
already downloaded) runs in 6.9 s including test-media generation.

## Estimates (not measured)

- Visual index on a 1-hour 1080p30 video: about 108,000 frames to decode; at the measured
  1,100–2,700 frames/s that is roughly 40–100 s. It runs in the background for videos over
  20 minutes.
- faster-whisper `small` on Apple Silicon CPU: commonly a few times faster than real time;
  a 10-minute talk likely takes 2–5 minutes. Not measured here.
- Memory: frames are streamed. Decoded audio (16 kHz float32 = 3.8 MB per minute, about
  230 MB for one hour) is cached on disk and memory-mapped. Audio analysis works in
  40-second blocks: measured extra memory was about 100 MB for 10 minutes and about 120 MB
  for 3 hours (before 1.1.0: about 1,500 MB for 10 minutes, growing with length). The
  whisper model adds its own memory during transcription.
