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


def test_proposal_rules_map_legacy_states():
    from app.migrate_qi001 import _propose_states
    rows = [
        {"id": 1, "Part Number": "50-00001", "Revision": "A", "Item description": "a", "State": [{"value": "Production Use"}]},
        {"id": 2, "Part Number": "50-00002", "Revision": "A", "Item description": "b", "State": [{"value": "Engineerig Use"}]},
        {"id": 3, "Part Number": "50-00003", "Revision": "A", "Item description": "c", "State": [{"value": "Finish Stock (Use Up)"}]},
        {"id": 4, "Part Number": "50-00004", "Revision": "A", "Item description": "d", "State": [{"value": "Do Not Use (Discard)"}]},
        {"id": 5, "Part Number": "50-00005", "Revision": "A", "Item description": "e", "State": [{"value": "EOL"}]},
        {"id": 6, "Part Number": "50-00005", "Revision": "B", "Item description": "f", "State": [{"value": "Unknown"}]},
    ]
    report = {r["id"]: r for r in _propose_states(rows)}
    assert report[1]["proposed_state"] == "Released" and report[1]["needs_review"]
    assert report[2]["proposed_state"] == "Development"
    assert (report[3]["proposed_state"], report[3]["proposed_disposition"]) == ("Superseded", "Use up")
    assert (report[4]["proposed_state"], report[4]["proposed_disposition"]) == ("Superseded", "Scrap")
    assert report[5]["proposed_state"] == "Superseded"  # newer revision exists
    assert report[6]["proposed_state"] == "Unknown" and report[6]["needs_review"]
