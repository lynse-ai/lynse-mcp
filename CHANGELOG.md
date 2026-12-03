# Changelog

## 0.2.3 (connector zips published 2026-12-03; Git tag pending)

The WorkBuddy connector zips (`dist/lynse-workbuddy-cn.zip` → `lynse-mcp-workbuddy-cn-0.2.3.zip`, connector version 0.2.3) were published to https://www.lynse.cn/app/downloads on 2026-12-03 with the web 0.1.2 release (`releases/20261203-141610-web-0.1.2`); the Agent 配置 page advertises v0.2.3 (`MCP_CN_VERSION`). No Git tag or GitHub Release exists yet.

Source tree at this version: the WorkBuddy/PRM/DCR fixes and the international domain migration. The SSO/OIDC work is **excluded** from this release; it lives on the `release/0.2.3-sso` branch for a later release.

### Version traceability

- `v0.2.2` was never tagged. Production self-identified as v0.2.2 after two incremental patches on 2026-11-17 (domestic final image `lynse-mcp-cn:20261117-162155`): PRM `scopes_supported` was widened to `lynse:read lynse:write`, then DCR default scopes were widened so WorkBuddy's scope-less registration could request write access. Test environment followed with a third incremental deploy on 2026-11-19 (`ai-test-20261119-221504`), adding the `api-en.lynse.ai` backend migration. Those images are the de-facto v0.2.2 patch set; the remote Git tag remains `v0.2.1`.
- This tree contains that production patch set **plus** the domain-migration code/deploy changes and the connector/server-side OAuth packaging changes that were never deployed as a tagged release. Tagging it `v0.2.2` would make the tag differ from what production actually runs, so the candidate is numbered **0.2.3** and keeps `v0.2.2` as a documentation-only label for the 11-17 patches. No tag or GitHub Release has been created for either version yet.

### Changed

- International deployment now uses `https://api-en.lynse.ai` as the account backend instead of `https://gapp.lynse.cn`. The existing server environment file is migrated in place with a backup; domestic `https://api.lynse.cn` is unchanged.
- Default local authorization prefill and the development OAuth client now point to the international backend. Override with `LYNSE_API_HOST` or `LYNSE_ACCOUNT_API_ORIGIN` as before.
- MCP and WorkBuddy connector entrypoints use the new `mcp.lynse.cn` / `mcp.lynse.ai` hosts; old `www.lynse.cn/mcp` and `www.lynse.ai/mcp` keep proxying to the same services. Existing sessions continue, but new authorization and refresh requests against the old hosts fail with `invalid_target` and clients must re-authorize on the new host.

### Fixed

- Declare server-side OAuth in the WorkBuddy connector metadata (`auth_mode: "server-side"`, `server_auth.auth_type: "mcp_oauth"`, matching resource URL and `lynse:read lynse:write` scopes) so WorkBuddy accepts the connector instead of rejecting it as an unauthenticated MCP.
- Validate that OAuth metadata in `scripts/package_workbuddy.py` and rewrite `server_auth.data.mcp_oauth.server_url` when `--url` overrides the MCP endpoint.
- Advertise both `lynse:read` and `lynse:write` in the RFC 9728 protected-resource metadata.
- Default dynamic client registration to both scopes. WorkBuddy omits `scope` when registering its client and then requests `lynse:read lynse:write` at authorization; the read-only registration default made that request fail with `invalid_scope`.
- Bump the connector version past the already-published 0.2.1; WorkBuddy requires every upload to be strictly newer.

### Compatibility notice (token re-authorization)

- Resource binding is validated by strict equality. Tokens and authorizations issued before the 2026-11-13 domain migration (against `www.lynse.cn/mcp` / `www.lynse.ai/mcp`) that have not refreshed since will receive HTTP 401 after upgrading and must re-authorize against `mcp.lynse.cn/mcp` / `mcp.lynse.ai/mcp`. With the 90-day absolute grant lifetime, these legacy credentials are expected to expire naturally by **2026-12-13**. The strict validation is deliberately kept; no blanket logout is forced and the validation is not relaxed in this release.

## 0.2.2 (2026-11-17; production patches only, no independent tag)

This is a documentation label for the two incremental production patches and the corresponding test-environment patch. There is no `v0.2.2` Git tag and no standalone source tree at this version; see the traceability note under 0.2.3 above.

### Fixed

- PRM `scopes_supported` on `mcp.lynse.cn` was widened to `lynse:read lynse:write` (image `lynse-mcp-cn:20261117-161301`).
- DCR default scopes were widened to both scopes so scope-less WorkBuddy registrations can request write access (final domestic image `lynse-mcp-cn:20261117-162155`).
- The international test environment received the same write-scope patches plus the `api-en.lynse.ai` backend migration on 2026-11-19 (release `ai-test-20261119-221504`).

## 0.2.1 (2026-11-11; tag `v0.2.1`)

### New Features
