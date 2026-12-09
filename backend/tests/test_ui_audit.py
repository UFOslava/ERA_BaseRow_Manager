"""Web UI writes are recorded in the audit log, like MCP writes."""
from unittest.mock import MagicMock, patch

from app import mcp_write_guard
from app.baserow_client import BaserowClient
from app.main import create_app


def _entries():
    return mcp_write_guard.read_audit_log()


def _ok(json_body=None):
    resp = MagicMock(status_code=200)
    resp.json.return_value = json_body if json_body is not None else {}
    resp.raise_for_status.return_value = None
    return resp


@patch("app.main.BaserowClient")
def test_item_edit_from_the_ui_is_logged_with_before_and_after(mock_cls, isolated_audit_log):
    inst = mock_cls.return_value
    inst.table_bom = "508"
    inst.get_row.return_value = {"id": 7, "Item description": "old text", "Notes": "n"}
    inst.update_item.return_value = {"id": 7, "Item description": "new text"}

    app = create_app()
    with app.test_client() as c:
        res = c.patch("/api/bom/items/7", json={"Item description": "new text"})

    assert res.status_code == 200
    entries = _entries()
    assert len(entries) == 1
    e = entries[0]
    assert e["via"] == "ui"
    assert e["user"] == "unknown"
    assert e["tool"] == "ui:PATCH /api/bom/items/<int:item_id>"
    assert e["http_status"] == 200
    assert e["args"] == {"item_id": 7, "body": {"Item description": "new text"}}
    assert res.headers["X-ERA-Change-Id"] == e["change_id"]
    (w,) = e["writes"]
    assert w["method"] == "update_item" and w["kind"] == "update" and w["row_id"] == 7
    assert w["before"] == {"Item description": "old text"}
    assert w["after"] == {"Item description": "new text"}


@patch("app.main.BaserowClient")
def test_reads_are_not_logged(mock_cls, isolated_audit_log):
    inst = mock_cls.return_value
    inst.get_manufacturers.return_value = []
    app = create_app()
    with app.test_client() as c:
        assert c.get("/api/manufacturers").status_code == 200
    assert _entries() == []


@patch("app.main.save_auth_configuration", return_value={"success": True})
@patch("app.main.BaserowClient")
def test_settings_changes_are_logged_without_secrets(mock_cls, _save, isolated_audit_log):
    app = create_app()
    with app.test_client() as c:
        res = c.post("/api/auth/save", json={
            "host": "http://100.69.33.105", "port": "7070",
            "token": "real-token", "admin_password": "real-pw", "admin_email": "a@b.c",
        })
    assert res.status_code == 200
    (e,) = _entries()
    body = e["args"]["body"]
    assert body["token"] == "<redacted>"
    assert body["admin_password"] == "<redacted>"
    assert body["host"] == "http://100.69.33.105"
    assert "real-token" not in str(e) and "real-pw" not in str(e)


@patch("app.main.BaserowClient")
def test_failed_request_that_wrote_nothing_is_not_logged(mock_cls, isolated_audit_log):
    inst = mock_cls.return_value
    inst.update_item.side_effect = RuntimeError("Baserow said no")
    app = create_app()
    with app.test_client() as c:
        assert c.patch("/api/bom/items/7", json={"Notes": "x"}).status_code == 500
    assert _entries() == []


@patch("app.main.BaserowClient")
def test_read_only_posts_are_not_logged(mock_cls, isolated_audit_log):
    app = create_app()
    with app.test_client() as c:
        with patch("app.main.discover_baserow_schema", return_value={}):
            c.post("/api/auth/test", json={"host": "http://100.69.33.105", "port": "7070", "token": "t"})
        c.post("/api/bom/scan/rescan")
    assert _entries() == []


def test_raw_baserow_writes_outside_guarded_methods_are_recorded(isolated_audit_log):
    client = BaserowClient()
    token = mcp_write_guard.start_ui_scope("POST /api/test", {"body": {"x": 1}})
    with patch("app.baserow_client.requests.post", return_value=_ok({"id": 99})):
        client._request("POST", f"{client.api_url}/api/database/rows/table/508/?user_field_names=true",
                        headers=client.headers, json={"Item description": "made by a composite method"})
    change_id = mcp_write_guard.finish_ui_scope(token, 200)
    (e,) = _entries()
    assert e["change_id"] == change_id
    (w,) = e["writes"]
    assert w["kind"] == "raw" and w["http_method"] == "POST"
    assert w["path"] == "/api/database/rows/table/508/?user_field_names=true"
    assert w["after"] == {"Item description": "made by a composite method"}


def test_writes_inside_a_guarded_method_are_not_logged_twice(isolated_audit_log):
    real = BaserowClient()
    guarded = mcp_write_guard.GuardedClient(real)
    token = mcp_write_guard.start_ui_scope("PATCH /api/bom/items/<int:item_id>", {"item_id": 5})
    with patch.object(real, "get_row", return_value={"id": 5, "Notes": "a"}), \
         patch("app.baserow_client.requests.patch", return_value=_ok({"id": 5, "Notes": "b"})), \
         patch.object(real.scanner, "reset"), patch.object(real.scanner, "start_scan"):
        guarded.update_item(5, {"Notes": "b"})
    mcp_write_guard.finish_ui_scope(token, 200)
    (e,) = _entries()
    assert [w["kind"] for w in e["writes"]] == ["update"]


def test_raw_writes_cannot_be_reverted_and_say_so():
    entry = {"writes": [{"method": "http", "kind": "raw", "http_method": "POST", "path": "/x", "after": {}}]}
    result = mcp_write_guard.revert_entry(MagicMock(), entry)
    assert result["reverted"] == []
    assert "cannot be undone" in result["skipped"][0]["reason"]
