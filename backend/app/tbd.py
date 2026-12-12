"""
TBD (to be determined) prices and manufacturers.

A price of 0 or an empty price means "not known yet", never "free": $0 would quietly lower
every cost total above the part. The same goes for a placeholder manufacturer ("TBD", ...).
These helpers decide which items carry a TBD flag; cost totals use them to say when they are
incomplete, and the UI shows a TBD badge and a list to work through.

Which items need a price of their own:
- not an EOL / Obsolete item (gaps on retired items are not worth fixing);
- not an assembly that is built here (it has BOM children and is neither a purchase kit nor a
  blackbox): its cost is the sum of its parts;
- not a part that only ever comes inside purchase kits or blackboxes (it is paid for with them).

Which items have a TBD manufacturer: only a TBD placeholder manufacturer, or a 20-/40- COTS part
with an MPN or source link but no manufacturer (the test of the retired "missing_manufacturer" rule).
"""

from collections import defaultdict


def _baserow():
    # Imported late: baserow_client imports this module.
    from app import baserow_client
    return baserow_client


def raw_price(part):
    if not part:
        return None
    return part.get("Price per unit") if part.get("Price per unit") is not None else part.get("Price")


def price_is_known(part) -> bool:
    """True when the stored (lot) price is a number above 0."""
    p = raw_price(part)
    if p is None or str(p).strip() == "":
        return False
    try:
        return float(p) > 0
    except (ValueError, TypeError):
        return False


def is_retired(part) -> bool:
    bc = _baserow()
    return bc._lifecycle_state_rank(bc._extract_lifecycle_state(part or {})) in (3, 4)


def needs_price(part, has_children=False, parents=None) -> bool:
    """
    Whether this item should carry a price of its own.
    parents: the parent item rows (or None when unknown, e.g. a row seen without its edges).
    """
    if not part or is_retired(part):
        return False
    if has_children and not part.get("Blackbox") and not part.get("Purchase Kit"):
        return False
    if parents:
        if all(bool(p.get("Purchase Kit")) or bool(p.get("Blackbox")) for p in parents):
            return False
    return True


def manufacturer_is_tbd(part) -> bool:
    if not part or is_retired(part):
        return False
    fields, _ = _baserow().item_computed_fields(part)
    if fields["has_manufacturer"] == "true":
        return False
    if fields["has_placeholder_manufacturer"] == "true":
        return True
    return fields["pn_prefix"] in ("20", "40") and fields["has_sourcing_info"] == "true"


def item_tbd(part, has_children=False, parents=None) -> dict:
    """{"price": bool, "manufacturer": bool} for one item row."""
    return {
        "price": needs_price(part, has_children, parents) and not price_is_known(part),
        "manufacturer": manufacturer_is_tbd(part),
    }


def _link_id(value):
    if isinstance(value, list) and value:
        value = value[0]
    if isinstance(value, dict):
        return value.get("id")
    return value


def tbd_by_id(bom_rows, assembly_rows) -> dict:
    """item id -> {"price": bool, "manufacturer": bool}, for every BOM row."""
    bom_map = {r["id"]: r for r in bom_rows}
    has_children = set()
    parents_of = defaultdict(list)
    for edge in assembly_rows or []:
        pid = _link_id(edge.get("Item"))
        cid = _link_id(edge.get("Contains"))
        if pid is None or cid is None:
            continue
        has_children.add(pid)
        if pid in bom_map:
            parents_of[cid].append(bom_map[pid])
    return {
        rid: item_tbd(row, rid in has_children, parents_of.get(rid))
        for rid, row in bom_map.items()
    }


def tbd_summary(bom_rows, assembly_rows) -> dict:
    """Counts and lists of items with a TBD price or manufacturer, sorted by Full PN."""
    flags = tbd_by_id(bom_rows, assembly_rows)
    bom_map = {r["id"]: r for r in bom_rows}
    out = {"price": [], "manufacturer": []}
    for rid, f in flags.items():
        row = bom_map[rid]
        entry = None
        for kind in ("price", "manufacturer"):
            if f[kind]:
                if entry is None:
                    entry = {
                        "id": rid,
                        "full_pn": _full_pn(row),
                        "description": row.get("Item description") or row.get("Description") or "",
                    }
                out[kind].append(entry)
    for kind in out:
        out[kind].sort(key=lambda e: e["full_pn"].lower())
    both = {e["id"] for e in out["price"]} | {e["id"] for e in out["manufacturer"]}
    return {
        "price_count": len(out["price"]),
        "manufacturer_count": len(out["manufacturer"]),
        "item_count": len(both),
        "price": out["price"],
        "manufacturer": out["manufacturer"],
    }


def _full_pn(row) -> str:
    v = row.get("Full PN")
    if isinstance(v, dict):
        v = v.get("value")
    if v:
        return str(v).strip()
    pn = str(row.get("Part Number") or "").strip()
    rev = row.get("Revision")
    return f"{pn} Rev.{rev}" if rev else pn


def old_rev_summary(bom_rows, assembly_rows) -> dict:
    """Active assemblies that point at an older revision of a part (see app/old_rev.py)."""
    from app.old_rev import old_rev_by_id
    bom_map = {r["id"]: r for r in bom_rows}
    entries = [
        {
            "id": rid,
            "full_pn": _full_pn(bom_map[rid]),
            "description": bom_map[rid].get("Item description") or bom_map[rid].get("Description") or "",
            "detail": "; ".join(refs),
        }
        for rid, refs in old_rev_by_id(bom_rows, assembly_rows).items()
        if rid in bom_map
    ]
    entries.sort(key=lambda e: e["full_pn"].lower())
    return {"old_rev_count": len(entries), "old_rev": entries}
