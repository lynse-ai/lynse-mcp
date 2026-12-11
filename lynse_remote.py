"""Account-authenticated Streamable HTTP MCP and website OAuth bridge."""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass, field
import os
import re
import secrets
import time
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.middleware.client_auth import AuthenticationError, ClientAuthenticator
from mcp.server.auth.handlers.revoke import RevocationRequest
from mcp.server.auth.routes import build_resource_metadata_url, cors_middleware, create_protected_resource_routes
from mcp.server.auth.provider import (
    AccessToken, AuthorizationCode, AuthorizationParams, AuthorizeError,
    RefreshToken, RegistrationError, TokenError, construct_redirect_uri,
)
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse
from starlette.responses import Response
from starlette.routing import Route
from pydantic import ValidationError
from lynse import LynseAPIError

from lynse_account import AccountBackend, AccountError, AccountLynseAPI
from lynse_mcp import LynseMCPTools, LynseToolError, create_server
from lynse_oauth_store import OAuthStore, fingerprint
from lynse_workbuddy_review import REVIEW_NAME, REVIEW_SUBJECT, WorkBuddyReview, WorkBuddyReviewAPI, review_dataset

READ = "lynse:read"
WRITE = "lynse:write"
COOKIE = "lynse_mcp_browser"
API_PATH = "/platform/oauth/api"
# Revoked and expired authorization records stay visible for this long.
RETENTION = 180 * 86400


def secure_origin(value: str) -> str:
    p = urlsplit(value)
    if (p.scheme != "https" and not (p.scheme == "http" and p.hostname in {"localhost", "127.0.0.1"})) \
            or not p.hostname or p.username or p.password or p.query or p.fragment:
        raise ValueError("Public URLs must use HTTPS (HTTP is allowed only on loopback)")
    return f"{p.scheme}://{p.netloc}"


@dataclass(frozen=True)
class Settings:
    resource: str
    web_origin: str
    api_origin: str
    encryption_key: str
    database: str
    wechat_callback: str = ""
    wechat_type: str = "WECHAT_JUMP"
    redirect_schemes: tuple[str, ...] = ("workbuddy", "cursor", "vscode")
    test_ui: bool = False
    grant_days: int = 90
    refresh_idle_days: int = 30
    stateless_http: bool = False
    allowed_origins: tuple[str, ...] = ()
    workbuddy_review: WorkBuddyReview | None = field(default=None, repr=False)

    def __post_init__(self):
        secure_origin(self.resource)
        if urlsplit(self.resource).path != "/mcp":
            raise ValueError("MCP public URL must use the /mcp path")
        for origin in (self.web_origin, self.api_origin, *self.allowed_origins):
            if secure_origin(origin) != origin:
                raise ValueError("Website/API/allowed origin must have no path or trailing slash")
        if self.wechat_callback and self.wechat_callback != self.web_origin + "/platform/oauth/wechat":
            raise ValueError("WeChat callback must be the website's /platform/oauth/wechat page")
        if min(self.grant_days, self.refresh_idle_days) < 1 or self.refresh_idle_days > self.grant_days:
            raise ValueError("Grant windows must be positive and the idle window cannot exceed it")

    @classmethod
    def from_env(cls):
        extra_origins = tuple(
            item.strip() for item in os.environ.get("LYNSE_MCP_ALLOWED_ORIGINS", "").split(",")
            if item.strip()
        )
        return cls(
            resource=os.environ.get("LYNSE_MCP_PUBLIC_URL", "https://mcp.lynse.cn/mcp"),
            web_origin=os.environ.get("LYNSE_WEB_ORIGIN", "https://www.lynse.cn"),
            api_origin=os.environ.get("LYNSE_ACCOUNT_API_ORIGIN", "https://api.lynse.cn"),
            encryption_key=os.environ["LYNSE_MCP_ENCRYPTION_KEY"],
            database=os.environ.get("LYNSE_MCP_DATABASE", "runtime-data/oauth.sqlite3"),
            wechat_callback=os.environ.get("LYNSE_WECHAT_CALLBACK_URL", ""),
            wechat_type=os.environ.get("LYNSE_WECHAT_AUTH_TYPE", "WECHAT_JUMP"),
            redirect_schemes=tuple(os.environ.get(
                "LYNSE_MCP_REDIRECT_SCHEMES", "workbuddy,cursor,vscode").split(",")),
            test_ui=os.environ.get("LYNSE_MCP_TEST_UI", "0") == "1",
            grant_days=int(os.environ.get("LYNSE_MCP_GRANT_DAYS", "90")),
            refresh_idle_days=int(os.environ.get("LYNSE_MCP_REFRESH_IDLE_DAYS", "30")),
            stateless_http=os.environ.get("LYNSE_MCP_STATELESS_HTTP", "0") == "1",
            allowed_origins=extra_origins,
            workbuddy_review=WorkBuddyReview.from_env(),
        )


class GrantCode(AuthorizationCode):
    grant_id: str


class GrantRefresh(RefreshToken):
    grant_id: str


def authorization_view(grant_id: str, record: dict, now: float | None = None):
    """Public view of one authorization record; no secrets ever leave the store."""
    moment = time.time() if now is None else now
    status = record.get("status", "valid")
    if status == "valid" and record.get("grant_expires", 0) <= moment:
        status = "expired"
    return {"authorization_id": grant_id, "client_id": record["client_id"],
            "client_name": record["client_name"], "grant_type": record.get("grant_type", "oauth"),
            "scopes": record["scopes"], "status": status,
            "authorized_at": record["authorized_at"], "expires_at": record["grant_expires"]}


class AccountOAuthProvider:
    def __init__(self, settings: Settings, store: OAuthStore, backend: AccountBackend):
        self.settings, self.store, self.backend = settings, store, backend
        # Match RFC 8414/9207 canonical issuer form (no trailing slash); SDK 2.x
        # AuthSettings preserves empty paths via url_preserve_empty_path=True.
        self.issuer = secure_origin(settings.resource)
        self.review = settings.workbuddy_review
        self.review_generation = self._load_review_generation()

    def _load_review_generation(self):
        with self.store.transaction() as db:
            if not self.review or self.review.expires <= time.time():
                self.store.delete(db, "review-config", REVIEW_SUBJECT)
                return None
            configuration = self.review.generation(self.settings.encryption_key)
            record = self.store.read(db, "review-config", REVIEW_SUBJECT)
            if not record or record["configuration"] != configuration:
                record = {"configuration": configuration, "generation": secrets.token_urlsafe(32)}
                self.store.write(db, "review-config", REVIEW_SUBJECT, record, self.review.expires)
            return record["generation"]

    def review_active(self, generation):
        if not generation or generation != self.review_generation or self.review.expires <= time.time():
            return False
        record = self.store.get("review-config", REVIEW_SUBJECT)
        return record is not None and record["generation"] == generation

    def grant_active(self, grant):
        if not grant or grant.get("idle_expires", grant["expires"]) <= time.time():
            return False
        return "review_generation" not in grant or self.review_active(grant["review_generation"])

    async def get_client(self, client_id: str):
        value = self.store.get("client", client_id)
        return OAuthClientInformationFull.model_validate(value) if value else None

    async def register_client(self, client: OAuthClientInformationFull):
        if not client.redirect_uris or len(client.redirect_uris) > 10:
            raise RegistrationError("invalid_redirect_uri", "Register 1 to 10 redirect URIs")
        for uri in client.redirect_uris:
            p = urlsplit(str(uri))
            allowed = (p.scheme == "https" and bool(p.hostname)) or (
                p.scheme == "http" and p.hostname in {"localhost", "127.0.0.1", "::1"}
            ) or p.scheme in self.settings.redirect_schemes
            if not allowed or p.fragment or p.username or p.password:
                raise RegistrationError("invalid_redirect_uri", "Redirect URI is not permitted")
        # DCR is open, so this TTL only bounds cleanup, not trust — but it must
        # outlive the longest grant a client authorizes, or active grants lose
        # their client record at the exact moment they expire.
        self.store.put("client", client.client_id, client.model_dump(mode="json"), time.time() + 365 * 86400)

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams):
        if params.resource != self.settings.resource:
            raise AuthorizeError("invalid_target",
                                 f"resource is required and must equal {self.settings.resource}")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", params.code_challenge):
            raise AuthorizeError("invalid_request", "S256 PKCE challenge is required")
        scopes = params.scopes or [READ]
        if READ not in scopes or not set(scopes).issubset({READ, WRITE}):
            raise AuthorizeError("invalid_scope", "Unsupported Lynse scopes")
        ticket = secrets.token_urlsafe(32)
        self.store.put("pending", fingerprint(ticket), {
            "client_id": client.client_id, "client_name": (client.client_name or "MCP 客户端")[:120],
            "params": params.model_dump(mode="json") | {"scopes": scopes},
            "csrf": secrets.token_urlsafe(32), "browser": None, "expires": time.time() + 600,
        }, time.time() + 600)
        return self.settings.web_origin + "/platform/oauth?" + urlencode({"ticket": ticket})

    async def load_authorization_code(self, client, code):
        value = self.store.get("code", fingerprint(code))
        if not value or value["client_id"] != client.client_id:
            return None
        # `token_response` is our internal idempotency cache, not an OAuth field.
        return GrantCode(code=code, **{k: v for k, v in value.items()
                                      if k != "token_response"})

    def _issue(self, db, client_id, grant_id, scopes):
        grant = self.store.read(db, "grant", grant_id)
        if not self.grant_active(grant) or not set(scopes).issubset(grant["scopes"]):
            raise TokenError("invalid_grant", "Authorization expired; sign in again")
        moment = time.time()
        # Refresh tokens slide a fresh idle window on every use, capped by the grant's absolute expiry.
        idle = min(moment + self.settings.refresh_idle_days * 86400, grant["expires"])
        if idle <= moment:
            raise TokenError("invalid_grant", "Authorization expired")
        access, refresh = secrets.token_urlsafe(32), f"{grant_id}.{secrets.token_urlsafe(48)}"
        lifetime = min(900, int(grant["expires"] - moment))
        common = {"client_id": client_id, "grant_id": grant_id, "scopes": scopes,
                  "subject": grant["subject"], "resource": self.settings.resource}
        self.store.write(db, "access", fingerprint(access), common | {"expires_at": int(moment) + lifetime},
                         moment + lifetime)
        self.store.write(db, "refresh", fingerprint(refresh), common | {"expires_at": int(idle)}, idle)
        grant["idle_expires"] = idle
        self.store.write(db, "grant", grant_id, grant, grant["expires"])
        return OAuthToken(access_token=access, token_type="Bearer", expires_in=lifetime,
                          refresh_token=refresh, scope=" ".join(scopes))

    async def exchange_authorization_code(self, client, authorization_code):
        key = fingerprint(authorization_code.code)
        with self.store.transaction() as db:
            value = self.store.read(db, "code", key)
            if not value or value["client_id"] != client.client_id:
                raise TokenError("invalid_grant", "Authorization code already used or expired")
            replay = value.get("token_response")
            if replay is not None:
                # A custom-scheme callback (workbuddy://...) can be delivered more
                # than once: the consent page has both an auto-redirect timer and a
                # manual "continue" button, and macOS may forward the deep link
                # twice. The SDK has already re-verified client_id, PKCE,
                # redirect_uri and expiry before getting here. Replaying the exact
                # token bundle from the first exchange makes the duplicate callback
                # harmless instead of letting "code does not exist" make the client
                # discard the credentials it just stored. No new token is minted,
                # the window is bounded by the code's original 120s lifetime, and
                # a revoked or expired grant still fails closed.
                if not self.grant_active(self.store.read(db, "grant", value["grant_id"])):
                    raise TokenError("invalid_grant", "Authorization expired; sign in again")
                return OAuthToken.model_validate(replay)
            token = self._issue(db, client.client_id, value["grant_id"], value["scopes"])
            value["token_response"] = token.model_dump(mode="json")
            self.store.write(db, "code", key, value, value["expires_at"])
            return token

    async def load_refresh_token(self, client, refresh_token: str):
        key = fingerprint(refresh_token)
        value = self.store.get("refresh", key)
        if not value:
            # RFC 9700 4.14: presenting a rotated (consumed) refresh token revokes
            # its whole grant family; the SDK turns the missing row into invalid_grant.
            grant_id = self._refresh_grant_id(refresh_token)
            ring = self.store.get("consumed", grant_id) if grant_id else None
            if ring and key in ring["fingerprints"]:
                with self.store.transaction() as db:
                    self._revoke_grant(db, grant_id)
            return None
        if value["client_id"] != client.client_id:
            return None
        return GrantRefresh(token=refresh_token, **value)

    @staticmethod
    def _refresh_grant_id(token: str) -> str:
        head, _, _ = token.partition(".")
        return head if re.fullmatch(r"[A-Za-z0-9_-]{43}", head) else ""

    def _check_refresh_replay(self, db, token: str):
        """RFC 9700 4.14: reusing a rotated refresh token revokes its whole grant family."""
        grant_id = self._refresh_grant_id(token)
        ring = self.store.read(db, "consumed", grant_id) if grant_id else None
        if ring and fingerprint(token) in ring["fingerprints"]:
            self._revoke_grant(db, grant_id)
            raise TokenError("invalid_grant", "Refresh token replay detected")

    def _mark_consumed(self, db, grant_id: str, key: str, retention: float):
        ring = self.store.read(db, "consumed", grant_id) or {"fingerprints": []}
        ring["fingerprints"] = (ring["fingerprints"] + [key])[-128:]
        self.store.write(db, "consumed", grant_id, ring, retention)

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        with self.store.transaction() as db:
            token = refresh_token.token
            key = fingerprint(token)
            value = self.store.read(db, "refresh", key)
            if not value or value["client_id"] != client.client_id or not set(scopes).issubset(value["scopes"]):
                self._check_refresh_replay(db, token)
                raise TokenError("invalid_grant", "Refresh token already used or expired")
            grant = self.store.read(db, "grant", value["grant_id"])
            if not self.grant_active(grant):
                raise TokenError("invalid_grant", "Authorization expired; sign in again")
            self.store.delete(db, "refresh", key)
            self._mark_consumed(db, value["grant_id"], key, grant["expires"])
            return self._issue(db, client.client_id, value["grant_id"], scopes)

    async def verify_token(self, token: str):
        value = self.store.get("access", fingerprint(token))
        grant = self.store.get("grant", value["grant_id"]) if value else None
        if not value or not self.grant_active(grant):
            return None
        return AccessToken(token=token, client_id=value["client_id"], scopes=value["scopes"],
                           expires_at=value["expires_at"], resource=self.settings.resource,
                           subject=value["subject"], claims={"iss": self.issuer, "grant_id": value["grant_id"]})

    async def load_access_token(self, token: str):
        return await self.verify_token(token)

    async def revoke_token(self, token):
        with self.store.transaction() as db:
            for kind in ("access", "refresh"):
                value = self.store.read(db, kind, fingerprint(token.token))
                if value:
                    # RFC 7009 revocation ends the whole authorization; the
                    # record stays visible as revoked for the user to delete.
                    self._revoke_grant(db, value["grant_id"])
                    break

    def _revoke_grant(self, db, grant_id: str):
        record = self.store.read(db, "authorization", grant_id)
        if record is not None:
            record["status"], record["revoked_at"] = "revoked", time.time()
            self.store.write(db, "authorization", grant_id, record, time.time() + RETENTION)
        # Deleting the grant row is what kills the family: verify_token and the
        # refresh path both require it, so lingering token rows turn inert.
        self.store.delete(db, "grant", grant_id)
        self.store.delete(db, "consumed", grant_id)
        self.store.delete(db, "review-data", grant_id)

    def _index_grant(self, db, subject: str, grant_id: str, retention: float):
        key = fingerprint(subject)
        entry = self.store.read(db, "user-grants", key) or []
        if grant_id not in entry:
            self.store.write(db, "user-grants", key, entry + [grant_id], retention)

    def _unindex_grant(self, db, subject: str, grant_id: str):
        key = fingerprint(subject)
        entry = self.store.read(db, "user-grants", key) or []
        if grant_id in entry:
            entry.remove(grant_id)
            if entry:
                self.store.write(db, "user-grants", key, entry, time.time() + RETENTION)
            else:
                self.store.delete(db, "user-grants", key)

    def list_authorizations(self, subject: str):
        with self.store.transaction() as db:
            grant_ids = self.store.read(db, "user-grants", fingerprint(subject)) or []
            records = [(key, value) for key in grant_ids
                       if (value := self.store.read(db, "authorization", key))]
        records.sort(key=lambda item: item[1].get("authorized_at", 0), reverse=True)
        return [authorization_view(key, value) for key, value in records]

    def principal(self):
        access = get_access_token()
        if not access or not access.subject or READ not in access.scopes:
            raise LynseToolError("Connect through the website OAuth flow first")
        grant = self.store.get("grant", (access.claims or {}).get("grant_id", ""))
        if not self.grant_active(grant) or grant["subject"] != access.subject:
            raise LynseToolError("Authorization expired or revoked; reconnect")
        if grant.get("upstream_expires", grant["expires"]) <= time.time():
            raise LynseToolError("Lynse login expired; sign in again on the website to refresh this connection")
        return access, grant


class AccountTools(LynseMCPTools):
    def __init__(self, provider: AccountOAuthProvider):
        self.provider = provider

    @property
    def api(self):
        access, grant = self.provider.principal()
        if "review_generation" in grant:
            return WorkBuddyReviewAPI(self.provider.store, access.claims["grant_id"], grant["expires"])
        return AccountLynseAPI(self.provider.settings.api_origin, grant["upstream_token"], access.subject)

    def get_auth_status(self):
        access, _ = self.provider.principal()
        return {"configured": True, "credential_source": "account_oauth", "scopes": access.scopes}

    async def _ensure_authorized(self, ctx):
        self.provider.principal()

    @staticmethod
    async def _call(operation, *args, **kwargs):
        try:
            return await asyncio.to_thread(operation, *args, **kwargs)
        except LynseAPIError as exc:
            # Upstream error bodies can contain credentials/internal diagnostics.
            if exc.http_code in (401, 403):
                raise LynseToolError("Lynse access denied or expired; reconnect through the website.") from None
            raise LynseToolError("Lynse request failed; please try again later.") from None

    def _confirmed(self, confirm: bool, action: str):
        access, _ = self.provider.principal()
        if WRITE not in access.scopes:
            raise LynseToolError("This connection has read permission only; authorize lynse:write to make changes")
        super()._confirmed(confirm, action)


class WebsiteBridge:
    # Login actions run inside a ticket flow or ticketless from the console page;
    # authorization records are always account-scope and never use a ticket.
    LOGIN_ACTIONS = {"sms", "phone-login", "logout", "wechat-start", "wechat-complete", "token-login"}
    ACCOUNT_ACTIONS = {"authorizations", "authorization-revoke", "authorization-delete"}

    def __init__(self, provider):
        self.provider = provider
        self.store, self.backend, self.settings = provider.store, provider.backend, provider.settings

    async def handle(self, request):
        try:
            body = await request.json() if request.method == "POST" else {}
            if not isinstance(body, dict):
                raise AccountError("授权请求无效，请重新连接。")
            ticket = body.get("ticket") or request.query_params.get("ticket", "")
            if not isinstance(ticket, str):
                raise AccountError("授权请求无效，请重新连接。")
            action = request.path_params["action"]
            cookie = request.cookies.get(COOKIE) or secrets.token_urlsafe(32)
            browser_key = fingerprint(cookie)
            if action in self.ACCOUNT_ACTIONS or (action in self.LOGIN_ACTIONS and not ticket):
                return await self._account(request, action, body, cookie, browser_key)
            if not re.fullmatch(r"[A-Za-z0-9_-]{43}", ticket):
                raise AccountError("授权链接无效，请从 MCP 客户端重新连接。")
            key = fingerprint(ticket)
            with self.store.transaction() as db:
                pending = self.store.read(db, "pending", key)
                if not pending:
                    raise AccountError("授权链接已过期，请从 MCP 客户端重新连接。")
                if pending["browser"] not in (None, browser_key):
                    raise AccountError("请在最初打开授权链接的浏览器中继续。")
                if request.method == "POST":
                    if (pending["browser"] is None or request.headers.get("origin") != self.settings.web_origin
                            or not secrets.compare_digest(request.headers.get("x-mcp-csrf", ""), pending["csrf"])):
                        return JSONResponse({"error": "授权请求校验失败，请重新打开页面。"}, status_code=403)
                else:
                    pending["browser"] = browser_key
                    self.store.write(db, "pending", key, pending, pending["expires"])
            if action == "context" and request.method == "GET":
                session = self._ticket_session(pending, browser_key)
                response = JSONResponse({"client_name": pending["client_name"], "scopes": pending["params"]["scopes"],
                                         "csrf": pending["csrf"], "user": {"name": session["name"]} if session else None,
                                         "wechat_enabled": bool(self.settings.wechat_callback)})
                response.set_cookie(COOKIE, cookie, httponly=True, secure=self.settings.web_origin.startswith("https:"),
                                    samesite="lax", path="/platform/oauth", max_age=86400)
                return response
            if request.method != "POST":
                return JSONResponse({"error": "Method not allowed"}, status_code=405)
            if self._uses_review_phone(action, body):
                return self._review_login(action, body, browser_key, key, pending)
            peer = request.client.host if request.client else "unknown"
            if self.store.rate_limit("website:" + peer + ":" + action, 20, 600):
                return JSONResponse({"error": "操作过于频繁，请稍后重试。"}, status_code=429)
            if action in self.LOGIN_ACTIONS:
                if "review_generation" in pending:
                    if action != "logout":
                        raise AccountError("请先切换账号再登录。")
                    with self.store.transaction() as db:
                        latest = self.store.read(db, "pending", key)
                        if latest and latest["browser"] == browser_key:
                            latest.pop("review_generation", None)
                            self.store.write(db, "pending", key, latest, latest["expires"])
                    return JSONResponse({"ok": True})
                return await self._login_action(action, body, browser_key, key)
            if action == "consent":
                decision = body.get("decision")
                if decision not in {"allow", "deny"}:
                    raise AccountError("请选择允许或拒绝授权。")
                review_generation = pending.get("review_generation")
                session = self._ticket_session(pending, browser_key)
                if decision == "allow":
                    if not session:
                        raise AccountError("请先登录你的 Lynse 账号。")
                    if review_generation is None:
                        user = await asyncio.to_thread(self.backend.current_user, session["upstream_token"])
                        if str(user["id"]) != session["subject"]:
                            raise AccountError("账号身份已变化，请重新登录。")
                with self.store.transaction() as db:
                    pending = self.store.read(db, "pending", key)
                    if not pending or pending["browser"] != browser_key:
                        raise AccountError("授权请求已经处理，请重新连接。")
                    if decision == "allow" and (pending.get("review_generation") != review_generation
                                                or (review_generation and not self.provider.review_active(review_generation))):
                        raise AccountError("账号身份已变化，请重新登录。")
                    self.store.delete(db, "pending", key)
                    params = pending["params"]
                    redirect_args = {"state": params.get("state"), "iss": self.provider.issuer}
                    if decision == "deny":
                        redirect_args["error"] = "access_denied"
                    else:
                        code, grant_id = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
                        # The grant owns its own absolute lifetime, decoupled from the
                        # browser login session; the upstream credential keeps the
                        # session's short lifetime and is refreshed by website logins.
                        now = time.time()
                        expires = now + self.provider.settings.grant_days * 86400
                        grant = {"subject": session["subject"], "scopes": params["scopes"], "expires": expires,
                                 "idle_expires": now + self.provider.settings.refresh_idle_days * 86400}
                        if review_generation:
                            expires = min(expires, self.provider.review.expires)
                            grant.update(review_generation=review_generation, expires=expires,
                                         idle_expires=min(grant["idle_expires"], expires))
                            self.store.write(db, "review-data", grant_id, review_dataset(now), expires)
                        else:
                            grant.update(upstream_token=session["upstream_token"], upstream_expires=session["expires"])
                        self.store.write(db, "grant", grant_id, grant, expires)
                        self.store.write(db, "authorization", grant_id, {
                            "subject": session["subject"], "client_id": pending["client_id"],
                            "client_name": pending["client_name"], "grant_type": "oauth",
                            "scopes": params["scopes"], "authorized_at": now,
                            "grant_expires": expires, "status": "valid", "revoked_at": None,
                        }, expires + RETENTION)
                        self.provider._index_grant(db, session["subject"], grant_id, expires + RETENTION)
                        auth_code = {"client_id": pending["client_id"], "grant_id": grant_id,
                                     "scopes": params["scopes"], "expires_at": time.time() + 120,
                                     "subject": session["subject"], "code_challenge": params["code_challenge"],
                                     "redirect_uri": params["redirect_uri"], "resource": params["resource"],
                                     "redirect_uri_provided_explicitly": params["redirect_uri_provided_explicitly"]}
                        self.store.write(db, "code", fingerprint(code), auth_code, time.time() + 120)
                        redirect_args["code"] = code
                return JSONResponse({"redirect_uri": construct_redirect_uri(params["redirect_uri"], **redirect_args)})
            return JSONResponse({"error": "Unknown action"}, status_code=404)
        except (AccountError, ValueError, TypeError):
            # Only deliberate AccountError text is suitable for the browser.
            import sys
            exc = sys.exception()
            message = str(exc) if isinstance(exc, AccountError) else "授权请求无效，请重新连接。"
            return JSONResponse({"error": message}, status_code=400)

    def _ticket_session(self, pending, browser_key):
        if "review_generation" not in pending:
            return self.store.get("browser", browser_key)
        if self.provider.review_active(pending["review_generation"]):
            return {"subject": REVIEW_SUBJECT, "name": REVIEW_NAME}
        return None

    def _uses_review_phone(self, action, body):
        review = self.provider.review
        return action in {"sms", "phone-login"} and review is not None and body.get("phone") == review.phone

    def _review_login(self, action, body, browser_key, key, pending):
        review = self.provider.review
        if action == "sms":
            raise AccountError("验证码发送失败，请核对手机号。")
        if not self.provider.review_active(self.provider.review_generation) or not review.permits(pending["params"]["redirect_uri"]):
            raise AccountError("手机号或验证码错误。")
        if self.store.rate_limit("workbuddy-review:" + self.provider.review_generation, 8, 900):
            return JSONResponse({"error": "操作过于频繁，请稍后重试。"}, status_code=429)
        code = body.get("code")
        if not isinstance(code, str) or not re.fullmatch(r"(?:[0-9]{4}|[0-9]{6})", code) or not secrets.compare_digest(code, review.code):
            raise AccountError("手机号或验证码错误。")
        with self.store.transaction() as db:
            latest = self.store.read(db, "pending", key)
            if not latest or latest["browser"] != browser_key:
                raise AccountError("授权请求已经处理，请重新连接。")
            latest["review_generation"] = self.provider.review_generation
            self.store.write(db, "pending", key, latest, latest["expires"])
        return JSONResponse({"user": {"name": REVIEW_NAME}})

    async def _login_action(self, action, body, browser_key, ticket_key):
        """Shared login/logout/wechat handling for ticket and console flows."""
        if action in {"sms", "phone-login"}:
            if self._uses_review_phone(action, body):
                raise AccountError("手机号或验证码错误。")
            phone = body.get("phone", "")
            if not isinstance(phone, str) or not re.fullmatch(r"1[3-9]\d{9}", phone):
                raise AccountError("请输入有效的中国大陆手机号。")
            if action == "sms":
                if self.store.rate_limit("sms:" + fingerprint(phone), 1, 60):
                    return JSONResponse({"error": "请稍后再发送验证码。"}, status_code=429)
                return JSONResponse(await asyncio.to_thread(self.backend.sms, phone))
            code = body.get("code", "")
            if not isinstance(code, str) or not re.fullmatch(r"(?:\d{4}|\d{6})", code):
                raise AccountError("请输入 4 位或 6 位验证码。")
            session = await asyncio.to_thread(self.backend.phone_login, phone, code)
            session = self._save_session(browser_key, session)
            self._refresh_grant_credentials(session)
            return JSONResponse({"user": {"name": session["name"]}})
        if action == "token-login":
            # The web console hands over its own account token; verification via
            # the account backend matches the phone-login trust level without a
            # second SMS round. Origin/CSRF/rate limits apply as for every
            # ticketless POST.
            token = body.get("token", "")
            if not isinstance(token, str) or not token or len(token) > 512:
                raise AccountError("登录状态无效，请重新登录网页版。")
            user = await asyncio.to_thread(self.backend.current_user, token)
            session = {"upstream_token": token, "subject": str(user["id"]),
                       "name": str(user.get("nickname") or "Lynse 用户")[:80], "lifetime": 86400}
            session = self._save_session(browser_key, session)
            self._refresh_grant_credentials(session)
            return JSONResponse({"user": {"name": session["name"]}})
        if action == "logout":
            with self.store.transaction() as db:
                self.store.delete(db, "browser", browser_key)
            return JSONResponse({"ok": True})
        if action == "wechat-start":
            if not self.settings.wechat_callback:
                raise AccountError("微信登录暂未配置，请使用手机验证码登录。")
            url = await asyncio.to_thread(self.backend.wechat_url)
            p = urlsplit(url)
            query = parse_qs(p.query)
            state = (query.get("state") or [""])[0]
            if p.scheme != "https" or p.hostname != "open.weixin.qq.com" or not state:
                raise AccountError("微信登录配置异常，请使用手机验证码登录。")
            query["redirect_uri"] = [self.settings.wechat_callback]
            self.store.put("wechat", fingerprint(state),
                           {"browser": browser_key, "ticket": ticket_key}, time.time() + 300)
            return JSONResponse({"url": urlunsplit((p.scheme, p.netloc, p.path, urlencode(query, doseq=True), p.fragment))})
        state, code = body.get("state", ""), body.get("code", "")
        if not isinstance(state, str) or not isinstance(code, str) or not code or len(code) > 512:
            raise AccountError("微信登录回调无效，请重新登录。")
        with self.store.transaction() as db:
            flow = self.store.read(db, "wechat", fingerprint(state))
            if not flow or flow["browser"] != browser_key or flow["ticket"] != ticket_key:
                raise AccountError("微信登录状态无效或已过期，请重新登录。")
            self.store.delete(db, "wechat", fingerprint(state))
        session = await asyncio.to_thread(self.backend.wechat_login, code, state)
        session = self._save_session(browser_key, session)
        self._refresh_grant_credentials(session)
        return JSONResponse({"user": {"name": session["name"]}})

    def _browser_csrf(self, db, browser_key, create=True):
        guard = self.store.read(db, "browser-csrf", browser_key)
        if guard is None and create:
            guard = {"csrf": secrets.token_urlsafe(32)}
            self.store.write(db, "browser-csrf", browser_key, guard, time.time() + 86400)
        return guard

    async def _account(self, request, action, body, cookie, browser_key):
        """Account-scope console actions: list, revoke, delete, ticketless login."""
        if (request.method == "GET") != (action == "authorizations"):
            return JSONResponse({"error": "Method not allowed"}, status_code=405)
        if request.method == "POST":
            if request.headers.get("origin") != self.settings.web_origin:
                return JSONResponse({"error": "授权请求校验失败，请重新打开页面。"}, status_code=403)
            peer = request.client.host if request.client else "unknown"
            if self.store.rate_limit("website:" + peer + ":" + action, 20, 600):
                return JSONResponse({"error": "操作过于频繁，请稍后重试。"}, status_code=429)
            with self.store.transaction() as db:
                guard = self._browser_csrf(db, browser_key, create=False)
            if not guard or not secrets.compare_digest(request.headers.get("x-mcp-csrf", ""), guard["csrf"]):
                return JSONResponse({"error": "授权请求校验失败，请重新打开页面。"}, status_code=403)
        if action == "authorizations":
            with self.store.transaction() as db:
                guard = self._browser_csrf(db, browser_key)
            session = self.store.get("browser", browser_key)
            response = JSONResponse({
                "user": {"name": session["name"]} if session else None, "csrf": guard["csrf"],
                "authorizations": self.provider.list_authorizations(session["subject"]) if session else []})
            response.set_cookie(COOKIE, cookie, httponly=True,
                                secure=self.settings.web_origin.startswith("https:"),
                                samesite="lax", path="/platform/oauth", max_age=86400)
            return response
        if action in self.LOGIN_ACTIONS:
            return await self._login_action(action, body, browser_key, None)
        session = self.store.get("browser", browser_key)
        if not session:
            raise AccountError("请先登录你的 Lynse 账号。")
        authorization_id = body.get("authorization_id", "")
        if not isinstance(authorization_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", authorization_id):
            raise AccountError("授权记录不存在。")
        with self.store.transaction() as db:
            record = self.store.read(db, "authorization", authorization_id)
            if not record or record["subject"] != session["subject"]:
                raise AccountError("授权记录不存在。")
            active = record["status"] == "valid" and record["grant_expires"] > time.time()
            if action == "authorization-revoke":
                if not active:
                    raise AccountError("该授权已失效，无需撤销。")
                self.provider._revoke_grant(db, authorization_id)
            elif active:
                raise AccountError("请先撤销授权，再删除该记录。")
            else:
                self.store.delete(db, "authorization", authorization_id)
                self.provider._unindex_grant(db, session["subject"], authorization_id)
        return JSONResponse({"ok": True})

    def _refresh_grant_credentials(self, session):
        """A fresh website login hands the account's active grants new upstream
        credentials; grants keep their own absolute and idle windows untouched."""
        now = time.time()
        with self.store.transaction() as db:
            for grant_id in self.store.read(db, "user-grants", fingerprint(session["subject"])) or []:
                grant = self.store.read(db, "grant", grant_id)
                if (grant and "review_generation" not in grant and grant["expires"] > now
                        and grant.get("upstream_token") != session["upstream_token"]):
                    grant["upstream_token"] = session["upstream_token"]
                    grant["upstream_expires"] = session["expires"]
                    self.store.write(db, "grant", grant_id, grant, grant["expires"])

    def _save_session(self, key, session):
        session = session | {"expires": time.time() + session["lifetime"]}
        self.store.put("browser", key, session, session["expires"])
        return session


class OAuthSecurityMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, provider):
        super().__init__(app)
        self.provider = provider

    async def dispatch(self, request, call_next):
        path = request.url.path
        protected = path in {"/register", "/authorize", "/token", "/revoke"} or path.startswith(API_PATH) \
            or path.startswith("/platform/oauth/test")
        if protected:
            body = await request.body()
            if len(body) > 16384:
                return JSONResponse({"error": "invalid_request"}, status_code=413)
            peer = request.client.host if request.client else "unknown"
            maximum = 10 if path == "/register" else 120
            if self.provider.store.rate_limit(path + ":" + peer, maximum, 600):
                return JSONResponse({"error": "slow_down"}, status_code=429)
            if path == "/token" and request.method == "POST":
                form = parse_qs(body.decode("utf-8", errors="replace"))
                if form.get("resource") != [self.provider.settings.resource]:
                    return JSONResponse({"error": "invalid_target", "error_description":
                        f"resource is required and must equal {self.provider.settings.resource}"}, status_code=400)
        response = await call_next(request)
        if path == "/authorize" and "location" in response.headers:
            destination = urlsplit(response.headers["location"])
            query = parse_qs(destination.query, keep_blank_values=True)
            if "error" in query or "code" in query:
                query["iss"] = [self.provider.issuer]
                response.headers["Location"] = urlunsplit((destination.scheme, destination.netloc,
                    destination.path, urlencode(query, doseq=True), destination.fragment))
        if path.endswith("/.well-known/oauth-authorization-server") and request.method == "GET" and response.status_code == 200:
            # The SDK accepts public clients but doesn't list `none` in metadata yet.
            import json
            body = b"".join([chunk async for chunk in response.body_iterator])
            metadata = json.loads(body)
            metadata["token_endpoint_auth_methods_supported"] = ["none", "client_secret_post", "client_secret_basic"]
            metadata["revocation_endpoint_auth_methods_supported"] = ["none", "client_secret_post", "client_secret_basic"]
            metadata["authorization_response_iss_parameter_supported"] = True
            response = JSONResponse(metadata)
            response.headers["Access-Control-Allow-Origin"] = "*"
        if protected:
            response.headers["Cache-Control"] = "no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
        return response


def revocation_handler(provider):
    """Retain SDK client authentication while allowing RFC 7009 public clients.

    SDK 2.0's revocation model requires client_secret even when auth method is none.
    Supplying the missing optional value during validation fixes that incompatibility.
    """
    authenticator = ClientAuthenticator(provider)

    async def handle(request):
        try:
            client = await authenticator.authenticate_request(request)
        except AuthenticationError:
            return JSONResponse({"error": "unauthorized_client"}, status_code=401)
        try:
            form = dict(await request.form())
            form.setdefault("client_secret", None)
            params = RevocationRequest.model_validate(form)
        except (ValidationError, ValueError):
            return JSONResponse({"error": "invalid_request"}, status_code=400)
        token = await provider.load_access_token(params.token)
        if token is None:
            token = await provider.load_refresh_token(client, params.token)
        if token and token.client_id == client.client_id:
            await provider.revoke_token(token)
        return Response(status_code=200, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})

    return handle


def create_app(settings: Settings, backend=None):
    store = OAuthStore(settings.database, settings.encryption_key)
    provider = AccountOAuthProvider(settings, store, backend or AccountBackend(settings.api_origin, settings.wechat_type))
    server = create_server(tools=AccountTools(provider), remote=True, auth_server_provider=provider,
                           auth=AuthSettings(
                               issuer_url=provider.issuer, resource_server_url=settings.resource,
                               validate_token_resource=True,
                               required_scopes=[READ],
                               # WorkBuddy registers without a scope and then requests
                               # lynse:read + lynse:write at authorization.
                               client_registration_options=ClientRegistrationOptions(
                                   enabled=True, valid_scopes=[READ, WRITE],
                                   default_scopes=[READ, WRITE]),
                               revocation_options=RevocationOptions(enabled=True)))
    bridge = WebsiteBridge(provider)
    server.custom_route(API_PATH + "/{action}", methods=["GET", "POST"])(bridge.handle)
    if settings.test_ui:
        from lynse_test_client import PATH, TestOAuthClient
        client = TestOAuthClient(provider)
        for path in (PATH, PATH + "/", PATH + "/start", PATH + "/callback", PATH + "/authorizations"):
            server.custom_route(path, methods=["GET"])(client.handle)
        server.custom_route(PATH + "/authorizations/{op}", methods=["POST"])(client.handle)
    async def health(request):
        return JSONResponse({"status": "ok"})
    server.custom_route("/health", methods=["GET"])(health)
    host = urlsplit(settings.resource).netloc
    allowed_origins = list(dict.fromkeys((
        settings.web_origin, secure_origin(settings.resource), *settings.allowed_origins,
    )))
    app = server.streamable_http_app(
        streamable_http_path=urlsplit(settings.resource).path,
        json_response=True,
        stateless_http=settings.stateless_http,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[host, host + ":443", urlsplit(settings.web_origin).netloc, "127.0.0.1:*", "localhost:*"],
            allowed_origins=allowed_origins))
    app.routes[:] = [Route("/revoke", endpoint=cors_middleware(revocation_handler(provider), ["POST", "OPTIONS"]),
        methods=["POST", "OPTIONS"]) if getattr(route, "path", None) == "/revoke" else route for route in app.routes]
    # RFC 9728 scopes_supported lists every scope the resource accepts; clients
    # use it to register, so advertising only lynse:read makes write unusable.
    metadata_path = build_resource_metadata_url(settings.resource).path
    metadata_route = create_protected_resource_routes(
        resource_url=settings.resource, authorization_servers=[provider.issuer],
        scopes_supported=[READ, WRITE])[0]
    app.routes[:] = [metadata_route if getattr(route, "path", None) == metadata_path else route for route in app.routes]
    root_metadata_path = "/.well-known/oauth-protected-resource"
    if metadata_path != root_metadata_path and not any(
        getattr(route, "path", None) == root_metadata_path for route in app.routes
    ):
        app.routes.append(Route(root_metadata_path, endpoint=metadata_route.endpoint, methods=["GET", "OPTIONS"]))
    app.add_middleware(OAuthSecurityMiddleware, provider=provider)
    app.state.oauth_provider = provider
    return app


def main():
    import uvicorn
    parser = argparse.ArgumentParser(description="Run account-authenticated Lynse MCP")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    uvicorn.run(create_app(Settings.from_env()), host=args.host, port=args.port, access_log=False)


if __name__ == "__main__":
    main()
