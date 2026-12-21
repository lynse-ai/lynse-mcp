# Lynse Codex Plugin (International)

Codex plugin marketplace entry for connecting to the international Lynse MCP server (`https://mcp.lynse.ai/mcp`) via browser OAuth (CIMD and DCR supported).

## Install

```sh
codex plugin marketplace add lynse-ai/lynse-mcp
```

Then install and enable the **Lynse** plugin in Codex, complete browser OAuth sign-in, and start a new thread.

- Reading meetings, transcripts, summaries, outlines, audio links, folders, and todos uses `lynse:read`.
- Write tools additionally require `lynse:write` and explicit `confirm=true`.
- For Mainland China accounts, use `https://mcp.lynse.cn/mcp`.
