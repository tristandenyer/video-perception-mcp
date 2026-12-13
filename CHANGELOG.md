# Changelog

All notable changes to this project are listed here. Versions follow
[Semantic Versioning](https://semver.org/): MAJOR.MINOR.PATCH.

## [1.0.1] - 2026-12-12

- Renamed the "super-transcript" to **descriptive transcript**, the established accessibility
  term: MCP tool `get_super_transcript` is now `get_descriptive_transcript`, CLI command
  `super` is now `descriptive-transcript`. `describe_moments` is unchanged.
- Install instructions for Linux (Debian/Ubuntu, Fedora, Arch) and Windows (PowerShell,
  winget). Both are documented but not yet tested by the project.
- Docs: folders in `VIDEO_PERCEPTION_ALLOWED_ROOTS` are separated by `;` on Windows; Windows
  path format for JSON client configs; `where.exe uv` for desktop apps.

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

[1.0.1]: https://github.com/tristandenyer/video-perception-mcp/releases/tag/v1.0.1
[1.0.0]: https://github.com/tristandenyer/video-perception-mcp/releases/tag/v1.0.0
