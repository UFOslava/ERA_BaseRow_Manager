"""
production_requirements.py
Live production requirements: how much of every item the workshop needs to build the
configured production targets (for example 20 Nova tips and 5 Novas).

- Targets are a list of {item_id, quantity}, kept in the data volume
  (ERA_DATA_DIR, or /app/data in the container) as production_targets.json. Any item can be a
  target, not only a top-level product: a sub-assembly sold on its own (a spare tip) is one too.
- The calculation reuses the Inventory Requirement Report's helpers (app/inventory_report.py):
  the same edge quantities, Measurement handling, Blackbox rule and Purchase UoM conversion.
- Results are stored per item in production_requirements.json next to the targets, so the item
  page shows them straight after a restart. They are recalculated
    * on startup,
    * when the targets change,
    * after any audited write (UI or MCP: the audit log changes), and
    * when they are older than ERA_REQUIREMENTS_MAX_AGE seconds (default 600), which catches
      edits made directly in Baserow.
  A stale result is still served (flagged "stale") while the new one is calculated in the
  background; the item page polls until it is fresh.
"""

import json
import math
import logging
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

TARGETS_FILE = "production_targets.json"
RESULTS_FILE = "production_requirements.json"


def _default_data_dir():
    """ERA_DATA_DIR, else /app/data in the container, else backend/data for local development."""
    if os.getenv("ERA_DATA_DIR"):
        return os.getenv("ERA_DATA_DIR")
    if os.path.isdir("/app/data"):
        return "/app/data"
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")


def _round(value):
    value = round(float(value), 6)
    return int(value) if value.is_integer() else value


def normalize_targets(targets):
    """Validate a targets list. Returns (targets, error). Repeated items are summed; quantity 0 drops it."""
    if not isinstance(targets, list):
        return None, "targets must be a list"
    merged = {}
    order = []
    for t in targets:
        if not isinstance(t, dict):
            return None, "each target must be an object with item_id and quantity"
        try:
            item_id = int(t.get("item_id"))
            qty = float(t.get("quantity"))
        except (TypeError, ValueError):
            return None, "item_id must be an integer and quantity a number"
        if not math.isfinite(qty) or qty < 0:
            return None, "quantity must be zero or more"
        if item_id not in merged:
            order.append(item_id)
            merged[item_id] = 0.0
        merged[item_id] += qty
    return [{"item_id": i, "quantity": _round(merged[i])} for i in order if merged[i] > 0], None


def compute_requirements(bom_rows, assembly_rows, uom_rows, targets):
    """
    Pure calculation. Returns {"by_item": {item_id: [row, ...]}, "targets": [...]} where each row is
      {target_id, target_full_pn, target_description, target_quantity, per_unit, required, uom}
    per_unit is the item's quantity in one unit of the target, required = per_unit x target quantity,
    both in the item's Purchase UoM (as the Inventory Requirement Report shows them).
    A target that is itself the item gets a row with per_unit 1 (its own direct demand).
    """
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
                "target_full_pn": info["full_pn"],
                "target_description": info["description"],
                "target_quantity": info["quantity"],
                "per_unit": _round(per_unit),
                "required": _round(per_unit * tqty),
                "uom": uom.get("Symbol") or uom.get("Name") or "",
            })
    return {"by_item": by_item, "targets": target_info}


class ProductionRequirements:
    """Targets, stored results and background recalculation (one instance shared per process)."""

    def __init__(self, data_dir=None, max_age=None, audit_log_path=None):
        if data_dir is None:
            data_dir = _default_data_dir()
        self.data_dir = data_dir
        self.targets_path = os.path.join(data_dir, TARGETS_FILE)
        self.results_path = os.path.join(data_dir, RESULTS_FILE)
        if max_age is None:
            try:
                max_age = float(os.getenv("ERA_REQUIREMENTS_MAX_AGE", "600"))
            except ValueError:
                max_age = 600.0
        self.max_age = max_age
        self._audit_log_path = audit_log_path
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._done.set()
        self._forced = False  # reset() asked for a recalculation
        self.status = "pending"  # pending, running, completed, failed
        self.last_error = None
        self.results = None  # {"by_item", "targets", "calculated_at", "audit_mtime", "targets_key"}
        self._load_results()

    # ------------------------------------------------------------------ storage
    @staticmethod
    def _read_json(path):
        try:
            if path and os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception as e:
            logger.error(f"Error reading {path}: {e}", exc_info=True)
        return None

    @staticmethod
    def _write_json(path, data):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.tmp{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, path)

    def load_targets(self):
        data = self._read_json(self.targets_path)
        raw = data.get("targets") if isinstance(data, dict) else data
        targets, err = normalize_targets(raw or [])
        return targets or []

    def save_targets(self, targets):
        """Validate and save. Returns (targets, error). Starts no calculation by itself."""
        clean, err = normalize_targets(targets)
        if err:
            return None, err
        self._write_json(self.targets_path, {"targets": clean})
        return clean, None

    def _load_results(self):
        data = self._read_json(self.results_path)
        if isinstance(data, dict) and isinstance(data.get("by_item"), dict):
            # JSON keys are strings; item ids are ints everywhere else.
            data["by_item"] = {int(k): v for k, v in data["by_item"].items()}
            self.results = data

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

    @staticmethod
    def _targets_key(targets):
        return json.dumps(targets, sort_keys=True)

    def stale_reason(self):
        """Why the stored results need a recalculation, or None when they are current."""
        res = self.results
        if not res:
            return "no results yet"
        if res.get("targets_key") != self._targets_key(self.load_targets()):
            return "targets changed"
        if res.get("audit_mtime") != self._audit_mtime():
            return "BOM changed"
        if self.max_age and time.time() - float(res.get("calculated_at") or 0) > self.max_age:
            return "older than the maximum age"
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
                targets = self.load_targets()
                audit_mtime = self._audit_mtime()
                bom_rows = client._get_all_rows(client.table_bom)
                assembly_rows = client._get_all_rows(client.table_assembly)
                uom_rows = client.get_uoms() or []
                result = compute_requirements(bom_rows, assembly_rows, uom_rows, targets)
                result["calculated_at"] = time.time()
                result["audit_mtime"] = audit_mtime
                result["targets_key"] = self._targets_key(targets)
                try:
                    self._write_json(self.results_path, result)
                except Exception as e:
                    logger.error(f"Could not store production requirements: {e}", exc_info=True)
                with self._lock:
                    self.results = result
                    self.last_error = None
                    # A reset() during the run leaves _forced set, so the next request runs again.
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
        with self._lock:
            forced = self._forced
        if reason is None and forced:
            reason = "recalculation requested"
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

    def for_item(self, item_id, client=None):
        meta = self._meta(client)
        res = self.results or {}
        rows = list(res.get("by_item", {}).get(int(item_id), []))
        rows.sort(key=lambda r: str(r.get("target_full_pn", "")).lower())
        total = _round(sum(float(r.get("required") or 0) for r in rows)) if rows else 0
        targets = self.load_targets()
        own = next((t["quantity"] for t in targets if t["item_id"] == int(item_id)), 0)
        return {**meta, "item_id": int(item_id), "rows": rows, "total_required": total,
                "uom": rows[0]["uom"] if rows else "", "own_target": own,
                "target_count": len(targets)}

    def summary(self, client=None):
        meta = self._meta(client)
        res = self.results or {}
        by_target = {t["item_id"]: t for t in res.get("targets", [])}
        targets = []
        for t in self.load_targets():
            info = by_target.get(t["item_id"], {})
            targets.append({**t, "full_pn": info.get("full_pn"), "description": info.get("description"),
                            "missing": info.get("missing", False)})
        return {**meta, "targets": targets}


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
