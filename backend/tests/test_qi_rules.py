import json
"""QI-001 Rev.A rules: lifecycle, disposition, revisions and item format checks."""

import pytest

from app.qi_rules import (
    DISPOSITION_OPTIONS,
    canonical_disposition,
    canonical_state,
    get_next_revision_str,
    is_valid_pn,
    is_valid_revision,
    next_revision_after,
    software_version_error,
    state_requires_disposition,
)
from app.mcp_server import _build_item_payload


class _Client:
    """Minimal client surface used by _build_item_payload."""

    table_bom = "508"
    states_map = {
        name: {"id": i, "name": name}
        for i, name in enumerate(("Development", "Released", "Superseded", "EOL", "Obsolete"), start=7)
    }

    def get_state_id(self, name):
        entry = self.states_map.get(name)
        return [entry["id"]] if entry else []

    def resolve_disposition(self, value):
        return 501

    def get_select_options(self, table, field):
        return [{"id": 501, "value": "Use up"}]


def test_revision_alphabet_sequence():
    assert get_next_revision_str("") == "A"
    assert get_next_revision_str("A") == "B"
    assert get_next_revision_str("H") == "J"
    assert get_next_revision_str("Y") == "AA"
    assert get_next_revision_str("AA") == "AB"
    assert get_next_revision_str("AY") == "BA"
    assert next_revision_after(["A", "B"]) == "C"
    assert next_revision_after(["S"]) == "T"  # legacy letter still sorts sensibly


@pytest.mark.parametrize("bad", ["I", "O", "Q", "S", "X", "Z", "123", "AAA"])
def test_invalid_revisions_rejected(bad):
    assert not is_valid_revision(bad)
    with pytest.raises(ValueError):
        get_next_revision_str(bad)


def test_pn_and_software_version_rules():
    assert is_valid_pn("40-00001")
    assert is_valid_pn("10-123456")
    assert not is_valid_pn("40-1")
    assert not is_valid_pn("ME-CHAS-001")
    assert software_version_error("2026.11.19") is None
    assert software_version_error("2026-11-19")


def test_state_and_disposition_rules():
    assert canonical_state("development") == "Development"
    assert canonical_state("Engineerig Use") is None
    assert state_requires_disposition("Superseded")
    assert state_requires_disposition("EOL")
    assert not state_requires_disposition("Released")
    assert canonical_disposition("scrap") == "Scrap"
    assert canonical_disposition("nope") is None


def test_released_requires_both_release_fields():
    client = _Client()
    payload, err = _build_item_payload(
        client, None, description="Board", lifecycle_state="Released",
        released_by="A. Britva", released_date="2026-11-19", part_number="50-00001",
    )
    assert err is None, err
    assert payload["Released by"] == "A. Britva"
    assert payload["Released date"] == "2026-11-19"

    payload, err = _build_item_payload(
        client, None, description="Board", lifecycle_state="Released", part_number="50-00001",
    )
    assert payload == {}
    assert "released_by" in err


def test_disposition_is_required_only_for_superseded_and_eol():
    client = _Client()
    payload, err = _build_item_payload(
        client, None, description="Old board", lifecycle_state="EOL", disposition="Scrap",
        part_number="50-00002",
    )
    assert err is None, err
    assert payload["Disposition"] == 501

    payload, err = _build_item_payload(
        client, None, description="Old board", lifecycle_state="EOL", part_number="50-00002",
    )
    assert payload == {}
    assert "disposition is required" in err

    payload, err = _build_item_payload(
        client, None, description="New board", lifecycle_state="Development", disposition="Scrap",
        part_number="50-00003",
    )
    assert payload == {}
    assert "only allowed" in err


def test_software_version_is_category_60_only():
    client = _Client()
    payload, err = _build_item_payload(
        client, None, description="Firmware", lifecycle_state="Development",
        software_version="2026.11.19", part_number="60-00001",
    )
    assert err is None, err
    assert payload["Software version"] == "2026.11.19"

    payload, err = _build_item_payload(
        client, None, description="Board", lifecycle_state="Development",
        software_version="2026.11.19", part_number="50-00004",
    )
    assert payload == {}
    assert "category 60" in err

    payload, err = _build_item_payload(
        client, None, description="Firmware", lifecycle_state="Development",
        software_version="19/11/2026", part_number="60-00002",
    )
    assert payload == {}
    assert "YYYY.MM.DD" in err


def test_description_may_not_be_empty():
    client = _Client()
    payload, err = _build_item_payload(client, None, description="   ", part_number="50-00005")
    assert payload == {}
    assert "must not be empty" in err


def _row(i, pn, rev, state, desc="x", disp=None):
    row = {"id": i, "Part Number": pn, "Revision": rev, "Item description": desc, "State": [{"value": state}]}
    if disp:
        row["Disposition"] = {"value": disp}
    return row


def test_annex_c1_mapping():
    from app.migrate_qi001 import _propose_states
    rows = [
        _row(1, "50-00001", "A", "Production Use"),          # latest, in use -> Development
        _row(2, "50-00002", "A", "Engineerig Use"),          # latest, in use -> Development
        _row(3, "50-00003", "A", "Finish Stock (Use Up)"),   # superseded by B -> Use up
        _row(4, "50-00003", "B", "Production Use"),
        _row(5, "50-00004", "A", "Do Not Use (Discard)"),    # superseded by B -> Scrap
        _row(6, "50-00004", "B", "Engineerig Use"),
        _row(7, "50-00005", "A", "Production Use"),          # rule 1 catches Production Use with a newer rev
        _row(8, "50-00005", "B", "EOL"),                     # latest + EOL -> EOL, Use up, review
        _row(9, "50-00006", "A", "Unknown"),                 # latest + Unknown -> kept, review
        _row(10, "50-00007", "A", "Do Not Use (Discard)"),   # latest, disposition-only: not covered
        _row(11, "50-00008", "A", "Superseded", disp="Rework"),
    ]
    report = {r["id"]: r for r in _propose_states(rows)}
    assert report[1]["proposed_state"] == "Development" and not report[1]["needs_review"]
    assert report[2]["proposed_state"] == "Development"
    assert (report[3]["proposed_state"], report[3]["proposed_disposition"]) == ("Superseded", "Use up")
    assert (report[5]["proposed_state"], report[5]["proposed_disposition"]) == ("Superseded", "Scrap")
    assert (report[7]["proposed_state"], report[7]["proposed_disposition"]) == ("Superseded", "Hold")
    assert report[7]["review_list"] == "superseded_hold"
    assert (report[8]["proposed_state"], report[8]["proposed_disposition"]) == ("EOL", "Use up")
    assert report[8]["review_list"] == "eol"
    assert report[9]["proposed_state"] == "Unknown" and report[9]["review_list"] == "unknown"
    assert not report[9]["changes"]
    assert report[10]["proposed_state"] == "Do Not Use (Discard)" and report[10]["review_list"] == "not_covered"
    assert (report[11]["proposed_state"], report[11]["proposed_disposition"]) == ("Superseded", "Rework")
    assert not report[11]["changes"]
    # Nothing becomes Released (D-10 open).
    assert all(r["proposed_state"] != "Released" for r in report.values())


def test_unknown_items_carry_where_used_and_conflicts_are_reported():
    from app.migrate_qi001 import _propose_states, _conflicts
    rows = [
        _row(1, "80-00000", "A", "Production Use"),
        _row(2, "55-00010", "A", "Production Use"),
        _row(3, "40-00001", "A", "Unknown"),
        _row(4, "40-00002", "A", "Production Use"),   # superseded by rev B but still in a current BOM
        _row(5, "40-00002", "B", "Production Use"),
    ]
    edges = [
        {"id": 100, "Item": [{"id": 1}], "Contains": [{"id": 2}]},
        {"id": 101, "Item": [{"id": 2}], "Contains": [{"id": 3}]},
        {"id": 102, "Item": [{"id": 2}], "Contains": [{"id": 4}]},
    ]
    steps = [{"id": 900, "Parent Item": [{"id": 2}], "Toll Map": '[{"item_id": 4, "qty": 1, "toll": true}]'}]
    report = _propose_states(rows, edges, steps)
    unknown = next(r for r in report if r["id"] == 3)
    assert unknown["where_used"]["parents"] == ["55-00010 Rev.A"]
    assert unknown["where_used"]["top_products"] == ["80-00000 Rev.A"]
    assert unknown["where_used"]["in_80_products"] is True

    conflicts = _conflicts(report, rows, edges, steps)
    assert [c["id"] for c in conflicts] == [4]
    c = conflicts[0]
    assert c["newest_revision"] == "40-00002 Rev.B" and c["auto_fixed"] == 2
    edge = next(r for r in c["references"] if r["kind"] == "BOM edge")
    assert edge["ref_id"] == 102 and edge["_patch"] == {"Contains": [5]}
    assert edge["parent_description"] == "x"
    step = next(r for r in c["references"] if r["kind"] == "WI step")
    assert step["ref_id"] == 900 and json.loads(step["_patch"]["Toll Map"])[0]["item_id"] == 5


def test_conflicts_keep_history_and_flag_duplicates():
    from app.migrate_qi001 import _propose_states, _conflicts
    rows = [
        _row(1, "55-00001", "A", "Production Use"),      # current parent, already has rev B too
        _row(2, "55-00002", "A", "Production Use"),      # old parent revision ...
        _row(3, "55-00002", "B", "Production Use"),      # ... superseded by this one
        _row(4, "40-00002", "A", "Production Use"),
        _row(5, "40-00002", "B", "Production Use"),
    ]
    edges = [
        {"id": 1, "Item": [{"id": 1}], "Contains": [{"id": 4}]},
        {"id": 2, "Item": [{"id": 1}], "Contains": [{"id": 5}]},
        {"id": 3, "Item": [{"id": 2}], "Contains": [{"id": 4}]},   # history: parent is Superseded
    ]
    report = _propose_states(rows, edges, [])
    conflicts = {c["id"]: c for c in _conflicts(report, rows, edges, [])}
    refs = {r["ref_id"]: r for r in conflicts[4]["references"]}
    assert refs[1]["action"].startswith("review") and refs[1]["_patch"] is None
    assert refs[3]["action"] == "history, kept"
    assert 2 not in conflicts   # 55-00002 Rev.A is used by nobody current


def test_owner_obsolete_list_and_unknown_in_use():
    from app.migrate_qi001 import _propose_states
    rows = [
        _row(1, "80-00000", "A", "Production Use"),
        _row(2, "20-00010", "A", "Unknown"),            # screw used in the product -> Development
        _row(3, "20-00011", "A", "Unknown"),            # unused -> stays for review
        _row(4, "40-00022", "A", "Production Use"),     # SMT resistor on the obsolete list
        _row(5, "55-00003", "A", "Unknown"),            # Unknown sub-assembly used by the product
        _row(6, "20-00012", "A", "Unknown"),            # ... and its Unknown child
    ]
    edges = [
        {"id": 1, "Item": [{"id": 1}], "Contains": [{"id": 2}]},
        {"id": 2, "Item": [{"id": 1}], "Contains": [{"id": 5}]},
        {"id": 3, "Item": [{"id": 5}], "Contains": [{"id": 6}]},
    ]
    report = {r["id"]: r for r in _propose_states(rows, edges, [], obsolete={"40-00022": "SMT"})}
    assert report[2]["proposed_state"] == "Development" and report[2]["review_list"] is None
    assert report[3]["proposed_state"] == "Unknown" and report[3]["review_list"] == "unknown"
    assert (report[4]["proposed_state"], report[4]["rule"]) == ("Obsolete", "owner-obsolete")
    assert report[5]["proposed_state"] == "Development"
    assert report[6]["proposed_state"] == "Development"


def test_obsolete_list_file_is_valid():
    from app.migrate_qi001 import _load_obsolete
    from app.qi_rules import is_valid_pn
    listed = _load_obsolete()
    assert listed and all(is_valid_pn(pn) for pn in listed)


def test_aml_proposals_use_to_review():
    from app.migrate_qi001 import _propose_approved_manufacturers
    bom = [
        {"id": 1, "Part Number": "40-00001", "Revision": "A", "Manufacturer": [{"id": 5, "value": "TI"}],
         "External Part Number": "LM317"},
        {"id": 2, "Part Number": "40-00002", "Revision": "A", "External Part Number": "X1"},
        {"id": 3, "Part Number": "40-00003", "Revision": "A", "Manufacturer": [{"id": 123, "value": "TBD"}]},
        {"id": 5, "Part Number": "20-00005", "Revision": "A", "Manufacturer": [{"id": 77, "value": "TBD (Wheels)"}]},
        {"id": 4, "Part Number": "40-00004", "Revision": "A",
         "Manufacturer": [{"id": 5, "value": "TI"}, {"id": 6, "value": "ST"}], "External Part Number": "Y"},
    ]
    props = _propose_approved_manufacturers(bom, [], [])
    by_item = {}
    for p in props:
        by_item.setdefault(p["item_id"], []).append(p["status"])
    assert by_item[1] == ["Approved"]
    assert by_item[2] == ["missing manufacturer"]   # not imported; problems finder
    assert by_item[3] == ["missing manufacturer"]
    assert by_item[5] == ["missing manufacturer"]
    assert by_item[4] == ["To review", "To review"]
    relaxed = _propose_approved_manufacturers(bom, [], [], one_approved=False)
    assert [p["status"] for p in relaxed if p["item_id"] == 4] == ["Approved", "Approved"]


# ---------------------------------------------------------------- revision assessment (Annex A.1)
from app.qi_rules import assessment_questions, assessment_violation, evaluate_assessment

_NO = {k: "no" for k in ("mpn", "q1", "q2", "q3", "q4", "q5", "q6", "q7")}


def test_assessment_questions_depend_on_category_and_state():
    ids = lambda qs: [q["id"] for q in qs]
    assert ids(assessment_questions("40", "Development")) == ["mpn", "q1", "q2", "q3", "q4", "q5", "q6", "q7", "coexist"]
    assert ids(assessment_questions("30", "Released")) == ["q1", "q2", "q3", "q4", "q5", "q6", "q7"]
    assert assessment_questions("60", "Development") == []
    q6 = next(q for q in assessment_questions("30", "Released", patient_contacting=True) if q["id"] == "q6")
    assert q6["prefill"] == "yes"


def test_assessment_results():
    green = evaluate_assessment("30", "Released", dict(_NO), "released_only")
    assert (green["result"], green["binding"], green["default_disposition"]) == ("green", True, "Use up")

    amber = evaluate_assessment("30", "Released", {**_NO, "q7": "yes"}, "released_only")
    assert amber["result"] == "amber" and amber["allowed_dispositions"] == ["Rework", "Scrap", "Return to supplier"]
    assert assessment_violation(amber, "Use up") and not assessment_violation(amber, "Scrap")

    red = evaluate_assessment("30", "Released", {**_NO, "q2": "not_sure"}, "released_only")
    assert red["result"] == "red" and red["binding"] and assessment_violation(red, "Use up")

    mpn = evaluate_assessment("40", "Released", {**_NO, "mpn": "yes"}, "released_only")
    assert mpn["result"] == "red" and "D-07" in mpn["reason"]

    assert evaluate_assessment("60", "Development", {}, "released_only")["result"] == "software"
    assert evaluate_assessment("30", "Released", {"q1": "no"}, "released_only")["missing"] == ["q2", "q3", "q4", "q5", "q6", "q7"]


def test_red_on_development_items_is_advisory_unless_both_stay_in_use():
    answers = {**_NO, "q3": "yes"}
    assert evaluate_assessment("30", "Development", answers, "released_only")["missing"] == ["coexist"]
    advisory = evaluate_assessment("30", "Development", {**answers, "coexist": "no"}, "released_only")
    assert advisory["result"] == "red" and not advisory["binding"] and assessment_violation(advisory, "Use up") is None
    binding = evaluate_assessment("30", "Development", {**answers, "coexist": "yes"}, "released_only")
    assert binding["binding"]
    always = evaluate_assessment("30", "Development", answers, "always")
    assert always["binding"] and not always["missing"]

def test_owner_decisions_override_rules():
    from app.migrate_qi001 import _apply_decisions, _propose_states
    rows = [
        _row(1, "30-00013", "A", "EOL"),
        _row(2, "20-00010", "A", "Unknown"),
        _row(3, "40-00022", "A", "Production Use"),
        _row(4, "40-00001", "A", "Production Use"),
        _row(5, "40-00001", "A", "Do Not Use (Discard)"),   # duplicate PN + revision
    ]
    report = _propose_states(rows, [], [], obsolete={"40-00022": "SMT"})
    decisions = {"items": {
        "30-00013 Rev.A": {"state": "Obsolete", "why": "replaced"},
        "20-00010 Rev.A": {"state": "Development"},
        "40-00022 Rev.A": {"state": "Development"},
        "99-99999 Rev.A": {"state": "Obsolete"},
        "40-00001 Rev.A": {"state": "Obsolete", "id": 5},
    }}
    unmatched = _apply_decisions(report, decisions)
    by_id = {r["id"]: r for r in report}
    assert unmatched == ["99-99999 Rev.A"]
    assert (by_id[1]["proposed_state"], by_id[1]["proposed_disposition"]) == ("Obsolete", "")
    assert by_id[1]["review_list"] is None and not by_id[1]["needs_review"]
    assert by_id[2]["proposed_state"] == "Development" and by_id[2]["changes"]
    assert by_id[3]["proposed_state"] == "Development" and by_id[3]["rule"] == "owner-decision"
    assert by_id[4]["proposed_state"] == "Development" and by_id[5]["proposed_state"] == "Obsolete"


def test_decisions_file_is_valid():
    from app.migrate_qi001 import _load_decisions
    from app.qi_rules import LIFECYCLE_STATES, is_valid_pn
    data = _load_decisions()
    assert data["items"]
    for key, decision in data["items"].items():
        pn, _, rev = key.partition(" Rev.")
        assert is_valid_pn(pn) and rev
        assert decision["state"] in LIFECYCLE_STATES
    assert all(isinstance(r["edge_id"], int) for r in data["remove_bom_edges"])
