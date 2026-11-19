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

    rows = _all_rows(api_url, headers, bom_id)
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
        }, f, indent=2)

    print(f"Items: {len(report)}; needs review: {len(needs_review)}")
    for row in summary:
        print(f"  {row['from'] or '(empty)'} -> {row['to']}: {row['count']}")
    print(f"Report: {args.report}")

    if args.apply:
        changed = _apply_report(api_url, headers, bom_id, states_id, report)
        print(f"Applied {changed} row update(s).")
    else:
        print("Dry run only: nothing was written. Review the report, then re-run with --apply --confirm-apply.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
