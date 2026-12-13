# Plans

## Phase status (2026-12-12)

| Phase | Scope | Status |
|---|---|---|
| 1. Functional MVP | ingestion (local, direct URL, YouTube), metadata, real frame retrieval, contact sheets, transcripts with provenance, caching, MCP stdio + HTTP, CLI | **done**, tested |
| 2. Intelligent inspection | scene detection (frame-accurate cuts), motion + camera motion, adaptive sampling (4 passes), OCR, `inspect_segment` | **done**, tested against ground truth |
| 3. Advanced perception | object tracking, audio events, text + perceptual-hash search, inspection profiles, local transcription | **done** except semantic visual embeddings and a bundled object detector (see roadmap) |
| 4. External providers | provider interface, Gemini (YouTube by URL, uploads with consent), privacy controls, usage/cost tracking, budget cap | **done**; tested with a fake client only, no live Gemini call made |
| Descriptive transcript (added) | compact transcript, screen-change analysis, speech cues linked to pointer and drawn marks, saved moment descriptions | **done**, tested on a synthetic screen recording and checked by eye on a real 38-minute video |
| 5. Hardening | benchmarks, security tests, install script, client compatibility, documentation | **mostly done**; real-client sessions not yet run (see docs/CLIENTS.md) |

## Prioritized roadmap

Ordered by value to the core goal (agents reaching evidence-based conclusions about video).

1. **Verify real clients end to end.** Approve the project server in Claude Code and run one
   investigation; run the same in Codex. Record results in docs/CLIENTS.md. (Needs the
   user: approval prompt, and model usage on their account.)
2. **Descriptive transcript follow-ups.** (a) Optional automatic descriptions of moments with Gemini
   when the user allows cloud use (one batched request per page, not per moment). (b) Mark
   detection is tuned on charts and synthetic video; test it on slides with laser pointers,
   whiteboard drawing and code editors. (c) Word timings from YouTube's caption format
   (json3) to place cues more precisely than the current position-in-caption estimate.
3. **Optional object detector plug-in** behind an interface (ONNX Runtime is already
   installed with faster-whisper), with a permissively licensed model, producing
   `model_interpretation` detections per frame and feeding search. Lets agents ask "when does
   a dog appear?" without viewing every frame.
4. **Semantic visual search** with optional local image embeddings (e.g. a CLIP-family
   model via ONNX), stored per index sample; `search_video(query=..., semantic=true)`.
5. **Gradual transition detection** (fades, dissolves) using a longer-window histogram
   slope, plus a content-change detector for screen recordings (UI changes without cuts).
6. **Streaming for very long videos**: progressive index results, keyframe-only
   reconnaissance for multi-hour files, and pagination for events.
7. **SSRF hardening**: connect to the validated IP directly to close the DNS-rebinding window.
8. **MLX-Whisper backend** for faster transcription on Apple GPUs; speaker diarization option.
9. **Audio event classification** (optional local model) to name sound categories as
   `model_interpretation`, separate from the measured transients.
10. **More sources**: Vimeo and other platforms through yt-dlp where permitted; screen
   recording ingestion; live stream segments (record a window, then analyse).
11. **Learned tracker** (e.g. OpenCV Vit/Nano with downloaded models) as an alternative cue,
    with re-identification after long occlusions.
12. **Embedded subtitle streams** (mov_text / SubRip inside MP4/MKV) extracted as captions.
13. **Linux and Windows packaging**; OCR fallback testing with Tesseract.

## Known limitations

- No semantic object labels from the server itself; the agent's vision model names things.
- Descriptive transcript: speech cues are found by phrase matching (English only); cue times inside a
  caption are estimated from the word's position in the caption (about ±1 s for automatic
  captions). A pointer that does not move near the words is not reported. Drawn marks are
  detected as new strongly coloured pixels; pale or grey annotations are missed.
- Scene detection targets hard cuts; fades/dissolves and cuts between near-identical shots can be missed.
- Camera-motion labels come from 2-D global transforms; strong parallax or a large moving
  foreground can mislabel. Rolling shutter is not modelled.
- The tracker follows one object from a box; it cannot re-identify an object that changes
  appearance completely, and a partly hidden object's box follows its visible part.
- Audio events are measurements; sources are not identified. Only the first audio track is analysed.
- OCR quality depends on resolution; small text needs `crop` + `upscale`.
- YouTube: public videos only; without Deno some formats may be unavailable; YouTube can rate-limit.
- Videos with variable frame rate: timestamps are exact, but "fps" in metadata is an average.
- No physical measurements (distance, speed, mass, force): there is no camera calibration.
- Gemini integration has not been exercised against the live API in this build.
