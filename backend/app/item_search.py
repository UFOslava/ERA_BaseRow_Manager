"""Item search for BOM rows: matching and ranking.

Mirrors frontend/src/explorer/search.js so the UI picker, the Flat BOM view and
the MCP search_items tool find the same items.

Why not Baserow's own ?search=: its full-text mode matches whole words only, so
"1206" misses "CRGCQ1206F39R", link fields such as Manufacturer are not matched
("TE Connectivity" found nothing), and part numbers typed without dividers
("4000057") never match "40-00057".
"""
import re
import unicodedata

_NON_ALNUM = re.compile(r"[^a-z0-9]")

# (label, candidate Baserow field names) in display order
SEARCH_FIELDS = (
    ("pn", ("Part Number",)),
    ("full_pn", ("Full PN", "Full Part Number")),
    ("description", ("Item description", "Description")),
    ("search_helper", ("Search helper", "Search Helper")),
    ("external_pn", ("External Part Number", "External PN")),
    ("manufacturer", ("Manufacturer",)),
    ("notes", ("Notes",)),
    ("revision", ("Revision",)),
)
_DIRECT_KEYS = ("pn", "full_pn", "search_helper", "external_pn")


def value_text(value):
    """Plain text of any Baserow value: str, number, link-row list, select dict."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, tuple)):
        return " ".join(t for t in (value_text(v) for v in value) if t)
    if isinstance(value, dict):
        return value_text(value.get("value", value.get("name", "")))
    return str(value)


def normalize_text(value):
    """Lowercase and fold look-alike characters (micro sign, Greek mu, Ohm sign)."""
    s = unicodedata.normalize("NFKC", value_text(value)).lower()
    return s.replace("µ", "u").replace("μ", "u").replace("ω", "ohm")


def strip_dividers(value):
    return _NON_ALNUM.sub("", normalize_text(value))


def query_tokens(query):
    return [t for t in normalize_text(query).split() if t]


def row_fields(row):
    """List of (key, text) for the searchable fields of a BOM row."""
    out = []
    for key, names in SEARCH_FIELDS:
        for name in names:
            text = value_text(row.get(name))
            if text:
                out.append((key, text))
                break
    return out


def _token_in(token, norm_texts, stripped_texts):
    if any(token in t for t in norm_texts):
        return True
    st = strip_dividers(token)
    return bool(st) and any(st in t for t in stripped_texts)


def row_matches(row, query, mode="all"):
    tokens = query_tokens(query)
    if not tokens:
        return True
    texts = [t for _, t in row_fields(row)]
    norm = [normalize_text(t) for t in texts]
    stripped = [strip_dividers(t) for t in texts]
    check = (lambda tok: _token_in(tok, norm, stripped))
    return any(map(check, tokens)) if mode == "any" else all(map(check, tokens))


def match_rank(row, query):
    """0 = exact PN / Full PN / search helper / MPN hit, 1 = PN starts with
    the query, 2 = any other match."""
    q = normalize_text(query).strip()
    qs = strip_dividers(q)
    fields = dict(row_fields(row))
    for key in _DIRECT_KEYS:
        v = normalize_text(fields.get(key, "")).strip()
        if v and (v == q or (qs and strip_dividers(v) == qs)):
            return 0
    pn = strip_dividers(fields.get("pn", ""))
    if qs and pn.startswith(qs):
        return 1
    return 2


def _natural_key(text):
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", normalize_text(text))]


def search_rows(rows, query, limit=None, mode="all"):
    """Rows matching every query token (or any, with mode='any'), best first."""
    hits = [r for r in rows if row_matches(r, query, mode)]
    hits.sort(key=lambda r: (match_rank(r, query),
                             _natural_key(value_text(r.get("Part Number"))),
                             _natural_key(value_text(r.get("Revision")))))
    if limit is not None:
        hits = hits[:max(0, int(limit))]
    return hits
