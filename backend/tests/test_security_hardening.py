"""Security hardening: stored Baserow secrets stay with the configured host; backup ids stay in the backups dir."""
import os
from unittest.mock import patch

import pytest

from app.baserow_init import resolve_baserow_secrets, save_auth_configuration
from app import backup_manager
from app.backup_manager import backup_zip_path

CONFIGURED = "http://100.69.33.105:7070"
STORED = {
    "BASEROW_API_URL": CONFIGURED,
    "BASEROW_TOKEN": "stored-token",
    "BASEROW_ADMIN_EMAIL": "admin@example.com",
    "BASEROW_ADMIN_PASSWORD": "stored-pw",
}


@pytest.fixture
def stored_env(monkeypatch):
    for k, v in STORED.items():
        monkeypatch.setenv(k, v)


def test_same_host_blank_fields_reuse_stored_secrets(stored_env):
    token, email, pw, err = resolve_baserow_secrets(CONFIGURED + "/", "", None, "")
    assert err is None
    assert (token, email, pw) == ("stored-token", "admin@example.com", "stored-pw")


def test_masked_fields_count_as_blank(stored_env):
    token, email, pw, err = resolve_baserow_secrets(CONFIGURED, "•••", "a••@x", "••")
    assert err is None
    assert (token, email, pw) == ("stored-token", "admin@example.com", "stored-pw")


def test_other_host_without_token_is_refused(stored_env):
    token, email, pw, err = resolve_baserow_secrets("http://attacker.example:7070", "", None, None)
    assert err and "never sent to a different host" in err
    assert token is None and email is None and pw is None


def test_other_host_with_own_token_never_gets_stored_admin_credentials(stored_env):
    token, email, pw, err = resolve_baserow_secrets("http://other:7070", "their-token", None, "")
    assert err is None
    assert (token, email, pw) == ("their-token", "", "")


def test_auth_test_endpoint_does_not_contact_other_host_with_stored_token(stored_env, client):
    with patch("app.main.discover_baserow_schema") as discover:
        res = client.post("/api/auth/test", json={"host": "http://attacker.example", "port": "80"})
    assert res.status_code == 400
    assert "never sent to a different host" in res.get_json()["error"]
    discover.assert_not_called()


def test_auth_test_endpoint_same_host_still_uses_stored_secrets(stored_env, client):
    with patch("app.main.discover_baserow_schema", return_value={"is_complete": True}) as discover:
        res = client.post("/api/auth/test", json={"host": "http://100.69.33.105", "port": "7070"})
    assert res.status_code == 200
    kwargs = discover.call_args.kwargs
    assert kwargs["token"] == "stored-token"
    assert kwargs["admin_password"] == "stored-pw"


def test_save_to_other_host_without_token_writes_nothing(stored_env):
    with patch("app.baserow_init.discover_baserow_schema") as discover, \
         patch("app.baserow_init.find_env_files") as find_env:
        res = save_auth_configuration({"host": "http://attacker.example", "port": "7070"})
    assert res["success"] is False
    discover.assert_not_called()
    find_env.assert_not_called()


@pytest.mark.parametrize("bad", ["../etc/passwd", "..", "a/b", "a\\b", "", "../../tmp/x.zip", "/abs", ".hidden", "x..y"])
def test_backup_zip_path_rejects_non_plain_ids(bad):
    with pytest.raises(ValueError):
        backup_zip_path(bad)


@pytest.mark.parametrize("good", ["backup_2026-12-05_20-02-56_daily", "backup_2026-12-05_20-02-56_daily.zip"])
def test_backup_zip_path_accepts_archive_names(good, tmp_path, monkeypatch):
    monkeypatch.setattr(backup_manager, "BACKUPS_DIR", str(tmp_path))
    assert backup_zip_path(good) == os.path.join(str(tmp_path), "backup_2026-12-05_20-02-56_daily.zip")


def test_restore_endpoint_rejects_traversal(client, tmp_path, monkeypatch):
    monkeypatch.setattr(backup_manager, "BACKUPS_DIR", str(tmp_path))
    with patch("app.backup_manager.create_backup") as create:
        res = client.post("/api/backup/restore", json={"backup_id": "../../app/data/parts"})
    assert res.status_code == 400
    create.assert_not_called()


def test_delete_backup_rejects_traversal(tmp_path, monkeypatch):
    monkeypatch.setattr(backup_manager, "BACKUPS_DIR", str(tmp_path / "backups"))
    victim = tmp_path / "victim.zip"
    victim.write_bytes(b"keep me")
    with pytest.raises(ValueError):
        backup_manager.delete_backup("../victim")
    assert victim.exists()
