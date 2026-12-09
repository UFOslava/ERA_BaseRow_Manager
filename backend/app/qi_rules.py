"""
qi_rules.py
QI-001 Rev.A item rules shared by the Baserow client, the MCP tools and the migration:
lifecycle states (D-08), disposition (D-09), revision letters and item format checks.

Pure functions and constants only: no I/O, no imports from the rest of the app.
"""

import re
from datetime import date, datetime
from typing import Iterable, List, Optional

# ----------------------------------------------------------------------------- lifecycle (D-08)

STATE_DEVELOPMENT = "Development"
STATE_RELEASED = "Released"
STATE_SUPERSEDED = "Superseded"
STATE_EOL = "EOL"
STATE_OBSOLETE = "Obsolete"

# Canonical item lifecycle states, in lifecycle order.
LIFECYCLE_STATES = (
    STATE_DEVELOPMENT,   # current revision, design not released
    STATE_RELEASED,      # approved for production and sale
    STATE_SUPERSEDED,    # replaced by a newer revision of the same PN
    STATE_EOL,           # phase-out without a successor
    STATE_OBSOLETE,      # no use, no stock; history only
)

# Transition-only aliases: legacy spellings that resolve to a canonical state when the
# States table has no row with the legacy name. New write paths never use these names.
LEGACY_STATE_ALIASES = {
    "engineerig use": STATE_DEVELOPMENT,
    "engineering use": STATE_DEVELOPMENT,
}

# States in which an item must carry a disposition (and the only ones that may).
STATES_REQUIRING_DISPOSITION = (STATE_SUPERSEDED, STATE_EOL)

# ----------------------------------------------------------------------------- approved manufacturers (D-07)

AML_APPROVED = "Approved"
AML_TO_REVIEW = "To review"
# "To review" marks a migrated row nobody has checked yet; "Not approved" would read as rejected.
AML_STATUSES = (AML_APPROVED, "Alternate", "Not approved", AML_TO_REVIEW)
ONE_APPROVED_SETTING = "ERA_AML_ONE_APPROVED_PER_REVISION"


def one_approved_per_revision() -> bool:
    """D-07 = C: at most one Approved MPN per item revision. A setting so it can be relaxed later."""
    import os
    return os.getenv(ONE_APPROVED_SETTING, "true").strip().lower() not in ("0", "false", "no", "off")


# ----------------------------------------------------------------------------- disposition (D-09)

DISPOSITION_OPTIONS = ("Use up", "Rework", "Scrap", "Return to supplier", "Hold")


def canonical_disposition(value: Optional[str]) -> Optional[str]:
    """The canonical spelling of a disposition (case/whitespace-insensitive), or None if unknown."""
    if value is None:
        return None
    wanted = " ".join(str(value).split()).lower()
    return next((d for d in DISPOSITION_OPTIONS if d.lower() == wanted), None)


def canonical_state(name: Optional[str]) -> Optional[str]:
    """The canonical state matching `name` case-insensitively, or None (legacy names -> None)."""
    if not name:
        return None
    wanted = str(name).strip().lower()
    return next((s for s in LIFECYCLE_STATES if s.lower() == wanted), None)


def state_requires_disposition(state_name: Optional[str]) -> bool:
    return canonical_state(state_name) in STATES_REQUIRING_DISPOSITION


def is_released(state_name: Optional[str]) -> bool:
    return canonical_state(state_name) == STATE_RELEASED


# ----------------------------------------------------------------------------- revisions

# I, O, Q, S, X and Z are never used as revision letters.
REVISION_ALPHABET = "ABCDEFGHJKLMNPRTUVWY"
REVISION_RE = re.compile(r"^[A-HJ-NPRTUVWY]{1,2}$")
MAX_REVISION_LENGTH = 2


def is_valid_revision(rev: Optional[str]) -> bool:
    return bool(rev) and bool(REVISION_RE.match(str(rev)))


def validate_revision(rev: Optional[str]) -> str:
    """Return the revision unchanged when valid, else raise ValueError explaining the alphabet."""
    if not is_valid_revision(rev):
        raise ValueError(
            f"Invalid revision {rev!r}: a revision is one or two letters from "
            f"{REVISION_ALPHABET} (I, O, Q, S, X and Z are not used)."
        )
    return str(rev)


def get_next_revision_str(rev_str: Optional[str]) -> str:
    """
    Next revision letter in the QI-001 alphabet ABCDEFGHJKLMNPRTUVWY:
    '' -> A, A -> B, H -> J, Y -> AA, AA -> AB, AY -> BA (base-20 carry, bijective).
    Raises ValueError for an invalid input revision (e.g. I, O, Q, S, X, Z, digits) and when
    the two-letter space is exhausted (after YY).
    """
    if rev_str is None or str(rev_str).strip() == "":
        return REVISION_ALPHABET[0]
    rev = validate_revision(str(rev_str).strip())
    digits = [REVISION_ALPHABET.index(c) for c in rev]
    i = len(digits) - 1
    while i >= 0:
        if digits[i] < len(REVISION_ALPHABET) - 1:
            digits[i] += 1
            break
        digits[i] = 0
        i -= 1
    else:
        digits.insert(0, 0)
    nxt = "".join(REVISION_ALPHABET[d] for d in digits)
    if len(nxt) > MAX_REVISION_LENGTH:
        raise ValueError(f"No revision after {rev!r}: revisions are limited to two letters.")
    return nxt


def revision_sort_key(rev: str):
    """Order revisions by length, then letters (A < B < ... < Y < Z < AA)."""
    rev = str(rev or "").strip().upper()
    return (len(rev), rev)


def next_revision_after(existing: Iterable[str]) -> str:
    """
    The revision that follows every revision in `existing`. Non-alphabetic values are
    ignored. When the highest existing revision is valid this is get_next_revision_str of
    it; when it is a legacy letter outside the alphabet (e.g. 'S', 'Z') it is the smallest
    valid revision that sorts after it ('S' -> 'T', 'Z' -> 'AA').
    """
    revs = [str(r).strip().upper() for r in existing if r and str(r).strip().isalpha()]
    if not revs:
        return REVISION_ALPHABET[0]
    highest = max(revs, key=revision_sort_key)
    if is_valid_revision(highest):
        return get_next_revision_str(highest)
    for candidate in _all_revisions():
        if revision_sort_key(candidate) > revision_sort_key(highest):
            return candidate
    raise ValueError(f"No valid revision sorts after {highest!r}: revisions are limited to two letters.")


def _all_revisions() -> List[str]:
    out = list(REVISION_ALPHABET)
    out += [a + b for a in REVISION_ALPHABET for b in REVISION_ALPHABET]
    return out


# ----------------------------------------------------------------------------- format checks (7)

PN_PREFIXES = ("10", "20", "30", "40", "50", "55", "60", "70", "80", "90", "99")
PN_RE = re.compile(r"^(10|20|30|40|50|55|60|70|80|90|99)-\d{5,}$")
SOFTWARE_PREFIX = "60"
SOFTWARE_VERSION_RE = re.compile(r"^\d{4}\.\d{2}\.\d{2}$")
ISO_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def is_valid_pn(pn: Optional[str]) -> bool:
    return bool(pn) and bool(PN_RE.match(str(pn).strip()))


def pn_prefix(pn: Optional[str]) -> str:
    return str(pn or "").strip()[:2]


def software_version_error(value: str) -> Optional[str]:
    """None when `value` is a valid YYYY.MM.DD software version, else an error message."""
    text = str(value).strip()
    if SOFTWARE_VERSION_RE.match(text):
        try:
            datetime.strptime(text, "%Y.%m.%d")
            return None
        except ValueError:
            pass
    return f"Invalid software_version {value!r}: use the format YYYY.MM.DD (e.g. '2026.11.19')."


def released_date_error(value: str) -> Optional[str]:
    """None when `value` is an ISO date (YYYY-MM-DD), else an error message."""
    text = str(value).strip()
    try:
        if len(text) == 10:
            date.fromisoformat(text)
            return None
    except ValueError:
        pass
    return f"Invalid released_date {value!r}: use the ISO format YYYY-MM-DD (e.g. '2026-11-19')."


def contains_iso_date(text: Optional[str]) -> bool:
    return bool(text) and bool(ISO_DATE_RE.search(str(text)))
