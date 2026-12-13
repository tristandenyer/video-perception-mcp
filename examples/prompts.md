# Sample agent prompts

Use the built-in MCP prompt for a full investigation:

```
/mcp__video-perception__investigate_video  source="~/Movies/clip.mp4" question="What causes the glass to fall?"
```

(Claude Code exposes MCP prompts as slash commands; other clients list them in their MCP menu.)

Direct requests that work well:

- "Inspect ~/Movies/rocket.mov. Find the moment of ignition, then step through it at native
  frame rate and describe the sequence of events with timestamps."
- "Watch https://www.youtube.com/watch?v=... and tell me what is visually demonstrated that
  the narrator never says. Cite timestamps and say which parts you actually looked at."
- "Use the software_tutorial profile on the 2:10–2:40 section of tutorial.mp4 and list every
  menu item clicked, in order. Read small text with a crop if needed."
- "In match.mp4, track the ball from 0:41.2 (it is at the centre of the frame) until it
  leaves the frame. Report when it was occluded."
- "Compare the frames at 0:12, 0:13 and 0:14 of demo.mp4 and tell me what changed on screen."
- "Is the impact sound at the same time as the visible impact? Give both timestamps."
- "Describe this gameplay clip so a game developer could rebuild the jump mechanic: camera,
  timing, animation phases, effects and sound. Do not guess physical units."

What to expect in a good answer:
- timestamps (and `frame_id`s) for each claim,
- a statement of which ranges were viewed and at what frame rate,
- whether the transcript was published captions, automatic captions or local transcription,
- a clear line between what was seen, what was measured, and what was inferred.
