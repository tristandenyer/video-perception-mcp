# Demo: a bug-report video becomes a code fix

A teammate records their screen and says "look at this number right here, that can't be
right." They never say which number. An AI agent with video-perception-mcp watches the
recording, sees what they point at, finds the cause in the code and fixes it, with no
person in the loop.

## What is in this folder

| File | What it is |
|---|---|
| [`app/`](app/) | A one-page shop checkout with a real bug: choosing Express shipping shows a total of $547.50 instead of $61.50. |
| [`bug-report.mp4`](bug-report.mp4) | The 24-second narrated screen recording of the bug (made by `record_demo.mjs`). |
| [`prompt.txt`](prompt.txt) | The exact prompt given to the agent. |
| [`agent-report.md`](agent-report.md) | The agent's report, unedited. |
| [`agent-fix.diff`](agent-fix.diff) | The change the agent made. |
| [`record_demo.mjs`](record_demo.mjs) | Rebuilds the video (macOS: Google Chrome, ffmpeg, `say`, `puppeteer-core`). |

## Run it yourself

1. Install video-perception-mcp (see the main [README](../../README.md)).
2. Copy `app/` and `bug-report.mp4` into an empty folder and `cd` into it.
3. Save this as `mcp.json` in that folder, with your own paths:

   ```json
   {"mcpServers": {"video-perception": {"type": "stdio", "command": "uv",
     "args": ["run", "--directory", "/ABSOLUTE/PATH/TO/video-perception-mcp", "--quiet", "video-perception-mcp", "serve"],
     "env": {"VIDEO_PERCEPTION_ALLOWED_ROOTS": "/ABSOLUTE/PATH/TO/THIS/FOLDER"}}}}
   ```

4. Run Claude Code without any manual steps:

   ```bash
   claude -p "$(cat /PATH/TO/prompt.txt)" \
     --mcp-config mcp.json --strict-mcp-config \
     --allowedTools "mcp__video-perception__*" Read Edit Glob Grep "Bash(node:*)"
   ```

## Measured result

One run on an Apple Silicon Mac, Claude Code 2.1.345, its default model (Claude Sonnet 5.5),
with an empty video cache. The local transcription model was already downloaded.

| | |
|---|---|
| Time, from command to finished report | **34 seconds**, including local speech transcription |
| Cost reported by Claude Code | **$0.20** |
| Tools the agent called | `inspect_video`, `transcribe_audio`, `get_processing_status`, `get_video_overview`, `get_descriptive_transcript`, then the file and `node` tools |
| Result | Correct cause (`cart.js:12` returned the shipping price as text, so `54 + "7.50"` became `"547.50"`), a one-line fix, and a check with `node` |

The descriptive transcript gave the agent this line, with the frame below attached:

```
[00:16.1] SAY Look at this number right here that can't be right. Can someone take a look?
[00:16.1] POINT m16100 speaker says "Look at this", "right here": pointer at x 0.91, y 0.46 (middle right)
```

![The frame the agent received: the pointer circles the $547.50 total](../../docs/assets/bug-demo-pointer.jpg)

## Honest notes

- This is one run on a small, purpose-built example. Real bug reports are messier, and
  results will vary from run to run.
- A first version of this demo exposed two problems in the tool, both fixed in 1.2.0:
  the pointer was reported where it passed through instead of where it settled, and an
  agent could miss that a video had untranscribed speech.
- The narration is a synthetic macOS voice, and the cursor is drawn by the recording script.
