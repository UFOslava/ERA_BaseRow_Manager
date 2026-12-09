"""BOM problems finder: computed fields, the shipped rules, definition storage and the MCP tools."""
import asyncio
import json
from unittest.mock import MagicMock

import pytest

from app.baserow_client import ProblemScanner, evaluate_condition, item_computed_fields
from app.mcp_server import create_mcp_server


def _mfg(*names):
    return [{"id": i + 1, "value": n} for i, n in enumerate(names)]


BOM_ROWS = [
    # Electrical COTS with an MPN, no manufacturer -> flagged
    {"id": 1, "Part Number": "40-00001", "Full PN": "40-00001 Rev.A", "Item description": "Resistor 10k",
     "External Part Number": "RC0603-10K", "Manufacturer": [], "State": [{"id": 1, "value": "Production Use"}]},
    # Mechanical COTS with the TBD placeholder only -> flagged
    {"id": 2, "Part Number": "20-00002", "Full PN": "20-00002 Rev.A", "Item description": "Screw M3",
     "Manufacturer": _mfg("TBD"), "State": [{"id": 3, "value": "Unknown"}]},
    # "TBD (Wheels)" also counts as a placeholder -> flagged
    {"id": 3, "Part Number": "20-00003", "Full PN": "20-00003 Rev.A", "Item description": "Wheel",
     "Manufacturer": _mfg("TBD (Wheels)"), "State": []},
    # Real manufacturer next to TBD -> fine
    {"id": 4, "Part Number": "40-00004", "Full PN": "40-00004 Rev.A", "External Part Number": "X1",
     "Manufacturer": _mfg("TBD", "Murata"), "State": []},
    # Custom part (30-) with TBD -> flagged too (TBD counts in every category)
    {"id": 5, "Part Number": "30-00005", "Full PN": "30-00005 Rev.A", "Manufacturer": _mfg("TBD"), "State": []},
    # EOL COTS with an MPN and no manufacturer -> skipped
    {"id": 6, "Part Number": "40-00006", "Full PN": "40-00006 Rev.A", "External Part Number": "OLD-1",
     "Manufacturer": [], "State": [{"id": 5, "value": "EOL"}]},
    # COTS with nothing at all -> not flagged (no sourcing info to go on)
    {"id": 7, "Part Number": "40-00007", "Full PN": "40-00007 Rev.A", "Manufacturer": [], "State": []},
    # COTS with only a source link -> flagged
    {"id": 8, "Part Number": "20-00008", "Full PN": "20-00008 Rev.A", "Source URL": "https://example.com/p",
     "Manufacturer": [], "State": []},
]


class _Client:
    table_bom, table_assembly, table_instructions = "508", "701", "5770"

    def _get_all_rows(self, table_id, params=None):
        return BOM_ROWS if table_id == self.table_bom else []


def test_item_computed_fields():
    fields, notes = item_computed_fields(BOM_ROWS[1])
    assert fields["has_manufacturer"] == "false"
    assert fields["has_placeholder_manufacturer"] == "true"
    assert fields["pn_prefix"] == "20"
    assert "TBD" in notes["has_manufacturer"]

    fields, notes = item_computed_fields(BOM_ROWS[0])
    assert fields["has_sourcing_info"] == "true"
    assert notes["has_manufacturer"] == "MPN RC0603-10K but no manufacturer"

    assert item_computed_fields(BOM_ROWS[3])[0]["has_manufacturer"] == "true"
    assert item_computed_fields(BOM_ROWS[5])[0]["is_retired"] == "true"


def test_evaluate_condition_computes_fields_when_not_given():
    rule = {"field": "has_placeholder_manufacturer", "operator": "equals", "value": "true"}
    assert evaluate_condition(BOM_ROWS[1], rule)
    assert not evaluate_condition(BOM_ROWS[0], rule)


def test_shipped_missing_manufacturer_rule(tmp_path):
    scanner = ProblemScanner(data_dir=str(tmp_path))
    defs = scanner.load_definitions()
    assert {d["id"] for d in defs} >= {"stale_revision_reference", "missing_manufacturer"}

    problems, details = scanner.compute(_Client(), defs)
    flagged = sorted(pid for pid, names in problems.items() if "Missing Manufacturer" in names)
    assert flagged == [1, 2, 3, 5, 8]
    assert details[2][0] == {"id": "missing_manufacturer", "name": "Missing Manufacturer",
                             "detail": "placeholder manufacturer (TBD)"}
    assert details[8][0]["detail"] == "source link but no manufacturer"


def test_settings_edits_live_in_data_dir_and_new_defaults_still_appear(tmp_path):
    scanner = ProblemScanner(data_dir=str(tmp_path))
    defaults = scanner.load_defaults()
    assert scanner.definitions_path == str(tmp_path / "problem_definitions.json")

    # Owner deletes the stale-revision default and adds a rule of their own.
    mine = {"id": "rule_1", "name": "Mine", "rule": {"field": "Part Number", "operator": "equals", "value": "x"}}
    kept = [d for d in defaults if d["id"] != "stale_revision_reference"] + [mine]
    assert scanner.save_definitions(kept)
    ids = [d["id"] for d in scanner.load_definitions()]
    assert "stale_revision_reference" not in ids and "rule_1" in ids

    # A later release ships a new default: it shows up; the deleted one stays deleted.
    new_default = {"id": "brand_new", "name": "New", "rule": {"field": "is_retired", "operator": "equals", "value": "true"}}
    scanner.load_defaults = lambda: defaults + [new_default]
    ids = [d["id"] for d in scanner.load_definitions()]
    assert "brand_new" in ids and "stale_revision_reference" not in ids


def test_reset_during_scan_discards_the_stale_result(tmp_path):
    scanner = ProblemScanner(data_dir=str(tmp_path))
    import threading
    gate = threading.Event()

    class SlowClient(_Client):
        def _get_all_rows(self, table_id, params=None):
            gate.wait(5)
            return super()._get_all_rows(table_id, params)

    scanner.start_scan(SlowClient())
    scanner.reset()  # a write lands mid-scan
    gate.set()
    assert scanner.wait(5)
    assert scanner.status == "pending" and scanner.problems == {}

    assert scanner.ensure_results(_Client()) == "completed"
    assert "Missing Manufacturer" in scanner.problems[1]


@pytest.fixture
def problem_client(tmp_path):
    client = MagicMock()
    client.table_bom, client.table_assembly, client.table_instructions = "508", "701", "5770"
    client._get_all_rows.side_effect = _Client()._get_all_rows
    client.scanner = ProblemScanner(data_dir=str(tmp_path))
    return client


def test_mcp_list_problem_definitions(problem_client):
    async def run():
        server = create_mcp_server(problem_client)
        res = await server.call_tool("list_problem_definitions", {})
        data = json.loads(res.content[0].text)
        assert "missing_manufacturer" in [d["id"] for d in data["definitions"]]
    asyncio.run(run())


def test_mcp_find_bom_problems(problem_client):
    async def run():
        server = create_mcp_server(problem_client)
        res = await server.call_tool("find_bom_problems", {"definition_id": "missing_manufacturer"})
        data = json.loads(res.content[0].text)
        assert data["total"] == 5
        group = data["definitions"][0]
        assert group["id"] == "missing_manufacturer"
        assert [i["full_pn"] for i in group["items"]] == [
            "20-00002 Rev.A", "20-00003 Rev.A", "20-00008 Rev.A", "30-00005 Rev.A", "40-00001 Rev.A"]
        assert group["items"][0]["state"] == "Unknown"

        res = await server.call_tool("find_bom_problems", {"definition_id": "missing_manufacturer", "category": "40"})
        data = json.loads(res.content[0].text)
        assert [i["id"] for i in data["definitions"][0]["items"]] == [1]

        res = await server.call_tool("find_bom_problems", {"definition_id": "nope"})
        assert "error" in json.loads(res.content[0].text)
    asyncio.run(run())
