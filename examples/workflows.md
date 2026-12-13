# Example workflows

Tool calls are shown as `tool(args)`. CLI equivalents are in brackets. Outputs below are
real results from this build unless marked otherwise.

## 1. Reference case: rock thrown from a cliff onto ice (no speech)

Video: `tests/media/cliff_throw.mp4` (synthetic, with ground truth).

1. `inspect_video(source="tests/media/cliff_throw.mp4")` → `video_id = v_660be53e3cba2d74646a`,
   7.0 s, 640x360, 30 fps, audio present, no captions.
2. `get_video_overview(video_id)` → one contact sheet; one scene; candidate events:
   ```
   00:03.200 audio_transient       inspect {start_s: 2.7, end_s: 3.7, fps: 15}
   00:03.500 visual_activity_peak  inspect {start_s: 3.0, end_s: 4.0, fps: 15}
   ```
3. `get_audio_events(video_id, kinds=["transient"])` → one transient at 3200 ms,
   "+46 dB within 30 ms … 72% of power below 300 Hz; spectrum low-frequency heavy
   (thump-like) (label is a hypothesis …)".
4. `get_frames(video_id, start=3.1, end=3.6, fps=30, as_contact_sheet=true)`
   [`video-perception-mcp frames v_660be… 3.1 3.6 --fps 30 --sheet`] → 16 consecutive native frames,
   coverage `{effective_fps: 30, max_gap_ms: 34}`. What the frames show: the rock rotating as
   it falls (3.100–3.167), contact with the ice at 3.200 (same frame time as the audio
   transient), a dark hole and radial cracks growing from 3.233, white splash particles
   rising from 3.233 and spreading through 3.600, and the cliff edge and figure shifting
   position between frames from 3.233 onward (camera shake).
5. `detect_motion(video_id, fps=15)` → object motion 1.5–4.4 s (rock flight, splash);
   camera motion 3.1–3.6 s labelled `shake`.
6. `track_object(video_id, start=1.5, end=3.5, region={x:0.2375, y:0.2056, w:0.05625, h:0.1}, fps=15)`
   → the rock is followed from (170, 92) px rising to about y=81 then falling to (452, 269);
   points are `tracked_by_motion` (the rotating rock no longer matches its template, so the
   motion+colour cue follows it); lost at 3233 ms (the rock disappears into the ice).
7. `record_observation(...)` for each finding, with frame ids and inference levels.

A good final answer separates: seen directly (frames 3.100–3.600), measured (impact sound
at 3.200 s, shake 3.1–3.6 s, trajectory in pixels), inferred (the rock broke through the
ice), and unknown (distance, mass, speed in m/s: no calibration reference). Coverage:
native 30 fps for 3.1–3.6 s, 15 fps for motion analysis over the whole clip, audio
inspected, no transcript.

For a game developer this gives: side-view static camera; arc with apex early in the
flight; rotation about 1.5 turns per second (count the pentagon's orientation across
frames); impact feedback layered as hole + radial cracks (grow over ~400 ms) + upward
particle spray (~1.5 s) + camera shake (~600 ms, decaying) + low thump on the impact frame.

## 2. Software tutorial: what did they click?

1. `inspect_video(...)`, `get_video_overview(...)`.
2. `detect_scenes(video_id)`; screen recordings often have few cuts, so also
   `get_contact_sheet(video_id, selection="motion")` to find UI changes.
3. `inspect_segment(video_id, start, end, profile="software_tutorial")` → PNG frames at
   1600 px, OCR on 4 frames with upscale 2, motion intervals (cursor, menus).
4. `read_screen_text(video_id, timestamps=[...], crop={...}, upscale=2)` for small menu text.
5. `compare_frames(video_id, [t_before, t_after])` → changed regions show which part of the
   UI changed.

## 3. Lecture: find where a formula is shown

1. `inspect_video`, `get_transcript(video_id, query="derivative")` to locate the spoken mention.
2. `read_screen_text(video_id, start=..., end=..., interval_s=5)`; then
   `search_video(video_id, query="dx")` searches the OCR text.
3. `get_frame(video_id, t, original=true)` to read the slide at full resolution.
4. Report if the slide content differs from what was said.

## 4. Narration versus evidence

`tests/media/narration_contradiction.mp4`: `get_transcript` (sidecar captions, or
`transcribe_audio` → local whisper) says "Watch the red ball as it rolls to the left side of
the screen." `get_frames(video_id, 0.5, 4.0, fps=1)` shows a blue ball moving from left to
right. The correct answer reports the contradiction and favours the frames.

## 5. Optional Gemini cross-check (needs consent)

```
analyze_video(video_id, question="List each physical event with timestamps", start=3, end=4)
```
- Off unless `VIDEO_PERCEPTION_ALLOW_CLOUD=1` and `GEMINI_API_KEY` are set.
- A local file also needs `authorize_upload=true` (ask the user first).
- Result observations are stored as `model_interpretation`; check their timestamps with
  `get_frames` before using them. *(Not run against the live API in this build.)*
