# Lynse MCP

English | [简体中文](https://github.com/lynse-ai/lynse-mcp/blob/main/README.zh-CN.md)

The official [Model Context Protocol (MCP)](https://modelcontextprotocol.io) server for **Lynse** (current version: `0.2.4`). Connect AI assistants to your meetings, transcripts, summaries, outlines, audio recordings, recording marks, folders, and to-dos using either **remote OAuth** or **local stdio**.

The underlying Lynse API client is shared with [`lynse-cli`](https://github.com/lynse-ai/lynse-cli) rather than duplicated in this repository.

## Quick Links

- **International MCP endpoint:** `https://mcp.lynse.ai/mcp` (account API: `api-en.lynse.ai`)
- **Mainland China MCP endpoint:** `https://mcp.lynse.cn/mcp` (account API: `api.lynse.cn`)
- **MCP & CLI overview page:** [lynse.ai/pages/mcp-cli](https://lynse.ai/pages/mcp-cli)
- **Lynse CLI:** [github.com/lynse-ai/lynse-cli](https://github.com/lynse-ai/lynse-cli)

## Remote Setup (Recommended)

Remote mode uses **Streamable HTTP** with **OAuth 2.1 + PKCE (`S256`)**. You sign in on the Lynse web page and grant permissions in your browser—no local Python or Node.js installation required.

The authorization server supports both **Client ID Metadata Documents (CIMD)** (`client_id_metadata_document_supported: true`) and **Dynamic Client Registration (DCR)**, with strict `resource` binding to the endpoint URL you connect to.

> [!IMPORTANT]
> Always configure new OAuth connections with `https://mcp.lynse.ai/mcp` (international) or `https://mcp.lynse.cn/mcp` (Mainland China). Legacy `www.lynse.ai/mcp` URLs now redirect to the storefront domain and do not serve MCP or OAuth endpoints.

After signing in, you can review and manage connected MCP apps from the **My Authorizations** console. Active grants can be revoked at any time (immediately invalidating every token tied to that connection). Revoked and expired records remain visible until you manually delete them. The browser uses same-origin `/platform/oauth/api/*` bridge endpoints—see the [Authorization Records API](https://github.com/lynse-ai/lynse-mcp/blob/main/docs/authorization-records-api.md) (Chinese) for the contract. When `LYNSE_MCP_TEST_UI=1` is set on a test instance, an equivalent self-test page is served at `/platform/oauth/test/authorizations`.

### Claude Code

Add the remote server and complete browser sign-in:

```bash
claude mcp add --scope user --transport http lynse https://mcp.lynse.ai/mcp
```

Inside Claude Code, run `/mcp`, select **Lynse**, and choose **Authenticate**.

### Codex

Use the international endpoint `https://mcp.lynse.ai/mcp` (Mainland China accounts use `https://mcp.lynse.cn/mcp`).

**Option 1: Codex Plugin Marketplace (International)**

```bash
codex plugin marketplace add lynse-ai/lynse-mcp
```

Install and enable the **Lynse** plugin in Codex, complete browser OAuth sign-in, and start a new thread. See [`plugins/lynse-codex/README.md`](https://github.com/lynse-ai/lynse-mcp/blob/main/plugins/lynse-codex/README.md).

**Option 2: Codex CLI**

```bash
codex mcp add lynse --url https://mcp.lynse.ai/mcp
codex mcp login lynse --scopes lynse:read
```

If your Codex version requires explicit Dynamic Client Registration, add `--oauth-client-registration dcr` to the login command.

You can also add the server directly to `~/.codex/config.toml`:

```toml
[mcp_servers.lynse]
url = "https://mcp.lynse.ai/mcp"
```

See the [Codex MCP documentation](https://developers.openai.com/codex/mcp) and the repo's [Codex test notes](https://github.com/lynse-ai/lynse-mcp/blob/main/docs/CODEX_TEST.md) (Chinese) for troubleshooting.

### Other Remote MCP Clients (Cursor, etc.)

Add `https://mcp.lynse.ai/mcp` as a remote Streamable HTTP MCP server in your client's settings, then sign in through your browser and start with read-only access (`lynse:read`).

### WorkBuddy (Mainland China)

Add the following custom MCP configuration:

```json
{
  "mcpServers": {
    "lynse": {
      "type": "streamableHttp",
      "url": "https://mcp.lynse.cn/mcp"
    }
  }
}
```

WorkBuddy handles OAuth login automatically. Connector metadata declares server-side OAuth (`auth_mode: "server-side"`, `server_auth.auth_type: "mcp_oauth"`) per WorkBuddy's specification.

To build the Mainland China connector package (strictly under 20 MB; metadata, remote MCP config, and icon only):

```bash
python3 scripts/package_workbuddy.py \
  --url https://mcp.lynse.cn/mcp \
  --output dist/lynse-workbuddy-cn.zip
```

Without `--url`, the script defaults to the international endpoint (`https://mcp.lynse.ai/mcp`). See the [WorkBuddy packaging guide](https://github.com/lynse-ai/lynse-mcp/blob/main/docs/WORKBUDDY_PACKAGE.md) (Chinese) and [WorkBuddy's connector docs](https://open.workbuddy.cn/docs/connector).

### Muse (muse.ai Web App)

Muse web connectors require a public HTTPS MCP server. The [Muse Connector Platform](https://muse.ai/platform) outlines connector submission, review, and directory publishing, though its public pages do not specify a custom MCP URL schema. End-to-end testing with a live Muse account has not yet been completed in this repository; do not reuse Muse Code's local `settings.json` format for `muse.ai`. Verify the exact OAuth callback and authentication requirements provided by the platform when submitting or connecting.

## Local Setup (stdio)

Local stdio mode requires **Python 3.11+**.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-mcp.txt
```

On Windows, replace `.venv/bin/python` with `.venv\Scripts\python.exe`. Dependencies pin `mcp==2.3.0` (MCP Python SDK 2.x) and pull `lynse-cli` from `main`. For side-by-side local development with a checkout of `lynse-cli`:

```bash
.venv/bin/python -m pip install -e ../lynse-cli "mcp==2.3.0"
```

**Codex local config** (replace with your absolute paths):

```toml
[mcp_servers.lynse]
command = "/absolute/path/to/lynse-mcp/.venv/bin/python"
args = ["/absolute/path/to/lynse-mcp/lynse_mcp.py"]
tool_timeout_sec = 360
```

**WorkBuddy local config:**

```json
{
  "mcpServers": {
    "lynse": {
      "type": "stdio",
      "command": "/absolute/path/to/lynse-mcp/.venv/bin/python",
      "args": ["/absolute/path/to/lynse-mcp/lynse_mcp.py"]
    }
  }
}
```

The client launches the stdio process directly, so the working directory does not matter.

### Local Authentication

On first use, the server opens a secure local browser page to collect and validate your Lynse API key—keys never enter chat history or tool arguments. Your MCP client must support **MCP URL elicitation** for this flow. Existing credentials in `~/.lynse/config.json` (from `lynse auth login`) or the `LYNSE_API_KEY` / `LYNSE_ACCESS_TOKEN` environment variables are also picked up automatically. If your client does not support URL elicitation, use remote OAuth instead.

### Node.js Launcher

The npm package (`@lynse.ai/lynse-mcp`) bundles only the local runtime files. Its launcher (`bin/lynse-mcp.js`, requires **Node.js 18+**) picks Python in this order:

1. `LYNSE_MCP_PYTHON`
2. A `.venv` directory inside the package
3. System Python (`python3` / `python`)

`npm` and `npx` do **not** install Python dependencies automatically. From a local checkout, you can run `node bin/lynse-mcp.js`.

### Lynse Desktop

Lynse Desktop includes a built-in local MCP toggle under **Settings → AI Assistant → MCP Connection**, exposing local and signed-in cloud data without requiring Python or Node.js. Enable it, copy the generated Codex or WorkBuddy config, and keep Lynse Desktop running. See the [Lynse Desktop MCP guide](https://github.com/lynse-ai/lynse-mcp/blob/main/docs/DESKTOP_MCP.md) (Chinese) for details. The desktop endpoint is loopback-only; web connectors like `muse.ai` require the remote HTTPS endpoint.

## Tools & Permissions

Remote connections default to `lynse:read`. Write operations require both the `lynse:write` OAuth scope and an explicit `confirm=true` argument.

| Category | Tool | Access | Notes |
| --- | --- | --- | --- |
| Auth | `get_auth_status` | Read | Check connection status without exposing credentials |
| Auth (local only) | `authorize_lynse` | Write | Enter and validate a Lynse key via a secure local browser page |
| Auth (local only) | `reset_lynse_key` | Write | Replace the saved key (`confirm=true`; takes effect only after validation) |
| Account | `get_current_user` | Read | Filtered profile fields for the signed-in account |
| Meetings | `list_meetings` | Read | List recent meetings by time range (default: 7 days) |
| Meetings | `search_meetings` | Read | Search meetings by title with pagination |
| Meetings | `get_meeting` | Read | Returns conclusion prose by default; pass `content="info" \| "outline" \| "transcript"` and page long output with `max_chars` / `offset` |
| Audio | `get_meeting_audio` | Read | Returns a pre-signed download link (call again when expired; checks cloud object availability) |
| Marks | `get_meeting_marks` | Read | Get playback offsets, text marks, and image records for a `file_id` |
| Marks | `list_mark_images` | Read | List mark image records by recording `md5` |
| Marks | `get_mark_image` | Read | Exchange an `image_id` for a temporary signed HTTPS resource link |
| Transcription | `get_transcription_status` | Read | Check status for 1–100 `file_id` values |
| Transcription | `transcribe_meeting` | Write | Submit cloud transcription and summary (`confirm=true`; may consume credits) |
| Transcription | `auto_transcribe_new_recordings` | Write | Scan once for new cloud recordings and submit (`confirm=true`; first run sets a baseline) |
| Folders | `list_folders` | Read | List meeting folders |
| Folders | `create_folder` | Write | Create a folder (`confirm=true`) |
| Folders | `move_meetings` | Write | Move meetings to a folder or back to unfiled (`confirm=true`) |
| Organization | `plan_meeting_organization` | Read | Preview a folder organization plan without modifying data |
| Organization | `apply_meeting_organization` | Write | Create folders and move meetings from the plan (`confirm=true`) |
| To-dos | `list_todos` | Read | List to-dos with status filter (`all`, `open`, `done`) and pagination |
| To-dos | `delete_todos` | Destructive | Permanently delete selected to-dos (`confirm=true`) |
| To-dos | `clear_completed_todos` | Destructive | Permanently delete all completed to-dos (`confirm=true`) |

### Security Boundaries

- `get_meeting` omits inline base64 mind-map images by default so large binary payloads don't overwhelm your context window.
- Replacing a local key only overwrites the saved key after the new key validates successfully. Environment-variable credentials must be updated in the environment before restarting the server.
- Remote access tokens expire in up to 15 minutes; refresh tokens rotate on use with a 30-day idle window (`LYNSE_MCP_REFRESH_IDLE_DAYS`), and grants expire after 90 days (`LYNSE_MCP_GRANT_DAYS`). Revoking a token or replaying a rotated refresh token immediately revokes the entire grant.

## MCP Apps UI

Clients that support [MCP Apps](https://modelcontextprotocol.io/extensions/apps/overview) can render interactive, inline views for three presentation tools:

| Tool | UI | Resource |
| --- | --- | --- |
| `show_meetings` | Meeting list, title search, pagination, summary/outline/transcript reader, audio playback with speed controls and link refresh; pass `file_id` to open one meeting directly | `ui://lynse/meetings-v1.html` |
| `show_todos` | Read-only to-do list with `all` / `open` / `done` filters, due dates, pagination, and source meeting links | `ui://lynse/todos-v1.html` |
| `show_confirmation` | Single-choice selector (e.g., A/B/C) with explicit confirm and cancel actions routed back to the chat | `ui://lynse/confirmation-v1.html` |

Internally, the UI widgets also use three app-only read tools (`read_meetings_view`, `read_meeting_view`, and `read_todos_view`) so filtering and navigation update in place instead of spawning new cards.

Views adapt to the host's light/dark theme variables (falling back to a teal accent). Standard MCP clients without MCP Apps support still receive plain-text and structured JSON results. `show_confirmation` only returns `awaiting_user`—when the user confirms, it posts their selection back via `ui/message` and never triggers a write tool directly.

See the [MCP Apps guide](https://github.com/lynse-ai/lynse-mcp/blob/main/docs/MCP_APPS.md) (Chinese) for local building, CSP/media origins, and the interactive preview server.

## Cloud Recording Transcription

Transcription tools share the same API client and `TRANSCRIPTION_OPERATIONS` contract with `lynse-cli`. Install MCP from `lynse-cli`'s `main` branch; when developing both repositories together, merge `lynse-cli` changes to `main` before rebuilding MCP images.

| MCP Tool | `lynse-cli` Command | Behavior |
| --- | --- | --- |
| `transcribe_meeting` | `meetings transcribe` | Submits cloud transcription and summary; returns a task ID (may consume credits) |
| `get_transcription_status` | `meetings transcribe-status` | Read-only progress check for up to 100 file IDs per call |
| `auto_transcribe_new_recordings` | `meetings auto-transcribe --once` | Runs one scan for newly uploaded cloud recordings; first call sets a baseline only |

Key behaviors:

- Submitting and auto-transcribing require `confirm=true` (and `lynse:write` on remote connections). Status checks are read-only.
- `auto_transcribe_new_recordings` executes a single scan—it never starts an infinite loop inside an MCP call. Schedule repeated calls from an authorized client or cron job.
- Incomplete uploads stay pending for a later scan. Existing tasks, historical recordings, and non-audio files are skipped.
- A `needsReview` entry means the submission outcome is ambiguous; inspect server status before retrying rather than resubmitting automatically.
- A returned task ID confirms submission, not completion.
- By default, CLI and MCP share state under `~/.lynse/auto-transcribe/`, isolated by account and API host. Server admins can override this with a persistent `LYNSE_AUTO_TRANSCRIBE_STATE_DIR` (e.g., `/data/auto-transcribe`). MCP clients cannot specify server paths, and responses strip server paths and raw upstream error bodies.

To refresh `lynse-cli` in an existing local install:

```bash
.venv/bin/python -m pip install --force-reinstall --no-deps \
  "lynse-cli @ git+https://github.com/lynse-ai/lynse-cli.git@main"
```

When rebuilding online Docker images, run `docker compose build --no-cache` to pull the latest Git dependency. For offline builds, run `python3 scripts/vendor_cli.py prepare` on a build host to vendor `main` with its source commit and wheel SHA-256 checksum.

## Development & Deployment

Install test dependencies and run the test suite:

```bash
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m unittest discover -s tests -v
```

Dependency files are split by purpose:

- `requirements-mcp.txt` — local stdio server (`mcp==2.3.0` + `lynse-cli`)
- `requirements-remote.txt` — remote OAuth server (adds `cryptography`)
- `requirements-dev.txt` — tests and tooling (adds `httpx`)

The default `production` Docker stage excludes Git and the web test client. Test deployments opt into the `test-ui` build stage explicitly. Tests and deployment scripts stay in the repository and are excluded from the npm package.

For multi-user hosting, run `lynse_remote.py`—see [Account OAuth & Deployment](https://github.com/lynse-ai/lynse-mcp/blob/main/docs/ACCOUNT_OAUTH.md) (Chinese). Do **not** expose `lynse_mcp.py --transport streamable-http` publicly; it is strictly for local loopback debugging.

## Additional Documentation

Most deep-dive operational guides in `docs/` are currently written in Chinese:

- [Account OAuth & Deployment](https://github.com/lynse-ai/lynse-mcp/blob/main/docs/ACCOUNT_OAUTH.md)
- [Authorization Records Bridge API](https://github.com/lynse-ai/lynse-mcp/blob/main/docs/authorization-records-api.md)
- [MCP Apps Guide & Local Preview](https://github.com/lynse-ai/lynse-mcp/blob/main/docs/MCP_APPS.md)
- [WorkBuddy Connector Package](https://github.com/lynse-ai/lynse-mcp/blob/main/docs/WORKBUDDY_PACKAGE.md)
- [Lynse Desktop Local MCP](https://github.com/lynse-ai/lynse-mcp/blob/main/docs/DESKTOP_MCP.md)
- [Codex Testing Notes](https://github.com/lynse-ai/lynse-mcp/blob/main/docs/CODEX_TEST.md)
- [Mainland China Deployment Notes](https://github.com/lynse-ai/lynse-mcp/blob/main/docs/deployment-www-lynse-cn.md) & [2026-10-31 Update](https://github.com/lynse-ai/lynse-mcp/blob/main/docs/deployment-www-lynse-cn-2026-10-31.md)

## License

MIT
