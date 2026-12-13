# Changelog

All notable changes to this project are listed here. Versions follow
[Semantic Versioning](https://semver.org/): MAJOR.MINOR.PATCH.

## [1.0.0] - 2026-12-12

First public version.

- MCP server (stdio and Streamable HTTP) and CLI for local files, direct video URLs and
  public YouTube videos.
- Real frames at any timestamp, frame sequences up to every native frame, contact sheets.
- Scene cuts, object and camera motion, audio events, OCR, object tracking, frame comparison,
  text and visual-similarity search, saved observations.
- Compact transcript text by default; local transcription with faster-whisper.
- Timeline of speech and screen that links spoken references ("right here") to the pointer
  and drawn marks, with saved descriptions of moments.
- Optional Gemini analysis, off by default and gated by explicit consent.

[1.0.0]: https://github.com/tristandenyer/video-perception-mcp/releases/tag/v1.0.0
