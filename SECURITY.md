# Security and privacy

## Threat model

The server runs on the user's machine and is driven by an AI agent. The agent's inputs can
be influenced by untrusted content: the videos themselves, their captions, on-screen text,
titles and descriptions, and web pages the agent read earlier. The main risks are:

1. reading files the user did not intend to expose,
2. making network requests to internal services (SSRF),
3. exhausting disk, memory or CPU,
4. sending private video to a third party without consent,
5. prompt injection through text inside videos,
6. exposing the server to the network.

## Controls

| Risk | Control | Where | Tested |
|---|---|---|---|
| File access | Local paths are resolved (symlinks followed) and must be inside `VIDEO_PERCEPTION_ALLOWED_ROOTS` (default: the Movies, Videos, Downloads, Desktop and Documents/Zoom folders in your home folder, plus the data folder); only video extensions are accepted; NUL bytes rejected. | `security.resolve_local_path` | yes: outside root, symlink escape, `..` traversal, wrong extension, cached video after its folder is removed |
| Path injection via ids | `video_id` must match `^[A-Za-z0-9_-]{3,80}$` before it touches the filesystem or database. | `security.validate_video_id` | yes |
| SSRF | Only http/https; no embedded credentials; every resolved address must be public (private, loopback, link-local, CGNAT, multicast, reserved and IPv4-mapped forms are blocked); redirects are followed manually and each hop is re-validated. Each host is resolved once and the connection goes to that checked address (HTTPS certificates are still verified against the host name), so a DNS server cannot answer with a public address for the check and a private one for the connection. Proxy environment variables are not used for these downloads. | `security.checked_addresses`, `sources/http_file.py` | yes: 9 blocked URL forms, private host end-to-end, DNS rebinding simulation, local server with redirect |
| Download size | `Content-Length` checked up front and the byte count enforced while streaming; yt-dlp gets `max_filesize` (per stream), and the combined size of the downloaded files is checked afterwards and deleted if over the limit; network timeouts on every request. | `sources/` | limit logic tested; live download tested with YouTube |
| Duration / resource use | Maximum video duration; audio analysis works in 40-second blocks on memory-mapped audio, so its memory use does not grow with video length; frame cap per call; image byte budget per response; frame caps for motion (6,000) and tracking (3,000) analysis; cache size limit with LRU eviction and an age limit for downloads (7 days without use by default), both applied when the server starts, after each new video and every 6 hours; leftovers from interrupted downloads are removed; bounded job pool. | `config.py`, `engine.py` | yes |
| Malicious media | All decoding goes through libav in-process via PyAV; errors become clear tool errors. Corrupt files are rejected at probe time. | `media.py` | yes: corrupted file |
| Subprocesses | No shell. The only subprocesses are `tesseract` (fixed argv, image on stdin, timeout) and ffmpeg inside yt-dlp. | `security.run_command`, `analysis/ocr.py` | n/a |
| SQL / search injection | Parameterised SQL everywhere; FTS5 queries are built from quoted terms only. | `store.py` | yes: FTS syntax injection attempts |
| Cloud consent | Gemini is disabled unless `VIDEO_PERCEPTION_ALLOW_CLOUD=1` and an API key are set. For a public YouTube video, enabling cloud is the consent: the video's URL and the question are sent to Google without a per-call flag, and no file is uploaded. Local/downloaded files are uploaded only with `authorize_upload=true` on that call; cached cloud answers are not returned while cloud is turned off; with a spending cap, cloud calls run one at a time so parallel calls cannot overshoot it; uploads are deleted after the request; every result states what data was sent; usage is recorded; an optional spending cap refuses calls once reached, and refuses all calls if the prices needed to estimate spending are not set. | `providers/gemini.py`, `engine.analyze` | yes: disabled by default, upload refused without authorization, failure recorded, success path with a fake client |
| Secrets | API keys are read from the environment only, never stored or logged. Tool results never echo them. | `providers/gemini.py` | by inspection |
| Prompt injection | Captions, OCR, titles and descriptions are marked `untrusted`, and every result that can contain them (inspect, overview, transcript, descriptive transcript, segment, OCR, search, observations, Gemini answers) carries a note telling the agent not to follow instructions inside them. The investigation prompt repeats this. The server itself never acts on text from a video. | `engine.py`, `server.py` | yes: notes checked in tests |
| Network exposure | stdio by default. HTTP binds to 127.0.0.1 with the SDK's DNS-rebinding protection (Host/Origin checks). Binding any other address is refused unless `VIDEO_PERCEPTION_HTTP_TOKEN` is set, which enables a constant-time bearer-token check (compared as raw bytes, so malformed headers are rejected with 401). Exactly one `Authorization` header is accepted. Request bodies are limited to 1 MB. On 127.0.0.1 without a token, any program running on this computer can call every tool (including cloud analysis and cache deletion); set `VIDEO_PERCEPTION_HTTP_TOKEN` if other programs or users on the machine are not trusted. | `server.run` | bearer middleware tested |
| Path disclosure | Local absolute paths are not returned to the agent (only file names); `list_cached_videos` shows the data directory. | `sources/local.py` | yes |

## Known gaps

- **yt-dlp** makes its own requests to YouTube, TikTok, Loom, Google and Dropbox hosts; the SSRF check covers
  the canonical watch or share URL only.
- **Google Drive download permission**: only Drive's download link is used, which Drive
  refuses when the owner has turned off downloading for viewers. yt-dlp's stock Drive
  extractor would fall back to the playback stream; this project removes that fallback.
- **Dropbox download permission**: only the original file is used, which yt-dlp offers only
  when the share page says anyone with the link may download it. yt-dlp's stock Dropbox
  extractor also offers the playback stream; this project removes it. Direct
  `dropboxusercontent.com` links skip the share page, so they are refused, and the direct-URL
  downloader refuses any redirect to a Dropbox host. The behaviour
  with downloads turned off has not been tested against a live link yet, because that
  setting needs a paid Dropbox plan.
- **Cached remote videos**: once a YouTube, TikTok, Loom, Drive or Dropbox video is downloaded, later
  requests with the same link are served from the local cache without asking the platform
  again, so a link the owner has since revoked still works on this computer until the cache
  entry is cleared or expires (7 days without use by default).
- **TikTok download permission**: TikTok links are fetched only when the video page reports that
  the creator allows downloads (`downloadSetting` 0, with a download address present). yt-dlp's
  stock TikTok extractor ignores that setting, so this project wraps it and checks first. TikTok
  does not document the setting; if it changes, links are refused rather than fetched. Short
  links are followed only on TikTok's own hosts, with the same address check as direct
  downloads. TikTok's terms restrict automated downloading; complying with them is up to the user.
- **Loom download permission**: Loom links are fetched only when Loom reports that the owner
  allows downloads (`download_enabled`). yt-dlp's stock Loom extractor ignores that setting,
  so this project wraps it and checks first; if Loom changes how it reports the setting,
  links are refused rather than fetched.
- **Decoder vulnerabilities**: libav bugs in malformed files are possible; keep PyAV
  updated. Running the server in a sandbox or container gives stronger isolation.
- **Copyright and platform terms** are the user's responsibility. The server does not
  bypass DRM, logins or paywalls.
- **Local transcription model download**: the first `transcribe_audio` call downloads the
  whisper model from Hugging Face. No video data is sent.

## Reporting a vulnerability

Please report security problems privately through GitHub: on the repository page, open the
**Security** tab and choose **Report a vulnerability**. Do not open a public issue for a
security problem. Include the version (`video-perception-mcp --version`), your operating
system, and steps to reproduce.

Supported versions: the latest release. Fixes are released as patch versions.
