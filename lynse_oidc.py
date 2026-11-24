"""OIDC account-center endpoints for Lynse SSO (feedlog, desktop, web).

Implements docs/lynse-sso-architecture.md §6 (and the wire contract in
feedlog/docs/lynse-oauth-provider-spec.md): authorization_code + PKCE S256
issuing RS256 JWT access tokens, userinfo mapped from the business backend,
a domain-wide SSO session, and static client registration via LYNSE_ID_CLIENTS.

MCP and CLI keep their existing opaque-token flows untouched; this module only
serves the `web` authorization source.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import secrets
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from mcp.server.auth.middleware.client_auth import AuthenticationError, ClientAuthenticator
from mcp.server.auth.provider import TokenError, construct_redirect_uri
from pydantic import AnyHttpUrl, ValidationError
from starlette.responses import JSONResponse, RedirectResponse

from lynse_account import AccountError
from lynse_oauth_store import fingerprint
from lynse_remote import ID_COOKIE

OIDC_SCOPES = ("openid", "profile", "email")
SYNTHETIC_EMAIL_DOMAIN = "noreply.lynse.ai"
CLIENT_ID_PATTERN = re.compile(r"[A-Za-z0-9_.-]{1,64}")
CHALLENGE_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
VERIFIER_PATTERN = re.compile(r"[A-Za-z0-9_-]{43,128}")
NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def reply(payload, status=200):
    return JSONResponse(payload, status_code=status, headers=NO_STORE)


async def form_fields(request):
    if request.headers.get("content-type", "").partition(";")[0].strip() != "application/x-www-form-urlencoded":
        raise ValueError("Expected an OAuth form")
    if int(request.headers.get("content-length") or 0) > 16384:
        raise ValueError("OAuth form too large")
    # request.form() reuses the cached parse when ClientAuthenticator already
    # consumed the stream; reading the raw body after that raises RuntimeError.
    items = list((await request.form()).multi_items())
    if len(items) > 12:
        raise ValueError("Too many OAuth parameters")
    fields: dict[str, str] = {}
    for key, value in items:
        if key in fields:
            raise ValueError("Duplicate OAuth parameter")
        fields[key] = value
    return fields


class SigningKey:
    """RS256 signing key for web access tokens. An environment PEM wins;
    otherwise a key file next to the OAuth database, generated on first boot
    and reused so JWKS stays stable across restarts."""

    def __init__(self, database: str, pem: str | None):
        self.private_key: RSAPrivateKey = self._load(database, pem)
        numbers = self.private_key.public_key().public_numbers()
        self.kid = fingerprint(str(numbers.n))[:16]

        def b64url_int(value: int) -> str:
            raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
            return base64.urlsafe_b64encode(raw).decode().rstrip("=")

        self.public_jwk = {"kty": "RSA", "use": "sig", "alg": "RS256", "kid": self.kid,
                           "n": b64url_int(numbers.n), "e": b64url_int(numbers.e)}

    @staticmethod
    def _load(database: str, pem: str | None) -> RSAPrivateKey:
        if pem:
            key = serialization.load_pem_private_key(pem.encode(), password=None)
            if not isinstance(key, RSAPrivateKey):
                raise ValueError("LYNSE_ID_JWT_KEY_PEM must be an RSA private key")
            return key
        path = Path(database).expanduser().resolve().parent / "jwt_key.pem"
        try:
            key = serialization.load_pem_private_key(path.read_bytes(), password=None)
        except (FileNotFoundError, ValueError):
            key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            descriptor = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
            path.chmod(0o600)
        if not isinstance(key, RSAPrivateKey):
            raise ValueError(f"{path} does not hold an RSA private key")
        return key


def register_static_clients(provider, config) -> dict[str, dict]:
    """Validate LYNSE_ID_CLIENTS entries and seed the shared client store.

    Returns the in-memory registry (display name + upstream disclosure flag)
    keyed by client_id. Failure raises ValueError so a bad config refuses to
    boot instead of silently dropping an integration.
    """
    entries: dict[str, dict] = {}
    for client_id, spec in config.items():
        if not isinstance(spec, dict) or not CLIENT_ID_PATTERN.fullmatch(client_id):
            raise ValueError(f"Invalid OIDC client registration: {client_id!r}")
        kind = spec.get("type", "confidential")
        if kind not in {"confidential", "public"}:
            raise ValueError(f"OIDC client {client_id} type must be confidential or public")
        secret = spec.get("client_secret", "")
        if kind == "confidential" and (not isinstance(secret, str) or len(secret) < 32 or not secret.isascii()):
            raise ValueError(f"OIDC client {client_id} needs an ASCII client_secret of at least 32 characters")
        if kind == "public" and secret:
            raise ValueError(f"Public OIDC client {client_id} must not carry a client_secret")
        raw_uris = spec.get("redirect_uris")
        if not isinstance(raw_uris, list) or not 1 <= len(raw_uris) <= 10:
            raise ValueError(f"OIDC client {client_id} must register 1 to 10 redirect URIs")
        uris = []
        for uri in raw_uris:
            p = urlsplit(str(uri))
            allowed = (p.scheme == "https" and bool(p.hostname)) or (
                p.scheme == "http" and p.hostname in {"localhost", "127.0.0.1", "::1"})
            if not allowed or p.fragment or p.username or p.password:
                raise ValueError(f"OIDC redirect URI {uri!r} is not permitted")
            uris.append(str(AnyHttpUrl(str(uri))))
        name = str(spec.get("name") or client_id)[:120]
        record = {"client_id": client_id, "client_name": name, "redirect_uris": uris,
                  "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
                  "token_endpoint_auth_method": "client_secret_post" if kind == "confidential" else "none"}
        if kind == "confidential":
            record["client_secret"] = secret
            record["client_secret_expires_at"] = 0
        # Static config outlives any grant window; re-seeded on every boot.
        provider.store.put("client", client_id, record, time.time() + 3650 * 86400)
        entries[client_id] = {"name": name, "issue_upstream": bool(spec.get("issue_upstream"))}
    return entries


class OIDCEndpoints:
    """HTTP handlers for /oauth/* plus the OIDC discovery document."""

    def __init__(self, provider, settings, clients: dict[str, dict] | None = None):
        self.provider = provider
        self.store = provider.store
        self.backend = provider.backend
        self.settings = settings
        self.clients = clients or {}
        self.key = SigningKey(settings.database, os.environ.get("LYNSE_ID_JWT_KEY_PEM"))
        # The provider's _issue calls this hook for source="web" access tokens.
        provider.jwt_signer = self._sign

    def _sign(self, claims: dict, lifetime: int) -> str:
        now = int(time.time())
        payload = claims | {"iss": self.provider.issuer, "aud": self.provider.resource_for("web"),
                            "iat": now, "exp": now + max(1, int(lifetime))}
        return jwt.encode(payload, self.key.private_key, algorithm="RS256", headers={"kid": self.key.kid})

    # --- authorize ---------------------------------------------------------

    async def authorize(self, request):
        query = request.query_params
        peer = request.client.host if request.client else "unknown"
        if self.store.rate_limit("oidc-authorize:" + peer, 30, 600):
            return reply({"error": "server_error", "error_description": "Too many requests"}, 429)
        client = await self.provider.get_client(query.get("client_id", ""))
        redirect_uri = query.get("redirect_uri", "")
        try:
            canonical = str(AnyHttpUrl(redirect_uri))
        except ValidationError:
            canonical = ""
        registered = {str(uri) for uri in (client.redirect_uris if client else [])}
        if not client or not redirect_uri or canonical not in registered:
            # Deliberately no redirect: an unregistered redirect_uri must never be
            # honored, even to carry an error back (open-redirect guard).
            return reply({"error": "invalid_request",
                          "error_description": "client_id or redirect_uri is not registered"}, 400)
        state = query.get("state", "")
        if len(state) > 512:
            return self._redirect_error(canonical, state, "invalid_request", "state too long")
        if query.get("response_type") != "code":
            return self._redirect_error(canonical, state, "unsupported_response_type",
                                        "Only the authorization code flow is supported")
        if query.get("code_challenge_method") != "S256" or not CHALLENGE_PATTERN.fullmatch(
                query.get("code_challenge", "")):
            return self._redirect_error(canonical, state, "invalid_request",
                                        "S256 PKCE challenge is required")
        requested = [s for s in dict.fromkeys(query.get("scope", "").split()) if s in OIDC_SCOPES]
        if query.get("scope") and not requested:
            return self._redirect_error(canonical, state, "invalid_scope", "Unsupported scopes")
        scopes = requested or list(OIDC_SCOPES)

        # Single sign-on: an existing account-center session with a remembered
        # authorization for this client skips both the login and the consent page.
        session = self._id_session(request.cookies.get(ID_COOKIE))
        if session and self._remembered(session["subject"], client.client_id, scopes):
            with self.store.transaction() as db:
                redirect = self._mint_code(db, session, client, canonical, state, scopes,
                                           query.get("code_challenge", ""))
            return RedirectResponse(redirect, status_code=302, headers=NO_STORE)

        # Otherwise hand the visitor to the shared login/consent page; the
        # WebsiteBridge ticket flow ends in the same code record shape.
        ticket = secrets.token_urlsafe(32)
        web_account = bool(self.settings.web_mcp_consent_path)
        self.store.put("pending", fingerprint(ticket), {
            "client_id": client.client_id, "client_name": (client.client_name or "Lynse 应用")[:120],
            "source": "web",
            "params": {"redirect_uri": canonical, "state": state, "scopes": scopes,
                       "code_challenge": query.get("code_challenge", ""),
                       "resource": self.provider.resource_for("web"),
                       "redirect_uri_provided_explicitly": True},
            "csrf": secrets.token_urlsafe(32), "browser": None, "expires": time.time() + 600,
            "web_account": web_account,
        }, time.time() + 600)
        path = self.settings.web_mcp_consent_path or "/platform/oauth"
        return RedirectResponse(
            self.settings.web_origin + path + "?" + urlencode({"ticket": ticket}),
            status_code=302, headers=NO_STORE)

    def _id_session(self, id_cookie: str):
        if not id_cookie:
            return None
        session = self.store.get("id-session", fingerprint(id_cookie))
        return session if session and session.get("expires", 0) > time.time() else None

    def _remembered(self, subject: str, client_id: str, scopes: list[str]) -> bool:
        with self.store.transaction() as db:
            grant_ids = self.store.read(db, "user-grants", fingerprint(subject)) or []
            for grant_id in grant_ids:
                record = self.store.read(db, "authorization", grant_id)
                if not record or record["client_id"] != client_id or record["status"] != "valid":
                    continue
                grant = self.provider.active_grant(db, grant_id, source="web")
                if grant and set(scopes).issubset(grant["scopes"]):
                    return True
        return False

    def _mint_code(self, db, session, client, redirect_uri, state, scopes, challenge) -> str:
        code = secrets.token_urlsafe(32)
        grant_id = self.provider.create_grant(
            db, source="web", session=session, client_id=client.client_id,
            client_name=client.client_name or "Lynse 应用", scopes=scopes)
        self.store.write(db, "code", fingerprint(code), {
            "client_id": client.client_id, "grant_id": grant_id, "scopes": scopes,
            "expires_at": time.time() + 120, "subject": session["subject"],
            "code_challenge": challenge, "redirect_uri": redirect_uri,
            "resource": self.provider.resource_for("web"), "redirect_uri_provided_explicitly": True,
        }, time.time() + 120)
        return construct_redirect_uri(redirect_uri, state=state, iss=self.provider.issuer, code=code)

    def _redirect_error(self, redirect_uri, state, error, description):
        return RedirectResponse(
            construct_redirect_uri(redirect_uri, state=state, iss=self.provider.issuer,
                                   error=error, error_description=description),
            status_code=302, headers=NO_STORE)

    # --- token -------------------------------------------------------------

    async def token(self, request):
        peer = request.client.host if request.client else "unknown"
        if self.store.rate_limit("oidc-token:" + peer, 20, 600):
            return reply({"error": "slow_down"}, 429)
        try:
            client = await ClientAuthenticator(self.provider).authenticate_request(request)
        except AuthenticationError as error:
            return reply({"error": "invalid_client", "error_description": error.message}, 401)
        try:
            fields = await form_fields(request)
        except ValueError:
            return reply({"error": "invalid_request"}, 400)
        try:
            if fields.get("grant_type") == "authorization_code":
                return reply(await self._exchange_code(client, fields))
            if fields.get("grant_type") == "refresh_token":
                return reply(await self._rotate(client, fields))
            return reply({"error": "unsupported_grant_type"}, 400)
        except TokenError as error:
            return reply({"error": error.error, "error_description": error.error_description}, 400)

    async def _exchange_code(self, client, fields):
        code = fields.get("code", "")
        if not code or len(code) > 256:
            raise TokenError("invalid_request", "Missing authorization code")
        record = await self.provider.load_authorization_code(client, code)
        if record is None or record.expires_at < time.time():
            raise TokenError("invalid_grant", "Authorization code already used or expired")
        # Cross-source guard: codes minted for MCP or CLI can never be cashed here.
        authorization = self.store.get("authorization", record.grant_id)
        if not authorization or authorization.get("source") != "web":
            raise TokenError("invalid_grant", "Authorization code already used or expired")
        if (fields.get("redirect_uri") or "") != str(record.redirect_uri):
            raise TokenError("invalid_request", "redirect_uri did not match the authorization request")
        verifier = fields.get("code_verifier", "")
        if not VERIFIER_PATTERN.fullmatch(verifier):
            raise TokenError("invalid_request", "PKCE code_verifier is required")
        digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        if not secrets.compare_digest(digest, record.code_challenge):
            raise TokenError("invalid_grant", "incorrect code_verifier")
        token = await self.provider.exchange_authorization_code(client, record, source="web")
        return self._enrich(token.model_dump(mode="json"), client.client_id, record.grant_id)

    async def _rotate(self, client, fields):
        token = fields.get("refresh_token", "")
        if not token or len(token) > 256:
            raise TokenError("invalid_request", "Missing refresh token")
        scopes = fields["scope"].split() if "scope" in fields else None
        refreshed = self.provider.rotate_refresh_token(client.client_id, token, scopes, source="web")
        grant_id = refreshed.refresh_token.partition(".")[0]
        return self._enrich(refreshed.model_dump(mode="json"), client.client_id, grant_id)

    def _enrich(self, response, client_id, grant_id):
        """Phase-2 desktop bridge: registered clients flagged issue_upstream also
        receive the underlying Lynse business session token, so product calls
        keep working unchanged while the backend still validates raw tokens."""
        entry = self.clients.get(client_id)
        if entry and entry.get("issue_upstream"):
            grant = self.store.get("web-grant", grant_id)
            if grant and grant.get("upstream_token"):
                response["upstream_token"] = grant["upstream_token"]
        return response

    # --- userinfo, discovery, jwks, logout ---------------------------------

    async def userinfo(self, request):
        peer = request.client.host if request.client else "unknown"
        if self.store.rate_limit("oidc-userinfo:" + peer, 120, 600):
            return reply({"error": "slow_down"}, 429)
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            return reply({"error": "invalid_token"}, 401)
        try:
            jwt.decode(token, self.key.private_key.public_key(), algorithms=["RS256"],
                       issuer=self.provider.issuer, audience=self.provider.resource_for("web"),
                       options={"require": ["iss", "sub", "aud", "exp"]})
        except jwt.InvalidTokenError:
            return reply({"error": "invalid_token",
                          "error_description": "Token signature or claims are invalid"}, 401)
        value = self.provider.access_record(token, source="web")
        if value is None:
            # Signature-valid but revoked or grant-expired: fail closed so unbind
            # and reset take effect immediately.
            return reply({"error": "invalid_token",
                          "error_description": "Token is revoked or expired"}, 401)
        grant = self.store.get("web-grant", value["grant_id"])
        if not grant or grant.get("upstream_expires", 0) <= time.time():
            return reply({"error": "invalid_token",
                          "error_description": "Lynse login expired; sign in again"}, 401)
        try:
            user = await asyncio.to_thread(self.backend.current_user, grant["upstream_token"])
        except AccountError:
            return reply({"error": "invalid_token",
                          "error_description": "Lynse session was rejected"}, 401)
        if str(user.get("id")) != value["subject"]:
            return reply({"error": "invalid_token",
                          "error_description": "Account session changed"}, 401)
        body = {"sub": value["subject"]}
        if "profile" in value["scopes"]:
            avatar = user.get("avatarUrl")
            body["name"] = str(user.get("nickname") or user.get("name") or "Lynse 用户")[:80]
            if isinstance(avatar, str) and avatar.startswith("https://"):
                body["picture"] = avatar
        if "email" in value["scopes"]:
            email = user.get("email")
            body["email"] = email.strip() if isinstance(email, str) and email.strip() \
                else f"{value['subject']}@{SYNTHETIC_EMAIL_DOMAIN}"
            # The business backend has no verification flag yet (see
            # docs/lynse-sso-backend-checklist.md), so email-based account
            # merging downstream must not trigger.
            body["email_verified"] = False
        return reply(body)

    async def discovery(self, _request):
        origin = self.provider.issuer_origin
        return reply({
            "issuer": self.provider.issuer,
            "authorization_endpoint": origin + "/oauth/authorize",
            "token_endpoint": origin + "/oauth/token",
            "userinfo_endpoint": origin + "/oauth/userinfo",
            "jwks_uri": origin + "/oauth/jwks",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "subject_type_supported": ["public"],
            "id_token_signing_alg_values_supported": ["RS256"],
            "scopes_supported": list(OIDC_SCOPES),
            "token_endpoint_auth_methods_supported": ["client_secret_post", "client_secret_basic", "none"],
            "code_challenge_methods_supported": ["S256"],
            "claims_supported": ["sub", "name", "picture", "email", "email_verified"],
            "authorization_response_iss_parameter_supported": True,
        })

    async def jwks(self, _request):
        return reply({"keys": [self.key.public_jwk]})

    async def logout(self, request):
        id_cookie = request.cookies.get(ID_COOKIE)
        if id_cookie:
            with self.store.transaction() as db:
                self.store.delete(db, "id-session", fingerprint(id_cookie))
        response = reply({"ok": True})
        response.delete_cookie(ID_COOKIE, path="/")
        return response
