import os
import shutil
import pytest
from app.main import create_app

@pytest.fixture
def client():
    app = create_app()
    app.config["TESTING"] = True

    with app.test_client() as client:
        yield client

# Table IDs the client would otherwise try to discover over the network when it is constructed.
_DEFAULT_TABLE_ENV = {
    "BASEROW_TABLE_BOM": "508",
    "BASEROW_TABLE_ASSEMBLY": "701",
    "BASEROW_TABLE_INSTRUCTIONS": "5770",
    "BASEROW_TABLE_PN_CATEGORIES": "42471",
    "BASEROW_TABLE_ITEM_STATES": "48537",
    "BASEROW_TABLE_WI_TEMPLATES": "48538",
    "BASEROW_TABLE_MANUFACTURERS": "683",
    "BASEROW_TABLE_SUPPLIERS": "682",
    "BASEROW_TABLE_CONTACTS": "684",
}


@pytest.fixture(autouse=True)
def configured_table_ids(monkeypatch):
    """
    Give every test configured table IDs, so constructing a BaserowClient never runs table
    discovery. Discovery would make real HTTP calls (or eat the responses a test queued on a
    mocked requests.get), and its result used to leak into os.environ and make later tests
    depend on the order they ran in. Tests of discovery itself delete these variables.
    """
    for key, value in _DEFAULT_TABLE_ENV.items():
        monkeypatch.setenv(key, value)
    yield


@pytest.fixture(autouse=True)
def isolated_auth_store(tmp_path, monkeypatch):
    """Sign-in off by default, and the session/agent-token database in a temporary file."""
    monkeypatch.delenv("ERA_AUTH_MODE", raising=False)
    monkeypatch.delenv("MCP_AUTH_TOKEN", raising=False)
    monkeypatch.setenv("ERA_AUTH_DB", str(tmp_path / "auth.sqlite"))
    from app import auth
    auth._store = None
    yield
    auth._store = None


@pytest.fixture(autouse=True)
def isolated_audit_log(tmp_path, monkeypatch):
    """Keep the MCP write audit log out of the real backups volume during tests."""
    path = tmp_path / "audit_log.jsonl"
    monkeypatch.setenv("ERA_AUDIT_LOG", str(path))
    yield path


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_logs():
    yield
    from app.logger import _global_handler
    if _global_handler:
        import logging
        logging.getLogger().removeHandler(_global_handler)
        _global_handler.close()
    
    test_log_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "logs", "test"))
    if os.path.exists(test_log_dir):
        try:
            shutil.rmtree(test_log_dir)
        except Exception:
            pass


@pytest.fixture(autouse=True)
def isolated_production_requirements(monkeypatch):
    """A fresh production requirements instance per test, with no Baserow table configured."""
    from app import production_requirements
    monkeypatch.delenv("BASEROW_TABLE_PRODUCTION_REQUIREMENTS", raising=False)
    production_requirements.reset_shared()
    yield
    production_requirements.reset_shared()
