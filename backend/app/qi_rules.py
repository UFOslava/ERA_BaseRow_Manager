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


# ----------------------------------------------------------------------------- revision assessment (Annex A.1)
# Plan: "ERA BOM - Revision assessment dialog - plan 2026-11-22.md", sections 3-6.

ASSESSMENT_QI = "QI-001 Rev.A"
ANSWER_VALUES = ("yes", "no", "not_sure")
ASSESSMENT_QUESTIONS = (
    ("q1", "Is the new revision not interchangeable with the old one in every assembly where it is "
           "used, including spares for units already built (blind-pull test)?"),
    ("q2", "Did a mounting or interface dimension, connector type, pinout or electrical rating change?"),
    ("q3", "Did the material, surface finish or manufacturing process change in a way that can affect "
           "form, fit, function, appearance or biocompatibility?"),
    ("q4", "Does the change alter the item's specification: performance, reliability, electrical "
           "rating or safety characteristics?"),
    ("q5", "Would a customer, technician or inspector be able to tell the difference?"),
    ("q6", "Is the item patient-contacting, or does the change affect a validated special process?"),
    ("q7", "Is the new revision only one-way interchangeable (new replaces old, old cannot replace new)?"),
)
QUESTION_MPN = ("mpn", "Does the manufacturer part number (MPN) change?")
QUESTION_COEXIST = ("coexist", "Must the old and the new revision both stay in use in current BOMs or units?")
MPN_PREFIXES = ("20", "40")          # COTS: a different MPN is a new PN (D-07)
AMBER_DISPOSITIONS = ("Rework", "Scrap", "Return to supplier")
FFF_ENFORCEMENT_SETTING = "ERA_FFF_ENFORCEMENT"   # released_only (default) | always  (D-05 open)

RESULT_TEXT = {
    "green": "New revision is correct.",
    "amber": "Revision allowed only if old stock is withdrawn (Rework, Scrap or Return to supplier).",
    "red": "New PN required.",
    "software": "Software revision: no form-fit-function questions.",
}


def fff_enforcement() -> str:
    import os
    value = os.getenv(FFF_ENFORCEMENT_SETTING, "released_only").strip().lower()
    return "always" if value == "always" else "released_only"


def normalize_answer(value) -> Optional[str]:
    if value is True:
        return "yes"
    if value is False:
        return "no"
    text = str(value or "").strip().lower().replace(" ", "_").replace("-", "_")
    return {"y": "yes", "n": "no", "unsure": "not_sure", "notsure": "not_sure", "?": "not_sure"}.get(text, text) \
        if text else None


def assessment_questions(prefix: str, state: Optional[str], patient_contacting: bool = False) -> List[dict]:
    """The questions the dialog asks for one item, with pre-fills. Software (60) has none."""
    if prefix == SOFTWARE_PREFIX:
        return []
    out = []
    if prefix in MPN_PREFIXES:
        out.append({"id": QUESTION_MPN[0], "text": QUESTION_MPN[1], "prefill": None})
    for qid, text in ASSESSMENT_QUESTIONS:
        out.append({"id": qid, "text": text, "prefill": "yes" if qid == "q6" and patient_contacting else None})
    if canonical_state(state) != STATE_RELEASED:
        out.append({"id": QUESTION_COEXIST[0], "text": QUESTION_COEXIST[1], "prefill": None,
                    "only_if": "result is red and the item is not Released"})
    return out


def evaluate_assessment(prefix: str, state: Optional[str], answers: dict,
                        enforcement: Optional[str] = None) -> dict:
    """
    Plan section 4. Returns {result, binding, reason, allowed_dispositions, default_disposition,
    missing}. `missing` lists answers still needed; the result is only final when it is empty.
    """
    enforcement = enforcement or fff_enforcement()
    answers = {k: normalize_answer(v) for k, v in (answers or {}).items()}
    released = canonical_state(state) == STATE_RELEASED
    out = {"result": None, "binding": True, "reason": "", "missing": [],
           "allowed_dispositions": list(DISPOSITION_OPTIONS), "default_disposition": "Use up",
           "enforcement": enforcement}

    if prefix == SOFTWARE_PREFIX:
        out.update(result="software", reason=RESULT_TEXT["software"])
        return out

    needed = [q["id"] for q in assessment_questions(prefix, state) if q["id"] != "coexist"]
    bad = [k for k in needed if answers.get(k) not in ANSWER_VALUES]
    if bad:
        out["missing"] = bad
        return out

    flagged = lambda k: answers.get(k) in ("yes", "not_sure")
    if prefix in MPN_PREFIXES and flagged("mpn"):
        result, reason = "red", "The MPN changes on a COTS item: a different MPN is a new PN (D-07)."
    elif any(flagged(k) for k in ("q1", "q2", "q3", "q4", "q5", "q6")):
        hits = [k.upper() for k in ("q1", "q2", "q3", "q4", "q5", "q6") if flagged(k)]
        result, reason = "red", f"{', '.join(hits)} answered yes or not sure: not interchangeable."
    elif flagged("q7"):
        result, reason = "amber", "Q7: only one-way interchangeable."
    else:
        result, reason = "green", "Fully interchangeable."

    binding = enforcement == "always" or released
    if result == "red" and not binding:
        coexist = answers.get("coexist")
        if coexist not in ANSWER_VALUES:
            out.update(result=result, reason=reason, missing=["coexist"])
            return out
        if coexist in ("yes", "not_sure"):
            binding, reason = True, reason + " Old and new must both stay in use, so the result is binding."
        else:
            reason += " Development item: advisory, any change may be a revision."
    if result == "amber":
        out["allowed_dispositions"] = list(AMBER_DISPOSITIONS)
        out["default_disposition"] = "Rework"
    out.update(result=result, binding=binding, reason=f"{RESULT_TEXT[result]} {reason}")
    return out


def assessment_violation(evaluation: dict, disposition: Optional[str]) -> Optional[str]:
    """What the user goes against, if anything (needs an override justification)."""
    if not evaluation.get("binding"):
        return None
    if evaluation.get("result") == "red":
        return "The assessment says a new PN is required."
    if evaluation.get("result") == "amber" and disposition not in AMBER_DISPOSITIONS:
        return f"A one-way change allows only {', '.join(AMBER_DISPOSITIONS)} for the old stock."
    return None
