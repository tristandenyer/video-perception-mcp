# Architecture

## Goal

Give an agent the means to watch a video the way a careful person does: get the gist, then
pause, rewind, zoom in, step frame by frame through the moment that matters, and check
what was heard against what was seen. The server does the decoding, measuring and
bookkeeping. The agent's own vision model does the seeing and the reasoning.

## Layers

```
 MCP client (Claude Code, Codex, ...)          CLI (video-perception-mcp ...)
          │ stdio / Streamable HTTP                     │
          ▼                                             ▼
 server.py ── tools + investigate_video prompt ─► engine.VideoService ◄─┘
                                                     │
      ┌──────────────┬──────────────┬────────────────┼───────────────┬──────────────┐
      ▼              ▼              ▼                ▼               ▼              ▼
  sources/        media.py      analysis/         profiles.py    providers/      store.py
  local, http,    PyAV decode   visual, motion,   named param    gemini         SQLite + files
  youtube         frames/audio  audio, ocr,       sets                          (cache, jobs,
                                transcript,                                       FTS search)
                                tracking, compare,
                                contact_sheet
```

| Module | Responsibility |
|---|---|
| `server.py` | MCP tool definitions (typed with Pydantic), content rendering (JSON text block, then image blocks each preceded by a caption), the `investigate_video` prompt, stdio and Streamable HTTP transports, bearer-token check. |
| `engine.py` | `VideoService`: every operation, caching, background jobs, response-size limits, coverage statements, provenance labels. The CLI and the MCP server both call it. |
| `sources/` | Adapters that turn a reference into a local decodable file and a stable `video_id`. New platforms implement `SourceAdapter` and register in `get_adapters()`. |
| `media.py` | All decoding, through PyAV (libav). Random access by timestamp, sequential sampling on a fixed time grid, rotation handling, audio resampling to 16 kHz mono. |
| `analysis/visual.py` | Visual index (one sequential pass), perceptual hash, HSV histograms, cut detection and frame-accurate cut refinement, brief-event candidates. |
| `analysis/motion.py` | Camera motion (similarity transform from tracked corners, with a spread check and a phase-correlation fallback, verified by compensation), camera-compensated object motion, optical flow, interval grouping, camera labels. |
| `analysis/audio.py` | Loudness envelope, silence, transients (spectral flux + level rise), level changes, low-band energy share. |
| `analysis/transcript.py` | WebVTT/SRT parsing with provenance; local transcription with faster-whisper. |
| `analysis/ocr.py` | Apple Vision OCR (macOS), Tesseract fallback; boxes mapped back to full-frame coordinates. |
| `analysis/tracking.py` | Appearance (NCC template) + motion/colour blob tracker with velocity prediction and loss reporting. |
| `analysis/compare.py` | SSIM, changed regions, histogram and hash distances between frames. |
| `analysis/contact_sheet.py` | Grids of real frames with timestamp labels. |
| `profiles.py` | Inspection profiles (general, lecture, software_tutorial, physical_motion, gameplay, visual_design, forensic) and custom profiles from JSON. |
| `providers/` | Provider interface and the optional Gemini provider. |
| `store.py` | SQLite schema and access: videos, visual index samples, artifacts (JSON cache), transcripts, OCR, observations, full-text index, jobs, provider usage. |
| `synth.py` | Synthetic test videos with ground truth. |

## Data flow for a new video

1. **Resolve** (`sources/`): local paths are checked against allowed roots and hashed
   (SHA-256 of the content gives `v_<hash>`; identical files share an id). YouTube ids give
   `yt_<id>` without downloading, so cached videos are found immediately. Direct URLs are
   downloaded with a size cap and hashed (`u_<hash>`).
2. **Probe** (`media.probe`): duration, size, fps, codecs, rotation, audio and subtitle
   streams, first-frame timestamp (the timeline origin). One frame is decoded to prove the
   stream works; corrupt files fail here with a clear message.
3. **Captions**: caption files fetched by yt-dlp or found next to a local file are parsed
   and stored with provenance (`published_captions`, `automatic_captions`,
   `sidecar_captions`).
4. **Visual index** (pass 1, reconnaissance): one sequential decode. On *every* decoded
   frame, a 32-px-wide grey image is differenced against the previous frame, keeping the
   largest change between samples (`max_frame_diff`). At a sparse grid (250 ms for ≤2 min,
   500 ms ≤20 min, 1 s ≤1 h, 2 s beyond) it stores a perceptual hash, HSV histogram distance,
   sample-to-sample difference, brightness and edge density. This is cheap (thousands of
   frames per second on Apple Silicon) and means a brief event between samples is still
   recorded.
5. **Audio analysis**: decode to 16 kHz mono once (cached as `.npy`), then measure.
6. Videos up to 20 minutes are indexed before `inspect_video` returns; longer videos are
   indexed in the background while frame tools already work.

## Adaptive sampling (the four passes)

| Pass | Where | What happens |
|---|---|---|
| 1. Reconnaissance | visual index, `get_video_overview` | Sparse grid plus per-frame change; activity timeline, static periods, one contact sheet. |
| 2. Event detection | `candidate_events`, `detect_scenes`, `detect_motion`, audio events | Scene cuts (refined to the exact frame by decoding every frame between the two straddling samples), brief visual changes, activity peaks, audio transients and level changes; each event comes with a suggested `[start, end, fps]` window. |
| 3. Targeted inspection | `inspect_segment` with a profile | Denser frames around events, plus transcript, audio, motion and OCR for the same interval. |
| 4. Agent-directed | `get_frames`, `get_frame`, `compare_frames`, `track_object` | Any range at any rate up to native; crops at source resolution; original-quality PNG. |

Frames are selected on a fixed time grid from actual decoded frames. If the requested
rate exceeds the source frame rate, the native frames are returned and a warning says so;
no frame is ever repeated or interpolated. Every frame response carries a coverage record
(first/last timestamp, effective fps, largest gap).

## Output shape

Every tool returns one JSON text block first (ids, timestamps, measurements, provenance,
warnings), then images. Each image is preceded by a short caption text block with its
timestamp, so the model can tie each picture to its time. `frame_id` is
`<video_id>@<pts_ms>` and is stable, so evidence can be cited and re-fetched later.

Response size is bounded: at most `MAX_FRAMES_PER_CALL` frames (48) and
`MAX_RESPONSE_IMAGE_BYTES` (12 MB) of image data per call; contact sheets put many moments
in one image to save context.

## Descriptive transcript

`get_descriptive_transcript` (engine `descriptive_transcript`, module `analysis/screen.py`), per call up
to 10 minutes:

1. Screen analysis per 60-second chunk, cached as `screen` artifacts: frames every 0.5 s at
   480 px; per frame pair, changed blobs; grid cells that change in more than 30% of pairs
   are masked (webcam, live data); each pair is a new view, a scroll (phase correlation), a
   redraw (changes spread across the screen), or local blobs (drawn mark = new strongly
   coloured pixels).
2. Speech cues: phrases that point at the screen, timed by word timestamps or by position
   inside the caption.
3. Moments: new views, spoken references (with a drawn mark within 3 s before / 2 s after,
   and a pointer path from 10 fps sampling within 1.2 s, cached as `pointer` artifacts),
   unlinked large marks, grouped redraws.
4. Large on-screen text for new views via the OCR cache.
5. Text timeline (SAY / VIEW / POINT / MARK / SEEN / NOTE) plus one frame per moment that
   still needs a description. `describe_moments` stores descriptions as observations of
   type `moment_description`; later calls print them as SEEN lines and attach no image.

## Provenance and claim types

`InferenceLevel` in `models.py` labels every result:

| Level | Used for |
|---|---|
| `direct_observation` | Frames and audio returned to the agent; published or sidecar captions as text. |
| `computed_measurement` | Deterministic algorithm output: diffs, flow, hashes, audio levels, tracking. |
| `model_interpretation` | ML output: OCR, ASR, automatic captions, external model claims (Gemini claims are downgraded from "direct" to this). |
| `inference`, `hypothesis`, `unknown` | Agent-recorded conclusions and labels such as "thump-like". |

`confidence` is null unless a method produces a real score, and `confidence_kind` says what
the number is (e.g. NCC appearance similarity, OCR engine confidence).

## Storage

```
<data_dir>/index.sqlite3                 one WAL-mode SQLite database
<data_dir>/videos/<video_id>/source.*    downloaded sources only (local files are not copied)
<data_dir>/videos/<video_id>/*.vtt       captions fetched with the source
<data_dir>/videos/<video_id>/audio16k.npy  decoded audio for analysis
<data_dir>/profiles.json                 optional custom profiles
```

Tables: `videos`, `samples` (visual index), `artifacts` (JSON results keyed by
`(video_id, kind, parameters)`, so identical requests are answered from cache),
`transcript_segments`, `ocr_lines`, `text_index` (FTS5 over transcripts, OCR and
observations), `observations`, `jobs`, `provider_usage`.

## Concurrency and jobs

Tool calls run in worker threads (the MCP SDK runs synchronous tools off the event loop).
Long work (indexing long videos, audio analysis, transcription) runs in a small thread pool
(`MAX_CONCURRENT_JOBS`, default 2) with progress stored in `jobs`. A per-video, per-job lock
prevents duplicate work. Jobs left `running` by a crash are marked `interrupted` on the
next start and can be rerun. Results are written in a single transaction or atomically
renamed, so an interrupted job leaves no half-written artifact.

## Extending

- **New source**: implement `SourceAdapter` (`matches`, `stable_id`, `resolve`) in
  `sources/`, add it to `get_adapters()`. Return a `SourceError` with a message that says
  what to do when access fails.
- **New provider**: implement `VideoProvider` (`available`, `analyze`) in `providers/`;
  return `ProviderResult` with token usage and a plain statement of what data left the
  machine.
- **New perception module**: put it in `analysis/`, expose it through a `VideoService`
  method that caches by parameters, labels its inference level, and a tool in `server.py`.
