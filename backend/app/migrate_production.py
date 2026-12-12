"""
migrate_production.py
Creates what production requirements need in Baserow (idempotent; dry run by default):
  - the "Production Target" number field on the BOM (items) table, and
  - the "Production Requirements" table (Name, Item, Target, Target quantity, Per unit,
    Required, UoM). Its Item/Target links have no reverse field, so the items table gets no
    extra columns.

Needs BASEROW_ADMIN_EMAIL / BASEROW_ADMIN_PASSWORD (schema changes need a Baserow login).
Prints the new table's id; put it in .env as BASEROW_TABLE_PRODUCTION_REQUIREMENTS.

    python -m app.migrate_production            # show what would change
    python -m app.migrate_production --apply    # make the changes
"""
import argparse
import os
import sys

import requests

from app.migrate_qi001 import _api, _database_id, _fields, _get_jwt, _load_env
from app.production_requirements import TABLE_ENV, TABLE_NAME, TARGET_FIELD


def ensure_target_field(api_url, headers, bom_id, apply):
    if any(f.get("name") == TARGET_FIELD for f in _fields(api_url, headers, bom_id)):
        return []
    if apply:
        requests.post(
            f"{api_url}/api/database/fields/table/{bom_id}/",
            headers=headers,
            json={"name": TARGET_FIELD, "type": "number", "number_decimal_places": 2},
            timeout=20,
        ).raise_for_status()
    return [f"add field '{TARGET_FIELD}' to the items table"]


def ensure_requirements_table(api_url, headers, db_id, bom_id, apply):
    """Returns (table_id or None, actions)."""
    actions = []
    tables = requests.get(f"{api_url}/api/database/tables/database/{db_id}/", headers=headers, timeout=15).json()
    table = next((t for t in tables if t.get("name") == TABLE_NAME), None)
    if table is None:
        actions.append(f"create table '{TABLE_NAME}'")
        if not apply:
            return None, actions
        resp = requests.post(f"{api_url}/api/database/tables/database/{db_id}/", headers=headers,
                             json={"name": TABLE_NAME}, timeout=20)
        resp.raise_for_status()
        table = resp.json()
    tid = str(table["id"])
    fields = _fields(api_url, headers, tid)
    names = {f.get("name") for f in fields}

    if "Name" not in names:
        primary = next((f for f in fields if f.get("primary")), None)
        if primary is not None:
            actions.append(f"rename primary field '{primary.get('name')}' to 'Name'")
            if apply:
                requests.patch(f"{api_url}/api/database/fields/{primary['id']}/", headers=headers,
                               json={"name": "Name", "type": "text"}, timeout=20).raise_for_status()

    wanted = [
        {"name": "Item", "type": "link_row", "link_row_table_id": int(bom_id), "has_related_field": False},
        {"name": "Target", "type": "link_row", "link_row_table_id": int(bom_id), "has_related_field": False},
        {"name": "Target quantity", "type": "number", "number_decimal_places": 4},
        {"name": "Per unit", "type": "number", "number_decimal_places": 4},
        {"name": "Required", "type": "number", "number_decimal_places": 4},
        {"name": "UoM", "type": "text"},
    ]
    for spec in wanted:
        if spec["name"] in names:
            continue
        actions.append(f"add field '{spec['name']}' to '{TABLE_NAME}'")
        if apply:
            requests.post(f"{api_url}/api/database/fields/table/{tid}/", headers=headers,
                          json=spec, timeout=20).raise_for_status()

    # A new Baserow table comes with sample fields and rows; remove what is not ours.
    ours = {"Name"} | {s["name"] for s in wanted}
    for f in fields:
        if not f.get("primary") and f.get("name") not in ours:
            actions.append(f"delete sample field '{f.get('name')}'")
            if apply:
                requests.delete(f"{api_url}/api/database/fields/{f['id']}/", headers=headers,
                                timeout=20).raise_for_status()
    return tid, actions


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="make the changes (default: dry run)")
    args = parser.parse_args(argv)
    _load_env()
    api_url = _api()
    headers = {"Authorization": f"JWT {_get_jwt(api_url)}", "Content-Type": "application/json"}
    db_id = _database_id(api_url, headers)
    bom_id = os.getenv("BASEROW_TABLE_BOM", "508")

    actions = ensure_target_field(api_url, headers, bom_id, args.apply)
    tid, table_actions = ensure_requirements_table(api_url, headers, db_id, bom_id, args.apply)
    actions += table_actions
    mode = "Applied" if args.apply else "Would apply (dry run)"
    print(f"{mode}: {len(actions)} change(s)")
    for a in actions:
        print(f"  - {a}")
    if tid:
        print(f"{TABLE_ENV}={tid}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
