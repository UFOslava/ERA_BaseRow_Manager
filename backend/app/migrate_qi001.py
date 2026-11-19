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
    STATE_RELEASED,
    STATE_SUPERSEDED,
    canonical_state,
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


def _propose_states(rows: list) -> list:
    by_pn = {}
    for row in rows:
        by_pn.setdefault(row.get("Part Number"), []).append(row)

    def highest_id(pn):
        candidates = by_pn.get(pn) or []
        if not candidates:
            return None
        return max(candidates, key=lambda r: revision_sort_key(r.get("Revision") or ""))["id"]

    report = []
    for row in rows:
        current = _state_name(row)
        pn = row.get("Part Number") or ""
        rev = str(row.get("Revision") or "")
        proposed = canonical_state(current) or current
        disposition = ""
        reason = ""
        review = False

        if current == "Production Use":
            proposed, reason = STATE_RELEASED, "legacy production state -> Released"
            review = True
            reason += "; set Released by / Released date"
        elif current in ("Engineerig Use", "Engineering Use"):
            proposed, reason = STATE_DEVELOPMENT, "design not released"
        elif current == "Finish Stock (Use Up)":
            proposed, disposition, reason = STATE_SUPERSEDED, "Use up", "disposition-only legacy state"
        elif current == "Do Not Use (Discard)":
            proposed, disposition, reason = STATE_SUPERSEDED, "Scrap", "disposition-only legacy state"
        elif current == "EOL":
            newer = any(
                revision_sort_key(other.get("Revision") or "") > revision_sort_key(rev)
                for other in (by_pn.get(pn) or [])
                if other is not row
            )
            if newer:
                proposed, disposition, reason = STATE_SUPERSEDED, "Hold", "replaced by a newer revision; confirm disposition"
                review = True
            else:
                proposed, disposition, reason = STATE_EOL, "Hold", "no successor; confirm disposition"
                review = True
        elif current in LIFECYCLE_STATES:
            reason = "already a QI-001 state"
            if current in (STATE_SUPERSEDED, STATE_EOL) and not _disposition_name(row):
                review = True
                reason += "; disposition missing"
        else:
            reason = "unknown legacy state; review"
            review = True

        if proposed in (STATE_SUPERSEDED, STATE_EOL) and not disposition:
            existing = _disposition_name(row)
            disposition = existing or "Hold"
            review = review or not existing

        if highest_id(pn) == row.get("id") and current in ("Engineerig Use", "Engineering Use"):
            review = True
            reason += "; highest revision, release decision"
        if pn == "50-00024" and rev.upper() == "D":
            review = True
            reason += "; current controller board called out in D-08"
        if not str(row.get("Item description") or "").strip():
            review = True
            reason += "; empty description"

        report.append({
            "id": row.get("id"),
            "pn": pn,
            "rev": rev,
            "current_state": current,
            "proposed_state": proposed,
            "proposed_disposition": disposition,
            "reason": reason,
            "needs_review": review,
        })
    return report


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
        {"name": "Lot-controlled", "type": "boolean"},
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
    fields = {f.get("name") for f in _fields(api_url, headers, table_id)}
    wanted = [
        {"name": "Item", "type": "link_row", "link_row_table_id": int(os.getenv("BASEROW_TABLE_BOM", "508"))},
        {"name": "Manufacturer", "type": "link_row", "link_row_table_id": int(os.getenv("BASEROW_TABLE_MANUFACTURERS", "683"))},
        {"name": "MPN", "type": "text"},
        {"name": "Suppliers", "type": "link_row", "link_row_table_id": int(os.getenv("BASEROW_TABLE_SUPPLIERS", "682"))},
        {"name": "Status", "type": "single_select",
         "select_options": [{"value": s} for s in ("Approved", "Alternate", "Not approved")]},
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


def _ensure_units_schema(api_url, headers, db_id, apply):
    """Create the three QI-001 unit tables and their fields when absent."""
    actions = []
    bom_table_id = int(os.getenv("BASEROW_TABLE_BOM", "508"))
    tables = requests.get(
        f"{api_url}/api/database/tables/database/{db_id}/", headers=headers, timeout=15
    ).json()
    by_name = {t.get("name"): t for t in tables}

    def link(name):
        return {"name": name, "type": "link_row"}

    specs = [
        ("Units", [
            {"name": "Serial number", "type": "text"},
            {"name": "Type", "type": "single_select",
             "select_options": [{"value": v} for v in ("X", "P", "C", "D", "S", "R")]},
            {"name": "Alias", "type": "text"},
            {"name": "Item", "type": "link_row", "link_row_table_id": bom_table_id},
            {"name": "Assigned date", "type": "date"},
            {"name": "Status", "type": "single_select",
             "select_options": [{"value": v} for v in
                                ("In build", "In test", "At test lab", "Delivered", "Returned", "Retired")]},
            {"name": "Location / owner", "type": "text"},
            {"name": "Parent unit", "type": "link_row"},
            {"name": "Replaces", "type": "link_row"},
            {"name": "Replaced by", "type": "link_row"},
        ]),
        ("Unit Configuration", [
            {"name": "Unit", "type": "link_row"},
            {"name": "Item", "type": "link_row", "link_row_table_id": bom_table_id},
            {"name": "Serial / manufacturer SN / lot", "type": "text"},
            {"name": "Software version", "type": "text"},
            {"name": "Deviation", "type": "text"},
            {"name": "Valid from", "type": "date"},
            {"name": "Valid to", "type": "date"},
        ]),
        ("Unit Events", [
            {"name": "Unit", "type": "link_row"},
            {"name": "Date", "type": "date"},
            {"name": "Type", "type": "single_select",
             "select_options": [{"value": v} for v in
                                ("build", "test", "rework", "repair", "software update",
                                 "refurbishment", "shipment", "return", "cut-in")]},
            {"name": "Description", "type": "long_text"},
            {"name": "Author", "type": "text"},
            {"name": "Reference", "type": "text"},
        ]),
    ]

    ids = {}
    for name, fields in specs:
        table = by_name.get(name)
        if table is None:
            actions.append(f"create table {name}")
            if not apply:
                continue
            resp = requests.post(
                f"{api_url}/api/database/tables/database/{db_id}/",
                headers=headers,
                json={"name": name},
                timeout=20,
            )
            resp.raise_for_status()
            table = resp.json()
        ids[name] = table["id"]

    if not apply:
        return ids, actions

    for name, fields in specs:
        table_id = ids[name]
        existing = {f.get("name") for f in _fields(api_url, headers, table_id)}
        for spec in fields:
            if spec["name"] in existing:
                continue
            spec = dict(spec)
            if spec.get("type") == "link_row" and "link_row_table_id" not in spec:
                target = "Units" if spec["name"] in ("Parent unit", "Replaces", "Replaced by", "Unit") else None
                if target and target in ids:
                    spec["link_row_table_id"] = int(ids[target])
            actions.append(f"add {name}.{spec['name']}")
            requests.post(
                f"{api_url}/api/database/fields/table/{table_id}/",
                headers=headers,
                json=spec,
                timeout=20,
            ).raise_for_status()
    return ids, actions


def _propose_approved_manufacturers(bom_rows, manufacturers, existing):
    suppliers_by_mfg = {}
    for mfg in manufacturers:
        links = mfg.get("Suppliers") or []
        suppliers_by_mfg[mfg["id"]] = [v.get("id") if isinstance(v, dict) else v for v in links]

    existing_keys = set()
    for row in existing:
        keys = []
        for link in row.get("Item") or []:
            keys.append(link.get("id") if isinstance(link, dict) else link)
        for mfg_link in row.get("Manufacturer") or []:
            keys.append(mfg_link.get("id") if isinstance(mfg_link, dict) else mfg_link)
        if keys:
            existing_keys.add((keys[0] if keys else None,
                               keys[1] if len(keys) > 1 else None,
                               str(row.get("MPN") or "").strip().lower()))

    proposals = []
    for item in bom_rows:
        mfg_links = item.get("Manufacturer") or []
        mpn = str(item.get("External Part Number") or "").strip()
        source = str(item.get("Source URL") or "").strip()
        if not (mfg_links or mpn or source):
            continue
        if not mfg_links:
            proposals.append({
                "item_id": item.get("id"),
                "pn": item.get("Part Number"),
                "rev": item.get("Revision"),
                "manufacturer_id": None,
                "manufacturer": "",
                "mpn": mpn,
                "supplier_ids": [],
                "status": "Approved",
                "evaluation_reference": "",
                "source_url": source,
                "needs_review": True,
                "reason": "no manufacturer on the item; review before approving",
            })
            continue
        for link in mfg_links:
            mfg_id = link.get("id") if isinstance(link, dict) else link
            mfg_name = link.get("value") if isinstance(link, dict) else ""
            key = (item.get("id"), mfg_id, mpn.lower())
            if key in existing_keys:
                continue
            proposals.append({
                "item_id": item.get("id"),
                "pn": item.get("Part Number"),
                "rev": item.get("Revision"),
                "manufacturer_id": mfg_id,
                "manufacturer": mfg_name or str(mfg_id),
                "mpn": mpn,
                "supplier_ids": suppliers_by_mfg.get(mfg_id, []),
                "status": "Approved",
                "evaluation_reference": "",
                "source_url": source,
                "needs_review": False,
                "reason": "from the legacy Manufacturer / External Part Number / Source URL fields",
            })
    return proposals


def _apply_approved_manufacturers(api_url, headers, table_id, proposals):
    created = 0
    for p in proposals:
        if p.get("manufacturer_id") is None:
            continue
        payload = {
            "Name": f"{p['pn']} Rev.{p['rev']} / {p['manufacturer']} / {p['mpn']}".strip(" /"),
            "Item": [p["item_id"]],
            "Manufacturer": [p["manufacturer_id"]],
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
    unit_ids, unit_actions = _ensure_units_schema(api_url, headers, db_id, args.apply)
    print(f"Unit tables schema actions: {unit_actions or 'none'}")

    rows = _all_rows(api_url, headers, bom_id)
    manufacturers_id = _table_id(api_url, headers, db_id, "BASEROW_TABLE_MANUFACTURERS", "Manufacturers")
    manufacturers = _all_rows(api_url, headers, manufacturers_id)
    existing_approved = _all_rows(api_url, headers, approved_table_id) if approved_table_id else []
    approved_proposals = _propose_approved_manufacturers(rows, manufacturers, existing_approved)
    report = _propose_states(rows)
    summary = _summary(report)
    needs_review = [r for r in report if r["needs_review"]]

    os.makedirs(os.path.dirname(os.path.abspath(args.report)), exist_ok=True)
    with open(args.report, "w", encoding="utf-8") as f:
        json.dump({
            "generated": datetime.now().isoformat(timespec="seconds"),
            "apply": bool(args.apply),
            "total": len(report),
            "needs_review": len(needs_review),
            "summary": summary,
            "items": report,
            "approved_manufacturers": {
                "proposed": len(approved_proposals),
                "needs_review": sum(1 for p in approved_proposals if p.get("needs_review")),
                "items": approved_proposals,
            },
        }, f, indent=2)

    print(f"Items: {len(report)}; needs review: {len(needs_review)}")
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
        if approved_table_id:
            created = _apply_approved_manufacturers(api_url, headers, approved_table_id, approved_proposals)
            print(f"Created {created} approved-manufacturer row(s).")
    else:
        print("Dry run only: nothing was written. Review the report, then re-run with --apply --confirm-apply.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
