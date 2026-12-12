# ERA ERP / BaseRow Manager

> **A specialized, agile Manufacturing ERP and Bill of Materials (BOM) management platform built on top of Baserow for ERA internal operations.**

---

> [!WARNING]
> ### ⚠️ Important Scope & Intended Use Disclaimer
> **This software was custom-developed specifically for the internal needs and unique manufacturing processes of ERA.**
>
> - **Not a General Commercial ERP:** This tool is strictly tailored to ERA's hardware assembly workflow and does **not** compete with commercial ERP platforms.
> - **External Use Not Advised:** The use of this system by other startups or third-party businesses is **strongly discouraged**. Every hardware startup possesses unique organizational structures, accounting rules, procurement practices, and manufacturing lifecycles. This system intentionally omits standard business modules in favor of bespoke assembly mechanics.

---

## 📖 Table of Contents

- [Why ERA ERP? (The Inception Story)](#-why-era-erp-the-inception-story)
- [Comparison: ERA ERP vs. ERPNext vs. Priority ERP](#️-comparison-era-erp-vs-erpnext-vs-priority-erp)
- [Capabilities of This Specialized ERP](#-capabilities-of-this-specialized-erp)
- [What This ERP Does NOT Do](#-what-this-erp-does-not-do-out-of-scope-capabilities)
- [System Architecture](#-system-architecture)
- [Setup & Configuration](#️-setup--configuration)
- [Sign-in & Roles](#-sign-in--roles)
- [Model Context Protocol (MCP) Server](#-model-context-protocol-mcp-server)
- [Backups & Restore](#-backups--restore)
- [Running with Docker](#-running-with-docker)
- [Local Development & Testing](#-local-development--testing)
- [Project Structure](#-project-structure)

---


## 💡 Why ERA ERP? (The Inception Story)

Traditional commercial and open-source enterprise ERP solutions—most notably **ERPNext**—are notoriously heavy, complex, and rigid. While ERPNext provides an expansive monolithic suite, its learning curve is steep, and customizing its DocType hierarchy for rapid, iterative hardware engineering and assembly proved overly complex and slow for a nimble engineering team.

**ERA ERP** was created to address this gap:
* **Zero Bloat & Maximum Customization:** Instead of wrestling with monolithic frameworks, ERA ERP utilizes **[Baserow](https://baserow.io/)** as an open, relational, no-code/low-code single source of truth.
* **Purpose-Built for Hardware Assembly:** Specifically designed for electronics and mechanical hardware assembly, multi-tier BOM trees, dynamic Work Instructions (WIs), tolling quantities, and part lifecycle states.
* **Agile Orchestration Layer:** A lightweight Python Flask backend and modern web frontend serve as an intelligent orchestration layer on top of Baserow's API, enabling instant modifications to data structures and views.

---

## ⚖️ Comparison: ERA ERP vs. ERPNext vs. Priority ERP

| Dimension | ERA ERP (Internal Tool) | ERPNext (Open-Source Monolith) | Priority ERP (Enterprise Commercial) |
| :--- | :--- | :--- | :--- |
| **Primary Target** | ERA internal hardware & assembly teams | Broad SMEs needing all-in-one operations | Mid-to-large industrial manufacturers |
| **BOM / Assembly Model** | Dynamic multi-tier tree, live assembly graph, step-by-step SOP/WI generation | Multi-level BOM with routing & operations | Complex industrial BOM with work centers & capacity scheduling |
| **SOP & Work Instructions** | Native step builder, tolling math, step photos, automated DOCX export | Basic rich text instructions / task attachments | Comprehensive ECO/EWM shop-floor tracking & quality gates |
| **BOM Balance & Validation** | Automated BOM equilibrium check, TBD and Old rev markers | Standard quantity rollups | Rigorous MRP II explosion & capacity validation |
| **Learning Curve** | Minimal (intuitive web UI for shop floor) | High (extensive Frappe framework concepts) | Very High (requires specialized consultants/training) |
| **Customization Effort** | Instant (via Baserow tables & Python API) | Moderate-High (Python/JS DocTypes, Frappe apps) | High (requires proprietary SDK, triggers, forms) |
| **Accounting & Financials** | ❌ None | ✅ Full general ledger, AP/AR, taxes, banking | ✅ Enterprise GL, multi-currency, audit trails |
| **HR & Payroll** | ❌ None | ✅ Complete HRMS & payroll | ✅ Enterprise HRMS, time & attendance |
| **CRM & Sales Pipeline** | ❌ None | ✅ Full CRM, leads, quotes, customer portal | ✅ Comprehensive enterprise CRM & quotes |
| **MRP & Capacity Planning**| ❌ None (manual / threshold-based) | ✅ Full automated MRP engine | ✅ Advanced finite capacity scheduling & MRP II |

---

## ✨ Capabilities of This Specialized ERP

- **Interactive Multi-Level BOM Tree:** Algorithmically converts flat relational tables into nested, interactive, multi-tiered BOM hierarchies with parent/child quantity cascading.
- **Assembly Nexus & Graph Explorer:** Visualizes relational assembly dependencies and bidirectional parent/child node relationships.
- **Dynamic Work Instruction (WI) & SOP Engine:** Author step-by-step assembly instructions, assign tolling item quantities, upload step-specific imagery, and export polished DOCX work instructions using customized templates.
- **Automated BOM Equilibrium (Balance) Check:** Mathematically verifies that every child component in an assembly hierarchy is fully accounted for across instruction sets.
- **Item markers (TBD and Old rev):** A price of 0 or no price counts as TBD, never free. Tree rows and item pages show a TBD badge for a missing price or a placeholder manufacturer, cost totals that include a TBD price say they are incomplete, and the TBD button in the explorer lists every TBD item. Active assemblies whose BOM points at an older revision of a part get an Old rev badge. Logic: `backend/app/tbd.py`, `backend/app/old_rev.py`; API `GET /api/bom/tbd`; MCP tool `find_flagged_items`. They replaced the rule-based BOM problems finder (retired 2026-12-12).
- **Production Requirements:** Set how many of each deliverable product the workshop plans to build (e.g. 20 Nova tips, 5 Novas) on the product's page or in Settings > Production Targets; it is stored in the item field `Production Target`. Every item page then shows a table of the targets that use the item, the quantity per unit and the total needed, through every BOM level. It uses the Inventory Requirement Report's quantity helpers (Measurement, Blackbox, Purchase UoM). Results are written to the Baserow table `Production Requirements` (changed rows only, not audited, left out of backups because the app rebuilds it) and recalculated on startup, when a target is set, and after any audited write (UI or MCP). Direct Baserow edits are not watched; use the item page's recalculate button after one. Create the field and table with `python -m app.migrate_production --apply`. MCP tool: `get_production_requirements`.
- **Phone layout:** On touch screens narrower than 1024 px (phones, an opened Galaxy Fold) and in any window narrower than 600 px, the explorer becomes a search-first item list, designed down to 280 px. Tapping a row opens a drawer with the item's photos, facts, datasheets, Contains, Used in, production requirements and work instructions. Photos open in a full-screen gallery (swipe, double-tap zoom). Work instructions show as swipeable read-only step cards; the Edit button (editors only) opens the step editor. The Scan button reads ERA sticker QR codes (the Full PN from the Label Printer, with any prefix or suffix) and opens the exact item; a software sticker (commit hash) shows a note instead. Scanning uses the browser's BarcodeDetector where it exists, otherwise the bundled `barcode-detector` WebAssembly reader (needs https for the camera). Editing stays on desktop. Code: `frontend/src/phone/`.
- **Part Number (PN) Categorization & Revision Tracking:** Prefix-based categorization (e.g., Raw Materials, Mechanical COTS, Electrical Custom, Packaging) and alphanumeric revision management.
- **Item Lifecycle States (QI-001):** Every item revision has one of five states: *Development*, *Released*, *Superseded*, *EOL* or *Obsolete*. An item with no State counts as Development. Superseded and EOL items carry a disposition for their remaining stock. The legacy *Engineering Use* state is read as Development. Rules live in `backend/app/qi_rules.py`; the one-off migration to these states is `python -m app.migrate_qi001` (dry run by default, `--apply --confirm-apply` to write, after a safety backup).
- **Revision Assessment:** A new revision is created through a short questionnaire (interchangeability, form, fit and function, MPN change, patient contact, whether old and new must coexist), shown with the item's where-used list. The answers decide whether the new revision is allowed and which dispositions the old stock may get (*Use up*, *Rework*, *Scrap*, *Return to supplier*, *Hold*). The record is stored on the new revision in the `Revision Assessment` field and in the audit log. Same logic for the web dialog and the MCP tool `create_item_revision` (`backend/app/revision_assessment.py`); `get_revision_assessment` returns the questionnaire.
- **Approved Manufacturer List (AML):** The `Approved Manufacturers` table links each item revision to its manufacturer part numbers with a status (*Approved*, *Alternate*, *Not approved*, *To review*). By default at most one MPN is Approved per revision (`ERA_AML_ONE_APPROVED_PER_REVISION`).
- **Item Search:** One matcher for the item picker, the Flat BOM view and the MCP tool `search_items` (`backend/app/item_search.py`, mirrored in `frontend/src/explorer/search.js`; keep the two in step). It matches part numbers typed with or without dividers, partial MPNs, manufacturer names and descriptions, and ranks exact part number hits first. Baserow's own `?search=` is not used, because it matches whole words only and skips link fields.
- **Manufacturer & Supplier Directory:** Contact, vendor, and manufacturer directory linking parts directly to external distributors and datasheets.

### 📦 Purchase Kit Model

`Purchase Kit` is a boolean field on the item/BOM table (raw row key `"Purchase Kit"`) representing items that are procured as bundled kits:

- **Single Purchased Unit:** You order the kit as **one purchased unit**, not its individual children.
- **Untracked Child Inventory:** When a kit is received, its children **increment in inventory as untracked** stock at their assembly amount.
- **No Price by Design:** The children are not purchased directly and legitimately have **no unit price**. This is expected behavior and design intent, not a missing data gap.
- **Concrete Example:** Kit `40-00016` (Q-G Audio Cbl Conn 3 Pin XLR Male) contains 4 sub-parts (`40-00151` Soldering Prongs, `40-00152` Cable Stress Relief, `40-00153` Cowl, and `40-00154` Body) — all four are unpriced because only the kit itself is ordered.
- **Demand View vs. Procurement:** The MCP tool `get_inventory_summary` provides a raw component **demand** view (kits are exploded into their terminal children), so unpriced kit children will appear there. For procurement purposes, use the `purchase_kit` flag exposed on items and BOM nodes to identify kit lines, or refer to the XLSX inventory report (`backend/app/inventory_report.py`), which already collapses purchase kits into kit lines and removes their children from the standalone buy list.

---

## 🚫 What This ERP Does NOT Do (Out-of-Scope Capabilities)

Because this tool was built exclusively for assembly engineering and BOM management, standard commercial ERP domains are intentionally excluded:

1. **No Financial Accounting or Bookkeeping:**
   - No General Ledger (GL), Accounts Payable (AP), Accounts Receivable (AR).
   - No tax calculations, VAT reporting, bank reconciliation, or financial statements (P&L, Balance Sheet).
2. **No HRMS or Payroll:**
   - No employee directory, payroll calculations, leave requests, or timesheet logging.
3. **No CRM, Sales & Quoting:**
   - No customer relationship management, sales pipeline, lead scoring, or customer-facing quotation generation.
4. **No Automated MRP II & Shop-Floor Machine Scheduling:**
   - No automated material requirements planning (MRP) explosion across procurement orders.
   - No work center loading, machine downtime scheduling, or shift management.
5. **No Multi-Warehouse Logistics & Barcode Scanning:**
   - No bin/shelf location tracking, automated pick-and-pack workflows, or carrier/shipping API integrations.
6. **No Formal Invoicing & Purchasing Workflows:**
   - No multi-level Purchase Order (PO) approval hierarchies, automated 3-way invoice matching, or electronic data interchange (EDI).

---

## 🏗 System Architecture

Baserow is the single source of truth. ERA ERP keeps no business data of its own (see [VISION.md](VISION.md)); the backend is an orchestration layer over the Baserow REST API.

The repository's `docker-compose.yml` runs two containers next to an existing Baserow instance (for example one managed with Dockge on WSL):

| Container | Ports | What it runs |
| :--- | :--- | :--- |
| `frontend` | `3000:80` | nginx serving the built Vite app (vanilla JavaScript, multi-page: `index.html`, `settings.html`, `relation-map.html`, `manufacturers.html`) |
| `backend` | `5000:5000`, `8001:8001` | `python run.py`: Flask REST API on 5000 and the MCP server on 8001, both using `app/baserow_client.py` |

```
 Browser ──► frontend (nginx, :3000) ──► backend Flask API (:5000) ──┐
                                                                      ├──► Baserow REST API
 AI agents ─────────────────────────► backend MCP server (:8001) ────┘
                                       (/mcp streamable HTTP, /sse)
```

What the backend keeps locally, in its two volumes:

- `backend-data` (`/app/data`): `auth.sqlite`, the sign-in sessions and per-agent MCP tokens.
- `backend-backups` (`/app/backups`): Baserow snapshots made by the backup manager, and `audit_log.jsonl`, the record of every write made through the MCP tools and the UI.

### Production deployment

The live stack runs from Dockge on the ERA server, next to Baserow, which the backend reaches over a Docker network. Every container port is bound to `127.0.0.1`. Two front doors sit outside this repository:

- **People:** a Caddy reverse proxy with Pocket ID serves the web UI over HTTPS, reachable only over Tailscale. The backend runs with `ERA_AUTH_MODE=on`.
- **Agents:** an `nginx:alpine` router on `127.0.0.1:8080`, published by Tailscale Funnel on port 443, sends the MCP paths (`/mcp`, `/sse`, `/messages/`, `/health`) to the backend's port 8001. MCP is the only part of the tool on the public internet, and every call needs an agent token.

**Merging to `main` deploys to production.** A timer on the server polls `origin/main` every 2 minutes, runs both test suites, and deploys only if they pass.

---

## ⚙️ Setup & Configuration

### 1. Create your `.env` file

```bash
cp .env.example .env            # Linux / macOS / WSL
Copy-Item .env.example .env     # Windows PowerShell
```

When deploying with Dockge, put the same values in the stack's `.env` pane instead, so secrets never reach Git.

### 2. Environment variables

| Variable | Description | Default / Example |
| :--- | :--- | :--- |
| `BASEROW_API_URL` | Base URL of the Baserow instance | `http://localhost:7070` |
| `BASEROW_TOKEN` | Baserow database token (required) | |
| `BASEROW_ADMIN_EMAIL`, `BASEROW_ADMIN_PASSWORD` | Optional Baserow admin login, used only to create missing tables and fields and by the migration scripts. Backups and restores use the database token and the table ids below. | |
| `BASEROW_TABLE_BOM` | Items (BOM) table | `508` |
| `BASEROW_TABLE_ASSEMBLY` | Parent/child assembly edges | `701` |
| `BASEROW_TABLE_INSTRUCTIONS` | Work instruction steps | `5770` |
| `BASEROW_TABLE_PN_CATEGORIES` | Part number categories | `42471` |
| `BASEROW_TABLE_ITEM_STATES` | Item lifecycle states | `48537` |
| `BASEROW_TABLE_WI_TEMPLATES` | Work instruction `.docx` templates | `48538` |
| `BASEROW_TABLE_MANUFACTURERS` / `_SUPPLIERS` / `_CONTACTS` | Directory tables | `683` / `682` / `684` |
| `BASEROW_TABLE_APPROVED_MANUFACTURERS` | Approved Manufacturer List (item revision to MPN) | |
| `VITE_API_URL` | Backend URL the frontend calls (baked in at build time) | `http://localhost:5000` |
| `FRONTEND_PORT`, `BACKEND_PORT`, `MCP_PORT` | Host ports | `3000`, `5000`, `8001` |
| `MCP_AUTH_TOKEN` | Shared MCP token. When it is empty and no per-agent token exists, MCP refuses every request. Kept as the `agent:legacy` admin token until every agent has its own token. | |
| `ERA_AUTH_MODE` | `on` requires Pocket ID sign-in; `off` (default) allows every request | `off` |
| `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET` | Pocket ID (OpenID Connect) client | |
| `ERA_PUBLIC_URL` | Address people open the tool at (for the sign-in redirect) | |
| `ERA_GROUP_ADMIN` / `_EDITOR` / `_VIEWER` | Pocket ID groups that grant each role | `era-admin` / `era-editor` / `era-viewer` |
| `ERA_SESSION_IDLE_SECONDS`, `ERA_SESSION_MAX_SECONDS`, `ERA_SESSION_RECHECK_SECONDS` | Session limits | `7200`, `43200`, `3600` |
| `ERA_AUTH_DB` | Sessions and agent tokens database | `/app/data/auth.sqlite` |
| `ERA_AUDIT_LOG` | Audit log path, or `off` | `audit_log.jsonl` in the backups volume |
| `BASEROW_TABLE_PRODUCTION_REQUIREMENTS` | Calculated production requirements (derived, not backed up) | |
| `ERA_AML_ONE_APPROVED_PER_REVISION` | Allow at most one Approved MPN per item revision | `true` |
| `ERA_FFF_ENFORCEMENT` | When the revision assessment's form-fit-function rule applies: `released_only` or `always` | `released_only` |
| `ERA_LOG_LEVEL` | Backend log level | `INFO` |

### 3. Table discovery & schema initialization

If a `BASEROW_TABLE_*` ID is missing, the backend asks Baserow for it at start-up and writes it to `.env`. To check the schema, create missing tables and fields, and seed default PN categories and lifecycle states, run:

```bash
./scripts/Baserow-Init.sh        # Linux / WSL / macOS
.\scripts\Baserow-Init.ps1       # Windows PowerShell
```

A database token can read and write rows but cannot create tables. Without `BASEROW_ADMIN_EMAIL` / `BASEROW_ADMIN_PASSWORD`, the script prints the tables and fields you need to create by hand in Baserow.

---

## 🔐 Sign-in & Roles

Sign-in is off by default. With `ERA_AUTH_MODE=on` (see [`backend/app/auth.py`](backend/app/auth.py)):

- People sign in with **Pocket ID** (OpenID Connect, authorization code flow with PKCE) at `/api/login`. Their role comes from their Pocket ID groups: `era-admin` > `era-editor` > `era-viewer`.
- The browser holds only an HttpOnly session cookie. Sessions end after 2 hours idle or 12 hours after sign-in, and the role is re-checked with Pocket ID every hour.
- Every REST route declares its minimum role; a route without one is refused. Writes also need the `X-ERA-Request` header.
- **Agents** use per-agent MCP tokens, each with a role. An admin issues them with `POST /api/admin/agent-tokens` and revokes them with `DELETE /api/admin/agent-tokens/<id>`. Only a SHA-256 hash of each token is stored. Agent writes are audited as `agent:<name>`. A viewer token gets the read tools; an editor adds the write and delete tools, `create_backup` and `revert_change` (its own changes only); an admin adds `restore_backup`.

---

## 🤖 Model Context Protocol (MCP) Server

[`backend/app/mcp_server.py`](backend/app/mcp_server.py) gives AI assistants (Claude, Cursor, Antigravity and others) direct access to the catalog, BOM trees, work instructions and the directory. It starts with the backend and serves:

- `http://<host>:8001/mcp`: streamable HTTP
- `http://<host>:8001/sse`: Server-Sent Events
- `--mcp` on the command line: stdio, for a local desktop client

Clients authenticate with `Authorization: Bearer <token>`, `X-API-Key: <token>`, or `?token=<token>`, using a per-agent token or `MCP_AUTH_TOKEN`. The server fails closed: with neither configured, every HTTP request gets 401. For local development without a token, use stdio (`--mcp`).

### Launch modes

| Command | What it starts |
| :--- | :--- |
| `python backend/run.py` | Flask API (5000) and MCP server (8001) |
| `python backend/run.py --NoMCP` | Flask API only |
| `python backend/run.py --mcp` | MCP over stdio only |
| `python backend/run.py --mcp-sse` | MCP HTTP server only |
| `--host`, `--port`, `--mcp-host`, `--mcp-port`, `--mcp-token`, `--debug` | Bind addresses, ports, MCP token, Flask debug (local only) |

### Safe writes

Every write tool accepts `dry_run=true`, which writes nothing and returns the planned changes as a before/after diff. A real write returns a `change_id` and is recorded in the audit log. `list_changes` shows recent writes and `revert_change(change_id, confirm=true)` undoes one without restoring a backup (deletes cannot be undone this way; use a backup).

### Tool catalog (47 tools)

- **Items:** `search_items`, `get_item_details`, `create_item`, `update_item`, `create_item_revision`, `get_revision_assessment`, `find_flagged_items`
- **Approved manufacturers:** `list_approved_manufacturers`, `add_approved_manufacturer`, `update_approved_manufacturer`
- **Files:** `list_item_files`, `upload_item_file`, `remove_item_file`, `download_item_file`, `upload_directory_logo`
- **BOM structure:** `get_bom_tree`, `get_where_used`, `create_bom_edge`, `delete_bom_edge`, `scan_bom_duplicates`, `find_assemblies_missing_instructions`
- **Work instructions:** `get_work_instructions`, `create_or_update_wi_step`, `delete_wi_step`, `audit_bom_balance`
- **Inventory & reference data:** `get_inventory_summary`, `get_production_requirements`, `list_pn_categories`, `list_item_lifecycle_states`
- **Directory:** `list_manufacturers_and_suppliers`, `list_manufacturers`, `create_manufacturer`, `update_manufacturer`, `delete_manufacturer`, `list_suppliers`, `create_supplier`, `update_supplier`, `delete_supplier`, `list_contacts`, `create_contact`, `update_contact`, `delete_contact`
- **Audit & backups:** `list_changes`, `revert_change`, `list_backups`, `create_backup`, `restore_backup`

Resources: `era://items/{pn}`, `era://bom/{pn}`, `era://wi/{pn}`, `era://inventory/{pn}`, `era://categories`, `era://states`. Prompts: `audit_bom_balance`, `create_assembly_wi`.

### Client examples

Local stdio (Claude Desktop, Antigravity):

```json
{
  "mcpServers": {
    "era-erp": { "command": "python", "args": ["backend/run.py", "--mcp"] }
  }
}
```

Remote: point the client at `https://<your-host>/mcp` (or `/sse`) and give it its agent token as a Bearer token.

---

## 💾 Backups & Restore

[`backend/app/backup_manager.py`](backend/app/backup_manager.py) snapshots every ERA table (rows and attached files) into the `backend-backups` volume. It uses the database token and the configured table ids; no Baserow admin login is needed.

- **Automatic:** one backup each evening (between 20:00 and midnight, server time). Daily backups are kept 14 days and Thursday backups 52 weeks. A safety backup is taken before every restore.
- **Manual and milestone backups** (for example before a migration) are never pruned; only a person deletes them.
- A backup that could not read every table or file is flagged as incomplete.
- Restore from Settings > Backups or with the MCP tool `restore_backup` (admin only). Restore keeps attachment names and writes values the way Baserow accepts them.
- The derived `Production Requirements` table is left out; the app rebuilds it.

[`scripts/restore-sandbox/`](scripts/restore-sandbox/README.md) restores a real backup into a throwaway Baserow with no route to the live stack and checks every row, link and file. Results of the first run: [docs/RESTORE-TEST.md](docs/RESTORE-TEST.md).

---

## 🐳 Running with Docker

```bash
docker compose up --build -d
```

Or use the scripts, which check `.env` first:

| Task | PowerShell | Bash |
| :--- | :--- | :--- |
| Build images (optionally export `.tar`) | `.\scripts\Pack-Docker.ps1 [-Tag v1.0.0] [-ExportTar]` | `./scripts/Pack-Docker.sh [v1.0.0] [--export-tar]` |
| Start the stack | `.\scripts\Run-Docker.ps1` | `./scripts/Run-Docker.sh` |
| Stop the stack | `.\scripts\Run-Docker.ps1 -Down` | `./scripts/Run-Docker.sh down` |

Then open the UI at <http://localhost:3000>. The API is on <http://localhost:5000> and MCP on <http://localhost:8001/mcp>.

---

## 💻 Local Development & Testing

Run the backend (with MCP) and the Vite dev server together:

```bash
./scripts/dev.sh                 # WSL: backend + frontend in a tmux session (also: backend, frontend, attach, stop, status)
.\scripts\Run-Dev.ps1            # Windows: starts the same through WSL
```

Tests need no Baserow and no network; Baserow is faked.

```bash
cd backend && pip install -r requirements.txt && python -m pytest -q
cd frontend && npm ci && npm test
.\scripts\Run-Tests.ps1          # both, with a coverage report
```

GitHub Actions runs both suites on every push and pull request ([`.github/workflows/tests.yml`](.github/workflows/tests.yml)). Contributor rules are in [AGENTS.md](AGENTS.md).

---

## 📁 Project Structure

```
.
├── .env.example                 # Environment template
├── docker-compose.yml           # backend + frontend
├── backend/
│   ├── run.py                   # Entrypoint: Flask API, MCP (HTTP or stdio)
│   ├── app/
│   │   ├── main.py              # Flask app and REST routes
│   │   ├── auth.py, auth_store.py   # Pocket ID sign-in, roles, sessions, agent tokens
│   │   ├── mcp_server.py        # MCP tools, resources and prompts
│   │   ├── mcp_write_guard.py   # dry_run, audit log and revert for writes
│   │   ├── baserow_client.py    # Baserow API client and BOM logic
│   │   ├── baserow_init.py      # Table discovery, schema check and seeding
│   │   ├── backup_manager.py    # Baserow snapshots and restore
│   │   ├── item_search.py       # Item matching and ranking (mirrors explorer/search.js)
│   │   ├── qi_rules.py          # QI-001 lifecycle states, dispositions, AML statuses
│   │   ├── revision_assessment.py   # New-revision questionnaire and record
│   │   ├── migrate_qi001.py     # One-off QI-001 migration (dry run by default)
│   │   ├── tbd.py, old_rev.py   # TBD price/manufacturer and Old rev markers
│   │   ├── production_requirements.py, migrate_production.py  # Production targets and requirements
│   │   ├── wi_export.py         # Work instruction .docx export
│   │   └── inventory_report.py  # Build-quantity inventory report (XLSX)
│   └── tests/                   # pytest suite (with a fake Baserow)
├── frontend/
│   ├── *.html                   # Pages: BOM explorer, settings, relation map, manufacturers
│   ├── src/                     # Page scripts, API client, shared helpers
│   │   ├── main.js              # BOM explorer start-up: wires the modules below
│   │   ├── explorer/            # Explorer modules: tree, item page, dialogs, WI editor, search, TBD, production requirements
│   │   └── phone/               # Phone layout: list, drawer, gallery, step cards, QR scan
│   └── tests/                   # vitest suite
├── scripts/                     # Init, Docker, dev and test runners (PowerShell + Bash)
│   └── restore-sandbox/         # Isolated restore test for a real backup
├── docs/                        # Runbooks: auth checklist, restore test
├── VISION.md, AGENTS.md, TASKS.md
└── README.md
```
