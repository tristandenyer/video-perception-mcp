# Connect an AI client

The server speaks MCP over **stdio** (default) and **Streamable HTTP**
(`video-perception-mcp serve --http`, `http://127.0.0.1:8765/mcp`). Frames are returned as MCP
`image` content blocks (base64 JPEG or PNG), each preceded by a text block with its timestamp.

Every config below starts the server the same way:

```
uv run --directory /ABSOLUTE/PATH/TO/video-perception-mcp --quiet video-perception-mcp serve
```

Replace `/ABSOLUTE/PATH/TO/video-perception-mcp` with the folder you cloned. Get it with
`pwd` inside that folder.

**Desktop apps and `uv`:** apps started from the Dock or Start menu often do not see your
shell's `PATH`, so `"command": "uv"` fails with "command not found" or "spawn uv ENOENT".
Use the full path from `which uv` (macOS, Linux) or `where.exe uv` (Windows), for example
`/opt/homebrew/bin/uv`, `/home/you/.local/bin/uv` or `C:/Users/you/.local/bin/uv.exe`.

**Windows paths in JSON:** use forward slashes (`C:/Users/you/video-perception-mcp`) or
doubled backslashes (`C:\\Users\\you\\video-perception-mcp`).

## Verification status

"Tested" means a real session in that client called the tools and its model received the
images. "Config from docs" means the format comes from that client's documentation and has
not been run with this server yet. Reports from users are welcome.

| Client | Status | Model sees frames |
|---|---|---|
| Claude Code 2.1.345 (macOS) | **tested**: connected, tools called, frames seen by the model | **yes** (tested) |
| MCP Python SDK client, stdio and HTTP | **tested** (automated tests) | n/a |
| Codex CLI 0.172.0 | `codex mcp add` syntax checked; not run in a session | reported yes since openai/codex PR #5600; **not tested here** |
| Claude Desktop | config from docs | expected yes; **not tested here** |
| Cursor | config from docs | **not tested here** |
| VS Code (GitHub Copilot agent mode) | config from docs | **not tested here** |
| Gemini CLI | config from docs | **not tested here** |
| Windsurf | config from docs | **not tested here** |
| ChatGPT | cannot reach a local server (see below) | developer reports say image blocks are unreliable |

If a client does not pass images to its model, the agent still gets timestamps,
measurements, OCR text and transcripts, but cannot look at frames. The tools tell the agent
to say so in its answer.

## Claude Code

User scope (available in every project):

```bash
claude mcp add video-perception --scope user \
  -e VIDEO_PERCEPTION_LOG_LEVEL=WARNING \
  -- uv run --directory /ABSOLUTE/PATH/TO/video-perception-mcp --quiet video-perception-mcp serve
```

Project scope: this repository already contains `.mcp.json`. Claude Code asks you to approve
it the first time you run `claude` in the folder.

Check: run `/mcp` inside Claude Code. `video-perception` should be listed as connected with
22 tools.

Claude Code warns when one tool result exceeds its MCP output limit
(`MAX_MCP_OUTPUT_TOKENS`). If that happens, ask for fewer frames, a lower `width`, or a
contact sheet.

## Codex CLI

```bash
codex mcp add video-perception \
  --env VIDEO_PERCEPTION_LOG_LEVEL=WARNING \
  -- uv run --directory /ABSOLUTE/PATH/TO/video-perception-mcp --quiet video-perception-mcp serve
```

Or in `~/.codex/config.toml` (also in `examples/codex-config.toml`):

```toml
[mcp_servers.video-perception]
command = "uv"
args = ["run", "--directory", "/ABSOLUTE/PATH/TO/video-perception-mcp", "--quiet", "video-perception-mcp", "serve"]
env = { VIDEO_PERCEPTION_LOG_LEVEL = "WARNING" }
startup_timeout_sec = 60
tool_timeout_sec = 300
```

The first `inspect_video` on a long video can take longer than default tool timeouts; the
setting above allows 5 minutes. Long work also runs in the background, and
`get_processing_status` reports progress.

## Claude Desktop

Settings → Developer → Edit Config, or edit the file directly:
- macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
- Windows: `%APPDATA%\Claude\claude_desktop_config.json`
- Linux: no official Claude Desktop app.

```json
{
  "mcpServers": {
    "video-perception": {
      "command": "/ABSOLUTE/PATH/TO/uv",
      "args": ["run", "--directory", "/ABSOLUTE/PATH/TO/video-perception-mcp", "--quiet",
               "video-perception-mcp", "serve"],
      "env": { "VIDEO_PERCEPTION_LOG_LEVEL": "WARNING" }
    }
  }
}
```

Quit and reopen Claude Desktop after saving.

## Cursor

`~/.cursor/mcp.json` (all projects) or `.cursor/mcp.json` (one project). Use the same
`mcpServers` block as Claude Desktop.

## Windsurf

`~/.codeium/windsurf/mcp_config.json`. Use the same `mcpServers` block as Claude Desktop.

## Gemini CLI

`~/.gemini/settings.json` (all projects) or `.gemini/settings.json` (one project). Add the
same `mcpServers` block as Claude Desktop to the existing settings object.

## VS Code (GitHub Copilot agent mode)

`.vscode/mcp.json` in a workspace. VS Code uses a `servers` key and a `type` field:

```json
{
  "servers": {
    "video-perception": {
      "type": "stdio",
      "command": "uv",
      "args": ["run", "--directory", "/ABSOLUTE/PATH/TO/video-perception-mcp", "--quiet",
               "video-perception-mcp", "serve"],
      "env": { "VIDEO_PERCEPTION_LOG_LEVEL": "WARNING" }
    }
  }
}
```

## Without cloning (uvx)

A client can run the server straight from PyPI. `uv` downloads and caches it on first start,
which takes 15 seconds or more; run the command once in a terminal first so the client does
not time out:

```bash
uvx --python 3.12 --from "video-perception-mcp[all]" video-perception-mcp doctor
```

Then use `uvx` as the command, with these arguments:

```json
"command": "uvx",
"args": ["--python", "3.12", "--from", "video-perception-mcp[all]",
         "video-perception-mcp", "serve"]
```

`--python 3.12` matters: without it, `uvx` may pick an older system Python and fail with
"current Python version does not satisfy Python>=3.12".

To run one specific version, put it in the `--from` value: `"video-perception-mcp[all]==1.7.1"`.
`uvx` keeps using the copy it cached first; to get a newer release, add `--refresh` once.

To run the latest code from GitHub instead of a PyPI release, use
`"video-perception-mcp[all] @ git+https://github.com/tristandenyer/video-perception-mcp"`
as the `--from` value.

## ChatGPT

ChatGPT connects to MCP servers over the internet (HTTPS), not to `localhost`, so it cannot
reach this server directly. Options, in order of preference for privacy:

1. **Use a local client instead** (Claude Code, Codex, Claude Desktop, Cursor...). They run the
   server on your computer over stdio; no video leaves your machine.
2. **Expose the HTTP transport through a tunnel** only if you accept that the server is then
   reachable from the internet:
   ```bash
   export VIDEO_PERCEPTION_HTTP_TOKEN="$(openssl rand -hex 32)"
   uv run video-perception-mcp serve --http            # 127.0.0.1:8765
   # then run a tunnel (e.g. cloudflared, ngrok) to http://127.0.0.1:8765
   ```
   Keep the token secret, and limit `VIDEO_PERCEPTION_ALLOWED_ROOTS` to a folder holding only
   the videos you want to share. The server refuses to bind a non-loopback address without a
   token, but a tunnel forwards to loopback, so **set the token yourself** before tunnelling.
   ChatGPT connectors support OAuth or no authentication, so it may not accept a static
   bearer token; in that case, do not tunnel.
3. Even when connected, ChatGPT may not pass image blocks to the model. Text results still
   work; looking at frames does not.

## Any other MCP client

Any client that can start a stdio server can run the command at the top of this page. Check
that the client passes `image` content to its model.
