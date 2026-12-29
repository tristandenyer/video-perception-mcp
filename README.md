<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/tristandenyer/video-perception-mcp/main/docs/assets/wordmark-dark.png">
    <img alt="video-perception-mcp" src="https://raw.githubusercontent.com/tristandenyer/video-perception-mcp/main/docs/assets/wordmark-light.png" width="640">
  </picture>
</h1>

<!-- mcp-name: io.github.tristandenyer/video-perception-mcp -->

<p align="center"><strong>Let your AI agent watch videos, not only read transcripts.</strong></p>

<p align="center">
  <a href="https://github.com/tristandenyer/video-perception-mcp/releases"><img alt="Latest release" src="https://img.shields.io/github/v/release/tristandenyer/video-perception-mcp"></a>
  <a href="https://github.com/tristandenyer/video-perception-mcp/blob/main/LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-blue"></a>
  <img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-blue">
  <img alt="MCP server" src="https://img.shields.io/badge/MCP-server-0e7c6b">
</p>

`video-perception-mcp` is a local [Model Context Protocol](https://modelcontextprotocol.io)
(MCP) server that gives AI agents such as Claude Code, Codex, Claude Desktop and Cursor the
ability to look at video: real frames at any timestamp, frame-by-frame stepping, scene cuts,
motion, on-screen text, sound events, and a **descriptive transcript** that links "look right
here" in the narration to what was on screen at that moment.

Works with public YouTube and TikTok videos, Loom, Google Drive and Dropbox share links, direct video links and
local files (`.mp4 .mov .webm .mkv .avi`). Runs on your computer. No paid API needed.

**Cleans up after itself:** downloaded videos are deleted automatically after 7 days without
use. Your own video files are never deleted. [How cleanup works](#automatic-cleanup-of-downloaded-videos).

<p align="center">
  <img src="https://raw.githubusercontent.com/tristandenyer/video-perception-mcp/main/docs/assets/overview.png" width="900"
       alt="A YouTube trading lesson at 3:59 with a magenta box where the narrator says 'right here'; the descriptive transcript linking that phrase to the pointer and a saved description; a contact sheet of six moments; and the agent's answer naming what the speaker pointed at.">
</p>
<p align="center"><sub>Real output from this tool on a public YouTube lesson. The presenter's webcam is pixelated.</sub></p>

## Contents

- [Why](#why)
- [How it works](#how-it-works)
- [What it can do](#what-it-can-do)
- [Use cases](#use-cases)
- [Quick start: let your AI agent set it up](#quick-start-let-your-ai-agent-set-it-up)
- [Manual install](#manual-install)
- [Connect your AI client](#connect-your-ai-client)
- [Using it](#using-it)
- [The descriptive transcript](#the-descriptive-transcript)
- [How much it costs in tokens](#how-much-it-costs-in-tokens)
- [Automatic cleanup of downloaded videos](#automatic-cleanup-of-downloaded-videos)
- [Configuration](#configuration)
- [Privacy and security](#privacy-and-security)
- [Command line](#command-line)
- [Limitations](#limitations)
- [Versions and updates](#versions-and-updates)
- [Development](#development)
- [Documentation](#documentation)

## Why

Most video tools for AI agents fetch the transcript and stop there. That misses everything
that is shown and not said: the chart the speaker points at, the code on screen, the moment
the glass tips over, the text in a slide, the sound of an impact. A narrator who says "see
this line right here" gives a transcript reader nothing to work with.

This server gives the agent its own eyes on the video:

- **Real frames only.** Every image is a decoded frame with its exact timestamp. Nothing is
  generated, interpolated or repeated.
- **The agent decides where to look.** Start with a contact sheet of the whole video, then
  zoom into any moment, up to every native frame (60 fps video gives 60 frames per second).
- **Measurements, not guesses.** Scene cuts to the exact frame, camera motion versus object
  motion, audio transients to within about 30 ms, OCR with positions.
- **Evidence and honesty built in.** Results say how they were obtained (seen, measured,
  model interpretation, inference) and what was not looked at, so the agent can report its
  coverage instead of overstating what it saw.

## How it works

```mermaid
flowchart LR
    user(["You"])
    agent["AI agent<br/>Claude Code, Codex,<br/>Cursor, ..."]
    src["YouTube, TikTok, Loom, Drive, Dropbox<br/>video URL<br/>local file"]
    gemini["Gemini API<br/>optional, off by default,<br/>only with your consent"]

    user <-->|"question ⇄ answer<br/>with timestamps"| agent
    agent <-->|"MCP tool calls ⇄<br/>real frames,<br/>measurements, text"| server

    subgraph pc["Your computer"]
        server["video-perception-mcp"]
        ingest["Ingest<br/>download or open,<br/>metadata, captions"]
        index["Index<br/>scene cuts, screen<br/>changes, audio levels"]
        cache[("Cache<br/>SQLite + files")]
        subgraph tools["Tools the agent calls"]
            direction TB
            see["See<br/>exact frames, sequences,<br/>contact sheets"]
            measure["Measure<br/>motion, camera, sound,<br/>on-screen text, tracking"]
            readt["Read<br/>transcript, descriptive<br/>transcript, search"]
        end
        server -->|"first use"| ingest --> index --> cache
        server --> tools
        cache --> tools
    end

    src --> ingest
    server -.-> gemini
```

1. You give your AI agent a video and a question.
2. The agent calls this server's tools over MCP. The first time a video is used, the server
   downloads or opens it and builds an index (scene cuts, screen changes, audio levels),
   cached on your computer. Downloads are [deleted after 7 days without use](#automatic-cleanup-of-downloaded-videos).
3. The tools return real frames, measurements and text. The agent looks at the frames
   itself, and can save what it saw (`describe_moments`) so later answers need no images.
4. The agent answers with timestamps and says which parts of the video it checked.

Main components: PyAV (FFmpeg) for exact frame decoding, OpenCV for motion, tracking and
screen changes, yt-dlp for public YouTube videos, faster-whisper for local speech-to-text,
Apple Vision or Tesseract for on-screen text, SQLite for the cache.

Only two parts use machine learning models, both on your computer: speech-to-text (when a
video has no captions) and on-screen text recognition. Everything else is standard
computer vision and signal processing. The optional Gemini integration is the only part
that can send data out, and it is off unless you turn it on.

Details: [ARCHITECTURE.md](https://github.com/tristandenyer/video-perception-mcp/blob/main/ARCHITECTURE.md). Why each choice was made:
[DECISIONS.md](https://github.com/tristandenyer/video-perception-mcp/blob/main/DECISIONS.md).

Speed on an Apple M5: a 5-minute 720p video is ready in about 3–6 seconds; one frame takes
about 30–50 ms; repeated requests are served from cache. More:
[docs/BENCHMARKS.md](https://github.com/tristandenyer/video-perception-mcp/blob/main/docs/BENCHMARKS.md).

## What it can do

| You want the agent to... | Tool |
|---|---|
| Open a YouTube, TikTok, Loom, Google Drive or Dropbox link, a direct video URL or a local file | `inspect_video` |
| See the whole video in one image, with scenes and events to check | `get_video_overview` |
| See the exact frame at a timestamp, cropped, or at original resolution | `get_frame` |
| Step through a moment at 0.1–60 fps or every native frame | `get_frames` |
| See many moments in one image | `get_contact_sheet` |
| Get frames, speech, sound, motion and on-screen text for one interval in one call | `inspect_segment` |
| Follow a talk or tutorial as a viewer would: speech + what was shown + what was pointed at | `get_descriptive_transcript`, `describe_moments` |
| Read the transcript (compact text by default), or transcribe locally if there are no captions | `get_transcript`, `transcribe_audio` |
| Use a transcript you already have (Zoom, Teams or notetaker export), with speaker names | `attach_transcript` |
| Find scene cuts | `detect_scenes` |
| Find when things move, and whether the camera pans, zooms or shakes | `detect_motion` |
| Find impacts, clicks, silences and volume changes | `get_audio_events` |
| Read on-screen text | `read_screen_text` |
| Measure what changed between frames | `compare_frames` |
| Follow an object through the video | `track_object` |
| Search speech, on-screen text and saved notes; find similar-looking moments | `search_video` |
| Save a finding with its evidence | `record_observation` |
| Optionally ask Google Gemini about the video (off by default, needs consent) | `analyze_video` |
| Check background jobs, list or clear the cache | `get_processing_status`, `list_cached_videos`, `clear_video_cache` |

It also provides an MCP prompt, `investigate_video`, that walks the agent through an
evidence-based method and ends with a coverage report.

## Use cases

Meeting and note-taking tools tell you what was said. This lets your agent act on what was
shown, on your own computer.

- **Bug-report recordings to fixes.** Someone records "I click here, and then this
  happens." The agent reads the error on screen, sees what was clicked, and fixes the code
  in your repository.
- **Design and product reviews to tickets.** "Move this up, this label is wrong": each
  "this" is linked to the element on screen, so every ticket says exactly what to change.
- **Recorded walkthroughs to runbooks.** The agent writes the exact commands and settings
  that were shown on screen, which speech usually leaves out.
- **Training recordings to step-by-step guides**, with the timestamp of each step.
- **Confidential recordings.** Transcription and analysis run locally. Nothing is uploaded
  unless you turn on cloud analysis.

Works with recordings saved as files (Zoom local recordings, which are readable by default
from `Documents/Zoom`; screen recordings), YouTube links, and Loom, Google Drive and Dropbox
share links. [Meeting and recording products](https://github.com/tristandenyer/video-perception-mcp/blob/main/docs/RECORDING_SOURCES.md) has short instructions for
Zoom, Google Meet, Teams, Vimeo, Webex and others. It does not join live meetings. It shows
who said what when the recording comes with a transcript file from Zoom, Teams or your
notetaker (`.vtt` or `.srt`): save it next to the video with the same name, or ask the agent
to attach it. It works alongside your notetaker, adding what was on screen to what was said.

TikTok: paste the link, including short share links (`tiktok.com/t/...`). It works when the
video is public and its creator allows downloads. TikTok's terms restrict automated
downloading, so check that your use is allowed. Instagram and similar apps: save the video with
the app's own download button, then analyze the file.

### Example: a bug video becomes a fix in 34 seconds

A 24-second screen recording: the narrator sets quantity 3, picks Express shipping and says
"look at this number right here, that can't be right." They never say the number. One
command, with no further input:

```bash
claude -p "$(cat prompt.txt)" --mcp-config mcp.json --allowedTools "mcp__video-perception__*" Read Edit Glob Grep "Bash(node:*)"
```

The agent transcribed the speech locally, read the descriptive transcript, and got the frame
the narrator pointed at:

```
[00:16.1] SAY Look at this number right here that can't be right. Can someone take a look?
[00:16.1] POINT m16100 speaker says "Look at this", "right here": pointer at x 0.91, y 0.46 (middle right)
```

<img src="https://raw.githubusercontent.com/tristandenyer/video-perception-mcp/main/docs/assets/bug-demo-pointer.jpg" alt="The frame the agent received: the pointer circles a wrong total of $547.50" width="560">

It reported that the total was $547.50 instead of $61.50, found the cause (`cart.js:12`
returned the shipping price as text, so `54 + "7.50"` became `"547.50"`), made a one-line
fix, and checked it with `node`.

| | Measured (one run) |
|---|---|
| Time, from command to finished report | 34 seconds |
| Cost reported by Claude Code (Claude Sonnet 5.5) | $0.20 |
| People involved after the recording | none |

Doing the same by hand (watch, reproduce, trace the code, fix, test) is roughly 10 to 15
minutes for an example this small. That is our estimate, not a measurement. The video, app,
prompt, unedited agent report and steps to rerun it are in
[examples/bug-demo](https://github.com/tristandenyer/video-perception-mcp/blob/main/examples/bug-demo/).

## Quick start: let your AI agent set it up

If you use an AI coding agent (Claude Code, Codex, Cursor, Gemini CLI...), paste this into it:

> Set up the video-perception-mcp server for me by following
> https://github.com/tristandenyer/video-perception-mcp/blob/main/docs/AGENT_SETUP.md
> and connect it to [name your AI client].

The agent checks your computer, installs the server, connects your client, runs a test
video, and tells you what it did. It will ask before installing system packages.

## Manual install

**Requirements**

| | |
|---|---|
| Operating system | macOS: tested on Apple Silicon. Linux and Windows: install steps below; not yet tested by the project. Reports welcome. |
| [uv](https://docs.astral.sh/uv/) | Python package manager. Installs Python 3.12 for you if needed. |
| ffmpeg | Needed to download YouTube videos. |
| Disk | About 400 MB for dependencies; the speech-to-text model downloads on first use (75–500 MB depending on size); downloaded videos are kept until 7 days after their last use (limit 20 GB). |
| Optional: Deno | Helps YouTube downloads for some videos. |
| Linux and Windows: Tesseract | Reads on-screen text. macOS uses its built-in text recognition instead. Without it, everything except on-screen text reading still works. |

### macOS

```bash
brew install uv ffmpeg deno
git clone https://github.com/tristandenyer/video-perception-mcp
cd video-perception-mcp
./scripts/install.sh
```

`install.sh` installs the dependencies (including local speech-to-text and text recognition)
and runs `video-perception-mcp doctor`, which checks every dependency. First install takes
1–3 minutes.

### Linux

Not yet tested by the project. Debian and Ubuntu:

```bash
sudo apt install git ffmpeg tesseract-ocr
curl -LsSf https://astral.sh/uv/install.sh | sh      # installs uv; open a new terminal afterwards
git clone https://github.com/tristandenyer/video-perception-mcp
cd video-perception-mcp
./scripts/install.sh
```

Fedora: `sudo dnf install git ffmpeg tesseract` (ffmpeg comes from the RPM Fusion
repository). Arch: `sudo pacman -S git uv ffmpeg tesseract tesseract-data-eng deno`.
Deno for other distributions: https://docs.deno.com/runtime/getting_started/installation/.

### Windows

Not yet tested by the project. In PowerShell:

```powershell
winget install --id astral-sh.uv
winget install --id Git.Git
winget install --id Gyan.FFmpeg
winget install --id UB-Mannheim.TesseractOCR
winget install --id DenoLand.Deno                    # optional
# Open a new PowerShell window so the new commands are found, then:
git clone https://github.com/tristandenyer/video-perception-mcp
cd video-perception-mcp
uv sync --all-extras
uv run video-perception-mcp doctor
```

`scripts/install.sh` is a bash script, so Windows uses the two `uv` commands instead. If
`doctor` reports that Tesseract is missing, add its folder (usually
`C:\Program Files\Tesseract-OCR`) to your `PATH` and open a new window.

On Windows, separate folders in `VIDEO_PERCEPTION_ALLOWED_ROOTS` with `;` instead of `:`, and
in JSON client configs write paths with forward slashes (`C:/Users/you/video-perception-mcp`)
or doubled backslashes (`C:\\Users\\you\\video-perception-mcp`).

### Check it works

```bash
uv run video-perception-mcp make-test-media
```

This makes small test videos on your computer and prints their folder plus the next command
to run (`video-perception-mcp inspect ".../test-media/scenes_text_flash.mp4"`). Run that
command with `uv run` in front; it prints a `video_id` and the scenes it found.

### Or install with pip

The package is on [PyPI](https://pypi.org/project/video-perception-mcp/). It needs Python 3.12
or newer; ffmpeg, Deno and Tesseract are still installed separately (see the table above).

```bash
python3.12 -m venv ~/.venvs/video-perception
~/.venvs/video-perception/bin/pip install "video-perception-mcp[all]"
~/.venvs/video-perception/bin/video-perception-mcp doctor
```

Then the client's command is `~/.venvs/video-perception/bin/video-perception-mcp serve`
(write out the full path in place of `~`). To update: `pip install -U "video-perception-mcp[all]"`.
To run without installing, use `uvx` (see [docs/CLIENTS.md](https://github.com/tristandenyer/video-perception-mcp/blob/main/docs/CLIENTS.md)).

## Connect your AI client

The client starts the server with this command (replace the path with your clone's folder;
get it with `pwd`):

```
uv run --directory /ABSOLUTE/PATH/TO/video-perception-mcp --quiet video-perception-mcp serve
```

**Claude Code**

```bash
claude mcp add video-perception --scope user \
  -- uv run --directory /ABSOLUTE/PATH/TO/video-perception-mcp --quiet video-perception-mcp serve
```

**Codex CLI**

```bash
codex mcp add video-perception \
  -- uv run --directory /ABSOLUTE/PATH/TO/video-perception-mcp --quiet video-perception-mcp serve
```

**Claude Desktop, Cursor, Windsurf, Gemini CLI** — add to the client's MCP config file:

```json
{
  "mcpServers": {
    "video-perception": {
      "command": "/ABSOLUTE/PATH/TO/uv",
      "args": ["run", "--directory", "/ABSOLUTE/PATH/TO/video-perception-mcp", "--quiet",
               "video-perception-mcp", "serve"]
    }
  }
}
```

Use the full path of `uv` (`which uv` on macOS and Linux, `where.exe uv` on Windows): desktop
apps often cannot find `uv` otherwise.

**Install from PyPI without cloning (`uvx`), VS Code, ChatGPT, file locations for each client, and
which clients pass images to their model:** [docs/CLIENTS.md](https://github.com/tristandenyer/video-perception-mcp/blob/main/docs/CLIENTS.md).

| Client | Status |
|---|---|
| Claude Code | tested: tools work and the model sees the frames |
| Codex CLI | setup checked; not yet tested in a session |
| Claude Desktop, Cursor, Windsurf, Gemini CLI, VS Code | config from each client's documentation; not yet tested |
| ChatGPT | cannot reach a server on your computer; see docs/CLIENTS.md |

Tried it in another client? Please open an issue with the result.

## Using it

Paste a link or a path and ask a question. The agent chooses the tools.

- `https://youtu.be/... What does the presenter draw on the whiteboard after the 10-minute mark?`
- `~/Movies/game.mp4 Show me frame by frame what happens in the 2 seconds before the goal.`
- `https://youtu.be/... Give me the descriptive transcript of the first 10 minutes, with what is on screen.`
- `~/Downloads/demo.mov List every command typed in the terminal, with timestamps.`
- `https://youtu.be/... Does what the narrator says match what is shown?`
- `~/Movies/clip.mp4 Is the camera shaking or is the object moving?`

For a full investigation with a coverage report, use the `investigate_video` prompt (in
Claude Code: `/mcp__video-perception__investigate_video`).

More examples: [examples/workflows.md](https://github.com/tristandenyer/video-perception-mcp/blob/main/examples/workflows.md) and
[examples/prompts.md](https://github.com/tristandenyer/video-perception-mcp/blob/main/examples/prompts.md).

## The descriptive transcript

A descriptive transcript is the accessibility term (used in the W3C's web accessibility
guidance) for a transcript that also describes what is shown, not only what is said.

For talks, tutorials, lectures and screen recordings, `get_descriptive_transcript` puts speech and
screen in one timeline, 5 minutes per call:

```
[03:02.0] VIEW m182000 screen changed (97% of the frame). Large on-screen text (OCR): "SCHW, 24h" | ...
[03:54.7] SAY dynamic of empty space or a lack of resistance. That's what empty space looks like right here, right?
[03:59.3] POINT m239302 speaker says "right here": pointer at x 0.45, y 0.66 (center), moving from x 0.43, y 0.65 ...
    SEEN (agent): pointer on the green candles rising through the orange-circled area ...
```

| Line | Meaning |
|---|---|
| `SAY` | Speech, merged into sentences. |
| `VIEW` | The screen changed (new slide, new chart, scroll), with large on-screen text. |
| `POINT` | The speaker says "here", "this line", "look at", "to your left"..., with where the mouse pointer was and any mark drawn at that moment. |
| `MARK` | A drawing (circle, arrow, highlight) appeared. |
| `SEEN` | A saved description of what was visible. |

How the gaps get filled: the server works out **when** and **where** to look on your
computer, with no AI model. Your agent says **what** is there: each undescribed moment
comes with its frame (a magenta box marks the detected spot), and the agent saves one
sentence per moment with `describe_moments`. After that, the descriptive transcript is complete
text, and any agent that reads it later gets the full picture without images.

Webcam insets and live data (price tickers) change all the time; the server finds those
areas and ignores them.

## How much it costs in tokens

The server itself uses no AI model and costs nothing to run. Token costs come from what the
agent reads. Measured on a 38-minute YouTube trading lesson:

| What the agent reads | Tokens (approximate) |
|---|---|
| One frame at 640 x 360 / 1280 x 720 | 300 / 1,200 |
| Contact sheet of 20 frames | 1,600 |
| Full transcript, compact text (default) | 9,400 |
| Full transcript, JSON (`format="json"`) | 72,000 |
| Full descriptive transcript, text only | 18,000 |
| Filling the descriptive transcript once (66 moments needed a look) | about 20,000 in images |

Images count as roughly (width x height) / 750 tokens in Claude. Other models differ.

## Automatic cleanup of downloaded videos

When you give the server a link, it saves a copy of the video on your computer so later
questions are fast. Those copies are deleted for you:

| What | When it is deleted |
|---|---|
| A downloaded video, with its transcript, notes and other analysis | 7 days after it was last used |
| The least recently used videos and analysis | As soon as the total goes above 20 GB |
| Pieces of a failed download | Right away; if the program was stopped mid-download, once they are a day old |
| **Your own video files** | **Never.** They are read where they are, not copied. |

Using a video again restarts its 7 days. If a deleted video is needed later, paste the link
again and it is downloaded again.

Cleanup runs when the server starts, after each new video, and every 6 hours while the server is
running. It cannot run while the server is off, so an old video may stay until the next start.

Saved analysis of your own files (transcripts, notes, extracted audio) is kept until the 20 GB
limit, unless you set the number of days yourself; then the same number applies to it.

To change it:

- **Keep downloads longer or shorter:** set `VIDEO_PERCEPTION_CACHE_MAX_AGE_DAYS`, for example `1`
  or `30`. `off` turns the age limit off.
- **Delete now:** ask your agent to "clear the video cache", or run `video-perception-mcp clear --all`.
  For one video, use `video-perception-mcp clear <video_id>`.
- **See what is stored:** `video-perception-mcp list`. Files are in `~/.local/share/video-perception-mcp`.

Images saved by the command line tool to `video-perception-mcp-out/` are not cleaned up
automatically.

## Configuration

Everything is optional and set through environment variables, in your shell or in the
client config's `env` block. Full list: [.env.example](https://github.com/tristandenyer/video-perception-mcp/blob/main/.env.example).

| Variable | Default | Meaning |
|---|---|---|
| `VIDEO_PERCEPTION_ALLOWED_ROOTS` | Movies, Videos, Downloads, Desktop, Documents/Zoom | Folders local videos may be read from (separated by `:`, or `;` on Windows). Set it to use videos stored elsewhere. |
| `VIDEO_PERCEPTION_DATA_DIR` | `~/.local/share/video-perception-mcp` | Index database and downloaded videos. |
| `VIDEO_PERCEPTION_CACHE_LIMIT_BYTES` | 20 GB | Oldest-used videos are removed above this. |
| `VIDEO_PERCEPTION_CACHE_MAX_AGE_DAYS` | 7 | Delete downloaded videos not used for this many days. `off` = never. See [Automatic cleanup](#automatic-cleanup-of-downloaded-videos). |
| `VIDEO_PERCEPTION_YOUTUBE_MAX_HEIGHT` | 720 | Highest resolution downloaded from YouTube. |
| `VIDEO_PERCEPTION_WHISPER_MODEL` | `small` | Local speech-to-text model (`tiny` is faster, `large-v3` more accurate). |
| `VIDEO_PERCEPTION_ALLOW_CLOUD` | `0` | Must be `1`, plus `GEMINI_API_KEY`, before anything is sent to Gemini. |

Custom inspection profiles: `<data_dir>/profiles.json` (see
[examples/profiles.json](https://github.com/tristandenyer/video-perception-mcp/blob/main/examples/profiles.json)).

## Privacy and security

- Videos are processed on your computer. Local files are read where they are, never copied.
- Downloaded videos are deleted after 7 days without use. Your own files are never deleted.
- Only folders you allow can be read. Default: the Movies, Videos, Downloads, Desktop and Documents/Zoom
  folders in your home folder. Set `VIDEO_PERCEPTION_ALLOWED_ROOTS` to add others.
- Remote URLs must point to public internet addresses; private network addresses are refused.
- YouTube: public videos only. No logins or cookies are used, so private, members-only,
  age-restricted and DRM-protected videos are not accessed.
- TikTok: public videos only, and only when the creator allows downloads. The setting is checked
  first, and the link is refused if downloads are off or the setting cannot be confirmed. No
  logins or browser cookies are used. Photo posts, profiles and live streams are not supported.
- Loom: share links only when the owner allows viewers to download the video. The setting is
  checked first, and the link is refused if downloads are off or the setting cannot be
  confirmed. Password-protected and workspace-only Looms are refused. Loom's transcript is
  used when Loom provides one; otherwise transcribe locally.
- Google Drive: single files shared as "Anyone with the link" whose owner lets viewers
  download. Only Drive's real download is used, so a file with downloading turned off is
  refused.
- Dropbox: share links to single files whose owner allows downloads. Only Dropbox's real
  download is used, never its playback stream, so a link with downloads turned off is
  refused. Direct `dropboxusercontent.com` links, folders and password-protected links are
  refused.
- Nothing goes to Gemini unless you set `VIDEO_PERCEPTION_ALLOW_CLOUD=1` and an API key.
  Uploading a local file also needs `authorize_upload=true` on the call, which the agent is
  told to ask you about first.
- The HTTP mode listens only on 127.0.0.1 unless you set an access token. Without a token, any program on your computer can use it; set `VIDEO_PERCEPTION_HTTP_TOKEN` if that matters to you.
- Captions, on-screen text, titles and descriptions come from the video's author and are
  labelled untrusted, so agents are told not to follow instructions found in them.

Details and threat model: [SECURITY.md](https://github.com/tristandenyer/video-perception-mcp/blob/main/SECURITY.md).

## Command line

Every tool also works from the terminal, without an AI client. Images are saved to `--out`
(default `./video-perception-mcp-out`).

```bash
uv run video-perception-mcp inspect "https://www.youtube.com/watch?v=pyx5-AgyMLw"
uv run video-perception-mcp overview yt_pyx5-AgyMLw
uv run video-perception-mcp frames yt_pyx5-AgyMLw 3:58 4:00 --fps 10
uv run video-perception-mcp transcript yt_pyx5-AgyMLw --start 3:00 --end 5:00
uv run video-perception-mcp descriptive-transcript yt_pyx5-AgyMLw --start 3:00 --end 8:00
uv run video-perception-mcp --help
```

## Limitations

- The server does not name objects ("dog", "car"); the agent's own vision model does that
  from the frames.
- The descriptive transcript finds spoken references in English only. With automatic captions,
  the time of a word is estimated to about ±1 second. A pointer that is not moving near the
  words is not reported, and pale or grey drawings are missed.
- Fades and dissolves are not reliably detected as scene cuts.
- Sounds are measured, not identified.
- No physical units (metres, km/h): there is no camera calibration.
- Clients that do not pass images to their model can only use the text results.

Full list and planned work: [ROADMAP.md](https://github.com/tristandenyer/video-perception-mcp/blob/main/ROADMAP.md).

## Versions and updates

Versions follow [semantic versioning](https://semver.org/) and are published as
[GitHub releases](https://github.com/tristandenyer/video-perception-mcp/releases). What
changed in each one: [CHANGELOG.md](https://github.com/tristandenyer/video-perception-mcp/blob/main/CHANGELOG.md). To be told about new versions, use
**Watch → Custom → Releases** on the repository page.

| To... | Run |
|---|---|
| See your version | `uv run video-perception-mcp --version` (also shown by `doctor`, and reported to your AI client when it connects) |
| Update to the latest version | `git pull` then `uv sync --all-extras` in your clone (with pip: `pip install -U "video-perception-mcp[all]"`), then restart your AI client |
| Install one specific version with pip | `pip install "video-perception-mcp[all]==1.9.0"` |
| Install one specific version | `git clone --branch v1.2.0 https://github.com/tristandenyer/video-perception-mcp` |
| Run one specific version with `uvx` | use `video-perception-mcp[all]==1.9.0` as the `--from` value (see [docs/CLIENTS.md](https://github.com/tristandenyer/video-perception-mcp/blob/main/docs/CLIENTS.md)) |

Please include your version in bug reports.

## Development

```bash
uv sync --all-extras
uv run pytest -q              # 196 tests, about 12 s
```

The tests run against synthetic videos with known answers (scene cut times, when an object
is hidden, when an impact sounds, where a pointer moves). See [TESTING.md](https://github.com/tristandenyer/video-perception-mcp/blob/main/TESTING.md).
Guidance for AI agents working on this code: [AGENTS.md](https://github.com/tristandenyer/video-perception-mcp/blob/main/AGENTS.md).

Issues and pull requests are welcome. Please include the client, operating system and, for
detection problems, a timestamp and a public video link if you can share one.

## Documentation

| Document | What it covers |
|---|---|
| [docs/AGENT_SETUP.md](https://github.com/tristandenyer/video-perception-mcp/blob/main/docs/AGENT_SETUP.md) | Step-by-step setup written for an AI agent to follow |
| [docs/CLIENTS.md](https://github.com/tristandenyer/video-perception-mcp/blob/main/docs/CLIENTS.md) | Every supported client, config file locations, image support |
| [docs/TROUBLESHOOTING.md](https://github.com/tristandenyer/video-perception-mcp/blob/main/docs/TROUBLESHOOTING.md) | Common errors and fixes |
| [docs/BENCHMARKS.md](https://github.com/tristandenyer/video-perception-mcp/blob/main/docs/BENCHMARKS.md) | Measured speed |
| [ARCHITECTURE.md](https://github.com/tristandenyer/video-perception-mcp/blob/main/ARCHITECTURE.md) | Components, data flow, storage |
| [DECISIONS.md](https://github.com/tristandenyer/video-perception-mcp/blob/main/DECISIONS.md) | Why each technology and approach was chosen |
| [SECURITY.md](https://github.com/tristandenyer/video-perception-mcp/blob/main/SECURITY.md) | Threat model and controls |
| [TESTING.md](https://github.com/tristandenyer/video-perception-mcp/blob/main/TESTING.md) | Test suite and synthetic ground truth |
| [docs/RECORDING_SOURCES.md](https://github.com/tristandenyer/video-perception-mcp/blob/main/docs/RECORDING_SOURCES.md) | Using Zoom, Google Meet, Teams, Loom, Vimeo and other recordings |
| [ROADMAP.md](https://github.com/tristandenyer/video-perception-mcp/blob/main/ROADMAP.md) | Planned work and known limitations |
| [CHANGELOG.md](https://github.com/tristandenyer/video-perception-mcp/blob/main/CHANGELOG.md) | What changed in each version |
| [examples/](https://github.com/tristandenyer/video-perception-mcp/blob/main/examples/) | Client configs, prompts, worked examples |

## License

[MIT](https://github.com/tristandenyer/video-perception-mcp/blob/main/LICENSE). Dependencies (PyAV and the FFmpeg libraries it bundles, OpenCV, yt-dlp,
faster-whisper and others) keep their own licenses.
