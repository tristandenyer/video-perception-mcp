# Setup instructions for an AI agent

You are an AI coding agent (Claude Code, Codex, Cursor, Gemini CLI, or similar) asked to
install **video-perception-mcp** and connect it to an AI client for your user. Follow these
steps in order. Run each check; stop and report to the user if a check fails and the fix
below does not apply.

## Rules while doing this

- Ask the user before installing system packages (Homebrew, apt) or changing a client's
  config file that already has other servers in it. Show the change you will make.
- Do not turn on cloud processing (`VIDEO_PERCEPTION_ALLOW_CLOUD`) or add API keys. That is the
  user's decision; mention it as optional at the end.
- Do not expose the HTTP transport to the network.
- Never edit a JSON or TOML config by replacing the whole file: add the one server entry.

## 1. Check the computer

macOS and Linux:

```bash
uname -s                      # Darwin = macOS, Linux = Linux
uv --version                  # needs uv; any recent version
ffmpeg -version | head -1     # needed for YouTube downloads
```

Windows (PowerShell): `uv --version`, `ffmpeg -version`, `tesseract --version`. Missing tools
install with `winget install --id astral-sh.uv`, `Gyan.FFmpeg`, `UB-Mannheim.TesseractOCR`
(ask first); open a new PowerShell window afterwards so they are on `PATH`.

- No `uv`: macOS `brew install uv`; Linux/macOS without Homebrew:
  `curl -LsSf https://astral.sh/uv/install.sh | sh` (ask first).
- No `ffmpeg`: macOS `brew install ffmpeg`; Debian/Ubuntu `sudo apt install ffmpeg` (ask first).
- Optional: `deno` (`brew install deno`) helps yt-dlp with some YouTube videos.
- Linux only, for on-screen text: `sudo apt install tesseract-ocr` (macOS uses its built-in
  text recognition).

Supported: macOS (tested on Apple Silicon). Linux and Windows have documented install steps
but are not tested by the project yet; say so to the user.

## 2. Get the code and install

Pick a permanent folder (the client will start the server from it), then:

```bash
git clone https://github.com/tristandenyer/video-perception-mcp
cd video-perception-mcp
./scripts/install.sh
```

Windows: `scripts/install.sh` is bash; run `uv sync --all-extras` and then
`uv run video-perception-mcp doctor` instead.

`install.sh` runs `uv sync` with the optional extras (local transcription, OCR on macOS,
Gemini client library) and then `video-perception-mcp doctor`. Python 3.12 is downloaded by
`uv` if needed. First install takes 1–3 minutes.

Check: the doctor output has no `[FAIL]` lines. `[warn]` lines are optional features.

Record the absolute path: `pwd`. Call it `REPO` below.

## 3. Prove it works without a client

```bash
uv run video-perception-mcp make-test-media
# then run the "try_next" command it prints, with "uv run" in front, for example:
uv run video-perception-mcp inspect "<folder it printed>/scenes_text_flash.mp4"
```

Check: the inspect command prints JSON with a `video_id` and scenes. Test videos are
generated on your computer in the data folder (always readable); nothing is downloaded.
Record the folder it printed; call it `TESTMEDIA` below.

## 4. Connect the client

Find out which client the user wants (ask if unclear; default to the one you are running in).
Use the matching section of `docs/CLIENTS.md` in the repo. The command the client must run is:

```
uv run --directory REPO --quiet video-perception-mcp serve
```

- **Claude Code:** `claude mcp add video-perception --scope user -e VIDEO_PERCEPTION_LOG_LEVEL=WARNING -- uv run --directory REPO --quiet video-perception-mcp serve`
- **Codex CLI:** `codex mcp add video-perception --env VIDEO_PERCEPTION_LOG_LEVEL=WARNING -- uv run --directory REPO --quiet video-perception-mcp serve`,
  then add `tool_timeout_sec = 300` under `[mcp_servers.video-perception]` in `~/.codex/config.toml`.
- **Claude Desktop, Cursor, Windsurf, Gemini CLI:** add the `mcpServers` entry from
  `docs/CLIENTS.md` to that client's config file. Use the absolute path of `uv`
  (`which uv`) as `command`, because desktop apps often do not have the shell's `PATH`.
- **VS Code:** `.vscode/mcp.json` with a `servers` key (see `docs/CLIENTS.md`).
- **ChatGPT:** cannot reach a local server. Explain the options in `docs/CLIENTS.md` and
  recommend a local client instead.

Optional: limit which folders local videos may be read from with
`VIDEO_PERCEPTION_ALLOWED_ROOTS` (`:`-separated, `;` on Windows; default is Movies, Videos, Downloads, Desktop and Documents/Zoom in the home folder). Ask the
user which folders hold their videos.

## 5. Check the connection

The client usually needs a restart (desktop apps) or a new session (CLIs) to load the server.

- Claude Code: `claude mcp list` shows `video-perception` as connected; inside a session,
  `/mcp`.
- Codex: `codex mcp list`.
- Others: the client's MCP or tools panel lists `video-perception` with 22 tools.

Then, in the client, ask:

> Use video-perception to inspect TESTMEDIA/screen_tutorial.mp4 and give me its
> descriptive transcript.

Expected: a timeline with `SAY`, `VIEW` and `POINT` lines, and frame images for the moments.
If the client shows the text but the model says it cannot see images, that client does not
pass MCP images to its model; tell the user (see the status table in `docs/CLIENTS.md`).

## 6. Tell the user

Report in a few lines:
1. Which client is connected, and the check you ran.
2. How to use it: paste a YouTube URL or a local video path and ask a question.
3. Optional features and how to turn them on: Gemini analysis (needs their API key and
   `VIDEO_PERCEPTION_ALLOW_CLOUD=1`), Deno for YouTube, `VIDEO_PERCEPTION_ALLOWED_ROOTS`.
4. Where downloads are cached: `~/.local/share/video-perception-mcp` (deleted after 7 days
   without use, 20 GB limit; `clear_video_cache` deletes them now).

## Troubleshooting

See `docs/TROUBLESHOOTING.md`. Most common:
- "spawn uv ENOENT" / "command not found: uv" in a desktop app: use the absolute path of `uv`.
- Server starts but times out on first use: run `uv run video-perception-mcp doctor` once in a
  terminal so dependencies are installed before the client starts it.
- YouTube "Sign in to confirm you're not a bot" or age-restricted errors: the server does not
  use logins or cookies, by design. Use a different video or a local file.
