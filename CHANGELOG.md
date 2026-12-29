# Changelog

All notable changes to this project are listed here. Versions follow
[Semantic Versioning](https://semver.org/): MAJOR.MINOR.PATCH.

- PATCH (1.0.x): small fixes and documentation; nothing a user needs to change.
- MINOR (1.x.0): new features or larger changes in how something works, still compatible.
- MAJOR (x.0.0): changes that break existing setups, tool names or results.

## [Unreleased]

### Changed
- The source package on PyPI (`.tar.gz`) is now written in the pax format, which PyPI will require.
  Built with `uv_build` 0.14. Building the package yourself with `uv build` needs a recent `uv`
  (tested with 0.14.0; 0.10.4 fails). Installing with `pip` or `uvx` is not affected.

## [1.9.0] - 2026-12-29

### Changed
- Downloaded videos are now deleted automatically 7 days after they were last used, together with
  their transcripts, notes and other analysis. Before, the age limit was off and only the 20 GB
  limit applied. The first start of this version deletes downloads that are already older than that.
  To keep them, set `VIDEO_PERCEPTION_CACHE_MAX_AGE_DAYS` to a larger number or to `off` before
  updating. Your own video files are never deleted.
- `VIDEO_PERCEPTION_CACHE_MAX_AGE_DAYS` accepts `off`, and `0` now also means off.

### Added
- Cleanup also runs every 6 hours while the server is running, not only at start and after a new video.
- `list_cached_videos` shows after how many unused days downloads are deleted.
- README: "Automatic cleanup of downloaded videos".

## [1.8.0] - 2026-12-29

### Added
- TikTok links: full video links (`tiktok.com/@name/video/...`) and short share links
  (`tiktok.com/t/...`, `vm.tiktok.com/...`). A video is downloaded only when it is public and its
  creator allows downloads. The setting is checked first, and the link is refused when downloads
  are off or the setting cannot be confirmed. No logins or browser cookies are used. TikTok's own
  captions are used when it provides them.
- Different short links to the same TikTok reuse one download.

### Changed
- The "Unsupported source" message now lists every supported kind of link.

## [1.7.2] - 2026-12-16

### Added
- README: "Or install with pip" section, plus pip commands for installing a specific version and updating.
- Each release tag now also updates the MCP Registry listing (GitHub OIDC sign-in; no stored token).

### Fixed
- Messages about missing extras (speech-to-text, on-screen text reading, Gemini) now give the pip command, not only the `uv sync` command that works in a clone.

## [1.7.1] - 2026-12-16

### Added
- Published on PyPI. Run it without cloning: `uvx --python 3.12 --from "video-perception-mcp[all]" video-perception-mcp serve`.
- Release tags now publish to PyPI automatically (GitHub Actions, PyPI trusted publishing; no API token is stored).

### Changed
- README links and images use full GitHub addresses, so they also work on the PyPI page.
- docs/CLIENTS.md: the `uvx` setup uses the PyPI package; running from GitHub is still described.

## [1.7.0] - 2026-12-14

Added
- Speaker names from caption and transcript files. WebVTT voice tags (`<v Dana>`, used by
  Teams) and "Name: text" lines (used by Zoom and many notetakers) are kept as the speaker
  of each line. `get_transcript` shows `[Dana] ...`, `get_descriptive_transcript` shows
  `SAY [Dana] ...`, and JSON output has a `speaker` field. A cue with two voices becomes
  two lines with the cue's own time range, and a merged line never mixes two speakers. "Name:" prefixes count only in
  files where most lines start with a name (at least 3 lines and 60%), or when the label is
  a generic "Speaker 2"; prefixes such as "Note:" or "Warning:" never count. Names in any
  script work, including ones with particles such as "van".
- `attach_transcript` tool: use a `.vtt` or `.srt` file you already have (Zoom, Teams or
  notetaker export) for a video, from any allowed folder. It becomes the preferred
  transcript for that video and reports the speakers it found, and warns when the file runs
  past the end of the video.
- docs/RECORDING_SOURCES.md: where to get transcripts with speaker names.

Note
- Videos already in the cache keep the transcript they were read with. To pick up speaker
  names from a sidecar file, attach it with `attach_transcript` or clear the video from the
  cache.

## [1.6.0] - 2026-12-14

Added
- Dropbox share links for single video files (`dropbox.com/scl/fi/...` and older
  `dropbox.com/s/...` links). A file is downloaded only through Dropbox's own download
  link, which Dropbox offers only when the owner allows downloads; the playback stream is
  never used. Folders, password-protected links and direct `dropboxusercontent.com` links
  are refused, and so are plain video URLs that redirect to Dropbox. Downloads are cached by
  Dropbox file id and access key.

Not added
- OneDrive and SharePoint links. For the public OneDrive link we tested, the share page is
  built in the browser and the download link led to a Microsoft sign-in, and this project
  never uses logins. Download the recording and give the file instead.

## [1.5.0] - 2026-12-13

Added
- Google Drive share links for single video files, including Google Meet recordings. A file
  is downloaded only through Drive's own download link, which Drive refuses when the owner
  has turned off downloading for viewers; the playback stream is never used. Folders and
  files shared only with specific people are not supported.
- `docs/RECORDING_SOURCES.md`: short instructions for YouTube, Loom, Google Drive and Meet,
  Zoom, Microsoft Teams, Vimeo, Webex, Wistia, Vidyard, AI notetakers, TikTok and Instagram.
  Linked from the README.

Changed
- Loom, and now Google Drive, share one download path (`sources/platform.py`) with the
  project's duration, size and timeout limits.

Not added
- Vimeo links. Vimeo only lets signed-in viewers download, and this project never uses
  logins. Vimeo files downloaded with Vimeo's own button work as local files.

## [1.4.0] - 2026-12-13

Added
- Loom share links (`loom.com/share/...` and `loom.com/embed/...`). A Loom is downloaded only
  when its owner allows viewers to download it: the setting is checked before anything is
  fetched, and the link is refused if downloads are off or the setting cannot be confirmed.
  Password-protected and workspace-only Looms are refused with a clear message. Loom's own
  transcript is used as captions when Loom provides one; otherwise `transcribe_audio` runs
  locally as usual. Downloads are cached by Loom id, like YouTube videos.

Documentation
- README: how to analyze TikTok, Instagram and similar videos (save the file with the app's own
  download button).

## [1.3.0] - 2026-12-12

Added
- `VIDEO_PERCEPTION_CACHE_MAX_AGE_DAYS`: remove cached videos that have not been used for
  this many days. Off by default. Videos with a running background job are kept.

Fixed
- A YouTube download that failed partway left its partial files on disk. No database row
  pointed to them, so the size limit never counted them and nothing removed them. They are
  now deleted when the download fails.
- When the server starts, it removes leftovers from interrupted downloads: files in
  `<data folder>/tmp` and video folders with no database row. Only items more than a day old
  are removed, because another server process may be downloading into the same folder.
- The size limit (and the new age limit) is now applied when the server starts, not only
  after a new video is added. Lowering `VIDEO_PERCEPTION_CACHE_LIMIT_BYTES` takes effect on
  the next start.

## [1.2.1] - 2026-12-12

Changed
- `Documents/Zoom` in the home folder, where Zoom saves local meeting recordings on macOS and
  Windows, is now readable by default. Only that folder is added, not all of Documents, and
  only if it exists. Setting `VIDEO_PERCEPTION_ALLOWED_ROOTS` still replaces the defaults.

Documentation
- Troubleshooting: macOS may ask the app that starts the server for permission to read the
  Documents folder.

## [1.2.0] - 2026-12-12

Added
- Bug-report demo in `examples/bug-demo`: a narrated screen recording of a real checkout
  bug, the app, the prompt, and the unedited result of a headless Claude Code run that
  found and fixed the bug in 34 seconds.
- README: "Use cases" section, with the demo's measured result.
- `inspect_video` returns a `speech` field and, when a video has audio but no transcript,
  lists `transcribe_audio` as the first next step.

Changed
- Pointer moments in the descriptive transcript report where the pointer settles (the spot
  it circles or stops on), not where it happened to be when the word was spoken. The search
  now looks 1 s before and 2.5 s after the cue (was 1.2 s either side), because people
  usually point just after saying "this".
- The descriptive transcript says clearly when a video's speech has not been transcribed
  yet, and tells the agent not to conclude the video is silent. The server instructions say
  the same.

Both changes came from running the demo: the first version boxed empty space instead of
the total being pointed at, and one agent run reported "no speech" for a narrated video.

Documentation
- `PLANS.md` renamed to `ROADMAP.md`; the internal project status section was removed.

## [1.1.1] - 2026-12-12

Fixes from a final review before the repository went public.

Fixed
- Clearing the cache no longer deletes a video while a background job is using it. A single
  video is refused with a message; "all videos" keeps busy ones and lists them.
- `analyze_video` no longer returns a saved cloud answer while cloud analysis is turned off.
- With a spending cap set, cloud calls run one at a time, so several parallel calls can no
  longer all pass the budget check and overshoot it.
- HTTP mode with a token rejects requests that carry more than one `Authorization` header.
- YouTube downloads: yt-dlp's size limit applies to each stream separately, so the video and
  audio together could exceed `VIDEO_PERCEPTION_MAX_DOWNLOAD_BYTES`. The total is now
  checked after download, and the files are deleted if it is over.

Documentation
- SECURITY.md and README: in HTTP mode without a token, any program on the computer can call
  every tool. SECURITY.md: for public YouTube videos, turning cloud on is the consent to send
  the URL and question; no per-call flag is needed because no file is uploaded.

## [1.1.0] - 2026-12-12

Fixes the two review items left open in 1.0.2. This is a minor version, not a patch,
because download connections and audio memory handling changed, and proxy environment
variables are no longer used for direct URL downloads. First published as 1.0.3 and
renumbered the same day.

Security
- Direct video URL downloads now resolve each host once and connect to that checked
  address. Before, the address was checked and then looked up again by the HTTP library,
  so a hostile DNS server could pass the check with a public address and then send the
  connection to a private one (DNS rebinding). HTTPS certificates are still verified
  against the host name. Proxy environment variables are not used for these downloads.

Fixed
- Long videos no longer need large amounts of memory for audio analysis. It now works in
  40-second blocks, and the cached audio is memory-mapped instead of loaded whole.
  Measured extra memory: about 1,500 MB for 10 minutes before, about 100 MB for 10 minutes
  and about 120 MB for 3 hours now. Results are unchanged (checked by a test).
- Audio decoding writes into one buffer instead of holding two full copies of the track.

Documentation
- README: "How it works" (with the diagram) moved up, directly after "Why".

## [1.0.2] - 2026-12-12

Fixes from an independent code review, plus documentation.

Security
- Text from videos is now labelled untrusted in every result that can contain it, including
  `search_video`, the descriptive transcript text, `analyze_video` answers and saved
  observations.
- Local videos are readable by default only from the Movies, Videos, Downloads and Desktop
  folders (previously the whole home folder). Set `VIDEO_PERCEPTION_ALLOWED_ROOTS` to add
  others. Test videos now go to `<data folder>/test-media`, which is always readable.
- HTTP mode: the access-token check compares raw bytes, so a malformed header gets a 401
  instead of an error.
- `SECURITY.md`: how to report a vulnerability privately.

Fixed
- `search_video` with a time range could miss matches inside that range.
- The Gemini spending cap had no effect unless both price settings were set; it now refuses
  calls until they are.
- The same direct video URL was downloaded again on every `inspect_video` call.
- A download rejected for being too long was left on disk.
- Cache cleanup could delete a video that a background job was still reading.
- Negative frame rates and infinite timestamps were accepted.
- Reading on-screen text with a different `languages` setting could return the earlier result.
- A rare race in the shared audio cache.

Added
- README: overview image built from real tool output (`scripts/make_readme_image.py`), a
  Mermaid diagram of how it works, version badges, and a "Versions and updates" section.
- `doctor` shows the installed version.

Changed
- `ENGINEERING_LOG.md` removed from the repository (internal notes).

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

[1.9.0]: https://github.com/tristandenyer/video-perception-mcp/releases/tag/v1.9.0
[1.8.0]: https://github.com/tristandenyer/video-perception-mcp/releases/tag/v1.8.0
[1.7.2]: https://github.com/tristandenyer/video-perception-mcp/releases/tag/v1.7.2
[1.7.1]: https://github.com/tristandenyer/video-perception-mcp/releases/tag/v1.7.1
[1.7.0]: https://github.com/tristandenyer/video-perception-mcp/releases/tag/v1.7.0
[1.6.0]: https://github.com/tristandenyer/video-perception-mcp/releases/tag/v1.6.0
[1.5.0]: https://github.com/tristandenyer/video-perception-mcp/releases/tag/v1.5.0
[1.4.0]: https://github.com/tristandenyer/video-perception-mcp/releases/tag/v1.4.0
[1.3.0]: https://github.com/tristandenyer/video-perception-mcp/releases/tag/v1.3.0
[1.2.1]: https://github.com/tristandenyer/video-perception-mcp/releases/tag/v1.2.1
[1.2.0]: https://github.com/tristandenyer/video-perception-mcp/releases/tag/v1.2.0
[1.1.1]: https://github.com/tristandenyer/video-perception-mcp/releases/tag/v1.1.1
[1.1.0]: https://github.com/tristandenyer/video-perception-mcp/releases/tag/v1.1.0
[1.0.2]: https://github.com/tristandenyer/video-perception-mcp/releases/tag/v1.0.2
[1.0.1]: https://github.com/tristandenyer/video-perception-mcp/releases/tag/v1.0.1
[1.0.0]: https://github.com/tristandenyer/video-perception-mcp/releases/tag/v1.0.0
