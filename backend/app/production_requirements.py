"""
production_requirements.py
Live production requirements: how much of every item the workshop needs to build the
production targets (for example 20 Nova tips and 5 Novas).

- A target is the BOM item field "Production Target" (a number; empty or 0 = not a target).
  Any item can be a target, not only a top-level product: a sub-assembly sold on its own (a
  spare tip) is one too. Setting it is an ordinary item edit, so it is audited and backed up.
- The calculation reuses the Inventory Requirement Report's helpers (app/inventory_report.py):
  the same edge quantities, Measurement handling, Blackbox rule and Purchase UoM conversion.
- Results are kept in memory for the item page and written to the Baserow table
  "Production Requirements" (BASEROW_TABLE_PRODUCTION_REQUIREMENTS), one row per item and
  target. Only rows whose numbers changed are written. These writes skip the audit log on
  purpose: the table is derived data that can be rebuilt at any time, and an audited write
  would itself trigger the next recalculation. For the same reason backups leave it out.
- Recalculated on startup, when a target is set, and after any audited write (UI or MCP: the
  audit log changes). Baserow itself is a maintenance hatch, not an input method, so it is
  not watched; use the recalculate button (or MCP refresh=true) after a manual edit there.
  A stale result is still served (flagged "stale") while the new one is calculated in the
  background; the item page polls until it is fresh.
"""

import logging
import math
import os
import threading
import time

from app.inventory_report import (
    build_parent_to_children,
    consumption_per_unit,
    item_full_pn,
    purchase_qty,
    purchase_uom,
)

logger = logging.getLogger(__name__)

TARGET_FIELD = "Production Target"
TABLE_ENV = "BASEROW_TABLE_PRODUCTION_REQUIREMENTS"
TABLE_NAME = "Production Requirements"
STORED_DECIMALS = 4
BATCH = 200  # Baserow's batch limit


def _round(value, places=6):
    value = round(float(value), places)
    return int(value) if value.is_integer() else value


def parse_quantity(raw):
    """A target quantity from a field or request value: float >= 0, or None when invalid."""
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        return 0.0
    try:
        qty = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(qty) or qty < 0:
        return None
    return qty


def targets_from_items(bom_rows):
    """[{item_id, quantity}] for every item whose Production Target is above 0, in row order."""
    targets = []
    for row in bom_rows:
        qty = parse_quantity(row.get(TARGET_FIELD))
        if qty:
            targets.append({"item_id": row["id"], "quantity": _round(qty)})
    return targets


def compute_requirements(bom_rows, assembly_rows, uom_rows, targets=None):
    """
    Pure calculation. Returns {"by_item": {item_id: [row, ...]}, "targets": [...]} where each row is
      {target_id, item_full_pn, target_full_pn, target_description, target_quantity, per_unit, required, uom}
    per_unit is the item's quantity in one unit of the target, required = per_unit x target quantity,
    both in the item's Purchase UoM (as the Inventory Requirement Report shows them).
    A target that is itself the item gets a row with per_unit 1 (its own direct demand).
    targets defaults to the items' Production Target field.
    """
    if targets is None:
        targets = targets_from_items(bom_rows)
    bom_map = {r["id"]: r for r in bom_rows}
    uom_map = {r["id"]: r for r in uom_rows}
    parent_to_children = build_parent_to_children(assembly_rows)

    by_item = {}
    target_info = []
    for t in targets:
        tid = t["item_id"]
        tqty = float(t["quantity"])
        target_part = bom_map.get(tid)
        info = {
            "item_id": tid,
            "quantity": _round(tqty),
            "full_pn": item_full_pn(target_part) if target_part else f"#{tid}",
            "description": (target_part or {}).get("Item description") or "",
            "missing": target_part is None,
        }
        target_info.append(info)
        if target_part is None:
            continue
        per_unit_base = consumption_per_unit(tid, parent_to_children, bom_map)
        per_unit_base[tid] = per_unit_base.get(tid, 0.0) + 1.0
        for item_id, base_qty in per_unit_base.items():
            part = bom_map.get(item_id, {})
            if item_id == tid:
                per_unit = base_qty  # the target counts in its own units
            else:
                per_unit = purchase_qty(part, base_qty, uom_map)
            uom = purchase_uom(part, uom_map)
            by_item.setdefault(item_id, []).append({
                "target_id": tid,
                "item_full_pn": item_full_pn(part) if part else f"#{item_id}",
                "target_full_pn": info["full_pn"],
                "target_description": info["description"],
                "target_quantity": info["quantity"],
                "per_unit": _round(per_unit),
                "required": _round(per_unit * tqty),
                "uom": uom.get("Symbol") or uom.get("Name") or "",
            })
    return {"by_item": by_item, "targets": target_info}


# ---------------------------------------------------------------------- Baserow table sync

def _link_id(value):
    if isinstance(value, list) and value:
        first = value[0]
        return first.get("id") if isinstance(first, dict) else first
    return None


def _num(value):
    try:
        return round(float(value), STORED_DECIMALS)
    except (TypeError, ValueError):
        return None


def desired_table_rows(by_item):
    """{(item_id, target_id): fields} for the Production Requirements table."""
    rows = {}
    for item_id, entries in by_item.items():
        for r in entries:
            rows[(int(item_id), int(r["target_id"]))] = {
                "Name": f"{r.get('item_full_pn', '')} for {r['target_full_pn']}",
                "Item": [int(item_id)],
                "Target": [int(r["target_id"])],
                "Target quantity": _round(r["target_quantity"], STORED_DECIMALS),
                "Per unit": _round(r["per_unit"], STORED_DECIMALS),
                "Required": _round(r["required"], STORED_DECIMALS),
                "UoM": r.get("uom") or "",
            }
    return rows


def _same(existing, fields):
    if (existing.get("Name") or "") != fields["Name"] or (existing.get("UoM") or "") != fields["UoM"]:
        return False
    return all(_num(existing.get(k)) == _num(fields[k]) for k in ("Target quantity", "Per unit", "Required"))


def plan_table_sync(existing_rows, desired):
    """(creates, updates, delete_ids): only rows that are new, changed or gone. Duplicates are deleted."""
    seen = {}
    delete_ids = []
    for row in existing_rows:
        key = (_link_id(row.get("Item")), _link_id(row.get("Target")))
        if key in desired and key not in seen:
            seen[key] = row
        else:
            delete_ids.append(row["id"])
    creates, updates = [], []
    for key, fields in desired.items():
        row = seen.get(key)
        if row is None:
            creates.append(fields)
        elif not _same(row, fields):
            updates.append({"id": row["id"], **fields})
    return creates, updates, delete_ids


def table_id():
    return (os.getenv(TABLE_ENV) or "").strip() or None


def sync_table(client, by_item, tid=None):
    """
    Write the results to the Production Requirements table, changed rows only.
    Uses client._send, below the audit hook, on purpose (see the module docstring).
    Returns {"created", "updated", "deleted"} or None when the table is not configured.
    """
    tid = tid or table_id()
    if not tid:
        return None
    existing = client._get_all_rows(tid)
    creates, updates, delete_ids = plan_table_sync(existing, desired_table_rows(by_item))
    base = f"{client.api_url}/api/database/rows/table/{tid}"

    def send(method, url, payload):
        resp = client._send(method, url, 4, 0.3, headers=client.headers, json=payload, timeout=30)
        resp.raise_for_status()

    for i in range(0, len(creates), BATCH):
        send("POST", f"{base}/batch/?user_field_names=true", {"items": creates[i:i + BATCH]})
    for i in range(0, len(updates), BATCH):
        send("PATCH", f"{base}/batch/?user_field_names=true", {"items": updates[i:i + BATCH]})
    for i in range(0, len(delete_ids), BATCH):
        send("POST", f"{base}/batch-delete/", {"items": delete_ids[i:i + BATCH]})
    return {"created": len(creates), "updated": len(updates), "deleted": len(delete_ids)}


class ProductionRequirements:
    """Results in memory, the Baserow table sync and background recalculation (one per process)."""

    def __init__(self, audit_log_path=None):
        self._audit_log_path = audit_log_path
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._done.set()
        self._forced = False  # reset() asked for a recalculation
        self.status = "pending"  # pending, running, completed, failed
        self.last_error = None
        self.last_sync = None
        self.results = None  # {"by_item", "targets", "calculated_at", "audit_mtime"}

    # ------------------------------------------------------------------ freshness
    def _audit_mtime(self):
        path = self._audit_log_path
        if path is None:
            try:
                from app.mcp_write_guard import audit_log_path
                path = audit_log_path()
            except Exception:
                path = None
        try:
            return os.path.getmtime(path) if path and os.path.exists(path) else None
        except OSError:
            return None

    def stale_reason(self):
        """Why the results need a recalculation, or None when they are current."""
        res = self.results
        if not res:
            return "no results yet"
        if res.get("audit_mtime") != self._audit_mtime():
            return "BOM changed"
        with self._lock:
            if self._forced:
                return "recalculation requested"
        return None

    # ------------------------------------------------------------------ calculation
    def reset(self):
        """Mark results out of date; the next request (or start()) recalculates."""
        with self._lock:
            self._forced = True

    def start(self, client):
        """Recalculate in the background unless a calculation is already running."""
        with self._lock:
            if self.status == "running":
                return
            self.status = "running"
            self._forced = False
            self._done.clear()

        def run():
            try:
                audit_mtime = self._audit_mtime()
                bom_rows = client._get_all_rows(client.table_bom)
                assembly_rows = client._get_all_rows(client.table_assembly)
                uom_rows = client.get_uoms() or []
                result = compute_requirements(bom_rows, assembly_rows, uom_rows)
                result["calculated_at"] = time.time()
                result["audit_mtime"] = audit_mtime
                with self._lock:
                    self.results = result
                try:
                    sync = sync_table(client, result["by_item"])
                    with self._lock:
                        self.last_sync = sync
                        self.last_error = None
                except Exception as e:
                    logger.error(f"Could not write the Production Requirements table: {e}", exc_info=True)
                    with self._lock:
                        self.last_error = f"Results not saved to Baserow: {e}"
                with self._lock:
                    self.status = "completed"
            except Exception as e:
                logger.error(f"Production requirements calculation failed: {e}", exc_info=True)
                with self._lock:
                    self.last_error = str(e)
                    self.status = "failed"
            finally:
                self._done.set()

        threading.Thread(target=run, daemon=True).start()

    def wait(self, timeout=None) -> bool:
        return self._done.wait(timeout)

    def refresh_if_stale(self, client):
        """Start a recalculation when the results are out of date. Returns the stale reason or None."""
        reason = self.stale_reason()
        if reason is not None:
            self.start(client)
        return reason

    # ------------------------------------------------------------------ queries
    def _meta(self, client=None):
        reason = self.refresh_if_stale(client) if client is not None else self.stale_reason()
        res = self.results or {}
        with self._lock:
            status = self.status
        return {
            "status": status,
            "stale": reason is not None,
            "stale_reason": reason,
            "calculated_at": res.get("calculated_at"),
            "error": self.last_error,
        }

    def targets(self):
        return list((self.results or {}).get("targets", []))

    def for_item(self, item_id, client=None):
        meta = self._meta(client)
        res = self.results or {}
        rows = list(res.get("by_item", {}).get(int(item_id), []))
        rows.sort(key=lambda r: str(r.get("target_full_pn", "")).lower())
        total = _round(sum(float(r.get("required") or 0) for r in rows)) if rows else 0
        targets = self.targets()
        own = next((t["quantity"] for t in targets if t["item_id"] == int(item_id)), 0)
        return {**meta, "item_id": int(item_id), "rows": rows, "total_required": total,
                "uom": rows[0]["uom"] if rows else "", "own_target": own,
                "target_count": len(targets)}

    def summary(self, client=None):
        meta = self._meta(client)
        return {**meta, "targets": self.targets(), "table_configured": bool(table_id())}


_shared = None
_shared_lock = threading.Lock()


def get_requirements():
    """The process-wide instance, shared by the REST API and the MCP server."""
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = ProductionRequirements()
        return _shared


def reset_shared():
    """Tests: forget the process-wide instance."""
    global _shared
    with _shared_lock:
        _shared = None
