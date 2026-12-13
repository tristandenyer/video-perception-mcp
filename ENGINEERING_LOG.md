# Engineering log

## 2026-12-12: initial build

### Environment found
- Empty repository (only `CLAUDE.md`), Apple M5, macOS 27.2.1, Homebrew Python 3.14 and 3.12,
  uv 0.10.4, ffmpeg 9.0.2. No yt-dlp, Tesseract or Deno installed system-wide.
- Claude Code 2.1.345 and Codex CLI 0.172.0 installed.

### Research and verification (against installed packages, not memory)
- `mcp` 2.3.0: `FastMCP` renamed `MCPServer`; sync tools run in worker threads
  (`anyio.to_thread`); `Image` helper and `ImageContent`; `Client` accepts an `MCPServer`
  in-process or `StdioServerParameters`; `streamable_http_app()` auto-enables DNS-rebinding
  protection for localhost.
- `google-genai` 3.9.0: `types.VideoMetadata(start_offset, end_offset, fps)`,
  `Part(file_data=FileData(file_uri=...))`, usage metadata fields, `response_json_schema`.
  Gemini docs: public YouTube URLs accepted, default sampling 1 fps. Current model names
  could not be confirmed from official pages, so the model is configurable.
- `faster-whisper` 1.2.1 `transcribe()` signature (word timestamps, VAD filter).
- PyAV 19.1.0: `frame.rotation`, `reformat(width, height, format, interpolation)`,
  `seek(offset, stream=..., backward=True)`, `AudioResampler`, `HWAccel` (VideoToolbox).
- OpenCV 5.1 headless: trackers MIL/Nano/Vit/DaSiamRPN only (no CSRT/KCF).
- Client support for image results: Claude Code passes MCP images to the model; Codex
  added it in PR #5600; ChatGPT needs a public HTTPS endpoint and image blocks are reported
  unreliable there.

### Built
- Package `video_perception_mcp`: config, models (evidence model, inference levels), security,
  SQLite store, PyAV media layer, source adapters (local, direct URL, YouTube), analysis
  modules (visual index/scenes, motion/camera, audio, transcript, OCR, tracking, compare,
  contact sheets), profiles, Gemini provider, `VideoService`, MCP server (20 tools + 1
  prompt), CLI, synthetic media generator.
- 90 tests, benchmarks, documentation set.

### Problems found and fixed
| Problem | Cause | Fix |
|---|---|---|
| Store init crashed ("cannot commit - no transaction") | `executescript` and `PRAGMA journal_mode` inside an explicit transaction | run schema on a separate connection outside the transaction wrapper |
| No motion found for a square moving the whole video | adaptive threshold assumed the median frame is still | fixed noise-floor threshold (0.1 % of pixels after blur and morphology) |
| Rock's flight reported as camera "rotate" | only corners in a flat scene were on the rock, so RANSAC fitted the rock | spread check on inliers, phase-correlation fallback, compensation check (D7) |
| False camera "pan" in a flat scene | phase correlation locked onto the moving square | keep camera estimate only if compensation removes ≥40 % of changed pixels |
| Tracker never reported the occlusion | a flat-coloured template has no texture, so NCC was meaningless | context margin around flat templates |
| Tracker stuck on empty sky after the rock left | context margin made the template mostly static background; rock rotates | hybrid tracker: velocity-predicted search, object-only template when textured, motion+colour blob cue, strict reacquisition (D8) |
| OpenCV MIL tracker drifted and never recovered | not suited to fast small objects | not used |
| Impact sound labelled "high-frequency" | spectral centroid pulled up by broadband noise | label from share of power below 300 Hz |
| MCP tool registration failed | a type alias defined inside a function cannot be resolved with postponed annotations | moved alias to module level |
| Contact sheet front-loaded (12 of 16 frames in the first 7 s of a 19 s video) | uniform fill walked forward and stopped at the count | farthest-point fill |
| Cached local videos skipped the allowed-folders check | id cache lookup ran before path validation | validate the path first; regression test |
| `get_frames` past the last frame returned nothing | duration includes the last frame's display time | fall back to the nearest real frame |
| PyAV deprecation warning | `VideoStream.thread_type` | `codec_context.thread_type` |

### Measurements
- Software vs VideoToolbox decode via PyAV, 1080p: 2,674 fps vs 339 fps (D4).
- Benchmarks: docs/BENCHMARKS.md.

### Live checks (manual)
- YouTube "Me at the zoo" (`jNQXAC9IVRw`, 19 s): downloaded (320x240 AV1, AAC), published
  English captions found and labelled `published_captions`, chapters and description
  captured and marked untrusted, overview contact sheet correct. yt-dlp warned that no
  JavaScript runtime is installed (Deno). The description field of this video contained
  unrelated text, a reminder that metadata is untrusted.
- Claude Code: reads the project `.mcp.json` (`claude mcp get video-perception` shows the
  stdio command); status "pending approval" until the user approves it interactively.

### Test results
- `uv run pytest -q`: 90 passed (Apple M5), about 8 s.

### Remaining
- See PLANS.md roadmap. First item: real-client sessions in Claude Code and Codex.


## 2026-12-12 (later): compact transcript and descriptive transcript

### Built
- `get_transcript` text format (default): about 9,400 tokens for a 38-minute video
  instead of about 72,000 as JSON.
- `analysis/screen.py`: screen changes every 0.5 s (view change, scroll, drawn mark,
  masked constantly changing areas), speech cues ("here", "this line", "look at", ...),
  dense pointer search around each cue, sentence merging.
- `get_descriptive_transcript` and `describe_moments` tools; CLI `descriptive-transcript` and `describe`.
- Synthetic `screen_tutorial` video: webcam noise, moving pointer, a price label that
  follows the pointer on the axis (decoy), an orange circle drawn during "right here",
  a cut. Six new tests.
- Fixed: replacing an observation left its old text in the search index.

### Problems found on the real video and fixes
| Problem | Cause | Fix |
|---|---|---|
| Orange "mark" reported where nothing was drawn | chart scrolled; orange candles moved | phase-correlation scroll check; wide spread of changes = redraw |
| Dozens of "pointer" blobs per frame pair | price and date labels redraw as the mouse moves | dense pointer search around the words instead of 0.5 s differences |
| Pointer placed on the right price axis | the price label follows the mouse vertically | reject paths that move along one line (robust 10th-90th percentile spread) |
| Slow pointer not found in the test video | at 100 ms steps the pointer overlaps its own previous position | also compare with frames 200 ms away |
| Images spent on chart redraws | redraws ranked like new screens | only spoken references and new screens need a look; redraws grouped |

### Measurements (Apple M5, 38-minute 720p60 screen recording, automatic captions)
- First full pass of the descriptive transcript, all 8 pages: 40 s; cached repeat: 3 s.
- Text for the whole video: about 18,000 tokens. Moments needing a look: 66
  (56 spoken references, 10 new screens); a pointer path was found for 45 of the 56.
- Pointer positions checked by eye on 7 moments between 3:00 and 6:00: all 7 on the
  chart element the speaker was talking about.

### Test results
- `uv run pytest -q`: 96 passed, about 8 s.
