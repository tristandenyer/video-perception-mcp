# Testing

## Run

```bash
uv run pytest -q                 # everything, including the slow transcription test (~10 s on Apple M5)
uv run pytest -q -m "not slow"   # skip the test that downloads a whisper model
```

The synthetic media is generated into a temporary directory once per test session
(`tests/conftest.py`). To look at it yourself: `uv run video-perception-mcp make-test-media` (writes to `<data folder>/test-media`).

## Synthetic videos with ground truth (`src/video_perception_mcp/synth.py`)

Every video writes a `<name>.truth.json` file. Tests compare tool output with these values,
so they check correctness, not only that functions return data.

| Video | What it contains | Ground truth used by tests |
|---|---|---|
| `moving_occlusion` | Red square moving left to right at constant speed, passing fully behind a blue pillar. No audio. | Positions every 500 ms; fully-hidden interval 2900–3300 ms. |
| `bounce_collision` | Ball bouncing twice; one block hits another at 4.0 s; a click in the audio at each contact. | Contacts at 1000, 2000, 4000 ms. |
| `scenes_text_flash` | Four scenes with hard cuts; on-screen text that changes; a white flash lasting 3 frames (100 ms) between index samples. | Cuts at 2000/4500/7000 ms; flash 5733–5800 ms; text per interval. |
| `narration_contradiction` | macOS `say` narration "the red ball … rolls to the left" while a blue ball moves to the right; a sidecar `.vtt`. | Sentence, speech start, true colour and direction. Skipped where `say` is missing. |
| `cliff_throw` | Reference scene: figure on a cliff throws a rotating rock onto ice; cracks, hole, splash, camera shake, low thump at impact; no speech. | Release 1500 ms, impact 3200 ms, shake 3200–3800 ms, impact point. |
| `corrupted.mp4`, `not_a_video.txt` | Broken and wrong-type inputs. | Must fail with clear messages. |

## What is covered

| Area | Tests |
|---|---|
| Ingestion, metadata | duration, size, fps, audio presence; identical content gives the same id; absolute paths not exposed |
| Timestamp accuracy | exact pts for 6 timestamps; nearest-frame rule; past-end handling; `mm:ss` parsing |
| Frame extraction | real JPEG/PNG bytes; width; crop at source resolution; original quality; rotation metadata (90°) |
| Sampling | 0.1/0.5/1/2/5/10 fps spacing; rates above native return native frames without duplicates; frame caps; byte budget; the 3-frame flash is missed at 1 fps and found at native rate |
| Scene detection | cuts within one frame of truth; no false cuts in continuous shots |
| Brief events | the 100 ms flash appears in overview candidate events with an inspection window that contains it |
| Motion | object-motion gap equals the occlusion within 150 ms; no false camera motion in a static shot; camera shake detected, labelled `shake`, separate from the rock's motion |
| Tracking | position error ≤ 6 px while visible; loss reported over the occlusion; reacquired afterwards; rock followed from release to impact and reported lost at impact |
| Audio | transients within 30 ms of each click; impact thump within 30 ms and labelled as a hypothesis; silences; missing audio |
| Audio–visual alignment | the frame at the collision click shows the blocks touching |
| OCR | three text states read exactly; text change flagged; box position; OCR becomes searchable |
| Transcripts | VTT rolling-caption cleanup, SRT, sidecar provenance; local faster-whisper transcription with word timestamps |
| Narration vs visuals | transcript says red/left, frames show blue/left-to-right |
| Compare | changed region contains the flash; diff map returned |
| Caching | index built once; motion results reused; repeated provider question answered from cache |
| Interrupted processing | running jobs are marked `interrupted` after a restart and can be rerun |
| Cache management | clear keeps local sources; LRU eviction protects the active video |
| Security | path traversal, symlink escape, allowed roots, id validation, SSRF (9 URL forms), FTS injection, bearer token |
| MCP | tool list and schemas, prompt text, image content blocks with valid images, caption blocks, errors as `isError`, observations; real stdio and Streamable HTTP subprocess round trips (HTTP rejects requests without the bearer token) |
| Providers | Gemini disabled by default; local upload refused without authorization (nothing uploaded); failures reported and recorded; success path with a fake client: usage, cost, provenance downgrade, upload deleted, cache |
| Reference use case | `test_reference_cliff_throw.py` follows the investigation workflow end to end |

## Results (2026-12-12, Apple M5, macOS 27.2.1, Python 3.12.14)

`125 passed` in about 12 s (`uv run pytest -q`), including the slow transcription test.

## Not covered by automated tests

- Live YouTube downloads (network; tested manually on 2026-12-12 with a 19-second and a
  38-minute public video).
- Live Gemini calls (cost; only a fake client is tested).
- Real MCP clients (Claude Code, Codex, ChatGPT); see docs/CLIENTS.md for what was verified.
- Long videos (hours); benchmarks cover 2–5 minute HD files.
- Tesseract fallback (not installed on the test machine).
