#!/usr/bin/env bash
# Install video-perception-mcp on macOS (Apple Silicon or Intel) or Linux, then check dependencies.
set -euo pipefail
cd "$(dirname "$0")/.."

if ! command -v uv >/dev/null 2>&1; then
  echo "uv is required. Install it with: brew install uv   (or see https://docs.astral.sh/uv/)" >&2
  exit 1
fi
if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "warning: ffmpeg not found. YouTube downloads that need audio+video merging will fail." >&2
  echo "         Install with: brew install ffmpeg" >&2
fi
if ! command -v deno >/dev/null 2>&1; then
  echo "note: deno not found. yt-dlp uses it for some YouTube videos: brew install deno" >&2
fi

extras="--extra transcribe --extra gemini"
if [[ "$(uname -s)" == "Darwin" ]]; then
  extras="$extras --extra ocr"
fi
# shellcheck disable=SC2086
uv sync $extras
uv run video-perception-mcp doctor
echo
echo "Installed. Next: see docs/CLIENTS.md to connect Claude Code or Codex."
