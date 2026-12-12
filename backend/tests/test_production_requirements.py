"""
Production requirements: how much of each item the production targets need.
Uses a fake client with in-memory rows; nothing talks to Baserow.
"""
import os
import time

import pytest

from app import production_requirements as pr
from app.production_requirements import ProductionRequirements, compute_requirements, normalize_targets


def _link(i):
    return [{"id": i, "value": str(i)}]


def _edge(eid, parent, child, qty=1, measurement=None):
    e = {"id": eid, "Item": _link(parent), "Contains": _link(child), "Amount of Times": qty}
    if measurement is not None:
        e["Measurement"] = measurement
    return e


# 1 Nova (product) contains 1 Nova tip (2) and 1 blackbox module (6) and 0.5 m of cable (5)
# 2 Nova tip contains 4 screws (3) and 1 bracket (4)
# 6 blackbox contains 10 hidden parts (7): never counted
# 4 bracket contains 2 screws (3)
BOM = [
    {"id": 1, "Part Number": "80-00001", "Revision": "A", "Full PN": "80-00001 Rev.A", "Item description": "Nova"},
    {"id": 2, "Part Number": "55-00001", "Revision": "A", "Full PN": "55-00001 Rev.A", "Item description": "Nova tip"},
    {"id": 3, "Part Number": "20-00001", "Revision": "A", "Full PN": "20-00001 Rev.A", "Item description": "Screw M2"},
    {"id": 4, "Part Number": "30-00001", "Revision": "A", "Full PN": "30-00001 Rev.A", "Item description": "Bracket"},
    {"id": 5, "Part Number": "40-00001", "Revision": "A", "Full PN": "40-00001 Rev.A", "Item description": "Cable",
     "Purchase UoM": [{"id": 900, "value": "m"}]},
    {"id": 6, "Part Number": "55-00002", "Revision": "A", "Full PN": "55-00002 Rev.A", "Item description": "Module", "Blackbox": True},
    {"id": 7, "Part Number": "40-00002", "Revision": "A", "Full PN": "40-00002 Rev.A", "Item description": "Hidden"},
]
EDGES = [
    _edge(10, 1, 2, 1),
    _edge(11, 1, 6, 1),
    _edge(12, 1, 5, 1, measurement=500),  # 500 mm in base units
    _edge(13, 2, 3, 4),
    _edge(14, 2, 4, 1),
    _edge(15, 6, 7, 10),
    _edge(16, 4, 3, 2),
]
UOMS = [{"id": 900, "Name": "Meter", "Symbol": "m", "Multiplier to Base": 1000}]
TARGETS = [{"item_id": 2, "quantity": 20}, {"item_id": 1, "quantity": 5}]


def _rows(result, item_id):
    return {r["target_id"]: r for r in result["by_item"].get(item_id, [])}


def test_screws_count_through_every_level_and_every_target():
    result = compute_requirements(BOM, EDGES, UOMS, TARGETS)
    screws = _rows(result, 3)
    # One tip: 4 direct + 2 in the bracket = 6
    assert screws[2]["per_unit"] == 6 and screws[2]["required"] == 120
    assert screws[1]["per_unit"] == 6 and screws[1]["required"] == 30


def test_sub_assembly_target_counts_own_demand_and_demand_inside_products():
    result = compute_requirements(BOM, EDGES, UOMS, TARGETS)
    tips = _rows(result, 2)
    assert tips[2]["per_unit"] == 1 and tips[2]["required"] == 20  # the 20 tips themselves
    assert tips[1]["per_unit"] == 1 and tips[1]["required"] == 5   # one inside each Nova


def test_blackbox_contents_are_not_counted_but_the_blackbox_is():
    result = compute_requirements(BOM, EDGES, UOMS, TARGETS)
    assert _rows(result, 6)[1]["required"] == 5
    assert 7 not in result["by_item"]


def test_measurement_is_converted_to_the_purchase_uom():
    result = compute_requirements(BOM, EDGES, UOMS, TARGETS)
    cable = _rows(result, 5)[1]
    assert cable["per_unit"] == 0.5 and cable["required"] == 2.5 and cable["uom"] == "m"


def test_matches_the_inventory_report_helper():
    from app.inventory_report import build_parent_to_children, consumption_per_unit
    bom_map = {r["id"]: r for r in BOM}
    per_unit = consumption_per_unit(1, build_parent_to_children(EDGES), bom_map)
    assert per_unit == {2: 1.0, 6: 1.0, 5: 500.0, 3: 6.0, 4: 1.0}


def test_cycle_does_not_loop_forever():
    edges = EDGES + [_edge(99, 3, 2, 1)]  # screw "contains" the tip
    result = compute_requirements(BOM, edges, UOMS, [{"item_id": 2, "quantity": 1}])
    assert result["by_item"][3]


def test_missing_target_is_reported_not_raised():
    result = compute_requirements(BOM, EDGES, UOMS, [{"item_id": 12345, "quantity": 3}])
    assert result["targets"][0]["missing"] is True
    assert result["by_item"] == {}


@pytest.mark.parametrize("bad", ["x", [{"item_id": "a", "quantity": 1}], [{"item_id": 1, "quantity": -1}],
                                 [{"item_id": 1, "quantity": "nan"}], [5]])
def test_normalize_rejects_bad_targets(bad):
    targets, err = normalize_targets(bad)
    assert targets is None and err


def test_normalize_sums_duplicates_and_drops_zero():
    targets, err = normalize_targets([{"item_id": 1, "quantity": 2}, {"item_id": "1", "quantity": 3},
                                      {"item_id": 2, "quantity": 0}])
    assert err is None and targets == [{"item_id": 1, "quantity": 5}]


class FakeClient:
    table_bom = 508
    table_assembly = 701
    token = "x"

    def __init__(self):
        self.calls = 0

    def _get_all_rows(self, table_id, filters=None):
        if table_id == self.table_bom:
            self.calls += 1
            return BOM
        return EDGES

    def get_uoms(self):
        return UOMS


@pytest.fixture
def store(tmp_path):
    audit = tmp_path / "audit_log.jsonl"
    return ProductionRequirements(data_dir=str(tmp_path), max_age=600, audit_log_path=str(audit)), audit


def test_results_are_stored_and_survive_a_restart(store, tmp_path):
    reqs, audit = store
    reqs.save_targets(TARGETS)
    client = FakeClient()
    reqs.start(client)
    assert reqs.wait(5)
    item = reqs.for_item(3)
    assert item["total_required"] == 150 and item["stale"] is False and item["target_count"] == 2
    again = ProductionRequirements(data_dir=str(tmp_path), max_age=600, audit_log_path=str(audit))
    assert again.for_item(3)["total_required"] == 150
    assert again.for_item(2)["own_target"] == 20


def test_audited_write_and_target_change_make_results_stale(store):
    reqs, audit = store
    reqs.save_targets(TARGETS)
    client = FakeClient()
    reqs.start(client)
    reqs.wait(5)
    assert reqs.stale_reason() is None
    audit.write_text("{}\n")
    assert reqs.stale_reason() == "BOM changed"
    reqs.start(client)
    reqs.wait(5)
    assert reqs.stale_reason() is None
    reqs.save_targets([{"item_id": 1, "quantity": 1}])
    assert reqs.stale_reason() == "targets changed"


def test_request_on_stale_results_recalculates_in_background(store):
    reqs, audit = store
    reqs.save_targets(TARGETS)
    client = FakeClient()
    first = reqs.for_item(3, client)
    assert first["stale"] is True  # nothing calculated yet
    reqs.wait(5)
    assert client.calls == 1
    assert reqs.for_item(3, client)["total_required"] == 150
    assert client.calls == 1  # fresh: no second calculation


def test_old_results_expire(store):
    reqs, _ = store
    reqs.max_age = 1
    reqs.save_targets(TARGETS)
    reqs.start(FakeClient())
    reqs.wait(5)
    reqs.results["calculated_at"] = time.time() - 5
    assert reqs.stale_reason() == "older than the maximum age"


def test_failed_calculation_is_reported(store):
    reqs, _ = store

    class Broken(FakeClient):
        def _get_all_rows(self, table_id, filters=None):
            raise RuntimeError("Baserow down")

    reqs.start(Broken())
    reqs.wait(5)
    assert reqs.status == "failed" and "Baserow down" in reqs.last_error


# ---------------------------------------------------------------------- REST API

@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("ERA_DATA_DIR", str(tmp_path))
    pr.reset_shared()
    from app.baserow_client import BaserowClient
    monkeypatch.setattr(BaserowClient, "_get_all_rows", lambda self, table_id, filters=None:
                        BOM if str(table_id) == str(self.table_bom) else EDGES)
    monkeypatch.setattr(BaserowClient, "get_uoms", lambda self: UOMS)
    from app.main import create_app
    app = create_app()
    with app.test_client() as c:
        yield c
    pr.reset_shared()


def test_api_set_target_then_read_item(api):
    resp = api.post("/api/bom/production-targets", json={"item_id": 2, "quantity": 20})
    assert resp.status_code == 200 and resp.get_json()["targets"] == [{"item_id": 2, "quantity": 20}]
    api.post("/api/bom/production-targets", json={"item_id": 1, "quantity": 5})
    pr.get_requirements().wait(5)
    data = None
    for _ in range(20):  # the audit entry of the POST may trigger one more recalculation
        data = api.get("/api/bom/items/3/production-requirements").get_json()
        pr.get_requirements().wait(5)
        if not data["stale"]:
            break
    assert data["total_required"] == 150
    assert [r["target_full_pn"] for r in data["rows"]] == ["55-00001 Rev.A", "80-00001 Rev.A"]

    summary = api.get("/api/bom/production-targets").get_json()
    assert [t["full_pn"] for t in summary["targets"]] == ["55-00001 Rev.A", "80-00001 Rev.A"]


def test_api_zero_quantity_removes_target_and_bad_body_is_400(api):
    api.post("/api/bom/production-targets", json={"targets": [{"item_id": 2, "quantity": 3}]})
    resp = api.post("/api/bom/production-targets", json={"item_id": 2, "quantity": 0})
    assert resp.get_json()["targets"] == []
    assert api.post("/api/bom/production-targets", json={"item_id": 2, "quantity": -4}).status_code == 400
    assert api.post("/api/bom/production-targets", json={"nope": 1}).status_code == 400


def test_api_recalculate(api):
    resp = api.post("/api/bom/production-requirements/recalculate")
    assert resp.status_code == 200 and resp.get_json()["status"] == "running"
    pr.get_requirements().wait(5)


# ---------------------------------------------------------------------- MCP tool

def test_mcp_get_production_requirements(tmp_path, monkeypatch):
    import asyncio
    import json
    from unittest.mock import patch
    from app.mcp_server import create_mcp_server

    monkeypatch.setenv("ERA_DATA_DIR", str(tmp_path))
    pr.reset_shared()
    pr.get_requirements().save_targets(TARGETS)
    fake = FakeClient()

    async def _run():
        server = create_mcp_server(fake)
        with patch("app.mcp_server._find_item_by_pn_or_id", return_value=BOM[2]):
            res = await server.call_tool("get_production_requirements", {"part_number_or_id": "20-00001", "refresh": True})
        item = json.loads(res.content[0].text)
        assert item["total_required"] == 150 and item["full_pn"] == "20-00001 Rev.A"
        res = await server.call_tool("get_production_requirements", {})
        summary = json.loads(res.content[0].text)
        assert [t["item_id"] for t in summary["targets"]] == [2, 1]

    try:
        asyncio.run(_run())
    finally:
        pr.reset_shared()
