"""
revision_assessment.py
The QI-001 revision assessment (plan "ERA BOM - Revision assessment dialog - plan 2026-11-22"),
shared by the web route POST /api/bom/items/<id>/revision and the MCP tool create_item_revision.

- questionnaire(): the stable payload both front ends render (questions, pre-fills, where-used,
  allowed dispositions, what a valid assessment requires). Returned when no assessment is given.
- build_record(): validates a submitted assessment and returns the JSON record that is stored on
  the new revision ('Revision Assessment' field) and in the audit log.
"""

import json
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple

from app.qi_rules import (
    ASSESSMENT_QI,
    DISPOSITION_OPTIONS,
    assessment_questions,
    assessment_violation,
    canonical_disposition,
    evaluate_assessment,
    fff_enforcement,
    normalize_answer,
    pn_prefix,
)

ASSESSMENT_FIELD = "Revision Assessment"
PATIENT_CONTACTING_FIELD = "Patient contacting"

REQUIRES = [
    "change_description",
    "change_reference",
    "answers (every question id listed in questions)",
    "old_disposition (one of allowed_dispositions unless override is given)",
    "override (justification text) when going against a binding red or amber result",
    "confirmed_by_user: true, only after the user has seen and confirmed the assessment",
]


def _state_name(item: Dict[str, Any]) -> str:
    raw = item.get("State")
    if isinstance(raw, list) and raw:
        raw = raw[0]
    if isinstance(raw, dict):
        return str(raw.get("value") or "")
    return str(raw or "")


def _label(row: Optional[Dict[str, Any]]) -> str:
    if not row:
        return ""
    if row.get("Full PN"):
        return str(row["Full PN"])
    pn, rev = row.get("Part Number") or "", row.get("Revision") or ""
    return f"{pn} Rev.{rev}" if rev else str(pn)


def where_used(client: Any, item_id: Any) -> Dict[str, Any]:
    """Direct parents, top products and WI steps that use the item."""
    from app.migrate_qi001 import _where_used, _wi_references
    try:
        rows = client.get_items()
        edges = client._get_all_rows(client.table_assembly)
        steps = client._get_all_rows(client.table_instructions)
    except Exception:
        return {"parents": [], "top_products": [], "wi_steps": 0, "error": "where-used unavailable"}
    rows = rows if isinstance(rows, list) else []
    by_id = {r.get("id"): r for r in rows if isinstance(r, dict)}
    usage = _where_used([r for r in rows if isinstance(r, dict)] or [{"id": item_id}],
                        edges if isinstance(edges, list) else []).get(item_id, {"parents": [], "top": []})
    refs = _wi_references(steps if isinstance(steps, list) else [])
    return {
        "parents": [_label(by_id.get(i)) or str(i) for i in usage["parents"]],
        "top_products": [_label(by_id.get(i)) or str(i) for i in usage["top"]],
        "wi_steps": len(refs.get(item_id, [])),
    }


def questionnaire(client: Any, item: Dict[str, Any]) -> Dict[str, Any]:
    prefix = pn_prefix(item.get("Part Number"))
    state = _state_name(item)
    patient = bool(item.get(PATIENT_CONTACTING_FIELD))
    questions = assessment_questions(prefix, state, patient)
    return {
        "assessment_required": True,
        "qi": ASSESSMENT_QI,
        "item": {
            "id": item.get("id"),
            "full_pn": _label(item),
            "category_prefix": prefix,
            "lifecycle_state": state,
            "patient_contacting": patient,
            "serialized": bool(item.get("Serialized")),
            "critical_component": bool(item.get("Critical component")),
        },
        "questions": questions,
        "prefill": {q["id"]: q["prefill"] for q in questions if q.get("prefill")},
        "where_used": where_used(client, item.get("id")),
        "allowed_dispositions": list(DISPOSITION_OPTIONS),
        "enforcement": fff_enforcement(),
        "requires": REQUIRES,
    }


def build_record(
    client: Any,
    item: Dict[str, Any],
    assessment: Dict[str, Any],
    old_disposition: Any,
    change_reference: Any,
    via: str,
    user: str,
) -> Tuple[Optional[Dict[str, Any]], Optional[str], Dict[str, Any]]:
    """(record, error, evaluation). On error nothing may be written."""
    if not isinstance(assessment, dict):
        return None, "assessment must be an object.", {}
    prefix = pn_prefix(item.get("Part Number"))
    state = _state_name(item)
    answers = {k: normalize_answer(v) for k, v in (assessment.get("answers") or {}).items()}
    evaluation = evaluate_assessment(prefix, state, answers)
    if evaluation["missing"]:
        return None, f"The assessment is missing answers: {', '.join(evaluation['missing'])} (yes, no or not_sure).", evaluation

    description = str(assessment.get("change_description") or "").strip()
    if not description:
        return None, "assessment.change_description is required: describe the change.", evaluation
    change_reference = str(change_reference or assessment.get("change_reference") or "").strip()
    if not change_reference:
        return None, "change_reference is required: a CR/PR/ECO number or a short reason, plus the date.", evaluation

    disposition = canonical_disposition(old_disposition)
    if disposition is None:
        return None, f"old_disposition must be one of: {', '.join(DISPOSITION_OPTIONS)}.", evaluation

    override = str(assessment.get("override") or "").strip() or None
    violation = assessment_violation(evaluation, disposition)
    if violation and not override:
        return None, f"{violation} Give an override justification to continue anyway.", evaluation
    if assessment.get("confirmed_by_user") is not True:
        return None, "confirmed_by_user must be true: show the assessment to the user and get their confirmation first.", evaluation

    record = {
        "qi": ASSESSMENT_QI,
        "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "user": user or "unknown",
        "via": via,
        "change_description": description,
        "change_reference": change_reference,
        "answers": answers,
        "result": evaluation["result"],
        "binding": evaluation["binding"],
        "reason": evaluation["reason"],
        "lifecycle_state_at_change": state,
        "enforcement": evaluation["enforcement"],
        "old_revision": _label(item),
        "old_revision_disposition": disposition,
        "parents_affected": where_used(client, item.get("id")).get("parents", []),
        "override": {"against": violation, "justification": override} if violation else None,
        "confirmed_by_user": True,
    }
    return record, None, evaluation


def store_record(client: Any, new_item_id: Any, record: Dict[str, Any]) -> None:
    client.update_item(new_item_id, {ASSESSMENT_FIELD: json.dumps(record, ensure_ascii=False, indent=1)})


def read_record(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    raw = item.get(ASSESSMENT_FIELD)
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return {"unparsed": str(raw)}
