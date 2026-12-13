# Decisions

Each entry: the decision, the alternatives considered, and the reason. Dated 2026-12-12
unless noted.

## D1. Python 3.12 managed by uv

Python 3.14 is the system default, but ML wheels (ctranslate2 for faster-whisper,
onnxruntime) are most reliably available for 3.12. uv gives a reproducible lockfile
(`uv.lock`) and one-command installs.

## D2. MCP Python SDK 2.x (`MCPServer`), not FastMCP 1.x or a separate FastMCP package

The installed official SDK is `mcp` 2.3.0, where FastMCP was renamed `MCPServer`
(`mcp.server.fastmcp` now raises an error pointing to the migration guide). The official
SDK covers what is needed: typed tools from function signatures, image content, prompts,
stdio and Streamable HTTP, and an in-process client for tests. No extra framework.

## D3. PyAV for decoding instead of shelling out to ffmpeg or using OpenCV VideoCapture

- PyAV gives each decoded frame's real presentation timestamp, keyframe seeking, scaling in
  libswscale, rotation metadata and audio resampling in one library with no subprocesses.
- OpenCV's `VideoCapture` timestamps after seeking are unreliable across codecs.
- Shelling out to ffmpeg per frame adds process start-up cost and stderr parsing.
- ffmpeg CLI is still used by yt-dlp to merge YouTube audio and video.

Measured: the visual index decodes 9,000 frames of 720p in 2.4–4.7 s on an Apple M5.

## D4. Software decoding, not VideoToolbox

Measured on the same 1080p file through PyAV: multithreaded software decode 2,674 fps;
VideoToolbox hardware decode 339 fps (frames must be copied back from GPU memory for
analysis). Software decoding is the default. Revisit if a zero-copy path becomes available.

## D5. Own scene detection instead of PySceneDetect

PySceneDetect would decode the video a second time. The visual index already computes
HSV histograms on the sample grid, so cut detection reuses them, and each candidate cut is
refined to the exact frame by decoding only the frames between the two straddling samples.
Result: frame-accurate hard cuts with no extra pass and one less dependency. Cost: fades
and dissolves are weaker than PySceneDetect's adaptive detectors (listed as a limitation).

## D6. Per-frame tiny difference during the index pass

Sparse sampling misses brief events. Computing a 32-px grey difference on every decoded
frame costs little because decoding dominates, and it records the largest change between
samples and when it happened. The 100 ms flash in the synthetic test is found this way
although it falls between 250 ms samples.

## D7. Camera motion: similarity transform with a spread check, phase-correlation fallback, verified by compensation

First version (RANSAC similarity transform on tracked corners) reported camera motion that
was really a moving object, whenever the only corners in the frame were on that object.
Fixes, each tested on synthetic ground truth:
1. accept the transform only if its inlier features span ≥40 % of the width and ≥25 % of the height;
2. otherwise use whole-frame phase correlation (translation only);
3. keep any estimate only if warping by it removes at least 40 % of changed pixels.
Object motion is then measured after compensation, so camera shake and a moving rock are
reported as separate intervals.

## D8. Tracker: NCC template + motion/colour blobs, not OpenCV MIL/KCF/CSRT

`opencv-python-headless` 5.1 has no CSRT/KCF (those are in contrib), and the bundled
trackers either need model files (Nano, Vit, DaSiamRPN) or failed both synthetic tests
(MIL drifted off the fast rock and did not recover after an occlusion). The hybrid tracker
uses a velocity-predicted NCC search (with a context margin for flat-coloured objects) and
falls back to blobs that both changed and match the object's colour. It reports which cue
located each point and marks loss honestly. A learned tracker remains on the roadmap.

## D9. No bundled semantic object detector

Common detectors carry licences that do not suit a general tool (for example Ultralytics
YOLO is AGPL-3.0) or add large downloads. The calling agent already has a vision model that
can name things in the frames this server returns. An optional detector plug-in is on the
roadmap.

## D10. OCR: Apple Vision first, Tesseract fallback

Apple Vision is local, accurate on screen text, and needs only the pyobjc bindings on
macOS. Tesseract is the cross-platform fallback when installed. Tested: Vision read all
three synthetic text states exactly.

## D11. faster-whisper for local transcription

Runs on Apple Silicon CPU with int8 (CTranslate2), gives word timestamps and voice-activity
filtering, and installs from PyPI. MLX-Whisper could be faster on Apple GPUs; it is on the
roadmap behind the same interface. Default model `small`; tests use `tiny`.

## D12. SQLite + filesystem storage

One file, inspectable with any SQLite tool, WAL mode for concurrent readers, FTS5 for text
search. No database server.

## D13. Timestamps: milliseconds on a timeline that starts at the first video frame

Agents see the same numbers a player shows. Inputs accept seconds or `mm:ss.mmm`. Audio is
shifted by its own start offset so audio and video events line up.

## D14. Gemini: off by default, two separate consents

`VIDEO_PERCEPTION_ALLOW_CLOUD=1` and an API key enable the provider. Public YouTube videos are
sent by URL only. Local or downloaded files also need `authorize_upload=true` on the call,
and uploads are deleted from the Gemini Files API after the request. The model name is
configurable (default alias `gemini-flash-latest`) because model names change often; costs
are estimated only from prices the user configures, never from hard-coded prices.
Gemini's own claims are stored as `model_interpretation`, even when the model calls them
direct observations.

## D15. Images returned inline as MCP image content

Clients that support MCP image content give the frames directly to their vision model;
returning a file path would require extra file access and is useless for remote clients.
JPEG by default (smaller), PNG for original-quality and forensic use.

## D16. Response budget and contact sheets

Default 768 px frames, at most 48 frames and 12 MB of images per call, contact sheets for
overviews. This keeps tool results inside client limits (Claude Code warns above its MCP
output token limit) while still allowing native-rate inspection of short ranges.

## D17. yt-dlp for YouTube, no cookies or logins

yt-dlp is the maintained way to fetch public YouTube media. The adapter never passes
cookies or credentials, so private, members-only, age-restricted and DRM-protected videos
fail with a clear message instead of being worked around.


## D18. Descriptive transcript: the server finds where and when, the agent says what

Goal: an agent should understand a talk or screen recording the way a viewer does,
including "see this right here". Options considered:

1. Describe every few seconds with a vision model (local or cloud). Rejected as the default:
   a local model large enough to read charts and UI is slow and heavy; a cloud model sends
   the video out (D11) and costs money per call.
2. Give the agent the transcript plus many frames. Works, but costs many images and the
   agent still has to find the moment the speaker points.
3. **Chosen**: compute locally which moments need a look (new screens; words that point at
   the screen, with the pointer path and any newly drawn mark near those words), return one
   frame per such moment, and let the calling agent's own vision describe it once.
   `describe_moments` stores the description (an observation, `model_interpretation`), so
   the next call is plain text. Costs one image per moment, once.

Details that came from testing on a real 38-minute trading video:
- Live data (webcam inset, price tickers, axis labels) changes all the time. Grid cells that
  change in more than 30% of frame pairs are masked.
- Chart scrolls and rescales are view changes, not marks; candle colours otherwise look like
  drawn marks. Detected with phase correlation and a "changed area spread across the
  screen" rule.
- The pointer is found by dense sampling (10 fps) around the spoken words: a small blob
  present in a frame but not in its neighbours, linked into a path. Paths that move along
  one line only (labels following a crosshair on a chart axis) are rejected. Cursor shape
  is not used: it varies (arrow, hand, crosshair).
- Minor redraws are grouped into one context line and do not need a description.

## D19. Compact transcript text by default

`get_transcript` returns `[mm:ss.s] sentence` lines by default (one line per sentence or
pause). The JSON format repeats nine fields per caption segment; on the 38-minute test
video it was about 72,000 tokens against about 9,400 for the text. JSON stays available
with `format="json"` for word timings and segment ids.
