"""
Production requirements: how much of each item the production targets need.
Uses a fake client with in-memory rows; nothing talks to Baserow.
"""
import os
import time

import pytest

from app import production_requirements as pr
from app.production_requirements import (
    ProductionRequirements, compute_requirements, desired_table_rows, parse_quantity, plan_table_sync,
    sync_table, targets_from_items,
)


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


@pytest.mark.parametrize("raw,expected", [(None, 0.0), ("", 0.0), ("5", 5.0), (2.5, 2.5),
                                          ("x", None), (-1, None), ("nan", None), ("inf", None)])
def test_parse_quantity(raw, expected):
    assert parse_quantity(raw) == expected


def test_targets_come_from_the_production_target_field():
    rows = [dict(r) for r in BOM]
    rows[1]["Production Target"] = "20"
    rows[0]["Production Target"] = 5
    rows[2]["Production Target"] = "0"
    rows[3]["Production Target"] = "junk"
    assert targets_from_items(rows) == [{"item_id": 1, "quantity": 5}, {"item_id": 2, "quantity": 20}]
    default = compute_requirements(rows, EDGES, UOMS)
    assert sum(r["required"] for r in default["by_item"][3]) == 150


def _bom_with_targets():
    rows = [dict(r) for r in BOM]
    rows[0]["Production Target"] = "5"
    rows[1]["Production Target"] = "20.00"
    return rows


# ---------------------------------------------------------------------- table sync

def _stored(row_id, item, target, fields):
    return {"id": row_id, "Item": [{"id": item, "value": "x"}], "Target": [{"id": target, "value": "y"}],
            **{k: (f"{v:.4f}" if isinstance(v, (int, float)) else v) for k, v in fields.items()
               if k not in ("Item", "Target")}}


def test_sync_plan_writes_only_changed_rows():
    desired = desired_table_rows(compute_requirements(BOM, EDGES, UOMS, TARGETS)["by_item"])
    keys = sorted(desired)
    existing = [_stored(100 + n, k[0], k[1], desired[k]) for n, k in enumerate(keys)]
    creates, updates, deletes = plan_table_sync(existing, desired)
    assert (creates, updates, deletes) == ([], [], [])  # Baserow's "6.0000" strings equal 6

    changed = [dict(e) for e in existing]
    changed[0]["Required"] = "999.0000"
    stale = {"id": 500, "Item": [{"id": 7}], "Target": [{"id": 1}], "Name": "old"}
    dup = dict(existing[1], id=501)
    blank = {"id": 502, "Item": [], "Target": [], "Name": ""}  # Baserow's sample row
    creates, updates, deletes = plan_table_sync(changed[1:] + [changed[0], stale, dup, blank], desired)
    assert creates == []
    assert [u["id"] for u in updates] == [100]
    assert sorted(deletes) == [500, 501, 502]

    creates, _, _ = plan_table_sync([], desired)
    assert len(creates) == len(desired)
    screw_nova = desired[(3, 1)]
    assert screw_nova["Item"] == [3] and screw_nova["Target"] == [1] and screw_nova["Required"] == 30
    assert screw_nova["Name"] == "20-00001 Rev.A for 80-00001 Rev.A"


class FakeClient:
    table_bom = 508
    table_assembly = 701
    token = "x"
    api_url = "http://baserow.test"
    headers = {"Authorization": "Token test"}

    def __init__(self, bom=None, table_rows=None):
        self.calls = 0
        self.bom = bom if bom is not None else _bom_with_targets()
        self.table_rows = table_rows if table_rows is not None else []
        self.sent = []

    def _get_all_rows(self, table_id, filters=None):
        if table_id == self.table_bom:
            self.calls += 1
            return self.bom
        if str(table_id) == "777":
            return self.table_rows
        return EDGES

    def get_uoms(self):
        return UOMS

    def _send(self, method, url, retries, backoff, **kwargs):
        self.sent.append((method, url, kwargs.get("json")))

        class R:
            def raise_for_status(self):
                pass
        return R()


def test_sync_table_batches_and_skips_the_audit_hook(monkeypatch):
    import app.mcp_write_guard as guard
    monkeypatch.setattr(guard, "record_raw_write", lambda *a, **k: pytest.fail("audited"))
    client = FakeClient()
    by_item = compute_requirements(client.bom, EDGES, UOMS)["by_item"]
    result = sync_table(client, by_item, tid="777")
    assert result == {"created": 9, "updated": 0, "deleted": 0}
    method, url, payload = client.sent[0]
    assert method == "POST" and url.endswith("/table/777/batch/?user_field_names=true")
    assert len(payload["items"]) == 9
    assert sync_table(client, by_item) is None  # no table configured


@pytest.fixture
def store(tmp_path):
    audit = tmp_path / "audit_log.jsonl"
    return ProductionRequirements(audit_log_path=str(audit)), audit


def test_calculation_writes_the_table_when_configured(store, monkeypatch):
    reqs, _ = store
    monkeypatch.setenv("BASEROW_TABLE_PRODUCTION_REQUIREMENTS", "777")
    client = FakeClient()
    reqs.start(client)
    assert reqs.wait(5)
    item = reqs.for_item(3)
    assert item["total_required"] == 150 and item["stale"] is False and item["target_count"] == 2
    assert reqs.last_sync == {"created": 9, "updated": 0, "deleted": 0}
    assert reqs.for_item(2)["own_target"] == 20


def test_table_write_failure_keeps_results_and_reports_it(store, monkeypatch):
    reqs, _ = store
    monkeypatch.setenv("BASEROW_TABLE_PRODUCTION_REQUIREMENTS", "777")

    class Refusing(FakeClient):
        def _send(self, *a, **k):
            raise RuntimeError("field missing")

    reqs.start(Refusing())
    reqs.wait(5)
    assert reqs.status == "completed"
    assert reqs.for_item(3)["total_required"] == 150
    assert "not saved to Baserow" in reqs.last_error


def test_audited_write_makes_results_stale(store):
    reqs, audit = store
    client = FakeClient()
    reqs.start(client)
    reqs.wait(5)
    assert reqs.stale_reason() is None
    audit.write_text("{}\n")
    assert reqs.stale_reason() == "BOM changed"
    reqs.start(client)
    reqs.wait(5)
    assert reqs.stale_reason() is None
    reqs.reset()
    assert reqs.stale_reason() == "recalculation requested"


def test_request_on_stale_results_recalculates_in_background(store):
    reqs, _ = store
    client = FakeClient()
    first = reqs.for_item(3, client)
    assert first["stale"] is True  # nothing calculated yet
    reqs.wait(5)
    assert client.calls == 1
    assert reqs.for_item(3, client)["total_required"] == 150
    assert client.calls == 1  # fresh: no second calculation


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
def api(monkeypatch):
    from app.baserow_client import BaserowClient
    bom = _bom_with_targets()
    updates = []

    def fake_update(self, item_id, data):
        updates.append((item_id, data))
        for row in bom:
            if row["id"] == item_id:
                row.update(data)
        return {"id": item_id, **data}

    monkeypatch.setattr(BaserowClient, "_get_all_rows", lambda self, table_id, filters=None:
                        bom if str(table_id) == str(self.table_bom) else EDGES)
    monkeypatch.setattr(BaserowClient, "get_uoms", lambda self: UOMS)
    monkeypatch.setattr(BaserowClient, "update_item", fake_update)
    from app.mcp_write_guard import GuardedClient
    monkeypatch.setattr(GuardedClient, "_snapshot", lambda self, table, row_id: None)  # no network
    from app.main import create_app
    app = create_app()
    with app.test_client() as c:
        c.updates = updates
        yield c


def _fresh(api, url):
    data = None
    for _ in range(20):  # the audit entry of a write triggers one more recalculation
        data = api.get(url).get_json()
        pr.get_requirements().wait(5)
        if not data["stale"]:
            break
    return data


def test_api_item_requirements(api):
    data = _fresh(api, "/api/bom/items/3/production-requirements")
    assert data["total_required"] == 150
    assert [r["target_full_pn"] for r in data["rows"]] == ["55-00001 Rev.A", "80-00001 Rev.A"]
    summary = api.get("/api/bom/production-targets").get_json()
    assert [t["full_pn"] for t in summary["targets"]] == ["80-00001 Rev.A", "55-00001 Rev.A"]


def test_api_set_one_target_is_an_audited_item_edit(api, isolated_audit_log):
    _fresh(api, "/api/bom/production-targets")
    resp = api.post("/api/bom/production-targets", json={"item_id": 4, "quantity": 3})
    assert resp.status_code == 200
    assert api.updates == [(4, {"Production Target": 3.0})]
    assert "production-targets" in isolated_audit_log.read_text()
    data = _fresh(api, "/api/bom/items/4/production-requirements")
    assert data["own_target"] == 3


def test_api_replace_list_clears_left_out_targets(api):
    _fresh(api, "/api/bom/production-targets")
    resp = api.post("/api/bom/production-targets", json={"targets": [{"item_id": 2, "quantity": 7}]})
    assert resp.get_json()["targets"] == [{"item_id": 2, "quantity": 7.0}]
    assert sorted(api.updates, key=lambda u: u[0]) == [(1, {"Production Target": None}),
                                                       (2, {"Production Target": 7.0})]


def test_api_bad_bodies_are_400(api):
    assert api.post("/api/bom/production-targets", json={"item_id": 2, "quantity": -4}).status_code == 400
    assert api.post("/api/bom/production-targets", json={"item_id": "a", "quantity": 1}).status_code == 400
    assert api.post("/api/bom/production-targets", json={"nope": 1}).status_code == 400
    assert api.updates == []


def test_api_recalculate(api):
    resp = api.post("/api/bom/production-requirements/recalculate")
    assert resp.status_code == 200 and resp.get_json()["status"] == "running"
    pr.get_requirements().wait(5)


# ---------------------------------------------------------------------- MCP tool

def test_mcp_get_production_requirements():
    import asyncio
    import json
    from unittest.mock import patch
    from app.mcp_server import create_mcp_server

    fake = FakeClient()

    async def _run():
        server = create_mcp_server(fake)
        with patch("app.mcp_server._find_item_by_pn_or_id", return_value=BOM[2]):
            res = await server.call_tool("get_production_requirements", {"part_number_or_id": "20-00001", "refresh": True})
        item = json.loads(res.content[0].text)
        assert item["total_required"] == 150 and item["full_pn"] == "20-00001 Rev.A"
        res = await server.call_tool("get_production_requirements", {})
        summary = json.loads(res.content[0].text)
        assert [t["item_id"] for t in summary["targets"]] == [1, 2]

    asyncio.run(_run())


# ---------------------------------------------------------------------- schema

def test_requirements_table_is_left_out_of_backups(monkeypatch):
    from app.backup_manager import resolve_backup_tables
    from app.baserow_init import ERA_SCHEMA_DEFINITIONS
    monkeypatch.setenv("BASEROW_TABLE_PRODUCTION_REQUIREMENTS", "777")
    assert "Production Requirements" in ERA_SCHEMA_DEFINITIONS
    assert "Production Requirements" not in resolve_backup_tables()["tables"]
    bom_fields = {f["name"] for f in ERA_SCHEMA_DEFINITIONS["BOM"]["fields"]}
    assert "Production Target" in bom_fields


def test_migration_dry_run_and_apply():
    from unittest.mock import MagicMock, patch
    from app import migrate_production as mig

    def resp(data):
        r = MagicMock()
        r.json.return_value = data
        r.raise_for_status.return_value = None
        return r

    def fake_get(url, **kw):
        if url.endswith("/tables/database/9/"):
            return resp([{"id": 508, "name": "BOM"}])
        return resp([{"id": 1, "name": "Full PN", "primary": True}])

    with patch("requests.get", side_effect=fake_get), patch("requests.post") as post:
        table, actions = mig.ensure_requirements_table("http://b", {}, "9", "508", apply=False)
        assert table is None and actions == ["create table 'Production Requirements'"]
        assert mig.ensure_target_field("http://b", {}, "508", apply=False) == ["add field 'Production Target' to the items table"]
        post.assert_not_called()

    created = {"id": 900}
    fields_new_table = [{"id": 11, "name": "Name", "primary": True}, {"id": 12, "name": "Notes"}, {"id": 13, "name": "Active"}]

    def fake_get_apply(url, **kw):
        if url.endswith("/tables/database/9/"):
            return resp([])
        return resp(fields_new_table)

    with patch("requests.get", side_effect=fake_get_apply), \
         patch("requests.post", return_value=resp(created)) as post, \
         patch("requests.delete", return_value=resp({})) as delete:
        table, actions = mig.ensure_requirements_table("http://b", {}, "9", "508", apply=True)
    assert table == "900"
    specs = [c.kwargs["json"] for c in post.call_args_list[1:]]
    links = [s for s in specs if s["type"] == "link_row"]
    assert [s["name"] for s in links] == ["Item", "Target"]
    assert all(s["has_related_field"] is False and s["link_row_table_id"] == 508 for s in links)
    assert delete.call_count == 2  # Baserow's sample Notes and Active fields
