"""
"Old rev" marker: an active assembly whose BOM points at an older revision of a part while a
more current revision of that part exists (e.g. after "+ Add revision" when a parent was not
re-pointed). Superseded, EOL and Obsolete assemblies are skipped: they rightly keep the
revisions of their day.

This replaced the stale-revision rule of the retired BOM problems finder (2026-12-12).
"""

from collections import defaultdict


def _baserow():
    # Imported late: baserow_client imports this module.
    from app import baserow_client
    return baserow_client


def _link_id(value):
    if isinstance(value, list) and value:
        value = value[0]
    if isinstance(value, dict):
        return value.get("id")
    return value


def _full_pn(row) -> str:
    v = row.get("Full PN")
    if isinstance(v, dict):
        v = v.get("value")
    if v:
        return str(v).strip()
    pn = str(row.get("Part Number") or "").strip()
    rev = row.get("Revision")
    return f"{pn} Rev.{rev}" if rev else pn


def _rank(row) -> int:
    """State rank (0 Released, 1 Development, 2 Superseded, 3 EOL, 4 Obsolete).
    No State (or an unknown one) counts as Development, the default state (Slava, 2026-12-12)."""
    bc = _baserow()
    rank = bc._lifecycle_state_rank(bc._extract_lifecycle_state(row or {}))
    return 1 if rank == 5 else rank


def old_rev_by_id(bom_rows, assembly_rows) -> dict:
    """
    parent id -> ["<child Full PN> -> current <Full PN>", ...] for active parents only.
    Items without an outdated reference are left out.
    """
    bom_map = {r["id"]: r for r in bom_rows}
    by_pn = defaultdict(list)
    for r in bom_rows:
        pn = str(r.get("Part Number") or "").strip().lower()
        if pn:
            by_pn[pn].append(r)
    current = {pn: min(rows, key=_rank) for pn, rows in by_pn.items()}

    out = defaultdict(list)
    for edge in assembly_rows or []:
        pid = _link_id(edge.get("Item"))
        cid = _link_id(edge.get("Contains"))
        parent = bom_map.get(pid)
        child = bom_map.get(cid)
        if not parent or not child:
            continue
        if _rank(parent) >= 2:  # Superseded, EOL, Obsolete
            continue
        pn = str(child.get("Part Number") or "").strip().lower()
        cur = current.get(pn)
        if cur is None or cur["id"] == cid or _rank(cur) >= _rank(child):
            continue
        ref = f"{_full_pn(child)} -> current {_full_pn(cur)}"
        if ref not in out[pid]:
            out[pid].append(ref)
    return dict(out)

