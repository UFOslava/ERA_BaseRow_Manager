"""
Sign-in, sessions and roles for the ERA BOM tool.

- People sign in with Pocket ID (OpenID Connect, authorization code flow with PKCE). Their
  role comes from the Pocket ID groups in the ID token: era-admin > era-editor > era-viewer.
- The browser holds only an opaque session cookie (HttpOnly, SameSite=Lax, Secure on HTTPS).
  Sessions end after 2 hours without a request, or 12 hours after sign-in, whichever is first.
  Every hour the backend asks Pocket ID again (refresh token) whether the person is still
  enabled and in an ERA group, so a removed person loses access within the hour.
- Every REST route declares its minimum role in ROUTE_ROLES. A route that is missing there
  is refused (default deny), and a test fails for it.
- Writes need the X-ERA-Request header, which a page on another site cannot send.
- Agents (MCP clients) use per-agent tokens with a role; the old shared MCP token still works
  as "agent:legacy" during the migration.

All of this is switched on by ERA_AUTH_MODE=on. With it off (the default) the tool behaves as
before: no sign-in, every request allowed, audit entries say user "unknown".
"""
import base64
import hashlib
import logging
import os
import secrets
import time
import urllib.parse
from dataclasses import dataclass
from typing import Callable, Dict, Optional, Tuple

import jwt
import requests
from flask import g, jsonify, make_response, redirect, request

from app.auth_store import ROLES, AuthStore, hash_secret

logger = logging.getLogger(__name__)

ROLE_RANK = {role: rank for rank, role in enumerate(ROLES, start=1)}
COOKIE_NAME = "era_session"
CSRF_HEADER = "X-ERA-Request"
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
ID_TOKEN_ALGORITHMS = ["RS256", "RS384", "RS512", "ES256", "ES384", "ES512", "PS256", "EdDSA"]

V, E, A = "viewer", "editor", "admin"

# Minimum role per (method, route). HEAD is checked as GET. Keep this in step with main.py:
# tests/test_auth.py fails for any route that is not listed here.
ROUTE_ROLES: Dict[Tuple[str, str], str] = {
    # Items, BOM, graph: reading is for everyone signed in, changing is for editors.
    ("GET", "/api/bom/uom"): V,
    ("GET", "/api/bom/tree"): V,
    ("GET", "/api/bom/top-level"): V,
    ("GET", "/api/bom/items"): V,
    ("POST", "/api/bom/items"): E,
    ("GET", "/api/bom/items/<int:item_id>"): V,
    ("GET", "/api/bom/items/<int:item_id>/export"): V,
    ("GET", "/api/bom/items/<int:item_id>/inventory-report"): V,
    ("GET", "/api/bom/items/<int:item_id>/production-requirements"): V,
    ("GET", "/api/bom/production-targets"): V,
    ("GET", "/api/bom/tbd"): V,  # items whose price or manufacturer is still TBD
    ("POST", "/api/bom/production-requirements/recalculate"): V,  # recalculates; changes no data
    ("PATCH", "/api/bom/items/<int:item_id>"): E,
    ("POST", "/api/bom/items/<int:item_id>/recategorize"): E,
    ("POST", "/api/bom/items/<int:item_id>/duplicate"): E,
    ("POST", "/api/bom/items/<int:item_id>/revision"): E,
    ("GET", "/api/bom/items/<int:item_id>/revision-assessment"): V,
    ("GET", "/api/bom/scan-status"): V,
    ("GET", "/api/bom/rules"): V,
    ("GET", "/api/bom/states"): V,
    ("GET", "/api/bom/templates"): V,
    ("GET", "/api/bom/problem-definitions"): V,
    ("GET", "/api/bom/problem-definitions/<string:definition_id>/count"): V,
    ("POST", "/api/bom/scan/rescan"): V,          # re-runs the problem scan; changes no data
    ("POST", "/api/bom/upload-file"): E,
    ("POST", "/api/bom/assembly"): E,
    ("PATCH", "/api/bom/assembly/<int:edge_id>"): E,
    ("DELETE", "/api/bom/assembly/<int:edge_id>"): E,
    ("GET", "/api/bom/items/<int:parent_id>/instruction-sets"): V,
    ("GET", "/api/bom/items/<int:parent_id>/instruction-sets/<int:set_index>"): V,
    ("POST", "/api/bom/items/<int:parent_id>/instruction-sets/<int:set_index>/steps"): E,
    ("PATCH", "/api/bom/instructions/<int:step_id>"): E,
    ("DELETE", "/api/bom/instructions/<int:step_id>"): E,
    ("POST", "/api/bom/items/<int:parent_id>/instruction-sets/<int:set_index>/reorder"): E,
    ("DELETE", "/api/bom/items/<int:parent_id>/instruction-sets/<int:set_index>"): E,
    ("POST", "/api/bom/items/<int:item_id>/instruction-sets/<int:set_index>/export-wi"): V,  # builds a document
    ("GET", "/api/bom/graph/<int:item_id>/children"): V,
    ("GET", "/api/bom/graph/<int:item_id>/parents"): V,
    # Directory
    ("GET", "/api/manufacturers"): V,
    ("GET", "/api/manufacturers/<int:mfg_id>"): V,
    ("POST", "/api/manufacturers"): E,
    ("PATCH", "/api/manufacturers/<int:mfg_id>"): E,
    ("PUT", "/api/manufacturers/<int:mfg_id>"): E,
    ("DELETE", "/api/manufacturers/<int:mfg_id>"): E,
    ("GET", "/api/suppliers"): V,
    ("GET", "/api/suppliers/<int:supplier_id>"): V,
    ("POST", "/api/suppliers"): E,
    ("PATCH", "/api/suppliers/<int:supplier_id>"): E,
    ("PUT", "/api/suppliers/<int:supplier_id>"): E,
    ("DELETE", "/api/suppliers/<int:supplier_id>"): E,
    ("GET", "/api/contacts"): V,
    ("GET", "/api/contacts/<int:contact_id>"): V,
    ("POST", "/api/contacts"): E,
    ("PATCH", "/api/contacts/<int:contact_id>"): E,
    ("PUT", "/api/contacts/<int:contact_id>"): E,
    ("DELETE", "/api/contacts/<int:contact_id>"): E,
    # WI templates: listing is needed for exports; managing them is an admin setting.
    ("GET", "/api/wi-templates"): V,
    ("POST", "/api/wi-templates"): A,
    ("PUT", "/api/wi-templates/<int:template_id>"): A,
    ("DELETE", "/api/wi-templates/<int:template_id>"): A,
    ("POST", "/api/wi-templates/<int:template_id>/approve"): A,
    ("GET", "/api/wi-templates/config"): V,
    ("POST", "/api/wi-templates/config"): A,
    # Settings
    ("POST", "/api/bom/rules"): A,
    ("POST", "/api/bom/templates"): A,
    ("POST", "/api/bom/problem-definitions"): A,
    ("POST", "/api/bom/production-targets"): E,  # what the workshop plans to build
    ("GET", "/api/logs/config"): A,
    ("POST", "/api/logs/config"): A,
    ("GET", "/api/logs/active"): A,
    ("GET", "/api/auth/status"): V,      # Baserow connection status, shown on start-up
    ("GET", "/api/auth/config"): A,
    ("POST", "/api/auth/test"): A,
    ("POST", "/api/auth/save"): A,
    # Backups hold the whole database
    ("GET", "/api/backup/list"): A,
    ("POST", "/api/backup/create"): A,
    ("POST", "/api/backup/restore"): A,
    ("GET", "/api/backup/download/<backup_id>"): A,
    ("DELETE", "/api/backup/<backup_id>"): A,
    ("GET", "/api/backup/config"): A,
    ("POST", "/api/backup/config"): A,
    # Agent tokens
    ("GET", "/api/admin/agent-tokens"): A,
    ("POST", "/api/admin/agent-tokens"): A,
    ("DELETE", "/api/admin/agent-tokens/<int:token_id>"): A,
}

# Routes that work without a session. /api/me reports whether one exists.
PUBLIC_ROUTES = {"/health", "/", "/api/login", "/api/login/callback", "/api/me", "/api/logout"}

# ---------------------------------------------------------------------- MCP tool roles
VIEWER_TOOLS = {
    "search_items", "get_item_details", "get_bom_tree", "find_assemblies_missing_instructions",
    "get_where_used", "audit_bom_balance", "get_work_instructions", "get_inventory_summary",
    "list_pn_categories", "list_item_lifecycle_states", "list_manufacturers_and_suppliers",
    "list_manufacturers", "list_suppliers", "list_contacts", "list_item_files", "download_item_file",
    "list_changes", "list_backups", "list_approved_manufacturers", "get_revision_assessment",
    "list_problem_definitions", "find_bom_problems", "get_production_requirements",
}
EDITOR_TOOLS = {
    "create_item", "update_item", "create_item_revision", "create_bom_edge", "delete_bom_edge",
    "scan_bom_duplicates", "create_or_update_wi_step", "delete_wi_step", "create_manufacturer",
    "update_manufacturer", "delete_manufacturer", "create_supplier", "update_supplier",
    "delete_supplier", "create_contact", "update_contact", "delete_contact", "upload_item_file",
    "remove_item_file", "upload_directory_logo", "create_backup",
    "add_approved_manufacturer", "update_approved_manufacturer",
    "revert_change",   # editors may revert only their own changes; see mcp_tool_denial()
}
ADMIN_TOOLS = {"restore_backup"}


def tool_required_role(name: str) -> str:
    """Minimum role for an MCP tool. Unknown tools need admin (default deny)."""
    if name in VIEWER_TOOLS:
        return V
    if name in EDITOR_TOOLS:
        return E
    return A


def role_allows(role: Optional[str], required: str) -> bool:
    return ROLE_RANK.get(role or "", 0) >= ROLE_RANK[required]


def route_required_role(method: str, rule: str) -> Optional[str]:
    method = "GET" if method == "HEAD" else method
    return ROUTE_ROLES.get((method, rule))


# ---------------------------------------------------------------------- configuration
def _int_env(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


@dataclass
class AuthConfig:
    mode: str
    issuer: str
    client_id: str
    client_secret: str
    public_url: str
    group_roles: Dict[str, str]
    idle_seconds: int
    max_age_seconds: int
    recheck_seconds: int

    @property
    def enabled(self) -> bool:
        return self.mode == "on"

    @property
    def callback_url(self) -> str:
        return self.public_url.rstrip("/") + "/api/login/callback"

    @property
    def secure_cookie(self) -> bool:
        return self.public_url.lower().startswith("https://")

    @classmethod
    def from_env(cls) -> "AuthConfig":
        return cls(
            mode=os.getenv("ERA_AUTH_MODE", "off").strip().lower(),
            issuer=os.getenv("OIDC_ISSUER", "").rstrip("/"),
            client_id=os.getenv("OIDC_CLIENT_ID", ""),
            client_secret=os.getenv("OIDC_CLIENT_SECRET", ""),
            public_url=os.getenv("ERA_PUBLIC_URL", "").rstrip("/"),
            group_roles={
                os.getenv("ERA_GROUP_ADMIN", "era-admin"): A,
                os.getenv("ERA_GROUP_EDITOR", "era-editor"): E,
                os.getenv("ERA_GROUP_VIEWER", "era-viewer"): V,
            },
            idle_seconds=_int_env("ERA_SESSION_IDLE_SECONDS", 2 * 3600),
            max_age_seconds=_int_env("ERA_SESSION_MAX_SECONDS", 12 * 3600),
            recheck_seconds=_int_env("ERA_SESSION_RECHECK_SECONDS", 3600),
        )

    def role_for_groups(self, groups) -> Optional[str]:
        """Highest ERA role among the given Pocket ID groups, or None."""
        if isinstance(groups, str):
            groups = [groups]
        best = None
        for group in groups or []:
            role = self.group_roles.get(group)
            if role and (best is None or ROLE_RANK[role] > ROLE_RANK[best]):
                best = role
        return best


# ---------------------------------------------------------------------- OIDC client
class RefreshRejected(Exception):
    """Pocket ID refused the refresh token: the person was removed, disabled or signed out."""


class OIDCClient:
    def __init__(self, config: AuthConfig, http=requests,
                 key_resolver: Optional[Callable[[str], object]] = None):
        self.config = config
        self.http = http
        self._discovery: Optional[dict] = None
        self._jwks_client = None
        self._key_resolver = key_resolver

    @property
    def discovery(self) -> dict:
        if self._discovery is None:
            url = self.config.issuer + "/.well-known/openid-configuration"
            resp = self.http.get(url, timeout=10)
            resp.raise_for_status()
            self._discovery = resp.json()
        return self._discovery

    def _signing_key(self, token: str):
        if self._key_resolver is not None:
            return self._key_resolver(token)
        if self._jwks_client is None:
            self._jwks_client = jwt.PyJWKClient(self.discovery["jwks_uri"], cache_keys=True)
        return self._jwks_client.get_signing_key_from_jwt(token).key

    def verify_id_token(self, id_token: str, nonce: Optional[str] = None) -> dict:
        claims = jwt.decode(
            id_token,
            self._signing_key(id_token),
            algorithms=ID_TOKEN_ALGORITHMS,
            audience=self.config.client_id,
            issuer=self.discovery.get("issuer", self.config.issuer),
            leeway=60,
            options={"require": ["exp", "iat", "sub"]},
        )
        if nonce is not None and claims.get("nonce") != nonce:
            raise jwt.InvalidTokenError("nonce mismatch")
        return claims

    def authorization_url(self, state: str, nonce: str, verifier: str) -> str:
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        params = {
            "client_id": self.config.client_id,
            "response_type": "code",
            "redirect_uri": self.config.callback_url,
            "scope": "openid profile email groups offline_access",
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        return self.discovery["authorization_endpoint"] + "?" + urllib.parse.urlencode(params)

    def _token_request(self, data: dict) -> dict:
        resp = self.http.post(
            self.discovery["token_endpoint"], data=data, timeout=15,
            auth=(self.config.client_id, self.config.client_secret),
        )
        if resp.status_code in (400, 401):
            raise RefreshRejected(resp.text[:200])
        resp.raise_for_status()
        return resp.json()

    def exchange_code(self, code: str, verifier: str) -> dict:
        return self._token_request({
            "grant_type": "authorization_code", "code": code,
            "redirect_uri": self.config.callback_url, "code_verifier": verifier,
        })

    def refresh(self, refresh_token: str) -> dict:
        if not refresh_token:
            raise RefreshRejected("no refresh token")
        return self._token_request({"grant_type": "refresh_token", "refresh_token": refresh_token})

    def end_session_url(self, id_token: str) -> Optional[str]:
        try:
            endpoint = self.discovery.get("end_session_endpoint")
        except Exception:
            return None
        if not endpoint:
            return None
        params = {"post_logout_redirect_uri": self.config.public_url + "/"}
        if id_token:
            params["id_token_hint"] = id_token
        return endpoint + "?" + urllib.parse.urlencode(params)


# ---------------------------------------------------------------------- principals
@dataclass
class Principal:
    """Who is making a request: a signed-in person, an agent, or nobody known."""
    label: str              # written to the audit log
    role: str
    kind: str               # "user", "agent", "legacy", "anonymous", "local"
    name: str = ""
    username: str = ""


ANONYMOUS = Principal(label="unknown", role=A, kind="anonymous")


_store: Optional[AuthStore] = None


def get_store() -> AuthStore:
    """The process-wide auth store (shared by the Flask app and the MCP server)."""
    global _store
    path = os.getenv("ERA_AUTH_DB") or None
    if _store is None or (path and _store.path != path):
        _store = AuthStore(path)
    return _store


def resolve_mcp_token(token: Optional[str], legacy_token: Optional[str]) -> Optional[Principal]:
    """The principal for an MCP credential: a per-agent token, or the shared legacy token."""
    if not token:
        return None
    agent = get_store().resolve_agent_token(token)
    if agent is not None:
        return Principal(label=f"agent:{agent.name}", role=agent.role, kind="agent", name=agent.name)
    if legacy_token and secrets.compare_digest(token, legacy_token):
        return Principal(label="agent:legacy", role=A, kind="legacy", name="legacy")
    return None


def mcp_tool_denial(principal: Principal, tool: str, arguments: dict,
                    read_audit_log: Callable[[], list]) -> Optional[str]:
    """Why this principal may not call this tool, or None if it may."""
    required = tool_required_role(tool)
    if not role_allows(principal.role, required):
        return (f"Your agent token has role '{principal.role}'; the tool '{tool}' needs role "
                f"'{required}'. Ask an admin for a token with a higher role.")
    if tool == "revert_change" and principal.role == E:
        change_id = (arguments or {}).get("change_id")
        entry = next((e for e in read_audit_log() if e.get("change_id") == change_id), None)
        if entry is not None and entry.get("user") != principal.label:
            return "Editors can revert only their own changes. Ask an admin to revert this one."
    return None


# ---------------------------------------------------------------------- Flask integration
def _safe_next(value: Optional[str]) -> str:
    """Only same-site relative paths may be used as the after-login destination."""
    if not value or not value.startswith("/") or value.startswith("//") or "\\" in value:
        return "/"
    return value


def _json_error(status: int, error: str, message: str, **extra):
    body = {"error": error, "message": message}
    body.update(extra)
    return make_response(jsonify(body), status)


def _now() -> float:
    return time.time()


class SessionManager:
    def __init__(self, config: AuthConfig, store: AuthStore, oidc: OIDCClient, clock=None):
        self.config = config
        self.store = store
        self.oidc = oidc
        self.clock = clock or (lambda: _now())

    def principal_from_cookie(self, session_id: Optional[str]) -> Optional[Principal]:
        if not session_id:
            return None
        session = self.store.get_session(session_id)
        if session is None:
            return None
        now = self.clock()
        cfg = self.config
        if now - session.created > cfg.max_age_seconds or now - session.last_seen > cfg.idle_seconds:
            self.store.delete_session(session.id_hash)
            return None
        role = session.role
        if now - session.last_check >= cfg.recheck_seconds:
            try:
                tokens = self.oidc.refresh(session.refresh_token)
                claims = self.oidc.verify_id_token(tokens["id_token"]) if tokens.get("id_token") else {}
                role = cfg.role_for_groups(claims.get("groups")) if claims else None
                if role is None:
                    logger.info("Session of %s ended: no ERA group on re-check", session.username)
                    self.store.delete_session(session.id_hash)
                    return None
                self.store.update_session_check(
                    session.id_hash, role, tokens.get("refresh_token") or session.refresh_token,
                    tokens.get("id_token") or session.id_token, now)
            except RefreshRejected:
                logger.info("Session of %s ended: Pocket ID refused the refresh", session.username)
                self.store.delete_session(session.id_hash)
                return None
            except Exception as exc:  # Pocket ID unreachable: keep working, try again in 5 minutes
                logger.warning("Role re-check for %s failed (%s); retrying later", session.username, exc)
                self.store.postpone_session_check(session.id_hash, now - cfg.recheck_seconds + 300)
        if now - session.last_seen >= 60:
            self.store.touch_session(session.id_hash, now)
        return Principal(label=session.username or session.sub, role=role, kind="user",
                         name=session.name, username=session.username)


def init_app(app, config: Optional[AuthConfig] = None, store: Optional[AuthStore] = None,
             oidc: Optional[OIDCClient] = None, clock=None) -> SessionManager:
    """Install sign-in routes, the per-request role check and the agent-token admin API."""
    config = config or AuthConfig.from_env()
    store = store or get_store()
    oidc = oidc or OIDCClient(config)
    clock = clock or (lambda: _now())
    sessions = SessionManager(config, store, oidc, clock)
    app.extensions["era_auth"] = sessions
    if config.enabled:
        missing = [n for n, v in (("OIDC_ISSUER", config.issuer), ("OIDC_CLIENT_ID", config.client_id),
                                  ("OIDC_CLIENT_SECRET", config.client_secret),
                                  ("ERA_PUBLIC_URL", config.public_url)) if not v]
        if missing:
            raise RuntimeError(f"ERA_AUTH_MODE=on needs {', '.join(missing)}")
        logger.info("Sign-in is ON (issuer %s); every request needs a session", config.issuer)
    else:
        logger.warning("Sign-in is OFF (ERA_AUTH_MODE != on): every request is allowed")

    def set_cookie(response, value: str, max_age: int):
        response.set_cookie(COOKIE_NAME, value, max_age=max_age, httponly=True,
                            secure=config.secure_cookie, samesite="Lax", path="/")

    @app.before_request
    def check_access():
        g.era_principal = ANONYMOUS
        if not config.enabled or request.method == "OPTIONS":
            return None
        rule = request.url_rule.rule if request.url_rule is not None else None
        principal = sessions.principal_from_cookie(request.cookies.get(COOKIE_NAME))
        if principal is not None:
            g.era_principal = principal
        if rule in PUBLIC_ROUTES or rule is None:
            return None   # public, or no such route (Flask answers 404/405)
        if principal is None:
            return _json_error(401, "auth_required", "Sign in to use the ERA BOM tool.",
                               login_url="/api/login")
        required = route_required_role(request.method, rule)
        if required is None:
            return _json_error(403, "forbidden", "This action has no role assigned, so it is refused.")
        if not role_allows(principal.role, required):
            return _json_error(403, "forbidden",
                               f"Your role is '{principal.role}'; this action needs '{required}'.",
                               your_role=principal.role, required_role=required)
        if request.method not in SAFE_METHODS and request.headers.get(CSRF_HEADER) != "1":
            return _json_error(403, "csrf", f"Write requests must carry the {CSRF_HEADER} header.")
        return None

    @app.route("/api/me", methods=["GET"])
    def who_am_i():
        p = g.get("era_principal", ANONYMOUS)
        if not config.enabled:
            return jsonify({"auth_mode": "off", "user": None})
        user = None if p.kind != "user" else {"username": p.username, "name": p.name, "role": p.role}
        return jsonify({"auth_mode": "on", "user": user, "login_url": "/api/login"})

    @app.route("/api/login", methods=["GET"])
    def login():
        if not config.enabled:
            return redirect("/")
        state, nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(64)
        store.add_pending_login(state, nonce, verifier, _safe_next(request.args.get("next")), now=clock())
        return redirect(oidc.authorization_url(state, nonce, verifier))

    @app.route("/api/login/callback", methods=["GET"])
    def login_callback():
        if not config.enabled:
            return redirect("/")
        if request.args.get("error"):
            return _json_error(401, "login_failed", f"Sign-in was not completed: {request.args.get('error')}")
        pending = store.pop_pending_login(request.args.get("state", ""), now=clock())
        if pending is None:
            return _json_error(400, "login_expired", "This sign-in link is unknown or expired. Start again.",
                               login_url="/api/login")
        try:
            tokens = oidc.exchange_code(request.args.get("code", ""), pending["verifier"])
            claims = oidc.verify_id_token(tokens["id_token"], nonce=pending["nonce"])
        except Exception as exc:
            logger.warning("Sign-in failed at the code exchange: %s", exc)
            return _json_error(401, "login_failed", "Sign-in could not be verified. Start again.",
                               login_url="/api/login")
        role = config.role_for_groups(claims.get("groups"))
        username = claims.get("preferred_username") or claims.get("email") or claims["sub"]
        if role is None:
            logger.info("Sign-in refused for %s: not in an ERA group", username)
            return _json_error(403, "no_role", "Your account has no ERA BOM role. Ask an admin to add you.")
        # Drop expired sessions (and the refresh tokens they hold) while we are here.
        store.delete_expired_sessions(config.idle_seconds, config.max_age_seconds, now=clock())
        session_id = store.create_session(
            sub=claims["sub"], username=username, name=claims.get("name") or username,
            email=claims.get("email") or "", role=role,
            refresh_token=tokens.get("refresh_token", ""), id_token=tokens["id_token"], now=clock())
        logger.info("%s signed in as %s", username, role)
        response = redirect(_safe_next(pending.get("next")))
        set_cookie(response, session_id, config.max_age_seconds)
        return response

    @app.route("/api/logout", methods=["POST"])
    def logout():
        logout_url = None
        session_id = request.cookies.get(COOKIE_NAME)
        if session_id:
            session = store.get_session(session_id)
            if session is not None:
                logout_url = oidc.end_session_url(session.id_token) if config.enabled else None
                store.delete_session(session.id_hash)
        response = jsonify({"ok": True, "logout_url": logout_url})
        response.delete_cookie(COOKIE_NAME, path="/")
        return response

    # ----------------------------------------------------------- agent tokens (admin)
    @app.route("/api/admin/agent-tokens", methods=["GET"])
    def list_agent_tokens():
        return jsonify([t.public() for t in store.list_agent_tokens()])

    @app.route("/api/admin/agent-tokens", methods=["POST"])
    def create_agent_token():
        body = request.get_json(silent=True) or {}
        days = body.get("expires_days", 365)
        try:
            expires = clock() + float(days) * 86400 if days not in (None, "", 0) else None
            agent, token = store.create_agent_token(body.get("name", ""), body.get("role", V), expires,
                                                    now=clock())
        except (TypeError, ValueError) as exc:
            return _json_error(400, "invalid", str(exc))
        result = agent.public()
        result["token"] = token
        result["note"] = "Copy the token now: it is shown only once."
        return jsonify(result), 201

    @app.route("/api/admin/agent-tokens/<int:token_id>", methods=["DELETE"])
    def revoke_agent_token(token_id):
        if not store.revoke_agent_token(token_id, now=clock()):
            return _json_error(404, "not_found", "No active token with that id.")
        return jsonify({"ok": True, "revoked": token_id})

    return sessions


def current_principal() -> Principal:
    return g.get("era_principal", ANONYMOUS)
