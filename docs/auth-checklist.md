# Sign-in and agent tokens: operations checklist

Sign-in (`ERA_AUTH_MODE=on`, Pocket ID) and per-agent MCP tokens are live. This checklist covers
checking that they still hold, retiring the shared `MCP_AUTH_TOKEN`, and recovering when
something breaks. How the code works is in `backend/app/auth.py`.

Addresses and secrets are left out on purpose: this repository is public. Use the stack's own
notes for the real host names.

## What the code guarantees

- Every REST route needs a Pocket ID session with a role from the groups `era-viewer`,
  `era-editor`, `era-admin`. Someone in no group is refused. Writes also need the
  `X-ERA-Request` header.
- The MCP server fails closed. A request needs an active per-agent token or the shared
  `MCP_AUTH_TOKEN`. With neither configured, every request except `/health` gets 401. Before
  this change, MCP was open to anyone who could reach it whenever no shared token and no active
  agent token existed: for example after all agent tokens expired (they are issued for 365 days),
  were revoked, or `auth.sqlite` was lost.
- A tool call over HTTP without a valid token runs with no role, never as admin.

## Before merging a change to auth (merging to main deploys)

- [ ] Backend and frontend test suites pass in CI.
- [ ] Every agent that uses MCP has a working credential: its own token, or the shared token
      while it is still set. Otherwise that agent is locked out once the deploy lands.
- [ ] A fresh app backup exists (Settings > Backups > Create, or `create_backup`).

## After a deploy

- [ ] Backend log shows `Sign-in is ON (issuer ...)`.
- [ ] Backend log shows `MCP server authentication ENABLED`. If it shows
      `MCP server has no token configured, so it refuses every request`, no agent can connect.
- [ ] Without a session, `GET /api/bom/items` on the tool's address returns 401.
- [ ] MCP without a token: `GET /sse` returns 401. With an agent token the agent connects, and
      a viewer token gets a role error on a write tool.
- [ ] Sign in through the browser: the header shows your name and role.

## Retiring the shared MCP_AUTH_TOKEN

- [ ] Watch the backend log and the change log until nothing appears as `agent:legacy`.
- [ ] Remove `MCP_AUTH_TOKEN` from the stack's environment and restart the backend.
- [ ] Log shows `MCP server authentication ENABLED (per-agent tokens configured).`
- [ ] A request with the old shared token now gets 401. Each agent still connects with its own.
- [ ] Follow-up code change: drop the `?token=` / `?api_key=` query-string option, so tokens
      stop appearing in URLs.

## Agent tokens

- Issue: `POST /api/admin/agent-tokens` with `{"name": "...", "role": "viewer|editor|admin",
  "expires_days": 365}` from an admin session (send `X-ERA-Request: 1`). The token is shown
  once; only its SHA-256 hash is stored in `auth.sqlite`.
- Revoke: `DELETE /api/admin/agent-tokens/<id>` from an admin session. Takes effect on the next
  request, no restart needed.
- List: `GET /api/admin/agent-tokens` shows names, roles, expiry and last use.
- [ ] Put each token's expiry date in the task board, a month ahead. When a token expires, that
      agent is refused (the server no longer falls open).

## People

- Add someone: Pocket ID > Users > add, put them in one `era-*` group, send a one-time login code.
- Remove someone: take them out of their `era-*` group, or disable them. They lose access within
  the hour, when their role is re-checked. Restarting the backend does not end sessions (they
  live in `auth.sqlite`); for an immediate stop, delete their rows from the `sessions` table.

## Recovery

- **MCP refuses everything:** no shared token is set and no active agent token exists. Issue a
  new agent token from an admin session, or set `MCP_AUTH_TOKEN` and restart.
- **Nobody can sign in:** check the backend can reach the Pocket ID issuer (it fetches the
  discovery document, keys and tokens), and that the Pocket ID client's callback URL is still
  `<ERA_PUBLIC_URL>/api/login/callback`.
- **Emergency open access:** `ERA_AUTH_MODE=off` and restart opens the web UI to anyone who can
  reach it, and audit entries say `unknown`. MCP stays token-protected either way. Use only on
  the owner's go, and switch back as soon as possible.
- **Data damage:** restore an app backup (Settings > Backups).
