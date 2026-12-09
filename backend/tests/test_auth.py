"""Sign-in, sessions, roles and agent tokens (app/auth.py, app/auth_store.py)."""
import asyncio
import json
import time
import urllib.parse
from unittest.mock import MagicMock, patch

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app import auth, mcp_write_guard
from app.auth import AuthConfig, OIDCClient, ROUTE_ROLES, PUBLIC_ROUTES
from app.auth_store import AuthStore
from app.main import create_app
from tests.test_mcp_server import mock_client  # noqa: F401  (fixture)

ISSUER = "https://id.test"
PUBLIC = "https://bom.test"
CLIENT_ID = "era-bom"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
CSRF = {"X-ERA-Request": "1"}


class Clock:
    def __init__(self):
        self.now = time.time()

    def __call__(self):
        return self.now


class FakeIdP:
    """Plays Pocket ID: discovery, the token endpoint (code and refresh) and signed ID tokens."""

    def __init__(self, clock):
        self.clock = clock
        self.groups = ["era-editor"]
        self.codes = {}
        self.refresh_ok = True
        self.refresh_raises = None
        self.refresh_calls = 0

    def id_token(self, nonce=None, sub="u-1", groups=None):
        now = int(time.time())   # PyJWT checks iat/exp against the real clock
        claims = {"iss": ISSUER, "aud": CLIENT_ID, "sub": sub, "iat": now, "exp": now + 3600,
                  "preferred_username": "slava", "name": "Slava T", "email": "s@example.invalid",
                  "groups": self.groups if groups is None else groups}
        if nonce:
            claims["nonce"] = nonce
        return jwt.encode(claims, KEY, algorithm="RS256")

    def get(self, url, timeout=None):
        assert url == ISSUER + "/.well-known/openid-configuration"
        resp = MagicMock(status_code=200)
        resp.json.return_value = {
            "issuer": ISSUER, "authorization_endpoint": ISSUER + "/authorize",
            "token_endpoint": ISSUER + "/api/oidc/token", "jwks_uri": ISSUER + "/.well-known/jwks.json",
            "end_session_endpoint": ISSUER + "/api/oidc/end-session"}
        resp.raise_for_status.return_value = None
        return resp

    def post(self, url, data=None, timeout=None, auth=None):
        assert auth == (CLIENT_ID, "secret")
        resp = MagicMock()
        resp.raise_for_status.return_value = None
        if data["grant_type"] == "authorization_code":
            nonce = self.codes.pop(data["code"], None)
            if nonce is None:
                resp.status_code = 400
                resp.text = "invalid_grant"
                return resp
            resp.status_code = 200
            resp.json.return_value = {"id_token": self.id_token(nonce), "refresh_token": "rt-1",
                                      "access_token": "at"}
            return resp
        self.refresh_calls += 1
        if self.refresh_raises:
            raise self.refresh_raises
        if not self.refresh_ok:
            resp.status_code = 400
            resp.text = "invalid_grant"
            return resp
        resp.status_code = 200
        resp.json.return_value = {"id_token": self.id_token(), "refresh_token": "rt-2", "access_token": "at"}
        return resp


def _config(**over):
    values = dict(mode="on", issuer=ISSUER, client_id=CLIENT_ID, client_secret="secret", public_url=PUBLIC,
                  group_roles={"era-admin": "admin", "era-editor": "editor", "era-viewer": "viewer"},
                  idle_seconds=7200, max_age_seconds=43200, recheck_seconds=3600)
    values.update(over)
    return AuthConfig(**values)


@pytest.fixture
def env(tmp_path):
    clock = Clock()
    idp = FakeIdP(clock)
    store = AuthStore(str(tmp_path / "auth.sqlite"))
    oidc = OIDCClient(_config(), http=idp, key_resolver=lambda token: KEY.public_key())
    with patch("app.main.BaserowClient") as mock_cls, \
         patch("app.auth.AuthConfig.from_env", return_value=_config()), \
         patch("app.auth.get_store", return_value=store), \
         patch("app.auth.OIDCClient", return_value=oidc), \
         patch("app.auth._now", clock):
        inst = mock_cls.return_value
        inst.table_bom = "508"
        inst.get_manufacturers.return_value = []
        inst.get_row.return_value = {"id": 7, "Notes": "old"}
        inst.update_item.return_value = {"id": 7, "Notes": "new"}
        app = create_app()
        yield {"app": app, "client": app.test_client(), "idp": idp, "clock": clock, "store": store}


def sign_in(env, groups=("era-editor",), next_path="/"):
    env["idp"].groups = list(groups)
    c = env["client"]
    res = c.get("/api/login?next=" + urllib.parse.quote(next_path))
    assert res.status_code == 302
    q = urllib.parse.parse_qs(urllib.parse.urlparse(res.headers["Location"]).query)
    env["idp"].codes["code-1"] = q["nonce"][0]
    return c.get(f"/api/login/callback?code=code-1&state={q['state'][0]}")


# ------------------------------------------------------------------- route coverage
def test_every_route_declares_a_role():
    app = create_app()
    missing = []
    for rule in app.url_map.iter_rules():
        if rule.endpoint == "static" or rule.rule in PUBLIC_ROUTES:
            continue
        for method in rule.methods - {"HEAD", "OPTIONS"}:
            if (method, rule.rule) not in ROUTE_ROLES:
                missing.append((method, rule.rule))
    assert missing == [], f"routes without a role in auth.ROUTE_ROLES: {missing}"


def test_role_table_has_no_stale_entries():
    app = create_app()
    existing = {(m, r.rule) for r in app.url_map.iter_rules() for m in r.methods}
    assert sorted(set(ROUTE_ROLES) - existing) == []


# ------------------------------------------------------------------- sign-in flow
def test_without_a_session_the_api_answers_401(env):
    res = env["client"].get("/api/manufacturers")
    assert res.status_code == 401
    assert res.get_json()["error"] == "auth_required"
    assert env["client"].get("/health").status_code == 200


def test_login_redirects_to_pocket_id_with_pkce(env):
    res = env["client"].get("/api/login?next=/items")
    q = urllib.parse.parse_qs(urllib.parse.urlparse(res.headers["Location"]).query)
    assert res.headers["Location"].startswith(ISSUER + "/authorize?")
    assert q["code_challenge_method"] == ["S256"] and len(q["state"][0]) >= 16 and len(q["nonce"][0]) >= 16
    assert q["redirect_uri"] == [PUBLIC + "/api/login/callback"]
    assert "groups" in q["scope"][0] and "offline_access" in q["scope"][0]


def test_callback_creates_a_session_cookie_and_returns_to_next(env):
    res = sign_in(env, next_path="/items?x=1")
    assert res.status_code == 302 and res.headers["Location"] == "/items?x=1"
    cookie = res.headers["Set-Cookie"]
    assert "era_session=" in cookie and "HttpOnly" in cookie and "Secure" in cookie and "SameSite=Lax" in cookie
    me = env["client"].get("/api/me").get_json()
    assert me == {"auth_mode": "on", "login_url": "/api/login",
                  "user": {"username": "slava", "name": "Slava T", "role": "editor"}}


def test_next_cannot_point_to_another_site(env):
    assert sign_in(env, next_path="//evil.example/x").headers["Location"] == "/"


def test_state_is_single_use(env):
    c = env["client"]
    res = c.get("/api/login")
    q = urllib.parse.parse_qs(urllib.parse.urlparse(res.headers["Location"]).query)
    env["idp"].codes["code-1"] = q["nonce"][0]
    assert c.get(f"/api/login/callback?code=code-1&state={q['state'][0]}").status_code == 302
    assert c.get(f"/api/login/callback?code=code-1&state={q['state'][0]}").status_code == 400


def test_wrong_nonce_is_refused(env):
    c = env["client"]
    res = c.get("/api/login")
    q = urllib.parse.parse_qs(urllib.parse.urlparse(res.headers["Location"]).query)
    env["idp"].codes["code-1"] = "some-other-nonce"
    res = c.get(f"/api/login/callback?code=code-1&state={q['state'][0]}")
    assert res.status_code == 401 and "Set-Cookie" not in res.headers


def test_person_without_an_era_group_gets_no_session(env):
    res = sign_in(env, groups=["photographers"])
    assert res.status_code == 403 and res.get_json()["error"] == "no_role"
    assert env["client"].get("/api/manufacturers").status_code == 401


def test_logout_ends_the_session_and_offers_the_pocket_id_logout(env):
    sign_in(env)
    res = env["client"].post("/api/logout")
    assert res.get_json()["logout_url"].startswith(ISSUER + "/api/oidc/end-session?")
    assert env["client"].get("/api/manufacturers").status_code == 401


# ------------------------------------------------------------------- roles
def test_viewer_reads_but_cannot_write(env):
    sign_in(env, groups=["era-viewer"])
    c = env["client"]
    assert c.get("/api/manufacturers").status_code == 200
    res = c.patch("/api/bom/items/7", json={"Notes": "x"}, headers=CSRF)
    assert res.status_code == 403
    assert res.get_json()["required_role"] == "editor"


def test_editor_writes_and_the_audit_log_names_them(env):
    sign_in(env, groups=["era-editor"])
    res = env["client"].patch("/api/bom/items/7", json={"Notes": "new"}, headers=CSRF)
    assert res.status_code == 200
    (entry,) = mcp_write_guard.read_audit_log()
    assert entry["via"] == "ui" and entry["user"] == "slava"


def test_writes_without_the_csrf_header_are_refused(env):
    sign_in(env, groups=["era-admin"])
    res = env["client"].patch("/api/bom/items/7", json={"Notes": "x"})
    assert res.status_code == 403 and res.get_json()["error"] == "csrf"


def test_editor_cannot_use_admin_settings(env):
    sign_in(env, groups=["era-editor"])
    c = env["client"]
    assert c.get("/api/backup/list").status_code == 403
    assert c.post("/api/backup/restore", json={}, headers=CSRF).status_code == 403
    assert c.post("/api/admin/agent-tokens", json={"name": "x"}, headers=CSRF).status_code == 403


def test_highest_group_wins():
    assert _config().role_for_groups(["era-viewer", "era-admin", "era-editor"]) == "admin"
    assert _config().role_for_groups("era-viewer") == "viewer"
    assert _config().role_for_groups([]) is None


# ------------------------------------------------------------------- session lifetime
def test_session_ends_after_two_idle_hours(env):
    sign_in(env)
    env["clock"].now += 2 * 3600 + 1
    assert env["client"].get("/api/manufacturers").status_code == 401


def test_sign_in_deletes_expired_sessions(env):
    # A session nobody comes back to (its cookie is never sent again) is removed at the next sign-in.
    env["store"].create_session(sub="gone", username="gone", name="gone", email="", role="viewer",
                                refresh_token="r", id_token="i", now=env["clock"].now)
    env["clock"].now += 2 * 3600 + 1
    sign_in(env)
    rows = env["store"]._run("SELECT sub FROM sessions", ())[0]
    assert [r["sub"] for r in rows] != [] and "gone" not in [r["sub"] for r in rows]


def test_activity_keeps_the_session_but_twelve_hours_is_the_limit(env):
    sign_in(env)
    c = env["client"]
    for _ in range(11):
        env["clock"].now += 3600 - 1
        assert c.get("/api/manufacturers").status_code == 200
    env["clock"].now += 3700          # now past 12 hours since sign-in
    assert c.get("/api/manufacturers").status_code == 401


def test_hourly_recheck_picks_up_a_role_change(env):
    sign_in(env, groups=["era-editor"])
    env["idp"].groups = ["era-viewer"]
    env["clock"].now += 3601
    res = env["client"].patch("/api/bom/items/7", json={"Notes": "x"}, headers=CSRF)
    assert res.status_code == 403 and res.get_json()["your_role"] == "viewer"
    assert env["idp"].refresh_calls == 1


def test_recheck_ends_the_session_when_pocket_id_refuses(env):
    sign_in(env)
    env["idp"].refresh_ok = False
    env["clock"].now += 3601
    assert env["client"].get("/api/manufacturers").status_code == 401


def test_recheck_ends_the_session_when_the_person_left_all_era_groups(env):
    sign_in(env)
    env["idp"].groups = []
    env["clock"].now += 3601
    assert env["client"].get("/api/manufacturers").status_code == 401


def test_pocket_id_outage_does_not_lock_people_out(env):
    sign_in(env)
    env["idp"].refresh_raises = ConnectionError("down")
    env["clock"].now += 3601
    c = env["client"]
    assert c.get("/api/manufacturers").status_code == 200
    env["clock"].now += 60
    assert c.get("/api/manufacturers").status_code == 200
    assert env["idp"].refresh_calls == 1       # retried only after 5 minutes


# ------------------------------------------------------------------- auth off
def test_with_sign_in_off_everything_works_as_before():
    with patch("app.main.BaserowClient") as mock_cls:
        mock_cls.return_value.get_manufacturers.return_value = []
        c = create_app().test_client()
        assert c.get("/api/manufacturers").status_code == 200
        assert c.get("/api/me").get_json() == {"auth_mode": "off", "user": None}


def test_sign_in_on_without_settings_refuses_to_start(monkeypatch):
    monkeypatch.setenv("ERA_AUTH_MODE", "on")
    with pytest.raises(RuntimeError, match="OIDC_ISSUER"):
        create_app()


# ------------------------------------------------------------------- agent tokens
def test_admin_issues_lists_and_revokes_agent_tokens(env):
    sign_in(env, groups=["era-admin"])
    c = env["client"]
    res = c.post("/api/admin/agent-tokens", json={"name": "Claude ERA Nova", "role": "editor"}, headers=CSRF)
    assert res.status_code == 201
    body = res.get_json()
    assert body["token"].startswith("era_") and body["role"] == "editor"
    listed = c.get("/api/admin/agent-tokens").get_json()
    assert listed[0]["name"] == "Claude ERA Nova" and "token" not in listed[0]
    assert env["store"].resolve_agent_token(body["token"]).name == "Claude ERA Nova"
    assert c.delete(f"/api/admin/agent-tokens/{body['id']}", headers=CSRF).status_code == 200
    assert env["store"].resolve_agent_token(body["token"]) is None


def test_agent_token_store_hashes_and_expires(tmp_path):
    store = AuthStore(str(tmp_path / "a.sqlite"))
    agent, token = store.create_agent_token("bot", "viewer", expires=100.0, now=0.0)
    raw = (tmp_path / "a.sqlite").read_bytes()
    assert token.encode() not in raw
    assert store.resolve_agent_token(token, now=50.0).role == "viewer"
    assert store.resolve_agent_token(token, now=150.0) is None
    with pytest.raises(ValueError):
        store.create_agent_token("bot", "owner", expires=None)


def test_mcp_token_resolution_agent_legacy_and_unknown(monkeypatch):
    store = auth.get_store()
    _, token = store.create_agent_token("Agent 46", "viewer", expires=None)
    assert auth.resolve_mcp_token(token, "shared").label == "agent:Agent 46"
    legacy = auth.resolve_mcp_token("shared", "shared")
    assert legacy.label == "agent:legacy" and legacy.role == "admin"
    assert auth.resolve_mcp_token("nope", "shared") is None
    assert auth.resolve_mcp_token("", "") is None


# ------------------------------------------------------------------- MCP tool roles
def test_every_mcp_tool_has_a_role():
    from app.mcp_server import create_mcp_server
    server = create_mcp_server(MagicMock())
    names = {t.name for t in server._tool_manager.list_tools()}
    classified = auth.VIEWER_TOOLS | auth.EDITOR_TOOLS | auth.ADMIN_TOOLS
    assert sorted(names - classified) == []
    assert sorted(classified - names) == []
    assert not (auth.VIEWER_TOOLS & auth.EDITOR_TOOLS) and not (auth.EDITOR_TOOLS & auth.ADMIN_TOOLS)


def test_unknown_tools_need_admin():
    assert auth.tool_required_role("something_new") == "admin"


def test_editor_reverts_only_own_changes():
    editor = auth.Principal(label="agent:bot", role="editor", kind="agent")
    log = lambda: [{"change_id": "c1", "user": "agent:bot"}, {"change_id": "c2", "user": "slava"}]
    assert auth.mcp_tool_denial(editor, "revert_change", {"change_id": "c1"}, log) is None
    assert "own changes" in auth.mcp_tool_denial(editor, "revert_change", {"change_id": "c2"}, log)
    admin = auth.Principal(label="agent:root", role="admin", kind="agent")
    assert auth.mcp_tool_denial(admin, "revert_change", {"change_id": "c2"}, log) is None


def _ctx(token):
    ctx = MagicMock()
    ctx.headers = {"authorization": f"Bearer {token}"}
    return ctx


def test_principal_for_tool_call():
    from app.mcp_server import principal_for_tool_call
    _, token = auth.get_store().create_agent_token("bot", "editor", expires=None)
    assert principal_for_tool_call(_ctx(token)).label == "agent:bot"
    assert principal_for_tool_call(None).label == "local"
    assert principal_for_tool_call(_ctx("bogus")).role == ""   # unknown token: no role


def test_principal_for_tool_call_without_any_token_has_no_role():
    from app.mcp_server import principal_for_tool_call
    ctx = MagicMock()
    ctx.headers = {}
    principal = principal_for_tool_call(ctx)
    assert principal.role == "" and principal.label == "unauthenticated"


def test_viewer_agent_cannot_call_a_write_tool():
    from app.mcp_server import create_mcp_server
    _, token = auth.get_store().create_agent_token("reader", "viewer", expires=None)
    mock_client = MagicMock()
    server = create_mcp_server(mock_client)

    async def run():
        return await server.call_tool("update_item", {"part_number_or_id": "7", "notes": "x"}, _ctx(token))

    result = asyncio.run(run())
    text = json.dumps(result if isinstance(result, (dict, list, str)) else str(result))
    assert "needs role" in text and "editor" in text
    mock_client.update_item.assert_not_called()


def test_agent_writes_are_recorded_under_the_agent_name(mock_client):
    from app import mcp_server
    agent = auth.Principal(label="agent:Claude ERA Nova", role="editor", kind="agent")
    server = mcp_server.create_mcp_server(mock_client)
    with patch("app.mcp_server.principal_for_tool_call", return_value=agent):
        res = asyncio.run(server.call_tool("create_item", {
            "part_number": "ME-CHAS-001", "name": "Alu Chassis", "category": "Mechanical"}))
    assert "Successfully created" in json.loads(res.content[0].text)["message"]
    entries = mcp_write_guard.read_audit_log()
    assert entries and entries[-1]["user"] == "agent:Claude ERA Nova"
    assert mcp_write_guard.current_user() == "unknown"   # reset after the call


def _mcp_http(static_token):
    from starlette.applications import Starlette
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route
    from starlette.testclient import TestClient
    from app.mcp_server import MCPAuthMiddleware

    async def ok(request):
        return PlainTextResponse("ok")

    app = Starlette(routes=[Route("/mcp", ok, methods=["POST"])])
    app.add_middleware(MCPAuthMiddleware, token=static_token)
    return TestClient(app)


def test_mcp_http_accepts_agent_and_legacy_tokens_and_refuses_others():
    _, token = auth.get_store().create_agent_token("bot", "viewer", expires=None)
    c = _mcp_http("shared-secret")
    assert c.post("/mcp", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert c.post("/mcp", headers={"Authorization": "Bearer shared-secret"}).status_code == 200
    assert c.post("/mcp", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert c.post("/mcp").status_code == 401


def test_mcp_http_fails_closed_when_no_token_is_configured():
    c = _mcp_http("")
    assert c.post("/mcp").status_code == 401            # nothing configured: refused
    assert c.post("/mcp", headers={"Authorization": "Bearer anything"}).status_code == 401
    assert c.post("/mcp?token=").status_code == 401
    # An agent token created while the server runs works at once, without a restart.
    _, token = auth.get_store().create_agent_token("bot", "viewer", expires=None)
    assert c.post("/mcp").status_code == 401
    assert c.post("/mcp", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert c.post("/mcp", headers={"X-API-Key": token}).status_code == 200


def test_mcp_http_refuses_when_the_token_store_fails():
    c = _mcp_http("")
    with patch("app.auth.get_store", side_effect=RuntimeError("db locked")):
        assert c.post("/mcp", headers={"Authorization": "Bearer x"}).status_code == 401


def test_mcp_http_header_spoofing_with_x_api_key_is_rewritten():
    """A bad Authorization scheme plus a valid X-API-Key passes on only the valid token."""
    _, token = auth.get_store().create_agent_token("bot", "viewer", expires=None)
    c = _mcp_http("")
    assert c.post("/mcp", headers={"Authorization": "Basic Zm9v", "X-API-Key": token}).status_code == 200


def test_revoked_agent_token_is_refused_over_http():
    store = auth.get_store()
    agent, token = store.create_agent_token("bot", "viewer", expires=None)
    store.revoke_agent_token(agent.id)
    assert _mcp_http("shared-secret").post("/mcp", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_mcp_http_stays_closed_after_every_agent_token_expires_or_is_revoked():
    """With MCP_AUTH_TOKEN removed, expired or revoked agent tokens must not reopen the server."""
    import time as _time
    store = auth.get_store()
    _, expired = store.create_agent_token("old", "editor", expires=_time.time() - 1)
    agent, revoked = store.create_agent_token("gone", "editor", expires=None)
    store.revoke_agent_token(agent.id)
    assert not store.has_active_agent_tokens()
    c = _mcp_http("")
    assert c.post("/mcp").status_code == 401
    assert c.post("/mcp", headers={"Authorization": f"Bearer {expired}"}).status_code == 401
    assert c.post("/mcp", headers={"Authorization": f"Bearer {revoked}"}).status_code == 401
