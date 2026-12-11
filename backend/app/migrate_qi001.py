"""
QI-001 Rev.A migration helper for the ERA BOM database.

DEFAULTS TO A DRY RUN: it reads the live BOM and writes a JSON report of the proposed
lifecycle/disposition mapping. Nothing is written until --apply --confirm-apply is passed,
and --apply creates a safety backup first.

Usage:
    python -m app.migrate_qi001 --report backups/qi001-migration-report.json
    python -m app.migrate_qi001 --apply --confirm-apply

The dry-run report is meant to be reviewed item by item before the apply step.
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime
from collections import Counter

import requests
from dotenv import load_dotenv

from app.qi_rules import (
    DISPOSITION_OPTIONS,
    LIFECYCLE_STATES,
    STATE_DEVELOPMENT,
    STATE_EOL,
    STATE_OBSOLETE,
    STATE_RELEASED,
    STATE_SUPERSEDED,
    AML_APPROVED,
    AML_STATUSES,
    AML_TO_REVIEW,
    canonical_state,
    one_approved_per_revision,
    is_valid_revision,
    revision_sort_key,
)

DEFAULT_STATE_COLORS = {
    "Development": "hsl(210, 75%, 50%)",
    "Released": "hsl(130, 65%, 40%)",
    "Superseded": "hsl(38, 95%, 50%)",
    "EOL": "hsl(25, 75%, 45%)",
    "Obsolete": "hsl(0, 0%, 55%)",
}
DISPOSITION_COLORS = {
    "Use up": "light-green",
    "Rework": "light-blue",
    "Scrap": "light-red",
    "Return to supplier": "light-orange",
    "Hold": "light-gray",
}


def _load_env():
    here = os.path.dirname(os.path.abspath(__file__))
    for path in (
        os.path.join(os.path.dirname(here), ".env"),
        "/opt/stacks/era/.env",
    ):
        if os.path.exists(path):
            load_dotenv(path)


def _api() -> str:
    return os.getenv("BASEROW_API_URL", "http://localhost:7070").rstrip("/")


def _get_jwt(api_url: str) -> str:
    email = os.getenv("BASEROW_ADMIN_EMAIL", "")
    password = os.getenv("BASEROW_ADMIN_PASSWORD", "")
    if not email or not password:
        raise RuntimeError("BASEROW_ADMIN_EMAIL and BASEROW_ADMIN_PASSWORD are required.")
    last = None
    for key in ("email", "username"):
        for _ in range(3):
            try:
                resp = requests.post(
                    f"{api_url}/api/user/token-auth/",
                    json={key: email, "password": password},
                    timeout=15,
                )
                if resp.status_code == 200:
                    return resp.json()["token"]
                last = f"{resp.status_code}: {resp.text[:200]}"
                if resp.status_code not in (429, 502, 503, 504):
                    break
            except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
                last = str(e)
            time.sleep(1)
    raise RuntimeError(f"Could not authenticate to Baserow: {last}")


def _database_id(api_url: str, headers: dict) -> str:
    configured = os.getenv("BASEROW_DATABASE_ID", "").strip()
    if configured:
        return configured
    apps = requests.get(f"{api_url}/api/applications/", headers=headers, timeout=15).json()
    for app in apps:
        if app.get("type") == "database":
            tables = requests.get(
                f"{api_url}/api/database/tables/database/{app['id']}/",
                headers=headers,
                timeout=15,
            ).json()
            if any(t.get("name") == "BOM" for t in tables):
                return str(app["id"])
    raise RuntimeError("Could not locate the Baserow database containing the BOM table.")


def _table_id(api_url: str, headers: dict, db_id: str, env_var: str, name: str) -> str:
    configured = os.getenv(env_var, "").strip()
    if configured:
        return configured
    tables = requests.get(
        f"{api_url}/api/database/tables/database/{db_id}/", headers=headers, timeout=15
    ).json()
    for table in tables:
        if table.get("name") == name:
            return str(table["id"])
    raise RuntimeError(f"Table '{name}' was not found; set {env_var} explicitly.")


def _all_rows(api_url: str, headers: dict, table_id: str) -> list:
    rows, url = [], f"{api_url}/api/database/rows/table/{table_id}/?user_field_names=true&size=200"
    while url:
        resp = requests.get(url, headers=headers, timeout=30)
        resp.raise_for_status()
        payload = resp.json()
        rows.extend(payload.get("results", []))
        url = payload.get("next")
    return rows


def _fields(api_url: str, headers: dict, table_id: str) -> list:
    resp = requests.get(f"{api_url}/api/database/fields/table/{table_id}/", headers=headers, timeout=20)
    resp.raise_for_status()
    return resp.json()


def _state_name(row: dict) -> str:
    raw = row.get("State")
    if isinstance(raw, list) and raw:
        raw = raw[0]
    if isinstance(raw, dict):
        return str(raw.get("value") or "")
    return str(raw or "")


def _disposition_name(row: dict) -> str:
    raw = row.get("Disposition")
    if isinstance(raw, list) and raw:
        raw = raw[0]
    if isinstance(raw, dict):
        return str(raw.get("value") or "")
    return str(raw or "")


# Legacy state values (pre QI-001) by meaning. "Engineerig Use" is the live misspelling.
LEGACY_IN_USE = ("Production Use", "Engineerig Use", "Engineering Use")
LEGACY_DISPOSITION = {
    "Finish Stock (Use Up)": "Use up",
    "Do Not Use (Discard)": "Scrap",
}
LEGACY_UNKNOWN = ("Unknown", "")
TOP_PRODUCT_PREFIX = "80-"


OBSOLETE_LIST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "qi001_obsolete.json")


def _load_obsolete(path: str = OBSOLETE_LIST) -> dict:
    """PN -> reason, from qi001_obsolete.json (owner's knock-out list)."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    reason = data.get("reason") or "owner's obsolete list"
    return {str(pn).strip(): reason for pn in data.get("part_numbers") or []}


DECISIONS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "qi001_decisions.json")


def _load_decisions(path: str = DECISIONS_FILE) -> dict:
    """Owner decisions from the dry run review: {"items": {"PN Rev.X": {...}}, "remove_bom_edges": [...]}."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {"items": {}, "remove_bom_edges": []}
    return {"items": data.get("items") or {}, "remove_bom_edges": data.get("remove_bom_edges") or []}


def _apply_decisions(report: list, decisions: dict) -> list:
    """Owner decisions override the Annex C.1 rules and the obsolete list. Returns unmatched keys."""
    items = (decisions or {}).get("items") or {}
    seen = set()
    for entry in report:
        key = f"{entry['pn']} Rev.{entry['rev']}" if entry.get("rev") else entry["pn"]
        decision = items.get(key)
        if not decision or (decision.get("id") is not None and decision["id"] != entry["id"]):
            continue
        seen.add(key)
        state = decision.get("state") or entry["proposed_state"]
        disposition = decision.get("disposition") or ""
        entry.update(
            proposed_state=state,
            proposed_disposition=disposition,
            rule="owner-decision",
            reason=f"owner decision: {decision.get('why') or 'review'}",
            needs_review=False,
            review_list=None,
            changes=state != entry["current_state"]
            or (disposition or "") != (entry.get("current_disposition") or ""),
        )
    return sorted(set(items) - seen)


def _link_ids(value) -> list:
    if not isinstance(value, list):
        return []
    return [v.get("id") if isinstance(v, dict) else v for v in value if v is not None]


def _label(row: dict) -> str:
    if not row:
        return ""
    pn = row.get("Part Number") or ""
    rev = row.get("Revision") or ""
    return f"{pn} Rev.{rev}" if rev else str(pn)


def _last_modified(row: dict, last_modified_field: str = None):
    """The row's last-modified time, from a 'last_modified' field when the BOM table has one."""
    if last_modified_field and row.get(last_modified_field):
        return row.get(last_modified_field)
    return row.get("updated_on") or row.get("Last modified") or None


def _where_used(rows: list, edges: list) -> dict:
    """item id -> {"parents": [ids], "top": [ids]}. Top = ancestors that have no parent."""
    parents = {}
    for edge in edges or []:
        pid = (_link_ids(edge.get("Item")) or [None])[0]
        cid = (_link_ids(edge.get("Contains")) or [None])[0]
        if pid and cid:
            parents.setdefault(cid, set()).add(pid)

    def tops(item_id):
        out, seen, stack = set(), set(), list(parents.get(item_id, ()))
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            up = parents.get(cur)
            if up:
                stack.extend(up)
            else:
                out.add(cur)
        return out

    return {
        row["id"]: {"parents": sorted(parents.get(row["id"], ())), "top": sorted(tops(row["id"]))}
        for row in rows if row.get("id") is not None
    }


def _wi_references(instructions: list) -> dict:
    """item id -> [step ids] for every WI step that uses the item (not as its own Parent Item)."""
    refs = {}
    for step in instructions or []:
        owner = set(_link_ids(step.get("Parent Item")))
        used = set()
        raw_toll = step.get("Toll Map")
        try:
            toll = json.loads(raw_toll) if isinstance(raw_toll, str) and raw_toll.strip() else (raw_toll or [])
        except (TypeError, ValueError):
            toll = []
        for entry in toll if isinstance(toll, list) else []:
            if isinstance(entry, dict):
                used.add(entry.get("item_id") or entry.get("id"))
        try:
            tools = json.loads(step.get("Tool Map") or "[]")
        except (TypeError, ValueError):
            tools = []
        for entry in tools if isinstance(tools, list) else []:
            if isinstance(entry, dict):
                used.add(entry.get("id"))
        for field in ("Child Item", "Action Receiving Item", "Tool"):
            used.update(_link_ids(step.get(field)))
        for item_id in used - owner - {None}:
            try:
                item_id = int(item_id)
            except (TypeError, ValueError):
                continue
            refs.setdefault(item_id, []).append(step.get("id"))
    return refs


def _propose_states(rows: list, edges: list = None, instructions: list = None,
                    last_modified_field: str = None, obsolete: dict = None) -> list:
    """
    QI-001 Annex C.1, applied per item revision (Claude/Slava, 2026-11-19; D-10 open, so no
    item becomes Released):

    1. A newer revision of the same PN exists -> Superseded. Disposition: Finish Stock (Use Up)
       -> Use up; Do Not Use (Discard) -> Scrap; any other legacy value -> Hold, for review.
    2. Latest revision + legacy EOL -> EOL, disposition Use up, for review.
    3. Latest revision + legacy Unknown -> keep the legacy value, for review with where-used.
    4. Latest revision + Production Use / Engineerig Use -> Development.
    5. Conflicts (reported by _conflicts): Superseded revisions still used by a BOM edge or WI step.

    Rows already in a QI-001 state are kept. Latest revisions with a disposition-only legacy
    value (Finish Stock / Do Not Use) are not covered by Annex C.1: kept and listed for review.

    Owner's additions (Slava, 2026-12-09):
    - every revision of a PN on the obsolete list (qi001_obsolete.json) -> Obsolete, first;
    - a latest-revision Unknown item that a current assembly uses -> Development (it is in use);
      only unused Unknown items stay on the review list.
    """
    obsolete = obsolete if obsolete is not None else {}
    by_id = {r.get("id"): r for r in rows}
    by_pn = {}
    for row in rows:
        by_pn.setdefault(row.get("Part Number"), []).append(row)
    usage = _where_used(rows, edges or [])
    wi_refs = _wi_references(instructions or [])

    report = []
    for row in rows:
        current = _state_name(row)
        existing_disp = _disposition_name(row)
        pn = row.get("Part Number") or ""
        rev = str(row.get("Revision") or "")
        newer = [
            other for other in (by_pn.get(pn) or [])
            if other is not row
            and revision_sort_key(str(other.get("Revision") or "")) > revision_sort_key(rev)
        ]
        proposed, disposition, rule, reason, review = current, existing_disp, "", "", False
        review_list = None

        if pn in obsolete:
            proposed, disposition, rule = STATE_OBSOLETE, "", "owner-obsolete"
            reason = f"obsolete list: {obsolete[pn]}"
        elif current in (STATE_SUPERSEDED, STATE_OBSOLETE):
            rule, reason = "kept", "already a QI-001 state"
            if current == STATE_SUPERSEDED and not existing_disp:
                disposition, review, review_list = "Hold", True, "superseded_hold"
                reason += "; disposition missing -> Hold"
            if current == STATE_OBSOLETE:
                disposition = ""
        elif newer:
            proposed, rule = STATE_SUPERSEDED, "C.1-1"
            newest = max(newer, key=lambda r: revision_sort_key(str(r.get("Revision") or "")))
            reason = f"newer revision exists ({_label(newest)})"
            if current in LEGACY_DISPOSITION:
                disposition = LEGACY_DISPOSITION[current]
                reason += f"; legacy '{current}' -> {disposition}"
            elif existing_disp:
                reason += "; existing disposition kept"
            else:
                disposition, review, review_list = "Hold", True, "superseded_hold"
                reason += f"; legacy '{current or '(empty)'}' gives no disposition -> Hold, review"
        elif current == STATE_EOL:
            proposed, rule = STATE_EOL, "C.1-2"
            disposition = existing_disp or "Use up"
            reason, review, review_list = "latest revision, legacy EOL -> EOL, Use up", True, "eol"
        elif current in LEGACY_UNKNOWN:
            proposed, disposition, rule = current, "", "C.1-3"
            reason, review, review_list = "latest revision, Unknown kept; classify by review", True, "unknown"
        elif current in LEGACY_IN_USE:
            proposed, disposition, rule = STATE_DEVELOPMENT, "", "C.1-4"
            reason = f"latest revision, legacy '{current}' -> Development"
        elif current in (STATE_DEVELOPMENT, STATE_RELEASED):
            rule, reason, disposition = "kept", "already a QI-001 state", ""
        elif current in LEGACY_DISPOSITION:
            rule = "not-covered"
            reason = f"latest revision with legacy '{current}' (no newer revision): not covered by Annex C.1, kept"
            disposition, review, review_list = "", True, "not_covered"
        else:
            rule, reason = "not-covered", f"unrecognised state '{current}', kept"
            disposition, review, review_list = "", True, "not_covered"

        if pn == "50-00024" and rev.upper() == "D":
            review = True
            reason += "; current controller board called out in D-08"
        if not str(row.get("Item description") or "").strip():
            review = True
            reason += "; empty description"

        use = usage.get(row.get("id"), {"parents": [], "top": []})
        entry = {
            "id": row.get("id"),
            "pn": pn,
            "rev": rev,
            "description": str(row.get("Item description") or "").strip(),
            "current_state": current,
            "current_disposition": existing_disp,
            "proposed_state": proposed,
            "proposed_disposition": disposition,
            "rule": rule,
            "reason": reason,
            "needs_review": review,
            "review_list": review_list,
            "changes": proposed != current or (disposition or "") != (existing_disp or ""),
        }
        if review_list == "unknown":
            entry["where_used"] = {
                "parents": [_label(by_id.get(i)) or str(i) for i in use["parents"]],
                "top_products": [_label(by_id.get(i)) or str(i) for i in use["top"]],
                "in_80_products": any(
                    str((by_id.get(i) or {}).get("Part Number") or "").startswith(TOP_PRODUCT_PREFIX)
                    for i in use["top"]
                ),
                "wi_steps": len(wi_refs.get(row.get("id"), [])),
            }
            entry["last_modified"] = _last_modified(row, last_modified_field)
        report.append(entry)

    # Unknown items used by a current assembly are in use -> Development. Repeat until stable,
    # because an Unknown sub-assembly that becomes current makes its Unknown children current too.
    inactive = (STATE_SUPERSEDED, STATE_OBSOLETE)
    state_of = {e["id"]: e["proposed_state"] for e in report}
    changed = True
    while changed:
        changed = False
        for entry in report:
            if entry.get("review_list") != "unknown":
                continue
            current_parents = [
                p for p in usage.get(entry["id"], {}).get("parents", [])
                if state_of.get(p) not in inactive and state_of.get(p) not in LEGACY_UNKNOWN
            ]
            if current_parents:
                flags = entry["reason"].split(";", 1)[1] if ";" in entry["reason"] else ""
                entry.update(
                    proposed_state=STATE_DEVELOPMENT, rule="C.1-3+in-use", review_list=None,
                    needs_review=bool(flags),
                    reason=f"latest revision, Unknown but used by {_label(by_id.get(current_parents[0]))}"
                           f"{' and others' if len(current_parents) > 1 else ''} -> Development"
                           + (f";{flags}" if flags else ""),
                    changes=True,
                )
                state_of[entry["id"]] = STATE_DEVELOPMENT
                changed = True
    return report


class _StepSource:
    """Lets mcp_server._plan_wi_repoint read WI steps from an in-memory list."""
    table_instructions = "steps"

    def __init__(self, steps):
        self._steps = steps

    def _get_all_rows(self, _table):
        return self._steps


def _conflicts(report: list, rows: list, edges: list, instructions: list) -> list:
    """
    Annex C.1 rule 5: revisions proposed Superseded that a BOM edge or WI step still uses.

    A reference from a parent that stays current is an honest leftover (the revision was bumped,
    the BOM line or WI step was not). The apply step re-points it to the newest revision of the
    same PN, as create_item_revision does, unless the parent already lists that revision (then it
    is left for review: deleting the old line is a decision). References from a parent that is
    itself Superseded or Obsolete are history and stay as they are.
    """
    from app.mcp_server import _plan_wi_repoint

    by_id = {r.get("id"): r for r in rows}
    proposed = {r["id"]: r["proposed_state"] for r in report}
    inactive = (STATE_SUPERSEDED, STATE_OBSOLETE)
    by_pn = {}
    for row in rows:
        by_pn.setdefault(row.get("Part Number"), []).append(row)
    children_of = {}
    for edge in edges or []:
        pid = (_link_ids(edge.get("Item")) or [None])[0]
        cid = (_link_ids(edge.get("Contains")) or [None])[0]
        if pid and cid:
            children_of.setdefault(pid, set()).add(cid)
    desc = lambda i: str((by_id.get(i) or {}).get("Item description") or "").strip().replace("\n", " ")
    source = _StepSource(instructions or [])

    out = []
    for item_id in sorted(i for i, st in proposed.items() if st in inactive):
        row = by_id.get(item_id) or {}
        newest = max(by_pn.get(row.get("Part Number")) or [row],
                     key=lambda r: revision_sort_key(str(r.get("Revision") or "")))
        target = newest.get("id") if newest.get("id") != item_id else None
        if proposed.get(target) in inactive:
            target = None   # Obsolete PN: there is nothing current to move to
        refs = []
        for edge in edges or []:
            if item_id not in _link_ids(edge.get("Contains")):
                continue
            pid = (_link_ids(edge.get("Item")) or [None])[0]
            current = proposed.get(pid) not in inactive
            duplicate = target in children_of.get(pid, set())
            refs.append({
                "kind": "BOM edge", "ref_id": edge.get("id"),
                "parent_id": pid, "parent": _label(by_id.get(pid)) or str(pid), "parent_description": desc(pid),
                "parent_state": proposed.get(pid, ""),
                "action": ("history, kept" if not current else
                           "review: no current revision to move to" if not target else
                           "review: parent already lists the newest revision" if duplicate else
                           "re-point to newest revision"),
                "_patch": {"Contains": [target]} if current and target and not duplicate else None,
            })
        for plan in _plan_wi_repoint(source, item_id, target if target else item_id):
            step = next((s for s in instructions or [] if s.get("id") == plan["step_id"]), {})
            pid = (_link_ids(step.get("Parent Item")) or [None])[0]
            current = proposed.get(pid) not in inactive
            refs.append({
                "kind": "WI step", "ref_id": plan["step_id"],
                "parent_id": pid, "parent": _label(by_id.get(pid)) or str(pid), "parent_description": desc(pid),
                "parent_state": proposed.get(pid, ""),
                "fields": plan["fields"],
                "action": ("history, kept" if not current else
                           "re-point to newest revision" if target else "review: no current revision to move to"),
                "_patch": plan["_patch"] if current and target else None,
            })
        if any(r["action"] != "history, kept" for r in refs):
            out.append({
                "id": item_id,
                "item": _label(row),
                "state": proposed.get(item_id),
                "description": desc(item_id),
                "newest_revision": _label(newest) if target else "",
                "newest_revision_id": target,
                "references": refs,
                "auto_fixed": sum(1 for r in refs if r["_patch"]),
                "needs_review": any(r["action"].startswith("review") for r in refs),
            })
    return out


def _apply_conflict_repoints(api_url, headers, edge_table, step_table, conflicts):
    done = 0
    for conflict in conflicts:
        for ref in conflict["references"]:
            if not ref.get("_patch"):
                continue
            table = edge_table if ref["kind"] == "BOM edge" else step_table
            requests.patch(
                f"{api_url}/api/database/rows/table/{table}/{ref['ref_id']}/?user_field_names=true",
                headers=headers, json=ref["_patch"], timeout=15,
            ).raise_for_status()
            done += 1
    return done


def _review_lists(report: list, approved: list, conflicts: list) -> dict:
    pick = lambda name: [r for r in report if r.get("review_list") == name]
    return {
        "superseded_hold": pick("superseded_hold"),
        "eol": pick("eol"),
        "unknown": pick("unknown"),
        "obsolete": [r for r in report if r.get("rule") == "owner-obsolete"],
        "owner_decisions": [r for r in report if r.get("rule") == "owner-decision"],
        "not_covered": pick("not_covered"),
        "aml_to_review": [p for p in approved if p.get("status") == AML_TO_REVIEW],
        "missing_manufacturer": [p for p in approved if p.get("status") == AML_MISSING],
        "conflicts": conflicts,
    }


def _summary(report: list) -> list:
    counts = Counter((r["current_state"], r["proposed_state"]) for r in report)
    return [
        {"from": old, "to": new, "count": count}
        for (old, new), count in counts.most_common()
    ]


def _ensure_states(api_url, headers, states_id, apply):
    rows = _all_rows(api_url, headers, states_id)
    existing = {str(r.get("Name") or "") for r in rows}
    to_add = [name for name in LIFECYCLE_STATES if name not in existing]
    if apply:
        for name in to_add:
            requests.post(
                f"{api_url}/api/database/rows/table/{states_id}/?user_field_names=true",
                headers=headers,
                json={"Name": name, "Color": DEFAULT_STATE_COLORS.get(name, "hsl(0, 0%, 60%)")},
                timeout=15,
            ).raise_for_status()
    return to_add


def _ensure_fields(api_url, headers, bom_id, apply):
    fields = _fields(api_url, headers, bom_id)
    by_name = {f.get("name"): f for f in fields}
    wanted = [
        {
            "name": "Disposition",
            "type": "single_select",
            "select_options": [
                {"value": value, "color": DISPOSITION_COLORS.get(value)} for value in DISPOSITION_OPTIONS
            ],
        },
        {"name": "Change reference", "type": "text"},
        {"name": "Released by", "type": "text"},
        {"name": "Released date", "type": "date"},
        {"name": "Software version", "type": "text"},
        {"name": "Serialized", "type": "boolean"},
        {"name": "Patient contacting", "type": "boolean"},
        {"name": "Revision Assessment", "type": "long_text"},
        {"name": "Critical component", "type": "boolean"},
        {"name": "Critical component list item no.", "type": "text"},
    ]
    added = []
    for spec in wanted:
        if spec["name"] in by_name:
            continue
        added.append(spec["name"])
        if apply:
            requests.post(
                f"{api_url}/api/database/fields/table/{bom_id}/",
                headers=headers,
                json=spec,
                timeout=20,
            ).raise_for_status()
    return added


def _ensure_approved_table(api_url, headers, db_id, apply):
    """Create the Approved Manufacturers table and fields when absent. Returns (table_id, actions)."""
    actions = []
    tables = requests.get(
        f"{api_url}/api/database/tables/database/{db_id}/", headers=headers, timeout=15
    ).json()
    table = next((t for t in tables if t.get("name") == "Approved Manufacturers"), None)
    if table is None:
        actions.append("create table Approved Manufacturers")
        if not apply:
            return None, actions
        resp = requests.post(
            f"{api_url}/api/database/tables/database/{db_id}/",
            headers=headers,
            json={"name": "Approved Manufacturers"},
            timeout=20,
        )
        resp.raise_for_status()
        table = resp.json()

    table_id = str(table["id"])
    field_rows = _fields(api_url, headers, table_id)
    fields = {f.get("name") for f in field_rows}
    status_field = next((f for f in field_rows if f.get("name") == "Status"), None)
    if status_field is not None:
        have = {str(o.get("value") or "") for o in status_field.get("select_options") or []}
        missing = [v for v in AML_STATUSES if v not in have]
        if missing:
            actions.append(f"add Status option(s) {missing}")
            if apply:
                options = [
                    {k: o[k] for k in ("id", "value", "color") if k in o}
                    for o in status_field.get("select_options") or []
                ] + [{"value": v, "color": "light-gray"} for v in missing]
                requests.patch(
                    f"{api_url}/api/database/fields/{status_field['id']}/",
                    headers=headers,
                    json={"select_options": options},
                    timeout=20,
                ).raise_for_status()
    wanted = [
        {"name": "Item", "type": "link_row", "link_row_table_id": int(os.getenv("BASEROW_TABLE_BOM", "508"))},
        {"name": "Manufacturer", "type": "link_row", "link_row_table_id": int(os.getenv("BASEROW_TABLE_MANUFACTURERS", "683"))},
        {"name": "MPN", "type": "text"},
        {"name": "Suppliers", "type": "link_row", "link_row_table_id": int(os.getenv("BASEROW_TABLE_SUPPLIERS", "682"))},
        {"name": "Status", "type": "single_select",
         "select_options": [{"value": s, "color": "light-gray"} for s in AML_STATUSES]},
        {"name": "Evaluation reference", "type": "text"},
        {"name": "Source URL", "type": "url"},
    ]
    for spec in wanted:
        if spec["name"] in fields:
            continue
        actions.append(f"add field {spec['name']}")
        if apply:
            requests.post(
                f"{api_url}/api/database/fields/table/{table_id}/",
                headers=headers,
                json=spec,
                timeout=20,
            ).raise_for_status()
    return table_id, actions


TBD_MANUFACTURER_NAMES = ("tbd", "unknown", "n/a", "?")
AML_MISSING = "missing manufacturer"   # report-only marker, never written


def _propose_approved_manufacturers(bom_rows, manufacturers, existing, one_approved=True):
    """
    Approved Manufacturers rows from the legacy Manufacturer / External Part Number / Source URL
    fields (Claude, 2026-11-19, Q5 and D-07):
    - no manufacturer on the item, or the placeholder "TBD" manufacturer (ID 123): NOT imported
      (Slava, 2026-12-09). Listed as missing manufacturer for the BOM problems finder; the
      legacy fields stay on the item, so nothing is lost;
    - more than one manufacturer while only one Approved MPN per revision is allowed -> every
      row of that item "To review" (a second source is a new PN);
    - otherwise "Approved".
    """
    suppliers_by_mfg, mfg_names = {}, {}
    for mfg in manufacturers:
        links = mfg.get("Suppliers") or []
        suppliers_by_mfg[mfg["id"]] = [v.get("id") if isinstance(v, dict) else v for v in links]
        mfg_names[mfg["id"]] = str(mfg.get("Name") or "")

    existing_keys = set()
    for row in existing:
        item_id = (_link_ids(row.get("Item")) or [None])[0]
        mfg_id = (_link_ids(row.get("Manufacturer")) or [None])[0]
        existing_keys.add((item_id, mfg_id, str(row.get("MPN") or "").strip().lower()))

    def is_tbd(mfg_id, name):
        text = str(name or "").strip().lower()
        # Same test as the problems finder's missing_manufacturer rule: any name starting "TBD".
        return mfg_id == 123 or text in TBD_MANUFACTURER_NAMES or text.startswith("tbd")

    proposals = []
    for item in bom_rows:
        mfg_links = item.get("Manufacturer") or []
        mpn = str(item.get("External Part Number") or "").strip()
        source = str(item.get("Source URL") or "").strip()
        if not (mfg_links or mpn or source):
            continue
        base = {
            "item_id": item.get("id"),
            "pn": item.get("Part Number"),
            "rev": item.get("Revision"),
            "description": str(item.get("Item description") or "").strip(),
            "mpn": mpn,
            "evaluation_reference": "",
            "source_url": source,
        }
        if not mfg_links:
            proposals.append({
                **base, "manufacturer_id": None, "manufacturer": "", "supplier_ids": [],
                "status": AML_MISSING, "needs_review": True,
                "reason": "MPN/source but no manufacturer on the item",
            })
            continue
        several = one_approved and len(mfg_links) > 1
        for link in mfg_links:
            mfg_id = link.get("id") if isinstance(link, dict) else link
            mfg_name = (link.get("value") if isinstance(link, dict) else "") or mfg_names.get(mfg_id, "")
            if (item.get("id"), mfg_id, mpn.lower()) in existing_keys:
                continue
            if is_tbd(mfg_id, mfg_name):
                status, reason = AML_MISSING, "placeholder manufacturer (TBD)"
            elif several:
                status = AML_TO_REVIEW
                reason = f"{len(mfg_links)} manufacturers on one revision; D-07 allows one Approved MPN"
            else:
                status, reason = AML_APPROVED, "from the legacy Manufacturer / External Part Number / Source URL fields"
            proposals.append({
                **base, "manufacturer_id": mfg_id, "manufacturer": mfg_name or str(mfg_id),
                "supplier_ids": suppliers_by_mfg.get(mfg_id, []),
                "status": status, "needs_review": status != AML_APPROVED, "reason": reason,
            })
    return proposals


def _apply_approved_manufacturers(api_url, headers, table_id, proposals):
    created = 0
    for p in proposals:
        if p["status"] == AML_MISSING:
            continue
        name = " / ".join(x for x in (f"{p['pn']} Rev.{p['rev']}", p.get("manufacturer") or "", p["mpn"]) if x)
        payload = {
            "Name": name,
            "Item": [p["item_id"]],
            "Manufacturer": [p["manufacturer_id"]] if p.get("manufacturer_id") is not None else [],
            "MPN": p["mpn"],
            "Suppliers": p.get("supplier_ids") or [],
            "Status": p["status"],
            "Evaluation reference": p.get("evaluation_reference") or "",
            "Source URL": p.get("source_url") or "",
        }
        requests.post(
            f"{api_url}/api/database/rows/table/{table_id}/?user_field_names=true",
            headers=headers,
            json=payload,
            timeout=15,
        ).raise_for_status()
        created += 1
    return created


def _select_option_id(field: dict, value: str):
    for option in field.get("select_options") or []:
        if str(option.get("value", "")).strip().lower() == value.strip().lower():
            return option.get("id", option.get("value"))
    return value


def _apply_report(api_url, headers, bom_id, states_id, report):
    states = {str(r.get("Name") or ""): r.get("id") for r in _all_rows(api_url, headers, states_id)}
    fields = {f.get("name"): f for f in _fields(api_url, headers, bom_id)}
    disp_field = fields.get("Disposition") or {}
    changed = 0
    for item in report:
        if not item.get("changes"):
            continue
        row_id = item["id"]
        proposed = item["proposed_state"]
        state_id = states.get(proposed)
        if state_id is None:
            raise RuntimeError(f"State '{proposed}' is missing from the States table after ensure.")
        payload = {"State": [state_id]}
        if item["proposed_disposition"]:
            payload["Disposition"] = _select_option_id(disp_field, item["proposed_disposition"])
        else:
            payload["Disposition"] = None
        requests.patch(
            f"{api_url}/api/database/rows/table/{bom_id}/{row_id}/?user_field_names=true",
            headers=headers,
            json=payload,
            timeout=15,
        ).raise_for_status()
        changed += 1
    return changed


def main(argv=None):
    parser = argparse.ArgumentParser(description="QI-001 lifecycle/disposition migration (dry run by default).")
    parser.add_argument("--apply", action="store_true", help="apply the proposed changes (requires --confirm-apply)")
    parser.add_argument("--confirm-apply", action="store_true", help="second confirmation for --apply")
    parser.add_argument("--report", default=os.path.join("backups", "qi001-migration-report.json"))
    args = parser.parse_args(argv)

    _load_env()
    api_url = _api()
    jwt = _get_jwt(api_url)
    headers = {"Authorization": f"JWT {jwt}", "Content-Type": "application/json"}
    db_id = _database_id(api_url, headers)
    bom_id = _table_id(api_url, headers, db_id, "BASEROW_TABLE_BOM", "BOM")
    states_id = _table_id(api_url, headers, db_id, "BASEROW_TABLE_ITEM_STATES", "States")

    if args.apply and not args.confirm_apply:
        print("Refusing to apply without --confirm-apply.", file=sys.stderr)
        return 2

    print(f"QI-001 migration {'APPLY' if args.apply else 'DRY RUN'} against {api_url}")
    if args.apply:
        from app import backup_manager
        backup = backup_manager.create_backup(
            api_url=api_url,
            token=os.getenv("BASEROW_TOKEN", ""),
            admin_email=os.getenv("BASEROW_ADMIN_EMAIL", ""),
            admin_password=os.getenv("BASEROW_ADMIN_PASSWORD", ""),
            backup_type="safety_pre_qi001",
            custom_note="QI-001 lifecycle/disposition migration",
        )
        print(f"Safety backup: {backup.get('backup_id') or backup.get('id') or backup}")

    added_states = _ensure_states(api_url, headers, states_id, args.apply)
    added_fields = _ensure_fields(api_url, headers, bom_id, args.apply)
    print(f"State rows to add: {added_states or 'none'}")
    print(f"BOM fields to add: {added_fields or 'none'}")

    approved_table_id, approved_actions = _ensure_approved_table(api_url, headers, db_id, args.apply)
    print(f"Approved Manufacturers schema actions: {approved_actions or 'none'}")

    rows = _all_rows(api_url, headers, bom_id)
    edges = _all_rows(api_url, headers, os.getenv("BASEROW_TABLE_ASSEMBLY", "701"))
    instructions = _all_rows(api_url, headers, os.getenv("BASEROW_TABLE_INSTRUCTIONS", "5770"))
    last_modified_field = next(
        (f.get("name") for f in _fields(api_url, headers, bom_id) if f.get("type") == "last_modified"), None
    )
    manufacturers_id = _table_id(api_url, headers, db_id, "BASEROW_TABLE_MANUFACTURERS", "Manufacturers")
    manufacturers = _all_rows(api_url, headers, manufacturers_id)
    existing_approved = _all_rows(api_url, headers, approved_table_id) if approved_table_id else []
    approved_proposals = _propose_approved_manufacturers(
        rows, manufacturers, existing_approved, one_approved=one_approved_per_revision()
    )
    report = _propose_states(rows, edges, instructions, last_modified_field, obsolete=_load_obsolete())
    decisions = _load_decisions()
    unmatched = _apply_decisions(report, decisions)
    if unmatched:
        print(f"WARNING: owner decisions that match no item: {unmatched}")
    edge_ids = {e.get("id") for e in edges}
    removals = [r for r in decisions["remove_bom_edges"] if r.get("edge_id") in edge_ids]
    removed_ids = {r["edge_id"] for r in removals}
    conflicts = _conflicts(report, rows, [e for e in edges if e.get("id") not in removed_ids], instructions)
    review_lists = _review_lists(report, approved_proposals, conflicts)
    summary = _summary(report)
    needs_review = [r for r in report if r["needs_review"]]

    os.makedirs(os.path.dirname(os.path.abspath(args.report)), exist_ok=True)
    with open(args.report, "w", encoding="utf-8") as f:
        json.dump({
            "generated": datetime.now().isoformat(timespec="seconds"),
            "apply": bool(args.apply),
            "total": len(report),
            "needs_review": len(needs_review),
            "mapping": "QI-001 Annex C.1 (2026-11-19); no item becomes Released (D-10 open)",
            "summary": summary,
            "rows_to_change": sum(1 for r in report if r.get("changes")),
            "last_modified_source": last_modified_field or "none (the BOM table has no last-modified field)",
            "review_lists": {k: len(v) for k, v in review_lists.items()},
            "review": review_lists,
            "bom_lines_to_remove": removals,
            "items": report,
            "approved_manufacturers": {
                "proposed": len(approved_proposals),
                "needs_review": sum(1 for p in approved_proposals if p.get("needs_review")),
                "by_status": dict(Counter(p["status"] for p in approved_proposals)),
                "one_approved_per_revision": one_approved_per_revision(),
                "items": approved_proposals,
            },
        }, f, indent=2)

    print(f"Items: {len(report)}; rows to change: {sum(1 for r in report if r.get('changes'))}; "
          f"needs review: {len(needs_review)}")
    print(f"BOM lines to remove (owner decision): {len(removals)}")
    print("Review lists: " + ", ".join(f"{k} {len(v)}" for k, v in review_lists.items()))
    for row in summary:
        print(f"  {row['from'] or '(empty)'} -> {row['to']}: {row['count']}")
    print(
        f"Approved manufacturer rows proposed: {len(approved_proposals)} "
        f"(needs review: {sum(1 for p in approved_proposals if p.get('needs_review'))})"
    )
    print(f"Report: {args.report}")

    if args.apply:
        changed = _apply_report(api_url, headers, bom_id, states_id, report)
        print(f"Applied {changed} row update(s).")
        repointed = _apply_conflict_repoints(
            api_url, headers, os.getenv("BASEROW_TABLE_ASSEMBLY", "701"),
            os.getenv("BASEROW_TABLE_INSTRUCTIONS", "5770"), conflicts,
        )
        print(f"Re-pointed {repointed} BOM line(s) / WI step(s) to the newest revision.")
        for removal in removals:
            requests.delete(
                f"{api_url}/api/database/rows/table/{os.getenv('BASEROW_TABLE_ASSEMBLY', '701')}/{removal['edge_id']}/",
                headers=headers, timeout=15,
            ).raise_for_status()
        print(f"Removed {len(removals)} BOM line(s) by owner decision.")
        if approved_table_id:
            created = _apply_approved_manufacturers(api_url, headers, approved_table_id, approved_proposals)
            print(f"Created {created} approved-manufacturer row(s).")
    else:
        print("Dry run only: nothing was written. Review the report, then re-run with --apply --confirm-apply.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
