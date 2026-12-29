# Troubleshooting

Run `uv run video-perception-mcp doctor` first. It lists every dependency and says how to install
what is missing.

| Symptom | Cause | Fix |
|---|---|---|
| `... is outside the allowed directories` | The file is not under `VIDEO_PERCEPTION_ALLOWED_ROOTS` (default: Movies, Videos, Downloads, Desktop and Documents/Zoom in your home folder). | Add its folder: `VIDEO_PERCEPTION_ALLOWED_ROOTS="/path/a:/path/b"` in the client's server env. |
| macOS asks to allow access to your Documents folder, or a Zoom recording cannot be opened | Zoom recordings are in `Documents/Zoom`, which macOS protects. The app that starts the server (Terminal, Claude, your editor) needs permission. | Click Allow, or turn it on in System Settings → Privacy & Security → Files and Folders. |
| `Unsupported file type` | Only .mp4 .mov .m4v .webm .mkv .avi are accepted. | Convert, e.g. `ffmpeg -i in.flv -c copy out.mkv`. |
| `Cannot decode ...` | Corrupt or truncated file, or an unsupported codec. | Check with `ffprobe file`; re-download or re-encode. |
| YouTube: `requires a login or is restricted` | Private, members-only or age-restricted video. | Not supported; only public videos. |
| YouTube: `rate-limiting this machine` | YouTube bot checks. | Wait and retry later; update yt-dlp (`uv lock --upgrade-package yt-dlp && uv sync`). |
| YouTube: warning about a JavaScript runtime, missing formats | yt-dlp needs Deno for some YouTube formats. | `brew install deno`. |
| YouTube downloads are low resolution | `VIDEO_PERCEPTION_YOUTUBE_MAX_HEIGHT` (720) or missing JS runtime. | Raise the limit; install Deno. |
| `The visual index ... is still being built` | Long video indexing in the background. | Poll `get_processing_status`; `get_frame`/`get_frames` already work. |
| `transcribe_audio` slow the first time | It downloads the whisper model. | Use `model="base"` or `"tiny"` for speed; the model is cached afterwards. |
| OCR unavailable | pyobjc Vision bindings not installed (macOS) or no Tesseract. | `uv sync --extra ocr` on macOS; `brew install tesseract` elsewhere. |
| Small text not read | Too few pixels per character. | `read_screen_text(..., crop={...}, upscale=2)`. |
| `analyze_video`: `Not sent to any external service` | Cloud is disabled, no key, or upload not authorized. | Set `VIDEO_PERCEPTION_ALLOW_CLOUD=1` and `GEMINI_API_KEY`; for local files pass `authorize_upload=true` after asking the user. |
| Gemini model not found | Model names change. | Set `VIDEO_PERCEPTION_GEMINI_MODEL` to a current model id from Google's model list. |
| Claude Code: tool output too large | One result exceeds the client's MCP output limit. | Fewer frames, smaller `width`, or `as_contact_sheet=true`. |
| Claude Code shows the server as "pending approval" | Project `.mcp.json` servers need approval. | Run `claude` in the repo and approve, or add it with `claude mcp add --scope user`. |
| stdio server prints garbage / client disconnects | Something wrote to stdout. | Server logs go to stderr; check custom code does not `print()` in server paths. |
| `objc: Class AVFFrameReceiver is implemented in both ...` on stderr | OpenCV and PyAV each bundle libavdevice; warning only. | Harmless (avdevice is not used). |
| HTTP: `Refusing to bind a non-loopback address` | Binding beyond localhost without a token. | Set `VIDEO_PERCEPTION_HTTP_TOKEN`, or bind 127.0.0.1. |
| Disk filling up | Downloads and caches. | `video-perception-mcp list`, `video-perception-mcp clear <id>` or `--all`; downloaded videos are deleted after 7 days without use; lower `VIDEO_PERCEPTION_CACHE_MAX_AGE_DAYS` or `VIDEO_PERCEPTION_CACHE_LIMIT_BYTES` to free space sooner. Leftovers from interrupted downloads are removed when the server starts (once they are a day old). Images the CLI saves to `video-perception-mcp-out/` are yours to delete. |
| Desktop app: `spawn uv ENOENT` or `command not found: uv` | Apps started from the Dock or Start menu do not see your shell's `PATH`. | Use the full path from `which uv` as `command`. |
| Client times out when the server first starts | Dependencies are still being installed on first launch (especially with `uvx`). | Run `uv run video-perception-mcp doctor` (or the `uvx ... doctor` command) once in a terminal, then restart the client. |
| `uvx`: `current Python version (3.11) does not satisfy Python>=3.12` | `uvx` picked an older system Python. | Add `--python 3.12` before `--from`. |
| Client lists the tools but the model says it cannot see images | That client does not pass MCP image content to its model. | Use a client marked "model sees frames" in docs/CLIENTS.md; text results still work. |
| Old setup used `video-reader` / `VIDEO_READER_*` | The project was renamed. | Use `video-perception-mcp` and `VIDEO_PERCEPTION_*`; move `~/.local/share/video-reader` to `~/.local/share/video-perception-mcp` to keep your cache. |
