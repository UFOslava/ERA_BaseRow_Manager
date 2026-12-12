"""TBD prices and manufacturers: flags, the list endpoint, and incomplete cost totals."""
import asyncio
import io
import json
from unittest.mock import MagicMock, patch

import openpyxl

from app.inventory_report import generate_inventory_report, item_unit_price
from app.tbd import item_tbd, price_is_known, tbd_by_id, tbd_summary

STATE_EOL = [{"id": 5, "value": "EOL"}]

BOM_ROWS = [
    # 1 product, built here: no price needed
    {"id": 1, "Part Number": "80-00001", "Full PN": "80-00001 Rev.A", "Item description": "Product",
     "Price per unit": "0.00000", "Manufacturer": [{"id": 9, "value": "ERA"}]},
    # 2 priced part
    {"id": 2, "Part Number": "20-00002", "Full PN": "20-00002 Rev.A", "Item description": "Screw",
     "Price per unit": "1.50000", "Manufacturer": [{"id": 1, "value": "Bossard"}]},
    # 3 price stored as 0 -> TBD; manufacturer TBD placeholder
    {"id": 3, "Part Number": "20-00003", "Full PN": "20-00003 Rev.A", "Item description": "Fitting",
     "Price per unit": "0.00000", "Manufacturer": [{"id": 2, "value": "TBD"}]},
    # 4 empty price -> TBD
    {"id": 4, "Part Number": "40-00004", "Full PN": "40-00004 Rev.A", "Item description": "LED",
     "Price per unit": None, "Manufacturer": [{"id": 3, "value": "Kingbright"}]},
    # 5 purchase kit with a price; its only child (6) needs no price of its own
    {"id": 5, "Part Number": "20-00005", "Full PN": "20-00005 Rev.A", "Item description": "Cable kit",
     "Price per unit": 12, "Purchase Kit": True, "Manufacturer": [{"id": 1, "value": "Bossard"}]},
    {"id": 6, "Part Number": "20-00006", "Full PN": "20-00006 Rev.A", "Item description": "Cable in kit",
     "Price per unit": 0, "Manufacturer": [{"id": 1, "value": "Bossard"}]},
    # 7 EOL part with no price -> skipped
    {"id": 7, "Part Number": "20-00007", "Full PN": "20-00007 Rev.A", "Item description": "Old part",
     "Price per unit": 0, "Manufacturer": [{"id": 2, "value": "TBD"}], "State": STATE_EOL},
    # 8 blackbox with children and no price -> needs a price
    {"id": 8, "Part Number": "55-00008", "Full PN": "55-00008 Rev.A", "Item description": "Bought module",
     "Price per unit": 0, "Blackbox": True, "Manufacturer": [{"id": 1, "value": "Bossard"}]},
    {"id": 9, "Part Number": "20-00009", "Full PN": "20-00009 Rev.A", "Item description": "Inside module",
     "Manufacturer": [{"id": 1, "value": "Bossard"}]},
]
ASSEMBLY_ROWS = [
    {"id": 101, "Item": [{"id": 1}], "Contains": [{"id": 2}], "Amount of Times": 4},
    {"id": 102, "Item": [{"id": 1}], "Contains": [{"id": 3}], "Amount of Times": 1},
    {"id": 103, "Item": [{"id": 1}], "Contains": [{"id": 4}], "Amount of Times": 2},
    {"id": 104, "Item": [{"id": 1}], "Contains": [{"id": 5}], "Amount of Times": 1},
    {"id": 105, "Item": [{"id": 5}], "Contains": [{"id": 6}], "Amount of Times": 3},
    {"id": 106, "Item": [{"id": 1}], "Contains": [{"id": 8}], "Amount of Times": 1},
    {"id": 107, "Item": [{"id": 8}], "Contains": [{"id": 9}], "Amount of Times": 1},
]


def _mock_client():
    c = MagicMock()
    c.table_bom = 508
    c.table_assembly = 701
    c._get_all_rows.side_effect = lambda t: BOM_ROWS if str(t) == "508" else ASSEMBLY_ROWS
    c.get_uoms.return_value = []
    return c


def test_zero_and_empty_prices_are_not_known():
    assert price_is_known({"Price per unit": "1.5"})
    assert not price_is_known({"Price per unit": "0.00000"})
    assert not price_is_known({"Price per unit": None})
    assert not price_is_known({"Price per unit": ""})
    assert item_unit_price({"Price per unit": 0}) is None
    assert item_unit_price({"Price per unit": 20, "Lot Size": 10}) == 2


def test_tbd_flags_per_item():
    flags = tbd_by_id(BOM_ROWS, ASSEMBLY_ROWS)
    price_tbd = sorted(i for i, f in flags.items() if f["price"])
    mfr_tbd = sorted(i for i, f in flags.items() if f["manufacturer"])
    # 1 built product, 6 kit content, 7 EOL, 9 blackbox content: no price needed
    assert price_tbd == [3, 4, 8]
    assert mfr_tbd == [3]


def test_part_used_in_a_kit_and_on_its_own_still_needs_a_price():
    rows = BOM_ROWS + [{"id": 20, "Part Number": "80-00020", "Full PN": "80-00020 Rev.A", "Price per unit": 0}]
    edges = ASSEMBLY_ROWS + [{"id": 200, "Item": [{"id": 20}], "Contains": [{"id": 6}], "Amount of Times": 1}]
    assert tbd_by_id(rows, edges)[6]["price"] is True


def test_item_tbd_without_edges_treats_item_as_a_loose_part():
    assert item_tbd(BOM_ROWS[2]) == {"price": True, "manufacturer": True}
    assert item_tbd(BOM_ROWS[0], has_children=True) == {"price": False, "manufacturer": False}


def test_tbd_summary_counts_and_lists():
    s = tbd_summary(BOM_ROWS, ASSEMBLY_ROWS)
    assert s["price_count"] == 3
    assert s["manufacturer_count"] == 1
    assert s["item_count"] == 3
    assert [e["full_pn"] for e in s["price"]] == ["20-00003 Rev.A", "40-00004 Rev.A", "55-00008 Rev.A"]
    assert s["manufacturer"][0] == {"id": 3, "full_pn": "20-00003 Rev.A", "description": "Fitting"}


def test_tbd_endpoint():
    with patch("app.main.BaserowClient") as cls:
        inst = cls.return_value
        inst.table_bom = 508
        inst.table_assembly = 701
        inst._get_all_rows.side_effect = lambda t: BOM_ROWS if str(t) == "508" else ASSEMBLY_ROWS
        from app.main import create_app
        app = create_app()
        with app.test_client() as c:
            resp = c.get("/api/bom/tbd")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["price_count"] == 3 and data["manufacturer_count"] == 1
    assert data["old_rev_count"] == 0 and data["old_rev"] == []


def test_inventory_report_marks_tbd_prices_and_incomplete_totals():
    wb = openpyxl.load_workbook(generate_inventory_report(_mock_client(), item_id=1, target_build_qty=1))
    ws1 = wb["Nested BOM Requirements"]
    by_pn = {}
    total_label = None
    for r in range(5, ws1.max_row + 1):
        pn = ws1.cell(row=r, column=2).value
        if pn:
            by_pn[pn.replace("└── ", "").strip()] = ws1.cell(row=r, column=8).value
        lbl = ws1.cell(row=r, column=1).value
        if isinstance(lbl, str) and lbl.startswith("Total Assembly Cost"):
            total_label = lbl
    assert by_pn["20-00002 Rev.A"] == 1.5
    assert by_pn["20-00003 Rev.A"] == "TBD"
    assert by_pn["40-00004 Rev.A"] == "TBD"
    assert by_pn["55-00008 Rev.A"] == "TBD"
    assert by_pn["20-00006 Rev.A"] in ("", None)  # kit content: paid with the kit, not TBD
    assert total_label == "Total Assembly Cost (incomplete: 3 parts with TBD price):"

    ws2 = wb["Flat BOM Requirements"]
    labels = [ws2.cell(row=r, column=1).value for r in range(5, ws2.max_row + 1)]
    assert "Total Summary (incomplete: 3 parts with TBD price):" in labels


def test_inventory_report_total_label_unchanged_when_all_priced():
    rows = [
        {"id": 1, "Part Number": "80-00001", "Full PN": "80-00001 Rev.A"},
        {"id": 2, "Part Number": "20-00002", "Full PN": "20-00002 Rev.A", "Price per unit": 2},
    ]
    edges = [{"id": 1, "Item": [{"id": 1}], "Contains": [{"id": 2}], "Amount of Times": 1}]
    c = MagicMock()
    c.table_bom, c.table_assembly = 508, 701
    c._get_all_rows.side_effect = lambda t: rows if t == 508 else edges
    c.get_uoms.return_value = []
    wb = openpyxl.load_workbook(generate_inventory_report(c, item_id=1))
    labels = [wb["Nested BOM Requirements"].cell(row=r, column=1).value for r in range(5, 8)]
    assert "Total Assembly Cost:" in labels


def test_export_marks_tbd_lines_and_incomplete_total():
    with patch("app.main.BaserowClient") as cls:
        inst = cls.return_value
        inst.table_bom = 508
        inst.table_assembly = 701
        inst._get_all_rows.side_effect = lambda t: BOM_ROWS if str(t) == "508" else ASSEMBLY_ROWS
        inst.get_item.return_value = {
            "id": 1, "Part Number": "80-00001", "Revision": "A",
            "contained_items": [
                {"id": 2, "part_number": "20-00002", "quantity": 4, "price": "1.50000", "Image": []},
                {"id": 3, "part_number": "20-00003", "quantity": 1, "price": "0.00000", "Image": []},
            ],
        }
        from app.main import create_app
        app = create_app()
        with app.test_client() as c:
            resp = c.get("/api/bom/items/1/export")
    assert resp.status_code == 200
    ws = openpyxl.load_workbook(io.BytesIO(resp.data)).active
    assert ws.cell(row=2, column=6).value == 1.5
    assert ws.cell(row=3, column=6).value == "TBD"
    assert ws.cell(row=4, column=4).value == "Total Sum (incomplete: 1 line with TBD price)"
    assert ws.cell(row=4, column=7).value == 6.0


def test_mcp_inventory_summary_reports_incomplete_cost():
    from app.mcp_server import create_mcp_server
    client = _mock_client()
    client._find_item = None
    with patch("app.mcp_server._find_item_by_pn_or_id", return_value=BOM_ROWS[0]):
        server = create_mcp_server(client)
        res = asyncio.run(server.call_tool("get_inventory_summary", {"part_number_or_id": "1"}))
    data = json.loads(res.content[0].text)
    assert data["cost_complete"] is False
    assert data["tbd_price_count"] == 3
    lines = {p["part_number"]: p for p in data["required_parts"]}
    assert lines["20-00003"]["price_tbd"] is True and lines["20-00003"]["unit_price"] is None
    assert lines["20-00006"]["price_tbd"] is False  # kit content
    assert lines["20-00002"]["subtotal_cost"] == 6.0
    # 4 x 1.5 = 6 is the only known cost: the kit is exploded into its content here
    assert data["total_estimated_unit_bom_cost"] == 6.0


def test_real_client_tree_item_and_mcp_details_carry_tbd(monkeypatch):
    from app.baserow_client import BaserowClient
    from app.mcp_server import create_mcp_server
    from tests.fake_baserow import FakeBaserow, TABLE_ENV, TABLE_BOM, TABLE_ASSEMBLY, STATES

    for k, v in TABLE_ENV.items():
        monkeypatch.setenv(k, v)
    fake = FakeBaserow()
    client = fake.attach(BaserowClient())
    fake.add_row(TABLE_BOM, {"Part Number": "55-00001", "Revision": "A", "Item description": "Tray",
                             "State": [STATES["Production Use"]], "Price per unit": 0}, row_id=10)
    fake.add_row(TABLE_BOM, {"Part Number": "20-00001", "Revision": "A", "Item description": "Screw",
                             "State": [STATES["Production Use"]], "Price per unit": 0}, row_id=11)
    fake.add_row(TABLE_BOM, {"Part Number": "20-00002", "Revision": "A", "Item description": "Nut",
                             "State": [STATES["Production Use"]], "Price per unit": 0.2}, row_id=12)
    fake.add_row(TABLE_ASSEMBLY, {"Item": [10], "Contains": [11], "Amount of Times": 4}, row_id=101)
    fake.add_row(TABLE_ASSEMBLY, {"Item": [10], "Contains": [12], "Amount of Times": 4}, row_id=102)

    tree = client.get_bom_tree()
    root = next(n for n in tree if n["id"] == 10)
    assert root["tbd"] == {"price": False, "manufacturer": False}
    kids = {c["id"]: c["tbd"] for c in root["children"]}
    assert kids == {11: {"price": True, "manufacturer": False}, 12: {"price": False, "manufacturer": False}}

    top = client.get_top_level_items(state=None)
    assert top["items"][0]["tbd"] == {"price": False, "manufacturer": False}

    assert client.get_item(11)["tbd"] == {"price": True, "manufacturer": False}
    assert client.get_item(10)["tbd"]["price"] is False

    server = create_mcp_server(client)
    res = asyncio.run(server.call_tool("get_item_details", {"part_number_or_id": "11"}))
    assert json.loads(res.content[0].text)["tbd"] == {"price": True, "manufacturer": False}


# ---------------------------------------------------------------- Old rev marker
STATES = {
    "Released": [{"id": 1, "value": "Released"}],
    "Development": [{"id": 2, "value": "Development"}],
    "Superseded": [{"id": 3, "value": "Superseded"}],
}
REV_ROWS = [
    {"id": 1, "Part Number": "55-00001", "Revision": "A", "State": STATES["Development"]},   # active, points at Rev.A
    {"id": 2, "Part Number": "55-00002", "Revision": "A", "State": STATES["Superseded"]},    # superseded: skipped
    {"id": 3, "Part Number": "55-00003", "Revision": "A", "State": STATES["Released"]},      # points at current Rev.B
    {"id": 10, "Part Number": "50-00007", "Revision": "A", "State": STATES["Superseded"]},
    {"id": 11, "Part Number": "50-00007", "Revision": "B", "State": STATES["Released"]},
]
REV_EDGES = [
    {"id": 1, "Item": [{"id": 1}], "Contains": [{"id": 10}]},
    {"id": 2, "Item": [{"id": 2}], "Contains": [{"id": 10}]},
    {"id": 3, "Item": [{"id": 3}], "Contains": [{"id": 11}]},
]


def test_old_rev_flags_only_active_assemblies_on_an_older_revision():
    from app.old_rev import old_rev_by_id
    assert old_rev_by_id(REV_ROWS, REV_EDGES) == {1: ["50-00007 Rev.A -> current 50-00007 Rev.B"]}


def test_old_rev_summary_and_mcp_find_flagged_items():
    from app.tbd import old_rev_summary
    from app.mcp_server import create_mcp_server
    s = old_rev_summary(REV_ROWS, REV_EDGES)
    assert s["old_rev_count"] == 1
    assert s["old_rev"][0]["detail"] == "50-00007 Rev.A -> current 50-00007 Rev.B"

    c = _mock_client()
    server = create_mcp_server(c)
    data = json.loads(asyncio.run(server.call_tool("find_flagged_items", {})).content[0].text)
    counts = {g["kind"]: g["count"] for g in data["groups"]}
    assert counts == {"price_tbd": 3, "manufacturer_tbd": 1, "old_rev": 0}

    data = json.loads(asyncio.run(server.call_tool("find_flagged_items", {"kind": "price_tbd", "category": "40"})).content[0].text)
    assert [i["full_pn"] for i in data["groups"][0]["items"]] == ["40-00004 Rev.A"]

    data = json.loads(asyncio.run(server.call_tool("find_flagged_items", {"kind": "nope"})).content[0].text)
    assert "error" in data


def test_real_client_item_page_shows_old_rev(monkeypatch):
    from app.baserow_client import BaserowClient
    from tests.fake_baserow import FakeBaserow, TABLE_ENV, TABLE_BOM, TABLE_ASSEMBLY, STATES as FS

    for k, v in TABLE_ENV.items():
        monkeypatch.setenv(k, v)
    fake = FakeBaserow()
    client = fake.attach(BaserowClient())
    fake.add_row(TABLE_BOM, {"Part Number": "55-00001", "Revision": "A", "State": [FS["Development"]]}, row_id=1)
    fake.add_row(TABLE_BOM, {"Part Number": "50-00007", "Revision": "A", "State": [FS["Superseded"]]}, row_id=10)
    fake.add_row(TABLE_BOM, {"Part Number": "50-00007", "Revision": "B", "State": [FS["Released"]]}, row_id=11)
    fake.add_row(TABLE_ASSEMBLY, {"Item": [1], "Contains": [10], "Amount of Times": 1}, row_id=101)

    assert client.get_item(1)["old_rev"] == ["50-00007 Rev.A -> current 50-00007 Rev.B"]
    tree = client.get_bom_tree()
    assert next(n for n in tree if n["id"] == 1)["old_rev"] == ["50-00007 Rev.A -> current 50-00007 Rev.B"]


def test_old_rev_treats_an_item_without_state_as_development():
    from app.old_rev import old_rev_by_id
    rows = [
        {"id": 1, "Part Number": "55-00001", "Revision": "A"},  # no State: Development
        {"id": 10, "Part Number": "50-00007", "Revision": "A", "State": STATES["Superseded"]},
        {"id": 11, "Part Number": "50-00007", "Revision": "B"},  # no State: Development, more current than Superseded
    ]
    edges = [{"id": 1, "Item": [{"id": 1}], "Contains": [{"id": 10}]}]
    assert old_rev_by_id(rows, edges) == {1: ["50-00007 Rev.A -> current 50-00007 Rev.B"]}
