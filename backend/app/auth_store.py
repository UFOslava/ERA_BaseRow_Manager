"""
Storage for user sessions, pending sign-ins and per-agent MCP tokens (SQLite).

Session ids and agent tokens are stored only as SHA-256 hashes: a copy of the database does
not let anyone sign in. The file lives in the backend's data volume by default.
"""
import hashlib
import os
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from typing import List, Optional

ROLES = ("viewer", "editor", "admin")


def hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def default_db_path() -> str:
    explicit = os.getenv("ERA_AUTH_DB")
    if explicit:
        return explicit
    if os.path.isdir("/app/data"):
        return "/app/data/auth.sqlite"
    backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(backend_dir, "data", "auth.sqlite")


@dataclass
class Session:
    id_hash: str
    sub: str
    username: str
    name: str
    email: str
    role: str
    created: float
    last_seen: float
    last_check: float
    refresh_token: str
    id_token: str


@dataclass
class AgentToken:
    id: int
    name: str
    role: str
    created: float
    expires: Optional[float]
    last_used: Optional[float]
    revoked: Optional[float]

    def public(self) -> dict:
        return {
            "id": self.id, "name": self.name, "role": self.role, "created": self.created,
            "expires": self.expires, "last_used": self.last_used, "revoked": self.revoked,
        }


_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id_hash TEXT PRIMARY KEY, sub TEXT NOT NULL, username TEXT, name TEXT, email TEXT,
    role TEXT NOT NULL, created REAL NOT NULL, last_seen REAL NOT NULL, last_check REAL NOT NULL,
    refresh_token TEXT, id_token TEXT
);
CREATE TABLE IF NOT EXISTS pending_logins (
    state TEXT PRIMARY KEY, nonce TEXT NOT NULL, verifier TEXT NOT NULL, next TEXT, created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, role TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE, created REAL NOT NULL, expires REAL, last_used REAL, revoked REAL
);
"""

PENDING_LOGIN_TTL = 600


class AuthStore:
    def __init__(self, path: Optional[str] = None):
        self.path = path or default_db_path()
        directory = os.path.dirname(self.path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as db:
            db.executescript(_SCHEMA)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def _run(self, sql: str, params=()):
        with self._lock, self._connect() as db:
            cur = db.execute(sql, params)
            return cur.fetchall(), cur.lastrowid, cur.rowcount

    # ------------------------------------------------------------------ sessions
    def create_session(self, sub: str, username: str, name: str, email: str, role: str,
                       refresh_token: str, id_token: str, now: Optional[float] = None) -> str:
        """Create a session and return its id (the cookie value). Only its hash is stored."""
        now = time.time() if now is None else now
        session_id = secrets.token_urlsafe(32)
        self._run(
            "INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (hash_secret(session_id), sub, username, name, email, role, now, now, now,
             refresh_token or "", id_token or ""),
        )
        return session_id

    def get_session(self, session_id: str) -> Optional[Session]:
        rows, _, _ = self._run("SELECT * FROM sessions WHERE id_hash = ?", (hash_secret(session_id),))
        return Session(**dict(rows[0])) if rows else None

    def touch_session(self, id_hash: str, now: float) -> None:
        self._run("UPDATE sessions SET last_seen = ? WHERE id_hash = ?", (now, id_hash))

    def update_session_check(self, id_hash: str, role: str, refresh_token: str, id_token: str,
                             checked_at: float) -> None:
        self._run(
            "UPDATE sessions SET role = ?, refresh_token = ?, id_token = ?, last_check = ? WHERE id_hash = ?",
            (role, refresh_token, id_token, checked_at, id_hash),
        )

    def postpone_session_check(self, id_hash: str, checked_at: float) -> None:
        self._run("UPDATE sessions SET last_check = ? WHERE id_hash = ?", (checked_at, id_hash))

    def delete_session(self, id_hash: str) -> None:
        self._run("DELETE FROM sessions WHERE id_hash = ?", (id_hash,))

    def delete_expired_sessions(self, idle: float, max_age: float, now: Optional[float] = None) -> int:
        now = time.time() if now is None else now
        _, _, count = self._run(
            "DELETE FROM sessions WHERE last_seen < ? OR created < ?", (now - idle, now - max_age))
        return count

    # ------------------------------------------------------------ pending logins
    def add_pending_login(self, state: str, nonce: str, verifier: str, next_path: str,
                          now: Optional[float] = None) -> None:
        now = time.time() if now is None else now
        self._run("DELETE FROM pending_logins WHERE created < ?", (now - PENDING_LOGIN_TTL,))
        self._run("INSERT INTO pending_logins VALUES (?,?,?,?,?)", (state, nonce, verifier, next_path, now))

    def pop_pending_login(self, state: str, now: Optional[float] = None) -> Optional[dict]:
        """Return and delete a pending sign-in; None if unknown or older than 10 minutes."""
        now = time.time() if now is None else now
        rows, _, _ = self._run("SELECT * FROM pending_logins WHERE state = ?", (state,))
        self._run("DELETE FROM pending_logins WHERE state = ?", (state,))
        if not rows:
            return None
        row = dict(rows[0])
        return row if now - row["created"] <= PENDING_LOGIN_TTL else None

    # -------------------------------------------------------------- agent tokens
    def create_agent_token(self, name: str, role: str, expires: Optional[float],
                           now: Optional[float] = None):
        """Create an agent token. Returns (AgentToken, token); the token is shown only this once."""
        if role not in ROLES:
            raise ValueError(f"role must be one of {ROLES}")
        name = (name or "").strip()
        if not name:
            raise ValueError("name is required")
        now = time.time() if now is None else now
        token = "era_" + secrets.token_urlsafe(32)
        _, row_id, _ = self._run(
            "INSERT INTO agent_tokens (name, role, token_hash, created, expires) VALUES (?,?,?,?,?)",
            (name, role, hash_secret(token), now, expires),
        )
        return self.get_agent_token(row_id), token

    def get_agent_token(self, token_id: int) -> Optional[AgentToken]:
        rows, _, _ = self._run(
            "SELECT id, name, role, created, expires, last_used, revoked FROM agent_tokens WHERE id = ?",
            (token_id,))
        return AgentToken(**dict(rows[0])) if rows else None

    def list_agent_tokens(self) -> List[AgentToken]:
        rows, _, _ = self._run(
            "SELECT id, name, role, created, expires, last_used, revoked FROM agent_tokens ORDER BY id")
        return [AgentToken(**dict(r)) for r in rows]

    def revoke_agent_token(self, token_id: int, now: Optional[float] = None) -> bool:
        now = time.time() if now is None else now
        _, _, count = self._run(
            "UPDATE agent_tokens SET revoked = ? WHERE id = ? AND revoked IS NULL", (now, token_id))
        return count > 0

    def has_active_agent_tokens(self, now: Optional[float] = None) -> bool:
        now = time.time() if now is None else now
        rows, _, _ = self._run(
            "SELECT 1 FROM agent_tokens WHERE revoked IS NULL AND (expires IS NULL OR expires > ?) LIMIT 1",
            (now,))
        return bool(rows)

    def resolve_agent_token(self, token: str, now: Optional[float] = None) -> Optional[AgentToken]:
        """The active agent token matching this secret, or None. Records when it was last used."""
        if not token:
            return None
        now = time.time() if now is None else now
        rows, _, _ = self._run(
            "SELECT id, name, role, created, expires, last_used, revoked FROM agent_tokens WHERE token_hash = ?",
            (hash_secret(token),))
        if not rows:
            return None
        agent = AgentToken(**dict(rows[0]))
        if agent.revoked is not None or (agent.expires is not None and agent.expires <= now):
            return None
        if agent.last_used is None or now - agent.last_used > 60:
            self._run("UPDATE agent_tokens SET last_used = ? WHERE id = ?", (now, agent.id))
            agent.last_used = now
        return agent
