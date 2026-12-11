import json
import pytest
import asyncio
from unittest.mock import MagicMock, patch
from app.baserow_client import BaserowClient
from app.mcp_server import create_mcp_server, run_mcp_stdio, run_mcp_sse, start_mcp_background, _find_item_by_pn_or_id

# A fully interchangeable (green) QI-001 revision assessment, confirmed by the user.
GREEN_ASSESSMENT = {
    "change_description": "test change",
    "answers": {k: "no" for k in ("mpn", "q1", "q2", "q3", "q4", "q5", "q6", "q7", "coexist")},
    "confirmed_by_user": True,
}



@pytest.fixture
def mock_client():
    client = MagicMock()
    client.table_bom = "508"
    client.table_assembly = "701"
    client.table_instructions = "5770"
    client.rules = [
        {"prefix": "EL-PCBA", "name": "PCBA", "category": "Electronics"},
        {"prefix": "ME-CHAS", "name": "Chassis", "category": "Mechanical"}
    ]
    # Same shape as BaserowClient.states_map. The legacy names stay during the QI-001
    # transition so the existing rows in the fixture still read back; the canonical states
    # are the ones new writes use.
    client.states_map = {
        name: {"id": sid, "name": name}
        for name, sid in (("Production Use", 1), ("Engineerig Use", 2), ("Unknown", 3),
                          ("Finish Stock (Use Up)", 4), ("EOL", 5), ("Do Not Use (Discard)", 6),
                          ("Development", 7), ("Released", 8), ("Superseded", 9),
                          ("Obsolete", 10))
    }
    client.get_state_id.side_effect = lambda name: BaserowClient.get_state_id(client, name)

    mock_items = [
        {
            "id": 1,
            "Part Number": "ASY-TOP-001",
            "Full PN": "ASY-TOP-001 Rev.A",
            "Revision": "A",
            "Item description": "Top Main Assembly",
            "Category": "Assembly",
            "State": [{"id": 1, "value": "Production Use"}],
            "Blackbox": False,
            "Purchase Kit": False,
            "Price per unit": "150.00",
            "Lot Size": 1,
            "External Part Number": "EXT-ASY-1",
            "Manufacturer": [{"id": 1, "value": "ERA In-House"}],
            "Notes": "Primary production unit",
            "Image": [{"url": "http://img.png"}],
            "Datasheet": [{"url": "http://doc.pdf"}]
        },
        {
            "id": 2,
            "Part Number": "EL-PCBA-001",
            "Full PN": "EL-PCBA-001 Rev.1",
            "Revision": "1",
            "Item description": "Main Control Board",
            "Category": "Electronics",
            "State": [{"id": 2, "value": "Engineerig Use"}],
            "Blackbox": True,
            "Purchase Kit": True,
            "Price per unit": "450.00",
            "Lot Size": 10,
            "External Part Number": "PCB-M1",
            "Manufacturer": [{"id": 2, "value": "BoardMaker Inc"}],
            "Notes": "MCU revision B",
            "Image": [{"url": "http://pcb.png"}],
            "Datasheet": [{"url": "http://pcb_spec.pdf"}]
        },
        {
            "id": 3,
            "Part Number": "ME-FAST-001",
            "Full PN": "ME-FAST-001",
            "Item description": "M3x8mm Screw",
            "Category": "Fasteners",
            "State": [{"id": 1, "value": "Production Use"}],
            "Blackbox": False,
            "Purchase Kit": False,
            "Price per unit": "10.00",
            "Lot Size": 100,
            "External Part Number": "SCR-M3-8",
            "Manufacturer": [{"id": 3, "value": "FastenerCo"}],
            "Notes": "",
            "Image": [],
            "Datasheet": []
        },
        {
            "id": 10,
            "Part Number": "A-001",
            "Full PN": "A-001 Rev.A",
            "Revision": "A",
            "Item description": "Sub Sensor Board Rev.A",
            "Category": "Electronics",
            "State": [{"id": 4, "value": "Finish Stock (Use Up)"}],
            "Blackbox": True,
            "Price per unit": "10.00",
            "Lot Size": 1,
            "External Part Number": "SEN-A",
            "Manufacturer": [{"id": 2, "value": "BoardMaker Inc"}],
            "Notes": "Retired revision",
            "Image": [],
            "Datasheet": []
        },
        {
            "id": 11,
            "Part Number": "A-001",
            "Full PN": "A-001 Rev.B",
            "Revision": "B",
            "Item description": "Sub Sensor Board Rev.B",
            "Category": "Electronics",
            "State": [{"id": 1, "value": "Production Use"}],
            "Blackbox": True,
            "Price per unit": "12.00",
            "Lot Size": 1,
            "External Part Number": "SEN-B",
            "Manufacturer": [{"id": 2, "value": "BoardMaker Inc"}],
            "Notes": "Active revision",
            "Image": [],
            "Datasheet": []
        },
        {
            "id": 20,
            "Part Number": "ASY-REV-001",
            "Full PN": "ASY-REV-001 Rev.A",
            "Revision": "A",
            "Item description": "Revision Test Assembly",
            "Category": "Assembly",
            "State": [{"id": 1, "value": "Production Use"}],
            "Blackbox": False,
            "Price per unit": "100.00",
            "Lot Size": 1,
            "External Part Number": "EXT-ASY-REV",
            "Manufacturer": [{"id": 1, "value": "ERA In-House"}],
            "Notes": "",
            "Image": [],
            "Datasheet": []
        }
    ]

    client.get_items.return_value = mock_items
    client.get_item.side_effect = lambda iid: next((x for x in mock_items if x["id"] == iid), {"error": "Not found"})
    client.search_items.return_value = [mock_items[0], mock_items[1]]
    client.get_top_level_items.return_value = [mock_items[0]]
    client.get_graph_parents.return_value = [{"id": 1, "part_number": "ASY-TOP-001", "name": "Top Main Assembly"}]
    client.get_graph_children.return_value = [
        {"id": 2, "part_number": "EL-PCBA-001", "name": "Main Control Board", "quantity": 1},
        {"id": 3, "part_number": "ME-FAST-001", "name": "M3x8mm Screw", "quantity": 4}
    ]
    client.get_bom_tree.return_value = [
        {
            "id": 1,
            "part_number": "ASY-TOP-001",
            "name": "Top Main Assembly",
            "children": [
                {"id": 2, "part_number": "EL-PCBA-001", "name": "Main Control Board", "children": []},
                {"id": 3, "part_number": "ME-FAST-001", "name": "M3x8mm Screw", "children": []}
            ]
        }
    ]

    # Assembly edges: Asy 1 contains PCBA 2 (qty 1) and Fastener 3 (qty 4); Asy 20 contains A-001 Rev.B (qty 1)
    client._get_all_rows.side_effect = lambda tbl: (
        mock_items if tbl == "508" else (
            [
                {"id": 101, "Item": [{"id": 1}], "Contains": [{"id": 2}], "Amount of Times": 1},
                {"id": 102, "Item": [{"id": 1}], "Contains": [{"id": 3}], "Amount of Times": 4},
                {"id": 201, "Item": [{"id": 20}], "Contains": [{"id": 11}], "Amount of Times": 1}
            ] if tbl == "701" else (
                [
                    {
                        "id": 501,
                        "Parent Item": [{"id": 1}],
                        "Step Order": "1",
                        "Step Number": 1,
                        "Action": "Mount Board",
                        "Step Title": "Mount Board",
                        "Description": "Place PCBA on chassis and secure with 4 screws",
                        "Instruction Text": "Place PCBA on chassis and secure with 4 screws",
                        "Set Index": "0",
                        "Instruction Set Index": 0,
                        "Photo": [{"url": "http://step1.png"}],
                        "Toll Map": json.dumps([
                            {"id": 2, "quantity": 1, "toll": True},
                            {"id": 3, "quantity": 4, "toll": True}
                        ])
                    },
                    {
                        "id": 601,
                        "Parent Item": [{"id": 20}],
                        "Step Order": "1",
                        "Step Number": 1,
                        "Action": "Mount Sensor",
                        "Step Title": "Mount Sensor",
                        "Description": "Mount sub sensor board",
                        "Instruction Text": "Mount sub sensor board",
                        "Set Index": "0",
                        "Instruction Set Index": 0,
                        "Photo": [{"url": "http://step_sensor.png"}],
                        "Toll Map": json.dumps([
                            {"edge_id": None, "item_id": 10, "toll": True, "qty": 1.0}
                        ])
                    }
                ] if tbl == "5770" else []
            )
        )
    )

    client.get_instruction_sets_for_item.return_value = [{"set_index": 0, "name": "Standard Assembly", "step_count": 1}]
    client.get_instruction_set_details.return_value = [
        {
            "id": 501,
            "step_order": "1",
            "Step Order": "1",
            "Step Number": 1,
            "action": "Mount Board",
            "Action": "Mount Board",
            "Step Title": "Mount Board",
            "Description": "Place PCBA on chassis and secure with 4 screws",
            "Instruction Text": "Place PCBA on chassis and secure with 4 screws",
            "Photo": [{"url": "http://step1.png"}],
            "Toll Map": json.dumps([{"id": 2, "quantity": 1, "toll": True}, {"id": 3, "quantity": 4, "toll": True}])
        }
    ]

    client.scanner.load_definitions.return_value = [
        {
            "id": "missing_datasheet",
            "name": "Missing Datasheet",
            "severity": "warning",
            "condition": {"field": "Datasheet", "operator": "is_empty", "value": ""}
        }
    ]

    client.get_manufacturers.return_value = [{"id": 1, "Name": "ERA In-House"}, {"id": 2, "Name": "BoardMaker Inc"}]
    client.get_suppliers.return_value = [{"id": 1, "Name": "DigiKey"}, {"id": 2, "Name": "McMaster"}]

    client.create_bom_item.return_value = {"id": 4, "Part Number": "ME-CHAS-001", "Item description": "Alu Chassis"}
    client.create_item.return_value = {"id": 4, "Part Number": "ME-CHAS-001", "Item description": "Alu Chassis"}
    client.update_item.return_value = {"id": 1, "Part Number": "ASY-TOP-001", "Item description": "Updated Name"}
    client.get_state_id.side_effect = lambda state: [1] if state and state != "InvalidState" else []
    client.create_instruction.return_value = {"id": 502, "Step Order": "2", "Step Number": 2, "Description": "Next step", "Instruction Text": "Next step"}
    client.update_instruction.return_value = {"id": 501, "Step Order": "1", "Step Number": 1, "Description": "Updated text", "Instruction Text": "Updated text"}

    return client


def test_mcp_server_registration(mock_client):
    async def _test():
        server = create_mcp_server(mock_client)
        tools = await server.list_tools()
        tool_names = [t.name for t in tools]

        expected_tools = [
            "search_items",
            "get_item_details",
            "create_item",
            "update_item",
            "get_bom_tree",
            "get_where_used",
            "audit_bom_balance",
            "scan_bom_duplicates",
            "get_work_instructions",
            "create_or_update_wi_step",
            "get_inventory_summary",
            "create_bom_edge",
            "delete_bom_edge",
            "list_pn_categories",
            "list_item_lifecycle_states",
            "list_manufacturers_and_suppliers",
            "list_backups",
            "create_backup",
            "restore_backup",
            "create_item_revision"
        ]
        for exp in expected_tools:
            assert exp in tool_names, f"Expected tool {exp} not registered"
        assert "run_quality_scan" not in tool_names, "run_quality_scan should not be registered"

        templates = await server.list_resource_templates()
        template_uris = [t.uri_template for t in templates]
        assert "era://items/{part_number}" in template_uris
        assert "era://bom/{part_number}" in template_uris
        assert "era://wi/{part_number}" in template_uris
        assert "era://inventory/{part_number}" in template_uris

        prompts = await server.list_prompts()
        prompt_names = [p.name for p in prompts]
        assert "audit_bom_balance" in prompt_names
        assert "create_assembly_wi" in prompt_names
        assert "hardware_problem_scan" not in prompt_names

    asyncio.run(_test())


def test_search_items_tool(mock_client):
    async def _test():
        server = create_mcp_server(mock_client)
        
        # 1. Broad search
        res = await server.call_tool("search_items", {"query": "ASY", "limit": 10})
        data = json.loads(res.content[0].text)
        assert data["count"] > 0
        assert data["items"][0]["part_number"] == "ASY-TOP-001"

        # 2. Filter by category
        res_cat = await server.call_tool("search_items", {"category": "Electronics"})
        data_cat = json.loads(res_cat.content[0].text)
        assert any(i["part_number"] == "EL-PCBA-001" for i in data_cat["items"])

        # 3. Filter by lifecycle state
        res_state = await server.call_tool("search_items", {"lifecycle_state": "Engineering Use"})
        data_state = json.loads(res_state.content[0].text)
        # Rows still stored under the old spelling "Engineerig Use" match too.
        assert data_state["items"]
        assert all(i["lifecycle_state"] in ("Engineering Use", "Engineerig Use") for i in data_state["items"])

    asyncio.run(_test())


def test_get_item_details_tool(mock_client):
    async def _test():
        server = create_mcp_server(mock_client)

        # By PN
        res = await server.call_tool("get_item_details", {"part_number_or_id": "ASY-TOP-001"})
        data = json.loads(res.content[0].text)
        assert data["part_number"] == "ASY-TOP-001"
        assert data["child_components_count"] == 2
        assert data["has_photos"] is True

        # By Numeric ID
        res_id = await server.call_tool("get_item_details", {"part_number_or_id": "2"})
        data_id = json.loads(res_id.content[0].text)
        assert data_id["part_number"] == "EL-PCBA-001"
        assert data_id["blackbox"] is True

        # Not found
        res_err = await server.call_tool("get_item_details", {"part_number_or_id": "NON-EXISTENT"})
        data_err = json.loads(res_err.content[0].text)
        assert "error" in data_err

    asyncio.run(_test())


def test_create_and_update_item_tools(mock_client):
    async def _test():
        server = create_mcp_server(mock_client)

        # Create item
        res_create = await server.call_tool("create_item", {
            "part_number": "20-00001",
            "name": "Alu Chassis",
            "category": "Mechanical",
            "price_per_unit": 25.50,
            "blackbox": False
        })
        data_create = json.loads(res_create.content[0].text)
        assert "Successfully created" in data_create["message"]
        mock_client.create_bom_item.assert_called_once()
        payload = mock_client.create_bom_item.call_args[0][0]
        assert payload["Part Number"] == "20-00001"
        assert payload["Item description"] == "Alu Chassis"
        assert payload["Price per unit"] == 25.50
        assert "Name" not in payload
        assert "Description" not in payload
        assert "Item Lifecycle State" not in payload

        # Update item
        res_upd = await server.call_tool("update_item", {
            "part_number_or_id": "ASY-TOP-001",
            "name": "Updated Top Assembly",
            "price_per_unit": 160.0
        })
        data_upd = json.loads(res_upd.content[0].text)
        assert "Successfully updated" in data_upd["message"]
        assert "Item description" in data_upd["updated_fields"]
        assert "Name" not in data_upd["updated_fields"]

    asyncio.run(_test())


def test_create_item_validation(mock_client):
    async def _test():
        server = create_mcp_server(mock_client)

        # Invalid lifecycle state rejected
        res_state = await server.call_tool("create_item", {
            "part_number": "40-00099",
            "name": "Bad State Item",
            "lifecycle_state": "InvalidState"
        })
        data_state = json.loads(res_state.content[0].text)
        assert "error" in data_state
        assert "Invalid lifecycle_state" in data_state["error"]

        # Unresolvable manufacturer rejected with error naming link_row
        res_mfg = await server.call_tool("create_item", {
            "part_number": "40-00099",
            "name": "Bad Mfg Item",
            "manufacturer": "NonexistentMfgXYZ"
        })
        data_mfg = json.loads(res_mfg.content[0].text)
        assert "error" in data_mfg
        assert "link_row" in data_mfg["error"]

    asyncio.run(_test())


def test_bom_tree_and_where_used(mock_client):
    async def _test():
        server = create_mcp_server(mock_client)

        # Whole tree
        res_tree = await server.call_tool("get_bom_tree", {})
        data_tree = json.loads(res_tree.content[0].text)
        assert "bom_tree" in data_tree

        # Subtree by PN
        res_sub = await server.call_tool("get_bom_tree", {"part_number_or_id": "ASY-TOP-001"})
        data_sub = json.loads(res_sub.content[0].text)
        assert data_sub["part_number"] == "ASY-TOP-001"

        # Where used
        res_wu = await server.call_tool("get_where_used", {"part_number_or_id": "EL-PCBA-001"})
        data_wu = json.loads(res_wu.content[0].text)
        assert data_wu["used_in_count"] >= 1
        assert data_wu["parent_assemblies"][0]["part_number"] == "ASY-TOP-001"

    asyncio.run(_test())


def test_audit_bom_balance_tool(mock_client):
    async def _test():
        server = create_mcp_server(mock_client)

        # Top assembly has 1 PCBA + 4 Screws, and Step 1 tolls 1 PCBA + 4 Screws -> Equilibrium Balanced
        res = await server.call_tool("audit_bom_balance", {"part_number_or_id": "ASY-TOP-001"})
        data = json.loads(res.content[0].text)
        assert data["bom_equilibrium_balanced"] is True
        assert data["discrepancies"] == []
        assert len(data["sets"]) == 1
        assert data["sets"][0]["is_balanced"] is True
        assert len(data["sets"][0]["discrepancies"]) == 0
        assert data["sets"][0]["steps"][0]["step_number"] == 1
        assert data["sets"][0]["steps"][0]["title"] == "Mount Board"

    asyncio.run(_test())


def test_audit_bom_balance_unambiguous_boolean_and_reason(mock_client):
    async def _test():
        server = create_mcp_server(mock_client)

        # 1. No instruction sets -> bom_equilibrium_balanced = False, reason = "no_instruction_sets"
        orig_side_effect = mock_client._get_all_rows.side_effect
        mock_client._get_all_rows.side_effect = lambda tbl: (
            orig_side_effect("508") if tbl == "508" else (
                orig_side_effect("701") if tbl == "701" else []
            )
        )
        res_no_sets = await server.call_tool("audit_bom_balance", {"part_number_or_id": "ASY-TOP-001"})
        data_no_sets = json.loads(res_no_sets.content[0].text)
        assert data_no_sets["bom_equilibrium_balanced"] is False
        assert data_no_sets["reason"] == "no_instruction_sets"
        assert data_no_sets["instruction_sets_count"] == 0

        # 2. Unbalanced instruction set -> bom_equilibrium_balanced = False, reason = "unbalanced_instruction_sets"
        mock_client._get_all_rows.side_effect = lambda tbl: (
            orig_side_effect("508") if tbl == "508" else (
                orig_side_effect("701") if tbl == "701" else (
                    [
                        {
                            "id": 501,
                            "Parent Item": [{"id": 1}],
                            "Step Order": "1",
                            "Action": "Mount Board",
                            "Set Index": "0",
                            "Toll Map": json.dumps([
                                {"id": 2, "quantity": 1, "toll": True},
                                {"id": 3, "quantity": 1, "toll": True}
                            ])
                        }
                    ] if tbl == "5770" else []
                )
            )
        )
        res_unbalanced = await server.call_tool("audit_bom_balance", {"part_number_or_id": "ASY-TOP-001"})
        data_unbalanced = json.loads(res_unbalanced.content[0].text)
        assert data_unbalanced["bom_equilibrium_balanced"] is False
        assert data_unbalanced["reason"] == "unbalanced_instruction_sets"
        assert len(data_unbalanced["discrepancies"]) > 0

        mock_client._get_all_rows.side_effect = orig_side_effect

    asyncio.run(_test())


def test_find_item_revision_preference(mock_client):
    # 1. Two revisions of one PN (A-001 Rev.A and Rev.B as separate rows, different states).
    # Bare Part Number returns the current revision (Production Use preferred over Finish Stock).
    item_bare = _find_item_by_pn_or_id(mock_client, "A-001")
    assert item_bare is not None
    assert item_bare["id"] == 11
    assert item_bare["Full PN"] == "A-001 Rev.B"
    assert item_bare["Revision"] == "B"
    assert "_ambiguous_matches" in item_bare

    # Exact Full PN match returns the exact revision requested.
    item_rev_a = _find_item_by_pn_or_id(mock_client, "A-001 Rev.A")
    assert item_rev_a is not None
    assert item_rev_a["id"] == 10
    assert item_rev_a["Full PN"] == "A-001 Rev.A"
    assert item_rev_a["Revision"] == "A"

    item_rev_b = _find_item_by_pn_or_id(mock_client, "A-001 Rev.B")
    assert item_rev_b is not None
    assert item_rev_b["id"] == 11
    assert item_rev_b["Full PN"] == "A-001 Rev.B"
    assert item_rev_b["Revision"] == "B"


def test_audit_bom_balance_stale_revision_resolution(mock_client):
    async def _test():
        server = create_mcp_server(mock_client)

        # 2. Stale-revision toll: parent ASY-REV-001 has BOM child Rev.B (id 11, qty 1.0);
        # the WI toll map references Rev.A (id 10, edge_id: None) at the same quantity 1.0.
        res = await server.call_tool("audit_bom_balance", {"part_number_or_id": "ASY-REV-001"})
        data = json.loads(res.content[0].text)

        assert data["bom_equilibrium_balanced"] is True
        assert data["discrepancies"] == []
        assert len(data["stale_revision_references"]) == 1

        stale = data["stale_revision_references"][0]
        assert stale["parent"] == "ASY-REV-001 Rev.A"
        assert stale["bom_child"] == "A-001 Rev.B"
        assert stale["tolled_row"] == "A-001 Rev.A"
        assert stale["part_number"] == "A-001"
        assert stale["quantity"] == 1.0
        assert stale["step_number"] == 1

        assert len(data["sets"]) == 1
        assert data["sets"][0]["is_balanced"] is True
        assert data["sets"][0]["discrepancies"] == []
        assert len(data["sets"][0]["stale_revision_references"]) == 1

    asyncio.run(_test())


def test_audit_bom_balance_genuine_mismatch_and_orphan(mock_client):
    async def _test():
        server = create_mcp_server(mock_client)
        orig_side_effect = mock_client._get_all_rows.side_effect

        # 3a. Toll quantity differs (required 1.0 vs tolled 2.0)
        mock_client._get_all_rows.side_effect = lambda tbl: (
            orig_side_effect("508") if tbl == "508" else (
                orig_side_effect("701") if tbl == "701" else (
                    [
                        {
                            "id": 601,
                            "Parent Item": [{"id": 20}],
                            "Step Order": "1",
                            "Action": "Mount Sensor",
                            "Set Index": "0",
                            "Photo": [{"url": "http://photo.png"}],
                            "Toll Map": json.dumps([
                                {"edge_id": None, "item_id": 10, "toll": True, "qty": 2.0}
                            ])
                        }
                    ] if tbl == "5770" else []
                )
            )
        )
        res_qty = await server.call_tool("audit_bom_balance", {"part_number_or_id": "ASY-REV-001"})
        data_qty = json.loads(res_qty.content[0].text)
        assert data_qty["bom_equilibrium_balanced"] is False
        assert len(data_qty["discrepancies"]) == 1
        disc = data_qty["discrepancies"][0]
        assert disc["part_id"] == 11
        assert disc["part_number"] == "A-001"
        assert disc["revision"] == "B"
        assert disc["full_pn"] == "A-001 Rev.B"
        assert disc["required_bom_qty"] == 1.0
        assert disc["tolled_wi_qty"] == 2.0
        assert disc["variance"] == 1.0
        assert disc["status"] == "OVER_TOLLED"
        assert len(data_qty["stale_revision_references"]) == 1

        # 3b. Tolled PN is absent from the BOM -> orphan_toll_entry
        mock_client._get_all_rows.side_effect = lambda tbl: (
            orig_side_effect("508") if tbl == "508" else (
                orig_side_effect("701") if tbl == "701" else (
                    [
                        {
                            "id": 601,
                            "Parent Item": [{"id": 20}],
                            "Step Order": "1",
                            "Action": "Mount Sensor",
                            "Set Index": "0",
                            "Photo": [{"url": "http://photo.png"}],
                            "Toll Map": json.dumps([
                                {"edge_id": None, "item_id": 10, "toll": True, "qty": 1.0},
                                {"edge_id": None, "item_id": 999, "toll": True, "qty": 3.0}
                            ])
                        }
                    ] if tbl == "5770" else []
                )
            )
        )
        res_orphan = await server.call_tool("audit_bom_balance", {"part_number_or_id": "ASY-REV-001"})
        data_orphan = json.loads(res_orphan.content[0].text)
        assert data_orphan["bom_equilibrium_balanced"] is False
        orphan_disc = next((d for d in data_orphan["discrepancies"] if d.get("part_id") == 999), None)
        assert orphan_disc is not None
        assert orphan_disc["reason"] == "orphan_toll_entry"
        assert orphan_disc["status"] == "OVER_TOLLED"
        assert orphan_disc["required_bom_qty"] == 0
        assert orphan_disc["tolled_wi_qty"] == 3.0

        mock_client._get_all_rows.side_effect = orig_side_effect

    asyncio.run(_test())


def test_work_instructions_tools(mock_client):
    async def _test():
        server = create_mcp_server(mock_client)

        # Get WI
        res_wi = await server.call_tool("get_work_instructions", {"part_number_or_id": "ASY-TOP-001", "compact": False})
        data_wi = json.loads(res_wi.content[0].text)
        assert len(data_wi["steps"]) == 1
        assert data_wi["steps"][0]["Step Title"] == "Mount Board"

        # Update WI Step
        res_step = await server.call_tool("create_or_update_wi_step", {
            "assembly_pn_or_id": "ASY-TOP-001",
            "step_number": 1,
            "instruction_text": "Updated step instructions",
            "step_title": "Mount PCBA"
        })
        data_step = json.loads(res_step.content[0].text)
        assert "Updated Step #1" in data_step["message"]
        mock_client.update_instruction.assert_called_once()

    asyncio.run(_test())


def test_inventory_summary_tool(mock_client):
    async def _test():
        server = create_mcp_server(mock_client)

        # Inventory explosion for 2 units of ASY-TOP-001
        res = await server.call_tool("get_inventory_summary", {
            "part_number_or_id": "ASY-TOP-001",
            "target_build_qty": 2.0
        })
        data = json.loads(res.content[0].text)
        assert data["assembly"]["target_build_qty"] == 2.0
        assert data["total_unique_terminal_parts"] == 2  # 1 blackbox PCBA + 1 screw fastener
        # 2 units * (1 PCBA @ 45 + 4 screws @ 0.10) = 2 * (45 + 0.40) = 90.80
        assert data["total_estimated_unit_bom_cost"] == 90.80

    asyncio.run(_test())


def test_metadata_tools(mock_client):
    async def _test():
        server = create_mcp_server(mock_client)

        # Categories
        res_cat = await server.call_tool("list_pn_categories", {})
        data_cat = json.loads(res_cat.content[0].text)
        assert len(data_cat["categories"]) == 2

        # Lifecycle states
        res_states = await server.call_tool("list_item_lifecycle_states", {})
        data_states = json.loads(res_states.content[0].text)
        assert "Production Use" in data_states["lifecycle_states"]

        # Manufacturers and suppliers
        res_mfgs = await server.call_tool("list_manufacturers_and_suppliers", {})
        data_mfgs = json.loads(res_mfgs.content[0].text)
        assert data_mfgs["manufacturers_count"] == 2
        assert data_mfgs["suppliers_count"] == 2

    asyncio.run(_test())


def test_mcp_resources_and_prompts(mock_client):
    async def _test():
        server = create_mcp_server(mock_client)

        # Read item resource
        item_res = await server.read_resource("era://items/ASY-TOP-001")
        assert item_res is not None
        item_data = json.loads(item_res[0].content)
        assert item_data["part_number"] == "ASY-TOP-001"

        # Read BOM resource
        bom_res = await server.read_resource("era://bom/ASY-TOP-001")
        bom_data = json.loads(bom_res[0].content)
        assert bom_data["part_number"] == "ASY-TOP-001"

        # Read Categories resource
        cat_res = await server.read_resource("era://categories")
        cat_data = json.loads(cat_res[0].content)
        assert len(cat_data["categories"]) == 2

        # Get prompt
        prompt_res = await server.get_prompt("audit_bom_balance", {"part_number": "ASY-TOP-001"})
        assert prompt_res is not None
        assert "ASY-TOP-001" in prompt_res.messages[0].content.text

    asyncio.run(_test())


def test_start_mcp_background(mock_client):
    with patch("app.mcp_server.run_mcp_sse") as mock_run_sse:
        thread = start_mcp_background(host="127.0.0.1", port=9999, client=mock_client)
        assert thread.name == "ERA-MCP-Server-Thread"


def test_run_cli_mcp_stdio():
    import run
    with patch("sys.argv", ["run.py", "--mcp"]), \
         patch("app.mcp_server.run_mcp_stdio") as mock_stdio:
        run.main()
        mock_stdio.assert_called_once()


def test_run_cli_mcp_sse():
    import run
    from unittest.mock import ANY
    with patch("sys.argv", ["run.py", "--mcp-sse", "--mcp-port", "8888"]), \
         patch("app.mcp_server.run_mcp_sse") as mock_sse:
        run.main()
        mock_sse.assert_called_once_with(host="127.0.0.1", port=8888, auth_token=ANY)


def test_run_cli_default_with_mcp():
    import run
    from unittest.mock import ANY
    mock_app = MagicMock()
    with patch("sys.argv", ["run.py", "--port", "5005"]), \
         patch("app.mcp_server.start_mcp_background") as mock_bg, \
         patch("app.main.create_app", return_value=mock_app):
        run.main()
        mock_bg.assert_called_once_with(host="127.0.0.1", port=8001, auth_token=ANY)
        mock_app.run.assert_called_once()


def test_run_cli_no_mcp_flag():
    import run
    mock_app = MagicMock()
    with patch("sys.argv", ["run.py", "--NoMCP", "--port", "5005"]), \
         patch("app.mcp_server.start_mcp_background") as mock_bg, \
         patch("app.main.create_app", return_value=mock_app):
        run.main()
        mock_bg.assert_not_called()
        mock_app.run.assert_called_once()


def test_metadata_extraction_with_baserow_field_conventions():
    client = MagicMock()
    client.get_items.return_value = [
        {
            "id": 532,
            "Part Number": "55-00013",
            "Full PN": "55-00013 Rev.A",
            "Item description": "Nova Populated Chassis with Screen",
            "Category": "Assemblies & Kits",
            "State": [{"id": 3, "value": "Production Use"}],
            "Price per unit": "0.00",
        }
    ]
    client.get_item.return_value = client.get_items.return_value[0]
    client.search_items.return_value = client.get_items.return_value
    client.get_graph_parents.return_value = []
    client.get_graph_children.return_value = []

    server = create_mcp_server(client)

    async def _test():
        res = await server.call_tool("get_item_details", {"part_number_or_id": "55-00013"})
        data = json.loads(res.content[0].text)
        assert data["part_number"] == "55-00013"
        assert data["name"] == "Nova Populated Chassis with Screen"
        assert data["description"] == "Nova Populated Chassis with Screen"
        assert data["category"] == "Assemblies & Kits"
        assert data["lifecycle_state"] == "Production Use"

        # Search fallback by Item description
        res_search = await server.call_tool("search_items", {"query": "Screen"})
        data_search = json.loads(res_search.content[0].text)
        assert data_search["count"] == 1
        assert data_search["items"][0]["lifecycle_state"] == "Production Use"

    asyncio.run(_test())


def test_mcp_auth_middleware():
    from starlette.applications import Starlette
    from starlette.routing import Route
    from starlette.responses import PlainTextResponse, JSONResponse
    from starlette.testclient import TestClient
    from app.mcp_server import MCPAuthMiddleware

    async def sse_endpoint(request):
        return PlainTextResponse("sse-content")

    async def health_endpoint(request):
        return JSONResponse({"status": "healthy"})

    # 1. Test with auth token enabled
    app = Starlette(routes=[
        Route("/sse", sse_endpoint),
        Route("/health", health_endpoint)
    ])
    app.add_middleware(MCPAuthMiddleware, token="test-secret-token")
    client = TestClient(app)

    # Health is public
    assert client.get("/health").status_code == 200

    # SSE requires token
    assert client.get("/sse").status_code == 401
    assert client.get("/sse", headers={"Authorization": "Bearer wrong-token"}).status_code == 401
    assert client.get("/sse", headers={"X-API-Key": "wrong-token"}).status_code == 401
    assert client.get("/sse?token=wrong-token").status_code == 401

    # Bearer header
    res_bearer = client.get("/sse", headers={"Authorization": "Bearer test-secret-token"})
    assert res_bearer.status_code == 200
    assert res_bearer.text == "sse-content"

    # X-API-Key header
    res_api_key = client.get("/sse", headers={"X-API-Key": "test-secret-token"})
    assert res_api_key.status_code == 200

    # Query param ?token=...
    res_query_token = client.get("/sse?token=test-secret-token")
    assert res_query_token.status_code == 200

    # Query param ?api_key=...
    res_query_api_key = client.get("/sse?api_key=test-secret-token")
    assert res_query_api_key.status_code == 200

    # 2. Without a token configured the server fails closed (health stays public)
    app_closed = Starlette(routes=[Route("/sse", sse_endpoint), Route("/health", health_endpoint)])
    app_closed.add_middleware(MCPAuthMiddleware, token="")
    client_closed = TestClient(app_closed)
    assert client_closed.get("/health").status_code == 200
    res = client_closed.get("/sse")
    assert res.status_code == 401
    assert res.headers["WWW-Authenticate"] == "Bearer"
    assert client_closed.get("/sse?token=").status_code == 401


def test_create_mcp_sse_app_with_auth(mock_client):
    from app.mcp_server import create_mcp_sse_app
    server = create_mcp_server(mock_client)
    app = create_mcp_sse_app(server, host="127.0.0.1", auth_token="my-token")
    assert app is not None


def test_run_cli_default_with_mcp_token():
    import run
    mock_app = MagicMock()
    with patch("sys.argv", ["run.py", "--port", "5005", "--mcp-token", "custom-token"]), \
         patch("app.mcp_server.start_mcp_background") as mock_bg, \
         patch("app.main.create_app", return_value=mock_app):
        run.main()
        mock_bg.assert_called_once_with(host="127.0.0.1", port=8001, auth_token="custom-token")
        mock_app.run.assert_called_once()


def test_get_bom_tree_enrichment(mock_client):
    async def _test():
        server = create_mcp_server(mock_client)

        res = await server.call_tool("get_bom_tree", {"part_number_or_id": "ASY-TOP-001"})
        data = json.loads(res.content[0].text)

        # Root node
        assert data["part_number"] == "ASY-TOP-001"
        assert data["blackbox"] is False
        assert data["purchase_kit"] is False
        assert data["has_children"] is True
        assert data["has_instructions"] is True

        # Children
        children = data["children"]
        assert len(children) == 2

        pcba = next(c for c in children if c["part_number"] == "EL-PCBA-001")
        assert pcba["blackbox"] is True
        assert pcba["purchase_kit"] is True
        assert pcba["has_children"] is False
        assert pcba["has_instructions"] is False

        screw = next(c for c in children if c["part_number"] == "ME-FAST-001")
        assert screw["blackbox"] is False
        assert screw["purchase_kit"] is False
        assert screw["has_children"] is False
        assert screw["has_instructions"] is False

    asyncio.run(_test())


def test_get_bom_tree_compact_projection(mock_client):
    async def _test():
        server = create_mcp_server(mock_client)

        res = await server.call_tool("get_bom_tree", {
            "part_number_or_id": "ASY-TOP-001",
            "compact": True
        })
        data = json.loads(res.content[0].text)

        # Core fields must be present
        expected_keys = {
            "id", "part_number", "name", "description", "state",
            "quantity", "blackbox", "purchase_kit", "has_children", "has_instructions", "children"
        }
        for k in expected_keys:
            assert k in data, f"Key '{k}' missing from compact node"

        # Heavy metadata must NOT be present
        forbidden_keys = {"edge_id", "uom_id", "search_helper", "pcb_symbol", "parent_id", "external_pn", "notes"}
        for k in forbidden_keys:
            assert k not in data, f"Heavy key '{k}' unexpectedly present in compact node"

        # Check child node
        child = data["children"][0]
        for k in expected_keys:
            assert k in child
        for k in forbidden_keys:
            assert k not in child

    asyncio.run(_test())


def test_get_bom_tree_max_nodes_capping(mock_client):
    async def _test():
        server = create_mcp_server(mock_client)

        # 1. max_nodes = 1: Capped to root only
        res_cap1 = await server.call_tool("get_bom_tree", {
            "part_number_or_id": "ASY-TOP-001",
            "max_nodes": 1
        })
        data_cap1 = json.loads(res_cap1.content[0].text)
        assert data_cap1["truncated"] is True
        assert data_cap1["node_count"] == 1
        assert len(data_cap1["children"]) == 0
        assert data_cap1["has_children"] is True  # still knows it has children!

        # 2. max_nodes = 2: Root + 1 child
        res_cap2 = await server.call_tool("get_bom_tree", {
            "part_number_or_id": "ASY-TOP-001",
            "max_nodes": 2
        })
        data_cap2 = json.loads(res_cap2.content[0].text)
        assert data_cap2["truncated"] is True
        assert data_cap2["node_count"] == 2
        assert len(data_cap2["children"]) == 1

        # 3. max_nodes = 10: Not truncated (tree has 3 nodes)
        res_cap10 = await server.call_tool("get_bom_tree", {
            "part_number_or_id": "ASY-TOP-001",
            "max_nodes": 10
        })
        data_cap10 = json.loads(res_cap10.content[0].text)
        assert data_cap10["truncated"] is False
        assert data_cap10["node_count"] == 3
        assert len(data_cap10["children"]) == 2

        # 4. max_nodes = 0: Backwards compatible, no truncated/node_count keys
        res_default = await server.call_tool("get_bom_tree", {
            "part_number_or_id": "ASY-TOP-001",
            "max_nodes": 0
        })
        data_default = json.loads(res_default.content[0].text)
        assert "truncated" not in data_default
        assert "node_count" not in data_default

    asyncio.run(_test())


def test_find_assemblies_missing_instructions_empty_when_all_covered(mock_client):
    async def _test():
        server = create_mcp_server(mock_client)

        # In standard mock_client: ASY-TOP-001 has instructions, PCBA is blackbox, Screw has no children
        res = await server.call_tool("find_assemblies_missing_instructions", {
            "part_number_or_id": "ASY-TOP-001"
        })
        data = json.loads(res.content[0].text)
        assert data["count"] == 0
        assert data["assemblies"] == []

    asyncio.run(_test())


def test_find_assemblies_missing_instructions_multitier():
    async def _test():
        client = MagicMock()
        client.table_bom = "508"
        client.table_assembly = "701"
        client.table_instructions = "5770"

        # Tree structure:
        # 80-00000 (id 100, has instructions, non-blackbox)
        #   ├── 55-00003 (id 101, NO instructions, non-blackbox) -> MATCH! depth 1
        #   │     ├── 20-00001 (id 201, leaf part)
        #   │     └── 50-00005 (id 102, NO instructions, non-blackbox) -> MATCH! depth 2
        #   │           └── 10-00001 (id 202, leaf part)
        #   ├── 55-00015 (id 103, HAS instructions, non-blackbox)
        #   │     └── 55-00016 (id 104, NO instructions, non-blackbox) -> MATCH! depth 2
        #   │           └── 20-00002 (id 203, leaf part)
        #   ├── 55-00020 (id 105, blackbox=True, has children) -> EXCLUDED, subtree NOT traversed!
        #   │     └── 20-00099 (id 204, leaf part)
        #   └── 20-00010 (id 205, leaf part)
        mock_tree = [
            {
                "id": 100,
                "part_number": "80-00000",
                "name": "Nova Main Console",
                "revision": "A",
                "children": [
                    {
                        "id": 101,
                        "part_number": "55-00003",
                        "name": "Nova Logo Light Fixture Assembly",
                        "revision": "B",
                        "children": [
                            {"id": 201, "part_number": "20-00001", "name": "Screw M2", "children": []},
                            {
                                "id": 102,
                                "part_number": "50-00005",
                                "name": "Light Cable Subassembly",
                                "revision": "1",
                                "children": [
                                    {"id": 202, "part_number": "10-00001", "name": "Wire red", "children": []}
                                ]
                            }
                        ]
                    },
                    {
                        "id": 103,
                        "part_number": "55-00015",
                        "name": "Umbilical Cord Assembly",
                        "revision": "A",
                        "children": [
                            {
                                "id": 104,
                                "part_number": "55-00016",
                                "name": "Umbilical Inner Core",
                                "revision": "C",
                                "children": [
                                    {"id": 203, "part_number": "20-00002", "name": "Connector 12p", "children": []}
                                ]
                            }
                        ]
                    },
                    {
                        "id": 105,
                        "part_number": "55-00020",
                        "name": "Sealed Power Supply Unit",
                        "revision": "1",
                        "children": [
                            {"id": 204, "part_number": "20-00099", "name": "Internal Cap", "children": []}
                        ]
                    },
                    {"id": 205, "part_number": "20-00010", "name": "Chassis Bumper", "children": []}
                ]
            }
        ]

        bom_items = [
            {"id": 100, "Part Number": "80-00000", "Item description": "Nova Main Console", "Revision": "A", "Blackbox": False},
            {"id": 101, "Part Number": "55-00003", "Item description": "Nova Logo Light Fixture Assembly", "Revision": "B", "Blackbox": False},
            {"id": 102, "Part Number": "50-00005", "Item description": "Light Cable Subassembly", "Revision": "1", "Blackbox": False},
            {"id": 103, "Part Number": "55-00015", "Item description": "Umbilical Cord Assembly", "Revision": "A", "Blackbox": False},
            {"id": 104, "Part Number": "55-00016", "Item description": "Umbilical Inner Core", "Revision": "C", "Blackbox": False},
            {"id": 105, "Part Number": "55-00020", "Item description": "Sealed Power Supply Unit", "Revision": "1", "Blackbox": True},
            {"id": 201, "Part Number": "20-00001", "Item description": "Screw M2", "Blackbox": False},
            {"id": 202, "Part Number": "10-00001", "Item description": "Wire red", "Blackbox": False},
            {"id": 203, "Part Number": "20-00002", "Item description": "Connector 12p", "Blackbox": False},
            {"id": 204, "Part Number": "20-00099", "Item description": "Internal Cap", "Blackbox": False},
            {"id": 205, "Part Number": "20-00010", "Item description": "Chassis Bumper", "Blackbox": False},
        ]

        # Only 100 and 103 have instructions
        instruction_rows = [
            {"id": 1, "Parent Item": [{"id": 100}]},
            {"id": 2, "Parent Item": [{"id": 103}]}
        ]

        client.get_bom_tree.return_value = mock_tree
        client.get_items.return_value = bom_items
        client.get_item.side_effect = lambda iid: next((x for x in bom_items if x["id"] == iid), None)
        client._get_all_rows.side_effect = lambda tbl: (
            bom_items if tbl == "508" else (
                instruction_rows if tbl == "5770" else []
            )
        )

        server = create_mcp_server(client)

        res = await server.call_tool("find_assemblies_missing_instructions", {
            "part_number_or_id": "80-00000",
            "max_depth": 10
        })
        data = json.loads(res.content[0].text)
        assert data["count"] == 3

        pns = [a["part_number"] for a in data["assemblies"]]
        assert pns == ["55-00003", "50-00005", "55-00016"]

        # Check fields on each result
        a1 = next(a for a in data["assemblies"] if a["part_number"] == "55-00003")
        assert a1["name"] == "Nova Logo Light Fixture Assembly"
        assert a1["revision"] == "B"
        assert a1["id"] == 101
        assert a1["depth"] == 1

        a2 = next(a for a in data["assemblies"] if a["part_number"] == "50-00005")
        assert a2["depth"] == 2
        assert a2["revision"] == "1"

        a3 = next(a for a in data["assemblies"] if a["part_number"] == "55-00016")
        assert a3["depth"] == 2
        assert a3["revision"] == "C"

        # Verify blackbox item 105 and its child 204 are excluded
        assert "55-00020" not in pns
        assert "20-00099" not in pns

        # Test error for unknown PN
        res_err = await server.call_tool("find_assemblies_missing_instructions", {
            "part_number_or_id": "DOES-NOT-EXIST"
        })
        data_err = json.loads(res_err.content[0].text)
        assert "error" in data_err

    asyncio.run(_test())


def test_get_item_details_child_components_description(mock_client):
    async def _test():
        server = create_mcp_server(mock_client)

        res = await server.call_tool("get_item_details", {"part_number_or_id": "ASY-TOP-001"})
        data = json.loads(res.content[0].text)
        assert data["child_components_count"] == 2
        assert "child_components_description" in data
        assert "Raw count of direct assembly table edges" in data["child_components_description"]

    asyncio.run(_test())


def test_get_bom_tree_problems_count_null(mock_client):
    async def _test():
        server = create_mcp_server(mock_client)

        # Full mode: problems_count must be null (None), not false 0
        res_full = await server.call_tool("get_bom_tree", {"part_number_or_id": "ASY-TOP-001", "compact": False})
        data_full = json.loads(res_full.content[0].text)
        assert data_full.get("problems_count") is None

        # Compact mode: problems_count must be dropped
        res_compact = await server.call_tool("get_bom_tree", {"part_number_or_id": "ASY-TOP-001", "compact": True})
        data_compact = json.loads(res_compact.content[0].text)
        assert "problems_count" not in data_compact

    asyncio.run(_test())


def test_create_or_update_wi_step_step_order_matching(mock_client):
    async def _test():
        server = create_mcp_server(mock_client)

        # Step Order in existing steps is string "1"
        mock_client.get_instruction_set_details.return_value = {
            "steps": [
                {
                    "id": 501,
                    "step_order": "1",
                    "action": "Mount Board",
                    "description": "Old text"
                }
            ]
        }

        res = await server.call_tool("create_or_update_wi_step", {
            "assembly_pn_or_id": "ASY-TOP-001",
            "step_number": 1,
            "instruction_text": "Updated step text",
            "step_title": "Mount Board"
        })
        data = json.loads(res.content[0].text)
        assert "Updated Step #1" in data["message"]
        mock_client.update_instruction.assert_called_once()
        args, kwargs = mock_client.update_instruction.call_args
        assert args[0] == 501
        # The step was matched by its order, so the update does not re-send it.
        assert "Step Order" not in args[1]
        assert args[1]["Description"] == "Updated step text"
        # step_title matches the stored Action, so it is not re-sent either.
        assert "Action" not in args[1]

    asyncio.run(_test())


def test_get_bom_tree_duplicate_edge_combining():
    from unittest.mock import patch
    from app.baserow_client import BaserowClient

    mock_bom = [
        {"id": 1, "Part Number": "55-00014", "Item description": "Housing Assy"},
        {"id": 2, "Part Number": "20-00027", "Item description": "Magnet", "Consumption UoM": [{"id": 3, "value": "Piece"}]},
        {"id": 3, "Part Number": "10-00023", "Item description": "Wire", "Consumption UoM": [{"id": 4, "value": "Millimeter"}]},
        {"id": 4, "Part Number": "40-00001", "Item description": "Single Part", "Consumption UoM": [{"id": 3, "value": "Piece"}]},
    ]
    mock_assembly = [
        # 55-00014 -> 20-00027 (2 count edges: 14 + 14)
        {"id": 149, "Item": [{"id": 1}], "Contains": [{"id": 2}], "Amount of Times": 14, "Measurement": 0, "PCB Symbol": ""},
        {"id": 152, "Item": [{"id": 1}], "Contains": [{"id": 2}], "Amount of Times": 14, "Measurement": 0, "PCB Symbol": ""},
        # 55-00014 -> 10-00023 (2 dimensional edges: 40mm and 400mm)
        {"id": 758, "Item": [{"id": 1}], "Contains": [{"id": 3}], "Amount of Times": 1, "Measurement": 40.0, "PCB Symbol": ""},
        {"id": 759, "Item": [{"id": 1}], "Contains": [{"id": 3}], "Amount of Times": 1, "Measurement": 400.0, "PCB Symbol": ""},
        # 55-00014 -> 40-00001 (single count edge: 1 pcs)
        {"id": 800, "Item": [{"id": 1}], "Contains": [{"id": 4}], "Amount of Times": 1, "Measurement": 0, "PCB Symbol": "R1"},
    ]

    with patch.object(BaserowClient, "_get_all_rows") as mock_rows:
        mock_rows.side_effect = lambda tbl, *args, **kwargs: mock_bom if str(tbl) in ("508", "mock_bom") else (mock_assembly if str(tbl) in ("701", "mock_assembly") else [])
        client = BaserowClient()
        client.table_bom = "508"
        client.table_assembly = "701"
        tree = client.get_bom_tree()

        assert len(tree) == 1
        root = tree[0]
        children = root["children"]
        assert len(children) == 4

        # Combined count-measured node for 20-00027
        magnet = next(c for c in children if c["part_number"] == "20-00027")
        assert magnet["quantity"] == 28
        assert magnet["quantity_label"] == "28 pcs"
        assert magnet["edge_id"] == 149
        assert magnet["edge_ids"] == [149, 152]

        # Kept separate dimensional nodes for 10-00023
        wires = [c for c in children if c["part_number"] == "10-00023"]
        assert len(wires) == 2
        assert wires[0]["length"] == 40.0
        assert wires[0]["edge_id"] == 758
        assert "edge_ids" not in wires[0]
        assert wires[1]["length"] == 400.0
        assert wires[1]["edge_id"] == 759
        assert "edge_ids" not in wires[1]

        # Single count edge for 40-00001
        single = next(c for c in children if c["part_number"] == "40-00001")
        assert single["quantity"] == 1
        assert single["edge_id"] == 800
        assert "edge_ids" not in single


def test_scan_bom_duplicates_classification():
    from unittest.mock import MagicMock
    from app.mcp_server import create_mcp_server

    mock_client = MagicMock()
    mock_client.table_bom = "508"
    mock_client.table_assembly = "701"

    mock_bom = [
        {"id": 1, "Part Number": "55-00014", "Item description": "Housing Assy"},
        {"id": 2, "Part Number": "20-00027", "Item description": "Magnet", "Consumption UoM": [{"id": 3, "value": "Piece"}]},
        {"id": 3, "Part Number": "50-00007", "Item description": "Board Assy"},
        {"id": 4, "Part Number": "40-00097", "Item description": "Resistor", "Consumption UoM": [{"id": 3, "value": "Piece"}]},
        {"id": 5, "Part Number": "50-00027", "Item description": "Cable Assy"},
        {"id": 6, "Part Number": "10-00023", "Item description": "Wire", "Consumption UoM": [{"id": 4, "value": "Millimeter"}]},
        {"id": 7, "Part Number": "40-00001", "Item description": "Single Part", "Consumption UoM": [{"id": 3, "value": "Piece"}]},
    ]
    mock_assembly = [
        # 1 -> 2: true_duplicate (2 count edges, no designators, 14 + 14 = 28)
        {"id": 149, "Item": [{"id": 1}], "Contains": [{"id": 2}], "Amount of Times": 14, "Measurement": 0, "PCB Symbol": ""},
        {"id": 152, "Item": [{"id": 1}], "Contains": [{"id": 2}], "Amount of Times": 14, "Measurement": 0, "PCB Symbol": ""},
        # 3 -> 4: placement_split (2 edges, designators R5, R6)
        {"id": 100, "Item": [{"id": 3}], "Contains": [{"id": 4}], "Amount of Times": 1, "Measurement": 0, "PCB Symbol": "R5"},
        {"id": 101, "Item": [{"id": 3}], "Contains": [{"id": 4}], "Amount of Times": 1, "Measurement": 0, "PCB Symbol": "R6"},
        # 5 -> 6: distinct_measure (2 edges: 40mm and 400mm)
        {"id": 758, "Item": [{"id": 5}], "Contains": [{"id": 6}], "Amount of Times": 1, "Measurement": 40.0, "PCB Symbol": ""},
        {"id": 759, "Item": [{"id": 5}], "Contains": [{"id": 6}], "Amount of Times": 1, "Measurement": 400.0, "PCB Symbol": ""},
        # 1 -> 7: single-edge child (should be ignored by duplicate scanner)
        {"id": 800, "Item": [{"id": 1}], "Contains": [{"id": 7}], "Amount of Times": 1, "Measurement": 0, "PCB Symbol": ""},
    ]

    mock_client._get_all_rows.side_effect = lambda tbl: mock_bom if str(tbl) in ("508", "mock_bom") else (mock_assembly if str(tbl) in ("701", "mock_assembly") else [])

    async def _test():
        server = create_mcp_server(mock_client)
        res = await server.call_tool("scan_bom_duplicates", {"apply": False})
        data = json.loads(res.content[0].text)

        assert data["totals"]["true_duplicate"] == 1
        assert data["totals"]["placement_split"] == 1
        assert data["totals"]["distinct_measure"] == 1
        assert data["totals"]["total"] == 3

        groups = data["groups"]
        assert len(groups) == 3

        # Group 1: 50-00007 -> 40-00097 (placement_split)
        g_split = next(g for g in groups if g["parent_pn"] == "50-00007" and g["child_pn"] == "40-00097")
        assert g_split["classification"] == "placement_split"
        assert g_split["action"] == "merge"
        assert g_split["sum_qty"] == 2
        assert g_split["designators"] == ["R5", "R6"]
        assert len(g_split["edges"]) == 2

        # Group 2: 50-00027 -> 10-00023 (distinct_measure)
        g_measure = next(g for g in groups if g["parent_pn"] == "50-00027" and g["child_pn"] == "10-00023")
        assert g_measure["classification"] == "distinct_measure"
        assert g_measure["action"] == "keep_separate"
        assert g_measure["sum_qty"] == 2
        assert len(g_measure["edges"]) == 2

        # Group 3: 55-00014 -> 20-00027 (true_duplicate)
        g_dup = next(g for g in groups if g["parent_pn"] == "55-00014" and g["child_pn"] == "20-00027")
        assert g_dup["classification"] == "true_duplicate"
        assert g_dup["action"] == "merge"
        assert g_dup["sum_qty"] == 28
        assert g_dup["designators"] == []
        assert len(g_dup["edges"]) == 2

        # Verify single edge 40-00001 was ignored
        assert not any(g["child_pn"] == "40-00001" for g in groups)

    asyncio.run(_test())


def test_scan_bom_duplicates_subtree_filter():
    from unittest.mock import MagicMock
    from app.mcp_server import create_mcp_server

    mock_client = MagicMock()
    mock_client.table_bom = "508"
    mock_client.table_assembly = "701"

    mock_bom = [
        {"id": 1, "Part Number": "55-00014", "Item description": "Housing Assy"},
        {"id": 2, "Part Number": "20-00027", "Item description": "Magnet", "Consumption UoM": [{"id": 3, "value": "Piece"}]},
        {"id": 3, "Part Number": "50-00007", "Item description": "Board Assy"},
        {"id": 4, "Part Number": "40-00097", "Item description": "Resistor", "Consumption UoM": [{"id": 3, "value": "Piece"}]},
    ]
    mock_assembly = [
        {"id": 149, "Item": [{"id": 1}], "Contains": [{"id": 2}], "Amount of Times": 14, "Measurement": 0, "PCB Symbol": ""},
        {"id": 152, "Item": [{"id": 1}], "Contains": [{"id": 2}], "Amount of Times": 14, "Measurement": 0, "PCB Symbol": ""},
        {"id": 100, "Item": [{"id": 3}], "Contains": [{"id": 4}], "Amount of Times": 1, "Measurement": 0, "PCB Symbol": "R5"},
        {"id": 101, "Item": [{"id": 3}], "Contains": [{"id": 4}], "Amount of Times": 1, "Measurement": 0, "PCB Symbol": "R6"},
    ]

    mock_client._get_all_rows.side_effect = lambda tbl: mock_bom if str(tbl) in ("508", "mock_bom") else (mock_assembly if str(tbl) in ("701", "mock_assembly") else [])

    async def _test():
        server = create_mcp_server(mock_client)
        res = await server.call_tool("scan_bom_duplicates", {"part_number_or_id": "55-00014", "apply": False})
        data = json.loads(res.content[0].text)

        assert data["totals"]["total"] == 1
        assert data["totals"]["true_duplicate"] == 1
        assert data["totals"]["placement_split"] == 0
        assert len(data["groups"]) == 1
        assert data["groups"][0]["parent_pn"] == "55-00014"
        assert data["groups"][0]["child_pn"] == "20-00027"

    asyncio.run(_test())


def test_scan_bom_duplicates_apply():
    from unittest.mock import MagicMock
    from app.mcp_server import create_mcp_server

    mock_client = MagicMock()
    mock_client.table_bom = "508"
    mock_client.table_assembly = "701"

    mock_bom = [
        {"id": 1, "Part Number": "55-00014", "Item description": "Housing Assy"},
        {"id": 2, "Part Number": "20-00027", "Item description": "Magnet", "Consumption UoM": [{"id": 3, "value": "Piece"}]},
        {"id": 3, "Part Number": "50-00007", "Item description": "Board Assy"},
        {"id": 4, "Part Number": "40-00097", "Item description": "Resistor", "Consumption UoM": [{"id": 3, "value": "Piece"}]},
        {"id": 5, "Part Number": "50-00027", "Item description": "Cable Assy"},
        {"id": 6, "Part Number": "10-00023", "Item description": "Wire", "Consumption UoM": [{"id": 4, "value": "Millimeter"}]},
    ]

    table_assembly_state = [
        # True duplicate (149, 152) -> lowest 149, sum 28
        {"id": 149, "Item": [{"id": 1}], "Contains": [{"id": 2}], "Amount of Times": 14, "Measurement": 0, "PCB Symbol": ""},
        {"id": 152, "Item": [{"id": 1}], "Contains": [{"id": 2}], "Amount of Times": 14, "Measurement": 0, "PCB Symbol": ""},
        # Placement split (100, 101) -> lowest 100, sum 2, designators "R5, R6"
        {"id": 100, "Item": [{"id": 3}], "Contains": [{"id": 4}], "Amount of Times": 1, "Measurement": 0, "PCB Symbol": "R5"},
        {"id": 101, "Item": [{"id": 3}], "Contains": [{"id": 4}], "Amount of Times": 1, "Measurement": 0, "PCB Symbol": "R6"},
        # Distinct measure (758, 759) -> MUST NOT BE TOUCHED
        {"id": 758, "Item": [{"id": 5}], "Contains": [{"id": 6}], "Amount of Times": 1, "Measurement": 40.0, "PCB Symbol": ""},
        {"id": 759, "Item": [{"id": 5}], "Contains": [{"id": 6}], "Amount of Times": 1, "Measurement": 400.0, "PCB Symbol": ""},
    ]

    mock_client._get_all_rows.side_effect = lambda tbl: mock_bom if str(tbl) in ("508", "mock_bom") else list(table_assembly_state)

    def mock_update_assembly(edge_id, quantity=None, pcb_symbol=None, **kwargs):
        for row in table_assembly_state:
            if row["id"] == edge_id:
                if quantity is not None:
                    row["Amount of Times"] = quantity
                if pcb_symbol is not None:
                    row["PCB Symbol"] = pcb_symbol
                return row
        return {}

    def mock_delete_assembly(edge_id):
        nonlocal table_assembly_state
        table_assembly_state = [r for r in table_assembly_state if r["id"] != edge_id]

    mock_client.update_assembly.side_effect = mock_update_assembly
    mock_client.delete_assembly.side_effect = mock_delete_assembly

    async def _test():
        server = create_mcp_server(mock_client)
        res = await server.call_tool("scan_bom_duplicates", {"apply": True})
        data = json.loads(res.content[0].text)

        assert "verified" in data
        verified = data["verified"]
        assert len(verified) == 2

        v1 = next(v for v in verified if v["parent_pn"] == "55-00014" and v["child_pn"] == "20-00027")
        assert v1["status"] == "verified"
        assert v1["surviving_edge_id"] == 149
        assert v1["deleted_edge_ids"] == [152]
        assert v1["pre_sum_qty"] == 28
        assert v1["post_sum_qty"] == 28
        assert v1["merged_group_gone"] is True
        assert v1["quantity_unchanged"] is True

        v2 = next(v for v in verified if v["parent_pn"] == "50-00007" and v["child_pn"] == "40-00097")
        assert v2["status"] == "verified"
        assert v2["surviving_edge_id"] == 100
        assert v2["deleted_edge_ids"] == [101]
        assert v2["pre_sum_qty"] == 2
        assert v2["post_sum_qty"] == 2
        assert v2["merged_group_gone"] is True
        assert v2["quantity_unchanged"] is True

        # Distinct measure group (758, 759) must NOT be modified or deleted
        assert not any(v["parent_pn"] == "50-00027" for v in verified)
        remaining_ids = [r["id"] for r in table_assembly_state]
        assert 758 in remaining_ids
        assert 759 in remaining_ids

        # Surviving edges check in state
        surviving_149 = next(r for r in table_assembly_state if r["id"] == 149)
        assert surviving_149["Amount of Times"] == 28
        assert surviving_149["PCB Symbol"] == "N/A"

        surviving_100 = next(r for r in table_assembly_state if r["id"] == 100)
        assert surviving_100["Amount of Times"] == 2
        assert surviving_100["PCB Symbol"] == "R5, R6"

        assert 152 not in remaining_ids
        assert 101 not in remaining_ids

    asyncio.run(_test())


def test_scan_bom_duplicates_apply_fail_closed():
    from unittest.mock import MagicMock
    from app.mcp_server import create_mcp_server

    mock_client = MagicMock()
    mock_client.table_bom = "508"
    mock_client.table_assembly = "701"

    mock_bom = [
        {"id": 1, "Part Number": "55-00014", "Item description": "Housing Assy"},
        {"id": 2, "Part Number": "20-00027", "Item description": "Magnet", "Consumption UoM": [{"id": 3, "value": "Piece"}]},
    ]
    mock_assembly = [
        {"id": 149, "Item": [{"id": 1}], "Contains": [{"id": 2}], "Amount of Times": 14, "Measurement": 0, "PCB Symbol": ""},
        {"id": 152, "Item": [{"id": 1}], "Contains": [{"id": 2}], "Amount of Times": 14, "Measurement": 0, "PCB Symbol": ""},
    ]

    mock_client._get_all_rows.side_effect = lambda tbl: mock_bom if str(tbl) in ("508", "mock_bom") else list(mock_assembly)
    mock_client.update_assembly.side_effect = RuntimeError("Baserow connection error")

    async def _test():
        server = create_mcp_server(mock_client)
        res = await server.call_tool("scan_bom_duplicates", {"apply": True})
        data = json.loads(res.content[0].text)

        assert "verified" in data
        assert len(data["verified"]) == 1
        assert data["verified"][0]["status"] == "failed"
        assert "Baserow connection error" in data["verified"][0]["error"]

    asyncio.run(_test())


def test_get_bom_tree_converted_dimensional_grouping():
    from unittest.mock import patch
    from app.baserow_client import BaserowClient

    mock_bom = [
        {"id": 1, "Part Number": "50-00027", "Item description": "Cable Assy"},
        {"id": 2, "Part Number": "10-00000", "Item description": "Equal Length Wire", "Consumption UoM": [{"id": 4, "value": "Millimeter"}]},
        {"id": 3, "Part Number": "10-00023", "Item description": "Different Length Wire", "Consumption UoM": [{"id": 4, "value": "Millimeter"}]},
    ]
    mock_assembly = [
        # 50-00027 -> 10-00000: edge 1 is 100 cm (mult 10 -> 1000mm), edge 2 is 1 m (mult 1000 -> 1000mm)
        {"id": 101, "Item": [{"id": 1}], "Contains": [{"id": 2}], "Amount of Times": 1, "Measurement": 100.0, "Measurement UoM": [{"id": 5, "value": "Centimeter"}], "PCB Symbol": ""},
        {"id": 102, "Item": [{"id": 1}], "Contains": [{"id": 2}], "Amount of Times": 2, "Measurement": 1.0, "Measurement UoM": [{"id": 6, "value": "Meter"}], "PCB Symbol": ""},
        # 50-00027 -> 10-00023: differing lengths 40 mm and 400 mm
        {"id": 758, "Item": [{"id": 1}], "Contains": [{"id": 3}], "Amount of Times": 1, "Measurement": 40.0, "Measurement UoM": [{"id": 4, "value": "Millimeter"}], "PCB Symbol": ""},
        {"id": 759, "Item": [{"id": 1}], "Contains": [{"id": 3}], "Amount of Times": 1, "Measurement": 400.0, "Measurement UoM": [{"id": 4, "value": "Millimeter"}], "PCB Symbol": ""},
    ]

    with patch.object(BaserowClient, "_get_all_rows") as mock_rows:
        mock_rows.side_effect = lambda tbl, *args, **kwargs: mock_bom if str(tbl) in ("508", "mock_bom") else (mock_assembly if str(tbl) in ("701", "mock_assembly") else [])
        client = BaserowClient()
        client.table_bom = "508"
        client.table_assembly = "701"
        tree = client.get_bom_tree()

        assert len(tree) == 1
        root = tree[0]
        children = root["children"]
        assert len(children) == 3

        # Combined dimensional node for 10-00000: 100 cm == 1 m == 1000 mm, qty 1 + 2 = 3
        wire_eq = next(c for c in children if c["part_number"] == "10-00000")
        assert wire_eq["quantity"] == 3
        assert wire_eq["length"] == 1000.0
        assert wire_eq["uom"] == "mm"
        assert wire_eq["quantity_label"] == "3 x 1000mm"
        assert wire_eq["edge_id"] == 101
        assert wire_eq["edge_ids"] == [101, 102]

        # Separate dimensional nodes for 10-00023: 40 mm and 400 mm
        wires_diff = [c for c in children if c["part_number"] == "10-00023"]
        assert len(wires_diff) == 2
        assert wires_diff[0]["length"] == 40.0
        assert wires_diff[0]["edge_id"] == 758
        assert "edge_ids" not in wires_diff[0]
        assert "pcb_symbols" not in wires_diff[0]

        assert wires_diff[1]["length"] == 400.0
        assert wires_diff[1]["edge_id"] == 759
        assert "edge_ids" not in wires_diff[1]
        assert "pcb_symbols" not in wires_diff[1]


def test_inventory_summary_collapsed_revisions(mock_client):
    async def _test():
        server = create_mcp_server(mock_client)
        orig_side_effect = mock_client._get_all_rows.side_effect

        # Assembly 20 contains:
        # - A-001 Rev.B (id 11, Production Use, $12) with qty 3
        # - A-001 Rev.A (id 10, Finish Stock, $10) with qty 2
        # - ME-FAST-001 (id 3, $0.10) with qty 5
        mock_client._get_all_rows.side_effect = lambda tbl: (
            orig_side_effect("508") if tbl == "508" else (
                [
                    {"id": 201, "Item": [{"id": 20}], "Contains": [{"id": 11}], "Amount of Times": 3},
                    {"id": 202, "Item": [{"id": 20}], "Contains": [{"id": 10}], "Amount of Times": 2},
                    {"id": 203, "Item": [{"id": 20}], "Contains": [{"id": 3}], "Amount of Times": 5},
                ] if tbl == "701" else orig_side_effect(tbl)
            )
        )

        res = await server.call_tool("get_inventory_summary", {
            "part_number_or_id": "ASY-REV-001",
            "target_build_qty": 1.0
        })
        data = json.loads(res.content[0].text)

        # Total unique PNs should be 2: A-001 and ME-FAST-001
        assert data["total_unique_terminal_parts"] == 2
        parts = data["required_parts"]
        assert len(parts) == 2

        # A-001 must be collapsed into 1 line, choosing current revision (Rev.B, id 11)
        a001_line = next(p for p in parts if p["part_number"] == "A-001")
        assert a001_line["part_id"] == 11
        assert a001_line["required_quantity"] == 5.0  # 3 + 2
        assert a001_line["unit_price"] == 12.0
        assert a001_line["subtotal_cost"] == 60.0
        assert a001_line["collapsed_revisions"] == ["A-001 Rev.B", "A-001 Rev.A"]

        # Fastener line must NOT have collapsed_revisions
        fast_line = next(p for p in parts if p["part_number"] == "ME-FAST-001")
        assert fast_line["part_id"] == 3
        assert fast_line["required_quantity"] == 5.0
        assert fast_line["unit_price"] == 0.10
        assert fast_line["subtotal_cost"] == 0.50
        assert "collapsed_revisions" not in fast_line

        # Total cost computed from collapsed lines: 60.0 + 0.50 = 60.50
        assert data["total_estimated_unit_bom_cost"] == 60.50

        mock_client._get_all_rows.side_effect = orig_side_effect

    asyncio.run(_test())


def test_problem_scanner_stale_revision_rule(monkeypatch):
    from app.baserow_client import ProblemScanner, BaserowClient, evaluate_condition
    import time

    # 1. Test evaluate_condition with has_stale_revision and aliases
    row = {"id": 1, "Part Number": "TEST-01"}
    for alias in ("has_stale_revision", "Has Stale Revision", "has_stale_revision_refs", "stale_revision"):
        cond = {"field": alias, "operator": "equals", "value": "true"}
        assert evaluate_condition(row, cond, has_children=True, has_stale_revision=True) is True
        assert evaluate_condition(row, cond, has_children=True, has_stale_revision=False) is False
        assert evaluate_condition(row, cond, has_children=False, has_stale_revision=False) is False

    # 2. Test ProblemScanner scan with real definition
    client = BaserowClient()
    orig_sleep = time.sleep
    monkeypatch.setattr("app.baserow_client.time.sleep", lambda x: None)

    # 3 assemblies:
    # - 100: Clean top assembly (contains subassembly 200, which has instructions)
    # - 200: Subassembly with stale WI toll (BOM child is A-001 Rev.B (id 11), toll is A-001 Rev.A (id 10))
    # - 300: Subassembly with stale BOM edge (BOM child is A-001 Rev.A (id 10))
    # Terminal items:
    # - 10: A-001 Rev.A (Finish Stock)
    # - 11: A-001 Rev.B (Production Use -> current)
    # - 2: PCBA-001 (Production Use)
    bom_rows = [
        {"id": 100, "Part Number": "ASY-TOP", "Full PN": "ASY-TOP Rev.A", "State": {"value": "Production Use"}},
        {"id": 200, "Part Number": "ASY-STALE-TOLL", "Full PN": "ASY-STALE-TOLL Rev.A", "State": {"value": "Production Use"}},
        {"id": 300, "Part Number": "ASY-STALE-EDGE", "Full PN": "ASY-STALE-EDGE Rev.A", "State": {"value": "Production Use"}},
        {"id": 10, "Part Number": "A-001", "Revision": "A", "Full PN": "A-001 Rev.A", "State": {"value": "Finish Stock"}},
        {"id": 11, "Part Number": "A-001", "Revision": "B", "Full PN": "A-001 Rev.B", "State": {"value": "Production Use"}},
        {"id": 2, "Part Number": "PCBA-001", "Revision": "1", "Full PN": "PCBA-001 Rev.1", "State": {"value": "Production Use"}},
    ]

    assembly_rows = [
        # 100 contains 200 (qty 1) and 2 (qty 1)
        {"id": 1, "Item": [{"id": 100}], "Contains": [{"id": 200}], "Amount of Times": 1},
        {"id": 2, "Item": [{"id": 100}], "Contains": [{"id": 2}], "Amount of Times": 1},
        # 200 contains 11 (qty 1)
        {"id": 3, "Item": [{"id": 200}], "Contains": [{"id": 11}], "Amount of Times": 1},
        # 300 contains 10 (qty 1) -> Stale BOM edge (10 is Rev.A, current is Rev.B)
        {"id": 4, "Item": [{"id": 300}], "Contains": [{"id": 10}], "Amount of Times": 1},
    ]

    instruction_rows = [
        # 100 instructions: clean toll to 200 and 2
        {
            "id": 1001,
            "Parent Item": [{"id": 100}],
            "Set Index": 1,
            "Photo": [{"url": "http://photo.png"}],
            "Toll Map": json.dumps([
                {"edge_id": 1, "item_id": 200, "toll": True, "qty": 1.0},
                {"edge_id": 2, "item_id": 2, "toll": True, "qty": 1.0},
            ])
        },
        # 200 instructions: stale toll to 10 (Rev.A) while BOM requires 11 (Rev.B)
        {
            "id": 2001,
            "Parent Item": [{"id": 200}],
            "Set Index": 1,
            "Photo": [{"url": "http://photo.png"}],
            "Toll Map": json.dumps([
                {"edge_id": None, "item_id": 10, "toll": True, "qty": 1.0}
            ])
        },
        # 300 instructions: toll to 10
        {
            "id": 3001,
            "Parent Item": [{"id": 300}],
            "Set Index": 1,
            "Photo": [{"url": "http://photo.png"}],
            "Toll Map": json.dumps([
                {"edge_id": 4, "item_id": 10, "toll": True, "qty": 1.0}
            ])
        }
    ]

    def mock_get_all_rows(table_id, params=None):
        if str(table_id) == str(client.table_bom):
            return bom_rows
        elif str(table_id) == str(client.table_assembly):
            return assembly_rows
        elif str(table_id) == str(client.table_instructions):
            return instruction_rows
        return []

    monkeypatch.setattr(client, "_get_all_rows", mock_get_all_rows)

    scanner = ProblemScanner()
    defs = [
        {
            "id": "stale_revision_reference",
            "name": "Stale Revision Reference",
            "rule": {"field": "has_stale_revision", "operator": "equals", "value": "true"}
        }
    ]
    monkeypatch.setattr(scanner, "load_definitions", lambda: defs)
    scanner.start_scan(client)
    if scanner.thread:
        scanner.thread.join(timeout=5.0)

    assert scanner.status == "completed"

    # ASY-STALE-TOLL (id 200) has stale WI toll -> Stale Revision Reference
    assert "Stale Revision Reference" in scanner.problems.get(200, [])

    # ASY-STALE-EDGE (id 300) has stale BOM edge -> Stale Revision Reference
    assert "Stale Revision Reference" in scanner.problems.get(300, [])

    # ASY-TOP (id 100) is clean in its assembly scope -> NO Stale Revision Reference
    assert "Stale Revision Reference" not in scanner.problems.get(100, [])


def test_purchase_kit_surface(mock_client):
    async def _test():
        server = create_mcp_server(mock_client)

        # 1. get_item_details
        res_kit = await server.call_tool("get_item_details", {"part_number_or_id": "EL-PCBA-001"})
        data_kit = json.loads(res_kit.content[0].text)
        assert data_kit["purchase_kit"] is True

        res_non_kit = await server.call_tool("get_item_details", {"part_number_or_id": "ASY-TOP-001"})
        data_non_kit = json.loads(res_non_kit.content[0].text)
        assert data_non_kit["purchase_kit"] is False

        # 2. get_bom_tree (root + at least one child)
        # Root ASY-TOP-001 (not kit) with child EL-PCBA-001 (kit) and ME-FAST-001 (not kit)
        res_tree = await server.call_tool("get_bom_tree", {"part_number_or_id": "ASY-TOP-001"})
        data_tree = json.loads(res_tree.content[0].text)
        assert data_tree["purchase_kit"] is False
        assert len(data_tree["children"]) >= 2
        child_kit = next(c for c in data_tree["children"] if c["part_number"] == "EL-PCBA-001")
        assert child_kit["purchase_kit"] is True
        child_non_kit = next(c for c in data_tree["children"] if c["part_number"] == "ME-FAST-001")
        assert child_non_kit["purchase_kit"] is False

        # Root as a purchase kit
        res_tree_root_kit = await server.call_tool("get_bom_tree", {"part_number_or_id": "EL-PCBA-001"})
        data_tree_root_kit = json.loads(res_tree_root_kit.content[0].text)
        assert data_tree_root_kit["purchase_kit"] is True

        # Compact mode
        res_tree_compact = await server.call_tool("get_bom_tree", {"part_number_or_id": "ASY-TOP-001", "compact": True})
        data_tree_compact = json.loads(res_tree_compact.content[0].text)
        assert data_tree_compact["purchase_kit"] is False
        compact_child_kit = next(c for c in data_tree_compact["children"] if c["part_number"] == "EL-PCBA-001")
        assert compact_child_kit["purchase_kit"] is True

        # 3. search_items
        res_search_kit = await server.call_tool("search_items", {"query": "PCBA"})
        data_search_kit = json.loads(res_search_kit.content[0].text)
        assert data_search_kit["count"] > 0
        search_kit_item = next(i for i in data_search_kit["items"] if i["part_number"] == "EL-PCBA-001")
        assert search_kit_item["purchase_kit"] is True

        res_search_non_kit = await server.call_tool("search_items", {"query": "ASY"})
        data_search_non_kit = json.loads(res_search_non_kit.content[0].text)
        assert data_search_non_kit["count"] > 0
        search_non_kit_item = next(i for i in data_search_non_kit["items"] if i["part_number"] == "ASY-TOP-001")
        assert search_non_kit_item["purchase_kit"] is False

    asyncio.run(_test())







# ---------------------------------------------------------------------------
# Regression tests for identifier resolution, search limits, inventory qty,
# and BOM-tree root reporting.
# ---------------------------------------------------------------------------

def test_find_item_by_pn_or_id_exact_only_no_fuzzy_fallback():
    """A partial/truncated identifier must NOT silently resolve to a different part."""
    client = MagicMock()
    rows = [
        {"id": 1, "Part Number": "55-00020", "Full PN": "55-00020 Rev.A", "Revision": "A",
         "Item description": "Enclosure Kit", "State": [{"id": 1, "value": "Production Use"}]},
        {"id": 2, "Part Number": "55-00021", "Full PN": "55-00021 Rev.A", "Revision": "A",
         "Item description": "XLR sub-assembly", "State": [{"id": 1, "value": "Production Use"}]},
    ]
    client.get_items.return_value = rows
    client.get_item.side_effect = lambda iid: next(
        (x for x in rows if x["id"] == iid), {"error": "Not found"})

    # Exact Part Number / Full PN / numeric ID still resolve.
    assert _find_item_by_pn_or_id(client, "55-00021")["id"] == 2
    assert _find_item_by_pn_or_id(client, "55-00020 Rev.A")["id"] == 1
    assert _find_item_by_pn_or_id(client, "2")["id"] == 2

    # A truncated identifier that is a substring of a real PN must NOT match it.
    assert _find_item_by_pn_or_id(client, "55-0002") is None
    # Unknown identifiers stay unresolved.
    assert _find_item_by_pn_or_id(client, "NOPE-99999") is None


def test_find_item_by_pn_or_id_prefers_current_revision_and_pins_full_pn():
    """Bare PN -> most current revision (+ ambiguity annotation); Full PN -> exact row."""
    client = MagicMock()
    rows = [
        {"id": 10, "Part Number": "A-001", "Full PN": "A-001 Rev.A", "Revision": "A",
         "Item description": "Rev A", "State": [{"id": 4, "value": "Finish Stock (Use Up)"}]},
        {"id": 11, "Part Number": "A-001", "Full PN": "A-001 Rev.B", "Revision": "B",
         "Item description": "Rev B", "State": [{"id": 1, "value": "Production Use"}]},
    ]
    client.get_items.return_value = rows
    client.get_item.side_effect = lambda iid: next(
        (x for x in rows if x["id"] == iid), {"error": "Not found"})

    got = _find_item_by_pn_or_id(client, "A-001")
    assert got["id"] == 11  # current (Production Use), not the retired Rev.A
    assert set(got["_ambiguous_matches"]) == {"A-001 Rev.A", "A-001 Rev.B"}

    # An exact Full PN pins the exact revision.
    assert _find_item_by_pn_or_id(client, "A-001 Rev.A")["id"] == 10


def test_search_items_non_positive_limit_returns_empty(mock_client):
    async def _test():
        server = create_mcp_server(mock_client)
        for lim in (0, -1):
            res = await server.call_tool("search_items", {"limit": lim})
            data = json.loads(res.content[0].text)
            assert data["count"] == 0
            assert data["items"] == []

    asyncio.run(_test())


def test_inventory_summary_non_positive_qty_rejected(mock_client):
    async def _test():
        server = create_mcp_server(mock_client)
        for q in (0, -5):
            res = await server.call_tool("get_inventory_summary", {
                "part_number_or_id": "ASY-TOP-001", "target_build_qty": q})
            data = json.loads(res.content[0].text)
            assert "error" in data
            assert "required_parts" not in data

    asyncio.run(_test())


def test_bom_tree_returns_all_roots_and_reports_truncation():
    """Every root is returned; deliberate capping is announced, never silent."""
    client = MagicMock()
    client.table_bom = "508"
    client.table_assembly = "701"
    client.table_instructions = "5770"
    client.get_bom_tree.return_value = [
        {"id": 1000 + i, "part_number": f"80-{i:05d}", "name": f"Root {i}", "children": []}
        for i in range(12)
    ]
    client._get_all_rows.side_effect = lambda tbl, *a, **k: []
    client.get_instruction_sets_for_item.return_value = []

    server = create_mcp_server(client)

    async def _test():
        res = await server.call_tool("get_bom_tree", {})
        data = json.loads(res.content[0].text)
        assert data["root_count"] == 12
        assert len(data["bom_tree"]) == 12          # nothing silently dropped
        assert "truncated" not in data
        assert data["roots_returned"] == 12

        res_cap = await server.call_tool("get_bom_tree", {"max_nodes": 5})
        data_cap = json.loads(res_cap.content[0].text)
        assert data_cap["truncated"] is True        # explicit cap is announced
        assert len(data_cap["bom_tree"]) == 5

    asyncio.run(_test())


def test_search_items_filter_uses_full_candidate_pool(mock_client):
    """A category filter must not be starved by a small `limit`.

    The tool fetches candidates, then filters locally, so when a filter is present it
    must rank all matches (limit=None) instead of stopping at the user's `limit`.
    """
    async def _test():
        server = create_mcp_server(mock_client)
        mock_client.search_items.reset_mock()
        res = await server.call_tool("search_items", {
            "query": "Connector", "category": "Electrical COTS", "limit": 5})
        data = json.loads(res.content[0].text)
        assert "error" not in data
        # Every match is considered before the category filter.
        assert "limit" in mock_client.search_items.call_args.kwargs
        assert mock_client.search_items.call_args.kwargs["limit"] is None

        # With no filter, the user's limit is passed straight through.
        mock_client.search_items.reset_mock()
        await server.call_tool("search_items", {"query": "Connector", "limit": 5})
        assert mock_client.search_items.call_args.kwargs.get("limit") == 5

    asyncio.run(_test())


def test_create_bom_edge_happy_path(mock_client):
    """create_bom_edge creates a new assembly relation edge with offline UoM resolution."""
    mock_client._get_all_rows.side_effect = lambda tbl: []
    mock_client.create_assembly.reset_mock()
    mock_client.create_assembly.return_value = {"id": 101}

    async def _test():
        server = create_mcp_server(mock_client)
        res = await server.call_tool("create_bom_edge", {
            "parent_part_number_or_id": "ASY-TOP-001",
            "child_part_number_or_id": "ME-FAST-001",
            "quantity": 4.0,
            "length": 0.0,
            "pcb_symbol": "H1-H4",
            "uom_id": "pcs"
        })
        data = json.loads(res.content[0].text)
        assert data["ok"] is True
        assert data["action"] == "created"
        assert data["edge_id"] == 101
        assert data["parent"]["part_number"] == "ASY-TOP-001"
        assert data["parent"]["name"] == "Top Main Assembly"
        assert data["child"]["part_number"] == "ME-FAST-001"
        assert data["child"]["name"] == "M3x8mm Screw"
        assert data["quantity"] == 4.0
        assert data["length"] == 0.0
        assert "Successfully created BOM edge" in data["message"]

        mock_client.create_assembly.assert_called_once_with(
            parent_id=1,
            child_id=3,
            quantity=4.0,
            length=0.0,
            pcb_symbol="H1-H4",
            uom_id=3  # offline UoM resolution 'pcs' -> 3
        )

    asyncio.run(_test())


def test_create_bom_edge_duplicate_edge(mock_client):
    """Duplicate edge returns existing edge_id, unless quantity is explicitly passed (which updates)."""
    existing_edges = [
        {"id": 55, "Item": [{"id": 1}], "Contains": [{"id": 2}], "Amount of Times": 2.0, "Measurement": 0.0}
    ]
    mock_client._get_all_rows.side_effect = lambda tbl: list(existing_edges)
    mock_client.create_assembly.reset_mock()
    mock_client.update_assembly.reset_mock()
    mock_client.update_assembly.return_value = {"id": 55, "Amount of Times": 5.0}

    async def _test():
        server = create_mcp_server(mock_client)

        # 1. Without explicit quantity: reports 'existing', does not modify or create
        res = await server.call_tool("create_bom_edge", {
            "parent_part_number_or_id": "ASY-TOP-001",
            "child_part_number_or_id": "EL-PCBA-001"
        })
        data = json.loads(res.content[0].text)
        assert data["ok"] is True
        assert data["action"] == "existing"
        assert data["edge_id"] == 55
        assert data["quantity"] == 2.0
        assert "already exists" in data["message"]
        assert not mock_client.create_assembly.called
        assert not mock_client.update_assembly.called

        # 2. With explicit quantity: reports 'updated', updates existing edge
        res2 = await server.call_tool("create_bom_edge", {
            "parent_part_number_or_id": "ASY-TOP-001",
            "child_part_number_or_id": "EL-PCBA-001",
            "quantity": 5.0
        })
        data2 = json.loads(res2.content[0].text)
        assert data2["ok"] is True
        assert data2["action"] == "updated"
        assert data2["edge_id"] == 55
        assert data2["quantity"] == 5.0
        assert "Updated existing assembly edge" in data2["message"]
        assert not mock_client.create_assembly.called
        mock_client.update_assembly.assert_called_once_with(
            55,
            quantity=5.0
        )

    asyncio.run(_test())


def test_create_bom_edge_refuses_cycle(mock_client):
    """create_bom_edge refuses direct cycles, multi-tier cycles, and self-referencing edges."""
    async def _test():
        server = create_mcp_server(mock_client)

        # 1. Direct cycle: edge 1 -> 2 exists, try to create 2 -> 1
        mock_client._get_all_rows.side_effect = lambda tbl: [
            {"id": 10, "Item": [{"id": 1}], "Contains": [{"id": 2}]}
        ]
        mock_client.create_assembly.reset_mock()
        res_direct = await server.call_tool("create_bom_edge", {
            "parent_part_number_or_id": "EL-PCBA-001",
            "child_part_number_or_id": "ASY-TOP-001"
        })
        data_direct = json.loads(res_direct.content[0].text)
        assert data_direct["ok"] is False
        assert "ancestor" in data_direct["message"].lower()
        assert "ASY-TOP-001" in data_direct["message"]
        assert not mock_client.create_assembly.called

        # 2. Multi-tier cycle: 1 -> 2 -> 3 exists, try to create 3 -> 1
        mock_client._get_all_rows.side_effect = lambda tbl: [
            {"id": 10, "Item": [{"id": 1}], "Contains": [{"id": 2}]},
            {"id": 11, "Item": [{"id": 2}], "Contains": [{"id": 3}]}
        ]
        res_multi = await server.call_tool("create_bom_edge", {
            "parent_part_number_or_id": "ME-FAST-001",
            "child_part_number_or_id": "ASY-TOP-001"
        })
        data_multi = json.loads(res_multi.content[0].text)
        assert data_multi["ok"] is False
        assert "ancestor" in data_multi["message"].lower()
        assert "ASY-TOP-001" in data_multi["message"]
        assert not mock_client.create_assembly.called

        # 3. Self-referencing edge: parent == child
        res_self = await server.call_tool("create_bom_edge", {
            "parent_part_number_or_id": "ASY-TOP-001",
            "child_part_number_or_id": "ASY-TOP-001"
        })
        data_self = json.loads(res_self.content[0].text)
        assert data_self["ok"] is False
        assert "same item" in data_self["message"].lower()
        assert not mock_client.create_assembly.called

    asyncio.run(_test())


def test_delete_bom_edge_happy_path(mock_client):
    """delete_bom_edge locates edge, calls delete_assembly, and returns deleted details."""
    existing_edges = [
        {"id": 77, "Item": [{"id": 1}], "Contains": [{"id": 2}]}
    ]
    mock_client._get_all_rows.side_effect = lambda tbl: list(existing_edges)
    mock_client.delete_assembly.reset_mock()
    mock_client.delete_assembly.return_value = None

    async def _test():
        server = create_mcp_server(mock_client)
        res = await server.call_tool("delete_bom_edge", {"edge_id": "77"})
        data = json.loads(res.content[0].text)
        assert data["ok"] is True
        assert data["action"] == "deleted"
        assert data["edge_id"] == 77
        assert data["parent"]["part_number"] == "ASY-TOP-001"
        assert data["parent"]["name"] == "Top Main Assembly"
        assert data["child"]["part_number"] == "EL-PCBA-001"
        assert data["child"]["name"] == "Main Control Board"
        assert "Successfully deleted" in data["message"]

        mock_client.delete_assembly.assert_called_once_with(77)

    asyncio.run(_test())


def test_delete_bom_edge_unknown_id(mock_client):
    """delete_bom_edge returns ok: false for unknown or invalid IDs without calling delete_assembly."""
    mock_client._get_all_rows.side_effect = lambda tbl: []
    mock_client.delete_assembly.reset_mock()

    async def _test():
        server = create_mcp_server(mock_client)

        # Unknown ID
        res = await server.call_tool("delete_bom_edge", {"edge_id": "99999"})
        data = json.loads(res.content[0].text)
        assert data["ok"] is False
        assert "not found" in data["message"].lower()
        assert not mock_client.delete_assembly.called

        # Non-numeric ID
        res_invalid = await server.call_tool("delete_bom_edge", {"edge_id": "not-a-number"})
        data_invalid = json.loads(res_invalid.content[0].text)
        assert data_invalid["ok"] is False
        assert "invalid" in data_invalid["message"].lower()
        assert not mock_client.delete_assembly.called

    asyncio.run(_test())


def test_create_bom_edge_revision_resolution_and_ambiguity(mock_client):
    """create_bom_edge resolves bare Part Number to current revision and annotates ambiguity."""
    mock_client._get_all_rows.side_effect = lambda tbl: []
    mock_client.create_assembly.reset_mock()
    mock_client.create_assembly.return_value = {"id": 102}

    async def _test():
        server = create_mcp_server(mock_client)
        # 'A-001' has Rev.A (Finish Stock, id 10) and Rev.B (Production Use, id 11)
        res = await server.call_tool("create_bom_edge", {
            "parent_part_number_or_id": "ASY-TOP-001",
            "child_part_number_or_id": "A-001",
            "quantity": 1.0
        })
        data = json.loads(res.content[0].text)
        assert data["ok"] is True
        assert data["action"] == "created"
        # Must resolve to current revision Rev.B (id 11)
        assert mock_client.create_assembly.call_args.kwargs["child_id"] == 11
        # Child metadata must annotate ambiguity
        assert "_ambiguous_matches" in data["child"]
        assert "A-001 Rev.A" in data["child"]["_ambiguous_matches"]
        assert "A-001 Rev.B" in data["child"]["_ambiguous_matches"]

    asyncio.run(_test())


def _make_mock_client_with_items(items, edges=None):
    from unittest.mock import MagicMock
    edges = edges or []
    client = MagicMock()
    client.table_bom = "508"
    client.table_assembly = "701"
    client.get_items.return_value = items
    client.get_item.side_effect = lambda item_id: next((i for i in items if i["id"] == item_id), None)
    client._get_all_rows.side_effect = lambda tbl, *args, **kwargs: items if str(tbl) in ("508", "mock_bom") else list(edges)
    client.create_assembly.return_value = {"id": 100}
    client.update_assembly.return_value = {"id": 100}
    return client


def test_create_bom_edge_unit_mismatch_returns_error_with_hint():
    """Unit mismatch returns ok: false, names both categories, and hints the child item's units."""
    items = [
        {"id": 1, "Part Number": "ASY-TOP-001", "Item description": "Top Main Assembly", "Consumption UoM": [{"id": 3, "value": "Piece"}]},
        {"id": 2, "Part Number": "20-00027", "Item description": "Magnet", "Consumption UoM": [{"id": 3, "value": "Piece"}]},
        {"id": 3, "Part Number": "10-00023", "Item description": "Wire", "Consumption UoM": [{"id": 4, "value": "Millimeter"}]},
    ]
    mock_client = _make_mock_client_with_items(items)

    async def _test():
        server = create_mcp_server(mock_client)

        # 1. Piece item requested with Length unit (mm)
        res = await server.call_tool("create_bom_edge", {
            "parent_part_number_or_id": "ASY-TOP-001",
            "child_part_number_or_id": "20-00027",
            "uom_id": "mm"
        })
        data = json.loads(res.content[0].text)
        assert data["ok"] is False
        assert "Unit category mismatch" in data["error"]
        assert "Length" in data["error"]
        assert "Unit" in data["error"]
        assert "Piece" in data["error"] or "pcs" in data["error"]
        assert not mock_client.create_assembly.called

        # 2. Length item requested with count unit (pcs)
        res2 = await server.call_tool("create_bom_edge", {
            "parent_part_number_or_id": "ASY-TOP-001",
            "child_part_number_or_id": "10-00023",
            "uom_id": "pcs"
        })
        data2 = json.loads(res2.content[0].text)
        assert data2["ok"] is False
        assert "Unit category mismatch" in data2["error"]
        assert "Length" in data2["error"]
        assert "Unit" in data2["error"]
        assert "Millimeter" in data2["error"] or "mm" in data2["error"]
        assert not mock_client.create_assembly.called

    asyncio.run(_test())


def test_create_bom_edge_matching_category_passes_and_reports_uom():
    """Matching unit category passes and reports the uom in force in the result."""
    items = [
        {"id": 1, "Part Number": "ASY-TOP-001", "Item description": "Top Main Assembly"},
        {"id": 3, "Part Number": "10-00023", "Item description": "Wire", "Consumption UoM": [{"id": 4, "value": "Millimeter"}]},
    ]
    mock_client = _make_mock_client_with_items(items)
    mock_client.create_assembly.return_value = {"id": 201}

    async def _test():
        server = create_mcp_server(mock_client)

        # 1. Matching category: wire (Length: mm) created with uom_id="cm" (Length)
        res = await server.call_tool("create_bom_edge", {
            "parent_part_number_or_id": "ASY-TOP-001",
            "child_part_number_or_id": "10-00023",
            "length": 10.0,
            "uom_id": "cm"
        })
        data = json.loads(res.content[0].text)
        assert data["ok"] is True
        assert data["action"] == "created"
        assert "uom" in data
        assert data["uom"]["id"] == 5
        assert data["uom"]["name"] == "Centimeter"
        assert data["uom"]["symbol"] == "cm"
        assert data["uom"]["category"] == "Length"
        mock_client.create_assembly.assert_called_with(
            parent_id=1,
            child_id=3,
            quantity=1.0,
            length=10.0,
            pcb_symbol="N/A",
            uom_id=5
        )

        # 2. Omitting uom_id: wire (Length: mm) uses item's Consumption UoM and reports it back
        mock_client.create_assembly.reset_mock()
        mock_client.create_assembly.return_value = {"id": 202}
        res2 = await server.call_tool("create_bom_edge", {
            "parent_part_number_or_id": "ASY-TOP-001",
            "child_part_number_or_id": "10-00023",
            "length": 25.0
        })
        data2 = json.loads(res2.content[0].text)
        assert data2["ok"] is True
        assert data2["action"] == "created"
        assert "uom" in data2
        assert data2["uom"]["id"] == 4
        assert data2["uom"]["name"] == "Millimeter"
        assert data2["uom"]["symbol"] == "mm"
        assert data2["uom"]["category"] == "Length"
        mock_client.create_assembly.assert_called_with(
            parent_id=1,
            child_id=3,
            quantity=1.0,
            length=25.0,
            pcb_symbol="N/A",
            uom_id=4
        )

        # 3. Omitting uom_id on a count item with UoM: Magnet (Piece) reports Unit UoM
        mock_client.create_assembly.reset_mock()
        mock_client.create_assembly.return_value = {"id": 203}
        magnet_items = [
            {"id": 1, "Part Number": "ASY-TOP-001", "Item description": "Top Main Assembly"},
            {"id": 2, "Part Number": "20-00027", "Item description": "Magnet", "Consumption UoM": [{"id": 3, "value": "Piece"}]},
        ]
        server_magnet = create_mcp_server(_make_mock_client_with_items(magnet_items))
        res3 = await server_magnet.call_tool("create_bom_edge", {
            "parent_part_number_or_id": "ASY-TOP-001",
            "child_part_number_or_id": "20-00027"
        })
        data3 = json.loads(res3.content[0].text)
        assert data3["ok"] is True
        assert data3["action"] == "created"
        assert "uom" in data3
        assert data3["uom"]["id"] == 3
        assert data3["uom"]["name"] == "Piece"
        assert data3["uom"]["symbol"] == "pcs"
        assert data3["uom"]["category"] == "Unit"

    asyncio.run(_test())


def test_create_bom_edge_equal_pcs_edges_combine():
    """Two count/pcs edges combine regardless of measurement."""
    items = [
        {"id": 1, "Part Number": "ASY-TOP-001", "Item description": "Top Main Assembly"},
        {"id": 2, "Part Number": "20-00027", "Item description": "Magnet", "Consumption UoM": [{"id": 3, "value": "Piece"}]},
    ]
    edges = [
        {"id": 61, "Item": [{"id": 1}], "Contains": [{"id": 2}], "Amount of Times": 3.0, "Measurement": 0.0, "Measurement UoM": [{"id": 3, "value": "Piece"}]}
    ]
    mock_client = _make_mock_client_with_items(items, edges)

    async def _test():
        server = create_mcp_server(mock_client)

        # Calling without explicit quantity returns existing
        res = await server.call_tool("create_bom_edge", {
            "parent_part_number_or_id": "ASY-TOP-001",
            "child_part_number_or_id": "20-00027",
            "uom_id": "pcs"
        })
        data = json.loads(res.content[0].text)
        assert data["ok"] is True
        assert data["action"] == "existing"
        assert data["edge_id"] == 61
        assert data["quantity"] == 3.0
        assert not mock_client.create_assembly.called
        assert not mock_client.update_assembly.called

        # Calling with explicit quantity updates existing edge
        res2 = await server.call_tool("create_bom_edge", {
            "parent_part_number_or_id": "ASY-TOP-001",
            "child_part_number_or_id": "20-00027",
            "quantity": 8.0,
            "uom_id": "pcs"
        })
        data2 = json.loads(res2.content[0].text)
        assert data2["ok"] is True
        assert data2["action"] == "updated"
        assert data2["edge_id"] == 61
        assert data2["quantity"] == 8.0
        assert not mock_client.create_assembly.called
        mock_client.update_assembly.assert_called_once_with(61, quantity=8.0, uom_id=3)

    asyncio.run(_test())


def test_create_bom_edge_equal_converted_lengths_combine():
    """Equal converted lengths combine (100 cm == 1000 mm)."""
    items = [
        {"id": 1, "Part Number": "ASY-TOP-001", "Item description": "Top Main Assembly"},
        {"id": 3, "Part Number": "10-00023", "Item description": "Wire", "Consumption UoM": [{"id": 4, "value": "Millimeter"}]},
    ]
    # Existing edge: 100 cm (id 5, multiplier 10.0 -> converted 1000.0 mm)
    edges = [
        {"id": 71, "Item": [{"id": 1}], "Contains": [{"id": 3}], "Amount of Times": 1.0, "Measurement": 100.0, "Measurement UoM": [{"id": 5, "value": "Centimeter"}]}
    ]
    mock_client = _make_mock_client_with_items(items, edges)

    async def _test():
        server = create_mcp_server(mock_client)

        # Call with 1000 mm (multiplier 1.0 -> converted 1000.0 mm). Must combine with 100 cm edge!
        res = await server.call_tool("create_bom_edge", {
            "parent_part_number_or_id": "ASY-TOP-001",
            "child_part_number_or_id": "10-00023",
            "length": 1000.0,
            "uom_id": "mm"
        })
        data = json.loads(res.content[0].text)
        assert data["ok"] is True
        assert data["action"] == "existing"
        assert data["edge_id"] == 71
        assert not mock_client.create_assembly.called

        # Also 1 m (multiplier 1000.0 -> converted 1000.0 mm) with explicit quantity updates edge 71
        res2 = await server.call_tool("create_bom_edge", {
            "parent_part_number_or_id": "ASY-TOP-001",
            "child_part_number_or_id": "10-00023",
            "quantity": 5.0,
            "length": 1.0,
            "uom_id": "m"
        })
        data2 = json.loads(res2.content[0].text)
        assert data2["ok"] is True
        assert data2["action"] == "updated"
        assert data2["edge_id"] == 71
        assert not mock_client.create_assembly.called
        mock_client.update_assembly.assert_called_once_with(71, quantity=5.0, length=1.0, uom_id=6)

    asyncio.run(_test())


def test_create_bom_edge_differing_lengths_create_distinct_edge():
    """Differing lengths create a second distinct edge (100 mm vs 150 mm)."""
    items = [
        {"id": 1, "Part Number": "ASY-TOP-001", "Item description": "Top Main Assembly"},
        {"id": 3, "Part Number": "10-00023", "Item description": "Wire", "Consumption UoM": [{"id": 4, "value": "Millimeter"}]},
    ]
    # Existing edge: 100 mm
    edges = [
        {"id": 81, "Item": [{"id": 1}], "Contains": [{"id": 3}], "Amount of Times": 1.0, "Measurement": 100.0, "Measurement UoM": [{"id": 4, "value": "Millimeter"}]}
    ]
    mock_client = _make_mock_client_with_items(items, edges)
    mock_client.create_assembly.return_value = {"id": 82}

    async def _test():
        server = create_mcp_server(mock_client)

        # Request 150 mm: different converted value, must create a distinct edge
        res = await server.call_tool("create_bom_edge", {
            "parent_part_number_or_id": "ASY-TOP-001",
            "child_part_number_or_id": "10-00023",
            "quantity": 2.0,
            "length": 150.0,
            "uom_id": "mm"
        })
        data = json.loads(res.content[0].text)
        assert data["ok"] is True
        assert data["action"] == "created"
        assert data["edge_id"] == 82
        assert not mock_client.update_assembly.called
        mock_client.create_assembly.assert_called_once_with(
            parent_id=1,
            child_id=3,
            quantity=2.0,
            length=150.0,
            pcb_symbol="N/A",
            uom_id=4
        )

    asyncio.run(_test())


def test_create_bom_edge_volume_pairs_with_volume():
    """Volume units pair with volume items, error on length/unit mismatch, and combine on equal converted volume."""
    items = [
        {"id": 1, "Part Number": "ASY-TOP-001", "Item description": "Top Main Assembly"},
        {"id": 4, "Part Number": "30-00001", "Item description": "Adhesive Glue", "Consumption UoM": [{"id": 7, "value": "Milliliter"}]},
    ]
    # Existing edge: 1 Liter (id 8, multiplier 1000.0 -> converted 1000.0 ml)
    edges = [
        {"id": 91, "Item": [{"id": 1}], "Contains": [{"id": 4}], "Amount of Times": 1.0, "Measurement": 1.0, "Measurement UoM": [{"id": 8, "value": "Liter"}]}
    ]
    mock_client = _make_mock_client_with_items(items, edges)
    mock_client.create_assembly.return_value = {"id": 92}

    async def _test():
        server = create_mcp_server(mock_client)

        # 1. Mismatch: pairing volume item with length unit (mm) fails
        res_mismatch = await server.call_tool("create_bom_edge", {
            "parent_part_number_or_id": "ASY-TOP-001",
            "child_part_number_or_id": "30-00001",
            "uom_id": "mm"
        })
        data_mismatch = json.loads(res_mismatch.content[0].text)
        assert data_mismatch["ok"] is False
        assert "Volume" in data_mismatch["error"]
        assert "Length" in data_mismatch["error"]
        assert "Milliliter" in data_mismatch["error"] or "ml" in data_mismatch["error"]

        # 2. Equal converted volume combines: 1000 ml == 1 Liter
        res_combine = await server.call_tool("create_bom_edge", {
            "parent_part_number_or_id": "ASY-TOP-001",
            "child_part_number_or_id": "30-00001",
            "length": 1000.0,
            "uom_id": "ml"
        })
        data_combine = json.loads(res_combine.content[0].text)
        assert data_combine["ok"] is True
        assert data_combine["action"] == "existing"
        assert data_combine["edge_id"] == 91
        assert not mock_client.create_assembly.called

        # 3. Differing volume creates distinct edge: 500 ml vs 1000 ml
        res_create = await server.call_tool("create_bom_edge", {
            "parent_part_number_or_id": "ASY-TOP-001",
            "child_part_number_or_id": "30-00001",
            "length": 500.0,
            "uom_id": "ml"
        })
        data_create = json.loads(res_create.content[0].text)
        assert data_create["ok"] is True
        assert data_create["action"] == "created"
        assert data_create["edge_id"] == 92
        mock_client.create_assembly.assert_called_once_with(
            parent_id=1,
            child_id=4,
            quantity=1.0,
            length=500.0,
            pcb_symbol="N/A",
            uom_id=7
        )

    asyncio.run(_test())


# =============================================================================
# BACKUP & RESTORE MCP TOOLS TESTS (MOCKED)
# =============================================================================

def test_list_backups_tool_happy_path(mock_client):
    """Cover list_backups happy path: formatted id, created, size_bytes, and summary."""
    mock_backups = [
        {
            "backup_id": "backup_2026-09-21_12-00-00_manual",
            "filename": "backup_2026-09-21_12-00-00_manual.zip",
            "timestamp": "2026-09-21T12:00:00+00:00",
            "created_at_display": "2026-09-21 12:00:00",
            "metrics": {
                "total_rows_count": 250,
                "total_tables_count": 9,
                "archive_size_bytes": 1048576
            }
        },
        {
            "backup_id": "backup_2026-09-20_20-00-00_daily",
            "timestamp": "2026-09-20T20:00:00+00:00",
            "summary": "Custom summary: 180 items archived",
            "metrics": {
                "archive_size_bytes": 524288
            }
        },
        {
            "backup_id": "backup_2026-09-19_08-00-00_bare",
            "timestamp": "2026-09-19T08:00:00+00:00",
            "size_bytes": 1024
        }
    ]

    async def _test():
        with patch("app.backup_manager.list_backups", return_value=mock_backups) as mock_list:
            server = create_mcp_server(mock_client)
            res = await server.call_tool("list_backups", {})
            data = json.loads(res.content[0].text)

            assert data["ok"] is True
            assert data["count"] == 3
            assert len(data["backups"]) == 3

            b1 = data["backups"][0]
            assert b1["id"] == "backup_2026-09-21_12-00-00_manual"
            assert b1["created"] == "2026-09-21T12:00:00+00:00"
            assert b1["size_bytes"] == 1048576
            assert "250 rows" in b1["summary"]
            assert "9 tables" in b1["summary"]

            b2 = data["backups"][1]
            assert b2["id"] == "backup_2026-09-20_20-00-00_daily"
            assert b2["summary"] == "Custom summary: 180 items archived"
            assert b2["size_bytes"] == 524288

            b3 = data["backups"][2]
            assert b3["id"] == "backup_2026-09-19_08-00-00_bare"
            assert b3["size_bytes"] == 1024
            assert "summary" not in b3

            mock_list.assert_called_once_with()

    asyncio.run(_test())


def test_list_backups_tool_failure(mock_client):
    """Cover list_backups error handling when backup_manager raises."""
    async def _test():
        with patch("app.backup_manager.list_backups", side_effect=OSError("Disk read error")):
            server = create_mcp_server(mock_client)
            res = await server.call_tool("list_backups", {})
            data = json.loads(res.content[0].text)
            assert data["ok"] is False
            assert "Disk read error" in data["error"]

    asyncio.run(_test())


def test_create_backup_tool_happy_path(mock_client):
    """Cover create_backup happy path with signature mirroring."""
    manifest = {
        "backup_id": "backup_2026-09-21_13-00-00_manual",
        "filename": "backup_2026-09-21_13-00-00_manual.zip",
        "timestamp": "2026-09-21T13:00:00+00:00",
        "metrics": {
            "archive_size_bytes": 2048000,
            "total_rows_count": 300,
            "total_tables_count": 9
        }
    }

    async def _test():
        with patch("app.backup_manager.create_backup", return_value=manifest) as mock_create:
            server = create_mcp_server(mock_client)
            res = await server.call_tool("create_backup", {
                "custom_note": "Pre-deployment backup",
                "backup_type": "manual"
            })
            data = json.loads(res.content[0].text)

            assert data["ok"] is True
            assert data["action"] == "created"
            assert data["backup_id"] == "backup_2026-09-21_13-00-00_manual"
            assert data["size_bytes"] == 2048000
            assert "backup_2026-09-21_13-00-00_manual" in data["message"]

            mock_create.assert_called_once_with(
                backup_type="manual",
                custom_note="Pre-deployment backup"
            )

            # Credentials are not tool arguments; passing one is rejected, not forwarded.
            res_cred = await server.call_tool("create_backup", {"token": "abc"})
            assert "Unknown argument(s) ['token']" in json.loads(res_cred.content[0].text)["error"]
            assert mock_create.call_count == 1
            tools = {t.name: t for t in await server.list_tools()}
            assert set(tools["create_backup"].input_schema["properties"]) == {"backup_type", "custom_note"}

    asyncio.run(_test())


def test_create_backup_tool_failure(mock_client):
    """Cover create_backup failure returning honest error structure."""
    async def _test():
        with patch("app.backup_manager.create_backup", side_effect=RuntimeError("Baserow connection timeout")):
            server = create_mcp_server(mock_client)
            res = await server.call_tool("create_backup", {})
            data = json.loads(res.content[0].text)

            assert data["ok"] is False
            assert "error" in data
            assert "Baserow connection timeout" in data["error"]

    asyncio.run(_test())


def test_restore_backup_tool_refused_without_confirm(mock_client):
    """Cover restore_backup refusing execution without confirm=True."""
    async def _test():
        with patch("app.backup_manager.restore_backup") as mock_restore:
            server = create_mcp_server(mock_client)

            # 1. Default (no confirm argument)
            res_default = await server.call_tool("restore_backup", {
                "backup_id": "backup_2026-09-21_12-00-00_manual"
            })
            data_default = json.loads(res_default.content[0].text)
            assert data_default["ok"] is False
            assert data_default["requires_confirmation"] is True
            assert "backup_2026-09-21_12-00-00_manual" in data_default["error"]
            assert "overwrite" in data_default["error"].lower()
            mock_restore.assert_not_called()

            # 2. Explicit confirm=False
            res_false = await server.call_tool("restore_backup", {
                "backup_id": "backup_2026-09-21_12-00-00_manual",
                "confirm": False
            })
            data_false = json.loads(res_false.content[0].text)
            assert data_false["ok"] is False
            assert data_false["requires_confirmation"] is True
            assert "backup_2026-09-21_12-00-00_manual" in data_false["error"]
            assert "overwrite" in data_false["error"].lower()
            mock_restore.assert_not_called()

    asyncio.run(_test())


def test_restore_backup_tool_proceeds_with_confirm(mock_client):
    """Cover restore_backup executing when confirm=True."""
    restore_result = {
        "success": True,
        "restored_backup_id": "backup_2026-09-21_12-00-00_manual",
        "restored_counts": {"BOM": 100, "Assembly": 50}
    }

    async def _test():
        with patch("app.backup_manager.restore_backup", return_value=restore_result) as mock_restore:
            server = create_mcp_server(mock_client)
            res = await server.call_tool("restore_backup", {
                "backup_id": "backup_2026-09-21_12-00-00_manual",
                "confirm": True
            })
            data = json.loads(res.content[0].text)

            assert data["ok"] is True
            assert data["action"] == "restored"
            assert data["backup_id"] == "backup_2026-09-21_12-00-00_manual"
            assert "backup_2026-09-21_12-00-00_manual" in data["message"]
            mock_restore.assert_called_once_with("backup_2026-09-21_12-00-00_manual")

    asyncio.run(_test())


def test_restore_backup_tool_unknown_backup_id(mock_client):
    """Cover restore_backup handling unknown backup id when confirm=True."""
    async def _test():
        with patch("app.backup_manager.restore_backup", side_effect=FileNotFoundError("Backup archive backup_unknown.zip not found.")):
            server = create_mcp_server(mock_client)
            res = await server.call_tool("restore_backup", {
                "backup_id": "backup_unknown",
                "confirm": True
            })
            data = json.loads(res.content[0].text)

            assert data["ok"] is False
            assert "error" in data
            assert "backup_unknown" in data["error"]
            assert "not found" in data["error"].lower()

    asyncio.run(_test())


def test_restore_backup_tool_empty_backup_id(mock_client):
    """Cover restore_backup handling empty or missing backup_id."""
    async def _test():
        with patch("app.backup_manager.restore_backup") as mock_restore:
            server = create_mcp_server(mock_client)
            res = await server.call_tool("restore_backup", {
                "backup_id": "",
                "confirm": True
            })
            data = json.loads(res.content[0].text)

            assert data["ok"] is False
            assert "error" in data
            assert "Missing backup_id" in data["error"]
            mock_restore.assert_not_called()

    asyncio.run(_test())


# =============================================================================
# TESTS - CREATE_ITEM_REVISION & ADD_REVISION
# =============================================================================

def test_create_item_revision_success(mock_client):
    """Cover create_item_revision tool success with exact result shapes and revision increment A->B."""
    async def _test():
        # Item 1 is ASY-TOP-001 Rev.A
        mock_client.plan_revision.return_value = {"next_revision": "B"}
        mock_client.add_revision.return_value = {
            "id": 100,
            "Part Number": "ASY-TOP-001",
            "Revision": "B",
            "Full PN": "ASY-TOP-001 Rev.B",
            "State": "Production Use",
            "edges_repointed": 2,
            "children_copied": 3
        }

        server = create_mcp_server(mock_client)
        res = await server.call_tool("create_item_revision", {"assessment": GREEN_ASSESSMENT,
            "part_number_or_id": "ASY-TOP-001 Rev.A",
            "old_disposition": "Scrap",
            "change_reference": "ECO-42 2026-11-19"
        })
        data = json.loads(res.content[0].text)

        assert data["ok"] is True
        assert data["action"] == "revised"
        assert data["old"] == {
            "id": 1,
            "full_pn": "ASY-TOP-001 Rev.A",
            "state": "Superseded",
            "disposition": "Scrap",
        }
        assert data["new"] == {
            "id": 100,
            "full_pn": "ASY-TOP-001 Rev.B",
            "revision": "B"
        }
        assert data["edges_repointed"] == 2
        assert data["children_copied"] == 3
        assert "Created revision B (ASY-TOP-001 Rev.B) replacing ASY-TOP-001 Rev.A" in data["message"]
        mock_client.add_revision.assert_called_once_with(
            1,
            old_disposition="Scrap",
            change_reference="ECO-42 2026-11-19",
            old_state=None,
        )

    asyncio.run(_test())


def test_create_item_revision_increments_y_to_aa(mock_client):
    """Cover revision increment Y->AA."""
    async def _test():
        # Create an item with revision Y (Z is not a QI-001 revision letter)
        item_y = {
            "id": 99,
            "Part Number": "40-00127",
            "Full PN": "40-00127 Rev.Y",
            "Revision": "Y",
            "State": {"value": "Production Use"}
        }
        mock_client.get_item.return_value = item_y
        mock_client.get_items.return_value = [item_y]
        mock_client.plan_revision.return_value = {"next_revision": "AA"}
        mock_client.add_revision.return_value = {
            "id": 101,
            "Part Number": "40-00127",
            "Revision": "AA",
            "Full PN": "40-00127 Rev.AA",
            "State": "Production Use",
            "edges_repointed": 1,
            "children_copied": 0
        }

        server = create_mcp_server(mock_client)
        res = await server.call_tool("create_item_revision", {"assessment": GREEN_ASSESSMENT,
            "part_number_or_id": "40-00127 Rev.Y",
            "old_disposition": "Use up",
            "change_reference": "ECO-7 2026-11-19"
        })
        data = json.loads(res.content[0].text)

        assert data["ok"] is True
        assert data["action"] == "revised"
        assert data["old"]["full_pn"] == "40-00127 Rev.Y"
        assert data["new"]["revision"] == "AA"
        assert data["new"]["full_pn"] == "40-00127 Rev.AA"
        mock_client.add_revision.assert_called_once_with(
            99,
            old_disposition="Use up",
            change_reference="ECO-7 2026-11-19",
            old_state=None,
        )

    asyncio.run(_test())


def test_create_item_revision_dispositions_allowed(mock_client):
    """Cover the five QI-001 dispositions on the retired old revision."""
    async def _test():
        mock_client.plan_revision.return_value = {"next_revision": "B"}
        mock_client.add_revision.return_value = {
            "id": 102,
            "Part Number": "ASY-TOP-001",
            "Revision": "B",
            "Full PN": "ASY-TOP-001 Rev.B",
            "edges_repointed": 0,
            "children_copied": 0
        }

        server = create_mcp_server(mock_client)

        for disposition in ("Use up", "Return to supplier"):
            res = await server.call_tool("create_item_revision", {"assessment": GREEN_ASSESSMENT,
                "part_number_or_id": "1",
                "old_disposition": disposition,
                "change_reference": "ECO-1 2026-11-19",
            })
            data = json.loads(res.content[0].text)
            assert data["ok"] is True
            assert data["old"]["state"] == "Superseded"
            assert data["old"]["disposition"] == disposition

        mock_client.add_revision.assert_called_with(
            1,
            old_disposition="Return to supplier",
            change_reference="ECO-1 2026-11-19",
            old_state=None,
        )

    asyncio.run(_test())


def test_create_item_revision_invalid_disposition(mock_client):
    """Cover rejection of a missing/invalid old_disposition, listing the five options."""
    async def _test():
        server = create_mcp_server(mock_client)
        res = await server.call_tool("create_item_revision", {"assessment": GREEN_ASSESSMENT,
            "part_number_or_id": "ASY-TOP-001",
            "old_disposition": "Production Use"
        })
        data = json.loads(res.content[0].text)

        assert data["ok"] is False
        assert "old_disposition is required" in data["error"]
        assert "Use up" in data["error"]
        assert "Return to supplier" in data["error"]
        mock_client.add_revision.assert_not_called()

    asyncio.run(_test())


def test_create_item_revision_unknown_item(mock_client):
    """Cover unknown item returns {'ok': false}."""
    async def _test():
        mock_client.get_item.return_value = None
        server = create_mcp_server(mock_client)
        res = await server.call_tool("create_item_revision", {"assessment": GREEN_ASSESSMENT,
            "part_number_or_id": "UNKNOWN-PN-999",
            "old_disposition": "Scrap"
        })
        data = json.loads(res.content[0].text)

        assert data["ok"] is False
        assert "error" in data
        assert "not found" in data["error"].lower()
        mock_client.add_revision.assert_not_called()

    asyncio.run(_test())


def test_create_item_revision_bare_pn_ambiguity(mock_client):
    """Cover bare PN picking most current revision and annotating _ambiguous_matches."""
    async def _test():
        # A-001 has id 10 (Rev.A, EOL) and id 11 (Rev.B, Production Use) in mock_client
        mock_client.plan_revision.return_value = {"next_revision": "C"}
        mock_client.add_revision.return_value = {
            "id": 12,
            "Part Number": "A-001",
            "Revision": "C",
            "Full PN": "A-001 Rev.C",
            "edges_repointed": 0,
            "children_copied": 0
        }

        server = create_mcp_server(mock_client)
        res = await server.call_tool("create_item_revision", {"assessment": GREEN_ASSESSMENT,
            "part_number_or_id": "A-001",
            "old_disposition": "Hold",
            "change_reference": "ECO-9 2026-11-19"
        })
        data = json.loads(res.content[0].text)

        assert data["ok"] is True
        # Must pick id 11 (Production Use) over id 10 (EOL)
        assert data["old"]["id"] == 11
        assert data["old"]["full_pn"] == "A-001 Rev.B"
        assert "_ambiguous_matches" in data
        assert len(data["_ambiguous_matches"]) >= 2
        mock_client.add_revision.assert_called_once_with(
            11,
            old_disposition="Hold",
            change_reference="ECO-9 2026-11-19",
            old_state=None,
        )

    asyncio.run(_test())


def test_baserow_client_add_revision_edge_repointing_and_uom_preservation():
    """
    Direct test of BaserowClient.add_revision with mock HTTP:
    - increments revision (A -> B, and Y -> AA)
    - re-points parents (edge where old revision is child) to new row
    - copies children with UoM preserved (edge Measurement UoM -> child Consumption UoM -> child Purchase UoM)
    - sets old revision state to Superseded with its disposition
    - rejects an invalid old_disposition
    """
    from app.baserow_client import BaserowClient

    # 1. Invalid old_disposition rejected
    client = BaserowClient()
    with pytest.raises(ValueError) as excinfo:
        client.add_revision(10, old_disposition="Invalid State")
    assert "Invalid disposition" in str(excinfo.value)
    assert "Use up" in str(excinfo.value)
    assert "Return to supplier" in str(excinfo.value)

    # 2. Test full execution of add_revision
    src_item = {
        "id": 10,
        "Part Number": "50-00007",
        "Revision": "A",
        "Item description": "Sensor Module",
        "State": [{"id": 1, "value": "Production Use"}],
        "Blackbox": False,
        "Disposition": [],
        "Change reference": "",
        "Revision Assessment": "",
    }

    all_items = [
        src_item,
        {
            "id": 20,
            "Part Number": "10-00001",
            "Revision": "A",
            "Item description": "Raw Wire",
            "Consumption UoM": [{"id": 4, "value": "Millimeter"}],
            "Purchase UoM": [{"id": 6, "value": "Meter"}]
        },
        {
            "id": 30,
            "Part Number": "10-00002",
            "Revision": "A",
            "Item description": "Tubing",
            "Consumption UoM": [],
            "Purchase UoM": [{"id": 6, "value": "Meter"}]
        },
        {
            "id": 40,
            "Part Number": "20-00001",
            "Revision": "A",
            "Item description": "Screw",
            "Consumption UoM": [],
            "Purchase UoM": []
        }
    ]

    # Assembly rows:
    # Edge 101: item 10 is parent to child 20 (has explicit edge Measurement UoM = cm, id 5)
    # Edge 102: item 10 is parent to child 30 (no edge UoM -> falls back to child Purchase UoM = m, id 6)
    # Edge 103: item 10 is parent to child 40 (no edge UoM, no child UoM -> None)
    # Edge 201: item 10 is child in parent 900 (parent BOM) -> MUST BE REPOINTED
    # Edge 202: item 10 is child in parent 901 (parent BOM) -> MUST BE REPOINTED
    assembly_rows = [
        {"id": 101, "Item": [{"id": 10}], "Contains": [{"id": 20}], "Amount of Times": 2, "Measurement": 15.0, "Measurement UoM": [{"id": 5, "value": "Centimeter"}], "PCB Symbol": "W1"},
        {"id": 102, "Item": [{"id": 10}], "Contains": [{"id": 30}], "Amount of Times": 1, "Measurement": 2.0, "Measurement UoM": [], "PCB Symbol": "T1"},
        {"id": 103, "Item": [{"id": 10}], "Contains": [{"id": 40}], "Amount of Times": 4, "Measurement": 0.0, "Measurement UoM": [], "PCB Symbol": "S1"},
        {"id": 201, "Item": [{"id": 900}], "Contains": [{"id": 10}], "Amount of Times": 1, "Measurement": 0.0, "PCB Symbol": ""},
        {"id": 202, "Item": [{"id": 901}], "Contains": [{"id": 10}], "Amount of Times": 3, "Measurement": 0.0, "PCB Symbol": ""}
    ]

    mock_client = BaserowClient()
    mock_client.table_bom = "508"
    mock_client.table_assembly = "701"
    mock_client.table_pn_categories = "42471"
    mock_client.api_url = "http://mock-baserow"
    mock_client.headers = {"Authorization": "Token mock"}
    mock_client.get_items = MagicMock(return_value=all_items)
    mock_client._get_all_rows = MagicMock(return_value=assembly_rows)
    mock_client.create_assembly = MagicMock(return_value={"id": 999})
    mock_client.get_state_id = MagicMock(side_effect=lambda s: {
        "Superseded": [9], "Development": [7], "EOL": [4]
    }.get(s, [1]))
    mock_client.get_select_options = MagicMock(return_value=[{"id": 501, "value": "Scrap"}])
    mock_client.scanner = MagicMock()

    # Mock _request for GET (src_item), POST (create new item), PATCH (repointing & EOL)
    new_item_created = {
        "id": 11,
        "Part Number": "50-00007",
        "Revision": "B",
        "Item description": "Sensor Module",
        "State": [1]
    }

    def fake_request(method, url, **kwargs):
        res = MagicMock()
        res.status_code = 200
        if method == "GET":
            res.json.return_value = src_item
        elif method == "POST":
            res.json.return_value = dict(new_item_created)
        elif method == "PATCH":
            res.json.return_value = {"success": True}
        return res

    mock_client._request = MagicMock(side_effect=fake_request)

    res_item = mock_client.add_revision(
        10, old_disposition="Scrap", change_reference="ECO-3 2026-11-19"
    )

    assert res_item["id"] == 11
    assert res_item["Revision"] == "B"
    assert res_item["edges_repointed"] == 2
    assert res_item["children_copied"] == 3

    # Verify parent repointing PATCHes:
    # Edges 201 and 202 had old revision 10 as child -> patched to Contains: [11]
    patch_calls = [
        call for call in mock_client._request.call_args_list
        if call[0][0] == "PATCH"
    ]
    # Expect 3 PATCH calls: 2 for parent edges repointed, 1 for old revision state
    assert len(patch_calls) == 3

    # Check parent repoints
    repoint_calls = [c for c in patch_calls if f"table/{mock_client.table_assembly}" in c[0][1]]
    assert len(repoint_calls) == 2
    assert f"/{mock_client.table_assembly}/201/" in repoint_calls[0][0][1]
    assert repoint_calls[0][1]["json"] == {"Contains": [11]}
    assert f"/{mock_client.table_assembly}/202/" in repoint_calls[1][0][1]
    assert repoint_calls[1][1]["json"] == {"Contains": [11]}

    # Check old item retired to Superseded with its disposition
    eol_call = [c for c in patch_calls if f"table/{mock_client.table_bom}/10/" in c[0][1]][0]
    assert eol_call[1]["json"] == {"State": [9], "Disposition": 501}

    # Verify children copied with UoM preserved:
    # 3 create_assembly calls for children 20, 30, 40
    assert mock_client.create_assembly.call_count == 3
    # Call 1: child 20 had edge Measurement UoM = cm (id 5)
    mock_client.create_assembly.assert_any_call(11, 20, 2, 15.0, "W1", uom_id=5)
    # Call 2: child 30 had no edge UoM -> child Purchase UoM = m (id 6)
    mock_client.create_assembly.assert_any_call(11, 30, 1, 2.0, "T1", uom_id=6)
    # Call 3: child 40 had no edge or child UoM -> uom_id=None
    mock_client.create_assembly.assert_any_call(11, 40, 4, 0.0, "S1", uom_id=None)


def test_bare_pn_resolution_lifecycle_tie_highest_rev_wins():
    """Defect 1: Lifecycle tie => highest revision letter wins (A-D all same state => D)."""
    client = MagicMock()
    rows = [
        {"id": 517, "Part Number": "50-00024", "Full PN": "50-00024 Rev.A", "Revision": "A", "State": [{"id": 2, "value": "Engineerig Use"}]},
        {"id": 519, "Part Number": "50-00024", "Full PN": "50-00024 Rev.B", "Revision": "B", "State": [{"id": 2, "value": "Engineerig Use"}]},
        {"id": 520, "Part Number": "50-00024", "Full PN": "50-00024 Rev.C", "Revision": "C", "State": [{"id": 2, "value": "Engineerig Use"}]},
        {"id": 521, "Part Number": "50-00024", "Full PN": "50-00024 Rev.D", "Revision": "D", "State": [{"id": 2, "value": "Engineerig Use"}]},
    ]
    client.get_items.return_value = rows
    item = _find_item_by_pn_or_id(client, "50-00024")
    assert item is not None
    assert item["id"] == 521
    assert item["Revision"] == "D"
    assert item["Full PN"] == "50-00024 Rev.D"
    assert item["_ambiguous_matches"] == [
        "50-00024 Rev.A", "50-00024 Rev.B", "50-00024 Rev.C", "50-00024 Rev.D"
    ]
    assert item["_ambiguous_selection"] == {
        "full_pn": "50-00024 Rev.D",
        "tie_break": "revision"
    }


def test_bare_pn_resolution_state_outranks_higher_revision():
    """Defect 1: A more current state beats a higher revision letter (Rev.A Production Use vs Rev.B EOL => A)."""
    client = MagicMock()
    rows = [
        {"id": 101, "Part Number": "50-00099", "Full PN": "50-00099 Rev.A", "Revision": "A", "State": [{"id": 1, "value": "Production Use"}]},
        {"id": 102, "Part Number": "50-00099", "Full PN": "50-00099 Rev.B", "Revision": "B", "State": [{"id": 5, "value": "EOL"}]},
    ]
    client.get_items.return_value = rows
    item = _find_item_by_pn_or_id(client, "50-00099")
    assert item is not None
    assert item["id"] == 101
    assert item["Revision"] == "A"
    assert item["Full PN"] == "50-00099 Rev.A"
    assert item["_ambiguous_matches"] == ["50-00099 Rev.A", "50-00099 Rev.B"]
    assert item["_ambiguous_selection"] == {
        "full_pn": "50-00099 Rev.A",
        "tie_break": "lifecycle_state"
    }


def test_bare_pn_resolution_multi_char_revision_ordering():
    """Defect 1: Multi-length revision letters order correctly (Z < AA: Rev.Z vs Rev.AA tie => AA)."""
    client = MagicMock()
    rows = [
        {"id": 201, "Part Number": "50-00100", "Full PN": "50-00100 Rev.Z", "Revision": "Z", "State": [{"id": 1, "value": "Production Use"}]},
        {"id": 202, "Part Number": "50-00100", "Full PN": "50-00100 Rev.AA", "Revision": "AA", "State": [{"id": 1, "value": "Production Use"}]},
    ]
    client.get_items.return_value = rows
    item = _find_item_by_pn_or_id(client, "50-00100")
    assert item is not None
    assert item["id"] == 202
    assert item["Revision"] == "AA"
    assert item["Full PN"] == "50-00100 Rev.AA"
    assert item["_ambiguous_selection"] == {
        "full_pn": "50-00100 Rev.AA",
        "tie_break": "revision"
    }


def test_bare_pn_ambiguity_annotation_branches():
    """Defect 1 companion: Ambiguous branch emits both _ambiguous_matches and companion field; unambiguous emits neither."""
    client = MagicMock()
    rows = [
        {"id": 301, "Part Number": "50-00200", "Full PN": "50-00200 Rev.A", "Revision": "A", "State": [{"id": 1, "value": "Production Use"}]},
        {"id": 302, "Part Number": "50-00200", "Full PN": "50-00200 Rev.B", "Revision": "B", "State": [{"id": 1, "value": "Production Use"}]},
        {"id": 303, "Part Number": "50-00300", "Full PN": "50-00300 Rev.A", "Revision": "A", "State": [{"id": 1, "value": "Production Use"}]},
    ]
    client.get_items.return_value = rows
    client.get_item.side_effect = lambda iid: next((r for r in rows if r["id"] == iid), None)

    # 1. Ambiguous bare PN -> emits both
    ambig_item = _find_item_by_pn_or_id(client, "50-00200")
    assert "_ambiguous_matches" in ambig_item
    assert "_ambiguous_selection" in ambig_item
    assert ambig_item["_ambiguous_selection"] == {
        "full_pn": "50-00200 Rev.B",
        "tie_break": "revision"
    }

    # 2. Unambiguous bare PN (single match) -> emits neither
    single_item = _find_item_by_pn_or_id(client, "50-00300")
    assert "_ambiguous_matches" not in single_item
    assert "_ambiguous_selection" not in single_item

    # 3. Unambiguous exact Full PN -> emits neither
    exact_item = _find_item_by_pn_or_id(client, "50-00200 Rev.A")
    assert "_ambiguous_matches" not in exact_item
    assert "_ambiguous_selection" not in exact_item

    # 4. Unambiguous numeric ID -> emits neither
    id_item = _find_item_by_pn_or_id(client, "301")
    assert "_ambiguous_matches" not in id_item
    assert "_ambiguous_selection" not in id_item


def test_get_item_details_propagates_ambiguity():
    """Defect 2: get_item_details propagates _ambiguous_matches and companion field when present, omits when not."""
    async def _test():
        client = MagicMock()
        rows = [
            {"id": 401, "Part Number": "50-00400", "Full PN": "50-00400 Rev.A", "Revision": "A", "State": [{"id": 2, "value": "Engineerig Use"}]},
            {"id": 402, "Part Number": "50-00400", "Full PN": "50-00400 Rev.B", "Revision": "B", "State": [{"id": 2, "value": "Engineerig Use"}]},
            {"id": 403, "Part Number": "50-00500", "Full PN": "50-00500 Rev.A", "Revision": "A", "State": [{"id": 2, "value": "Engineerig Use"}]},
        ]
        client.get_items.return_value = rows
        client.get_item.side_effect = lambda iid: next((r for r in rows if r["id"] == iid), None)
        client.get_graph_parents.return_value = []
        client.get_graph_children.return_value = []

        server = create_mcp_server(client)

        # Ambiguous bare PN: summary must contain both _ambiguous_matches and _ambiguous_selection
        res_ambig = await server.call_tool("get_item_details", {"part_number_or_id": "50-00400"})
        data_ambig = json.loads(res_ambig.content[0].text)
        assert data_ambig["id"] == 402
        assert "_ambiguous_matches" in data_ambig
        assert data_ambig["_ambiguous_matches"] == ["50-00400 Rev.A", "50-00400 Rev.B"]
        assert "_ambiguous_selection" in data_ambig
        assert data_ambig["_ambiguous_selection"] == {
            "full_pn": "50-00400 Rev.B",
            "tie_break": "revision"
        }

        # Exact Full PN: summary must NOT contain ambiguity fields
        res_exact = await server.call_tool("get_item_details", {"part_number_or_id": "50-00400 Rev.A"})
        data_exact = json.loads(res_exact.content[0].text)
        assert data_exact["id"] == 401
        assert "_ambiguous_matches" not in data_exact
        assert "_ambiguous_selection" not in data_exact

        # Numeric ID: summary must NOT contain ambiguity fields
        res_id = await server.call_tool("get_item_details", {"part_number_or_id": "402"})
        data_id = json.loads(res_id.content[0].text)
        assert data_id["id"] == 402
        assert "_ambiguous_matches" not in data_id
        assert "_ambiguous_selection" not in data_id

        # Single bare PN: summary must NOT contain ambiguity fields
        res_single = await server.call_tool("get_item_details", {"part_number_or_id": "50-00500"})
        data_single = json.loads(res_single.content[0].text)
        assert data_single["id"] == 403
        assert "_ambiguous_matches" not in data_single
        assert "_ambiguous_selection" not in data_single

    asyncio.run(_test())


def test_get_work_instructions_tolled_items_population():
    """Defect 3: get_work_instructions steps have non-null tolled_items reflecting toll: true entries only."""
    async def _test():
        client = MagicMock()
        item_row = {
            "id": 601,
            "Part Number": "55-00010",
            "Full PN": "55-00010 Rev.A",
            "Revision": "A",
            "State": [{"id": 1, "value": "Production Use"}]
        }
        client.get_items.return_value = [item_row]
        client.get_item.return_value = item_row
        client.get_instruction_sets_for_item.return_value = [{"set_index": 0, "name": "Set 0", "step_count": 2}]
        client.get_instruction_set_details.return_value = [
            {
                "id": 701,
                "step_order": 1,
                "action": "Toll Step",
                "toll_map": json.dumps([
                    {"item_id": 10, "toll": True, "qty": 2.5},
                    {"item_id": 20, "toll": False, "qty": 1.0},
                    {"item_id": 30, "toll": True, "qty": 3}
                ]),
                "tool_map": json.dumps([{"id": 99, "quantity": 1}]),
                "tolled_items": None  # reproduces the defect where tolled_items was null
            },
            {
                "id": 702,
                "step_order": 2,
                "action": "Non-Toll Step",
                "toll_map": "[]",
                "tool_map": "",
                "tolled_items": None
            }
        ]

        server = create_mcp_server(client)
        res = await server.call_tool("get_work_instructions", {"part_number_or_id": "55-00010", "compact": False})
        data = json.loads(res.content[0].text)

        steps = data["steps"]
        assert len(steps) == 2

        # Step 1 has non-null tolled_items matching audit_bom_balance format, filtering toll: false
        step1 = steps[0]
        assert step1["tolled_items"] is not None
        assert step1["tolled_items"] == [
            {"part_id": 10, "quantity": 2.5},
            {"part_id": 30, "quantity": 3.0}
        ]
        # Raw toll_map and tool_map preserved
        assert "toll_map" in step1
        assert "tool_map" in step1

        # Step 2 has empty list for tolled_items, not None/null
        step2 = steps[1]
        assert step2["tolled_items"] is not None
        assert step2["tolled_items"] == []

        # Also verify when details is a dict with 'steps'
        client.get_instruction_set_details.return_value = {
            "steps": [
                {
                    "id": 801,
                    "step_order": 1,
                    "Toll Map": json.dumps([{"id": 40, "quantity": 5, "toll": True}]),
                    "tolled_items": None
                }
            ]
        }
        res_dict = await server.call_tool("get_work_instructions", {"part_number_or_id": "55-00010", "compact": False})
        data_dict = json.loads(res_dict.content[0].text)
        step_dict = data_dict["steps"]["steps"][0]
        assert step_dict["tolled_items"] == [{"part_id": 40, "quantity": 5.0}]

    asyncio.run(_test())


def test_baserow_client_quantity_coercion():
    """_coerce_assembly_quantity coerces integral values to int and rejects fractional values with clear error."""
    client = BaserowClient()
    client._assembly_quantity_decimals = 0

    assert client._coerce_assembly_quantity(1.0) == 1
    assert isinstance(client._coerce_assembly_quantity(1.0), int)
    assert client._coerce_assembly_quantity(7.0) == 7
    assert isinstance(client._coerce_assembly_quantity(7.0), int)
    assert client._coerce_assembly_quantity(7) == 7
    assert client._coerce_assembly_quantity("7") == 7
    assert client._coerce_assembly_quantity("7.0") == 7
    assert client._coerce_assembly_quantity(None) == 1

    with pytest.raises(ValueError) as excinfo:
        client._coerce_assembly_quantity(2.5)
    assert "Amount of Times must be a whole number (the Assembly table field has 0 decimal places); got 2.5." in str(excinfo.value)

    with pytest.raises(ValueError) as excinfo2:
        client._coerce_assembly_quantity(7.5)
    assert "Amount of Times must be a whole number (the Assembly table field has 0 decimal places); got 7.5." in str(excinfo2.value)

    with pytest.raises(ValueError):
        client._coerce_assembly_quantity("2.5")

    with pytest.raises(ValueError):
        client._coerce_assembly_quantity(True)

    with pytest.raises(ValueError):
        client._coerce_assembly_quantity("invalid")


def test_baserow_client_create_assembly_and_update_assembly_wire_coercion():
    """create_assembly and update_assembly normalize quantity on the wire while leaving Measurement intact."""
    client = BaserowClient()
    client._assembly_quantity_decimals = 0

    captured_requests = []

    def mock_request(method, url, headers=None, json=None, **kwargs):
        captured_requests.append({"method": method, "url": url, "json": json})
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {"id": 123, **(json or {})}
        resp.raise_for_status = MagicMock()
        return resp

    client._request = mock_request

    # 1. create_assembly with float 1.0 -> wire sends integer 1
    res1 = client.create_assembly(parent_id=10, child_id=20, quantity=1.0)
    assert res1["id"] == 123
    assert captured_requests[-1]["json"]["Amount of Times"] == 1
    assert isinstance(captured_requests[-1]["json"]["Amount of Times"], int)

    # 2. create_assembly with float 7.0 -> wire sends integer 7
    client.create_assembly(parent_id=10, child_id=20, quantity=7.0)
    assert captured_requests[-1]["json"]["Amount of Times"] == 7
    assert isinstance(captured_requests[-1]["json"]["Amount of Times"], int)

    # 3. create_assembly with quantity=1, length=300.0 -> Measurement is 300.0 float
    client.create_assembly(parent_id=10, child_id=20, quantity=1, length=300.0)
    assert captured_requests[-1]["json"]["Amount of Times"] == 1
    assert captured_requests[-1]["json"]["Measurement"] == 300.0

    # 4. create_assembly with fractional quantity=2.5 -> raises clear ValueError
    with pytest.raises(ValueError) as exc:
        client.create_assembly(parent_id=10, child_id=20, quantity=2.5)
    assert "Amount of Times must be a whole number (the Assembly table field has 0 decimal places); got 2.5." in str(exc.value)

    # 5. update_assembly with float 3.0 -> wire sends integer 3
    client.update_assembly(edge_id=123, quantity=3.0)
    assert captured_requests[-1]["json"]["Amount of Times"] == 3
    assert isinstance(captured_requests[-1]["json"]["Amount of Times"], int)

    # 6. update_assembly with fractional quantity=2.5 -> raises clear ValueError
    with pytest.raises(ValueError) as exc_update:
        client.update_assembly(edge_id=123, quantity=2.5)
    assert "Amount of Times must be a whole number (the Assembly table field has 0 decimal places); got 2.5." in str(exc_update.value)

    # 7. update_assembly without quantity -> Amount of Times not in payload
    client.update_assembly(edge_id=123, length=150.0)
    assert "Amount of Times" not in captured_requests[-1]["json"]
    assert captured_requests[-1]["json"]["Measurement"] == 150.0


def test_create_bom_edge_tool_with_baserow_client_wire_coercion():
    """create_bom_edge tool succeeds with float quantity 1.0 and propagates clear fractional error for 2.5."""
    client = BaserowClient()
    client._assembly_quantity_decimals = 0
    client._get_all_rows = MagicMock(return_value=[])

    captured_requests = []

    def mock_request(method, url, headers=None, json=None, **kwargs):
        captured_requests.append({"method": method, "url": url, "json": json})
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {"id": 999, **(json or {})}
        resp.raise_for_status = MagicMock()
        return resp

    client._request = mock_request
    client.get_items = MagicMock(return_value=[
        {"id": 1, "Part Number": "ASY-TOP-001", "Full PN": "ASY-TOP-001 Rev.A", "Item description": "Top Main Assembly", "Category": "Assembly"},
        {"id": 3, "Part Number": "ME-FAST-001", "Full PN": "ME-FAST-001", "Item description": "Screw", "Category": "Fasteners"}
    ])

    async def _test():
        server = create_mcp_server(client)

        # Float quantity 1.0 succeeds and creates edge with integer 1 on wire
        res = await server.call_tool("create_bom_edge", {
            "parent_part_number_or_id": "ASY-TOP-001",
            "child_part_number_or_id": "ME-FAST-001",
            "quantity": 1.0
        })
        data = json.loads(res.content[0].text)
        assert data["ok"] is True
        assert data["action"] == "created"
        assert data["edge_id"] == 999
        assert captured_requests[-1]["json"]["Amount of Times"] == 1
        assert isinstance(captured_requests[-1]["json"]["Amount of Times"], int)

        # Fractional quantity 2.5 returns error JSON with clear message
        res_frac = await server.call_tool("create_bom_edge", {
            "parent_part_number_or_id": "ASY-TOP-001",
            "child_part_number_or_id": "ME-FAST-001",
            "quantity": 2.5
        })
        data_frac = json.loads(res_frac.content[0].text)
        assert data_frac["ok"] is False
        assert "Amount of Times must be a whole number (the Assembly table field has 0 decimal places); got 2.5." in data_frac["error"]

    asyncio.run(_test())




# ---------------------------------------------------------------------------
# Directory: manufacturers, suppliers and contacts
# ---------------------------------------------------------------------------

@pytest.fixture
def directory_client(mock_client):
    mock_client.get_manufacturers.return_value = [
        {"id": 1, "Name": "ERA In-House", "Notes": "", "Website": "", "Suppliers": [], "BOM": []},
        {
            "id": 2,
            "Name": "BoardMaker Inc",
            "Notes": "PCB house",
            "Website": "https://bm.example",
            "Suppliers": [{"id": 1, "value": "DigiKey"}],
            "BOM": [
                {"id": 1, "value": "ASY-TOP-001 Rev.A"},
                {"id": 3, "value": "ME-FAST-001"}
            ]
        }
    ]
    mock_client.get_suppliers.return_value = [
        {
            "id": 1, "Company Name": "DigiKey", "Notes": "", "Online Store": True,
            "URL": "", "Contacts": [], "Imports From": []
        },
        {
            "id": 2, "Company Name": "McMaster", "Notes": "", "Online Store": True,
            "URL": "", "Contacts": [{"id": 11, "value": "Dana Lee"}], "Imports From": []
        }
    ]
    mock_client.get_contacts.return_value = [
        {
            "id": 11, "Name": "Dana Lee", "Email": "dana@digikey.example",
            "Phone number": "555-0100", "Active": True, "Notes": "",
            "Suppliers": [{"id": 2, "value": "McMaster"}]
        },
        {
            "id": 12, "Name": "Ari Cohen", "Email": "ari@bm.example",
            "Phone number": "", "Active": False, "Notes": "retired",
            "Suppliers": [{"id": 1, "value": "DigiKey"}]
        }
    ]
    mock_client.get_items.return_value = [
        {
            "id": 1, "Part Number": "ASY-TOP-001", "Full PN": "ASY-TOP-001 Rev.A",
            "Item description": "Top Main Assembly",
            "Manufacturer": [{"id": 2, "value": "BoardMaker Inc"}]
        },
        {
            "id": 3, "Part Number": "ME-FAST-001", "Full PN": "ME-FAST-001",
            "Item description": "M3x8mm Screw",
            "Manufacturer": [{"id": 2, "value": "BoardMaker Inc"}]
        },
        {
            "id": 4, "Part Number": "EL-PCBA-001", "Full PN": "EL-PCBA-001 Rev.1",
            "Item description": "Main Control Board",
            "Manufacturer": [{"id": 1, "value": "ERA In-House"}]
        }
    ]
    mock_client.create_manufacturer.return_value = {"id": 3, "Name": "Acme Corp"}
    mock_client.update_manufacturer.return_value = {"id": 2, "Name": "BoardMaker Ltd"}
    mock_client.create_supplier.return_value = {"id": 3, "Company Name": "Mouser"}
    mock_client.update_supplier.return_value = {"id": 1, "Company Name": "DigiKey Corp"}
    mock_client.create_contact.return_value = {"id": 13, "Name": "Noa Bar"}
    mock_client.update_contact.return_value = {"id": 11, "Name": "Dana Lee"}
    return mock_client


def test_directory_tool_registration(directory_client):
    async def _test():
        server = create_mcp_server(directory_client)
        tools = await server.list_tools()
        tool_names = [t.name for t in tools]

        expected = [
            "create_manufacturer",
            "update_manufacturer",
            "delete_manufacturer",
            "create_supplier",
            "update_supplier",
            "delete_supplier",
            "create_contact",
            "update_contact",
            "delete_contact",
            "list_manufacturers",
            "list_suppliers",
            "list_contacts",
        ]
        for exp in expected:
            assert exp in tool_names, f"Expected tool {exp} not registered"

        # Item deletion stays out of scope: no item-delete tool is exposed.
        assert not any(name in tool_names for name in ("delete_item", "remove_item"))

    asyncio.run(_test())


def test_list_directory_tools(directory_client):
    async def _test():
        server = create_mcp_server(directory_client)

        res = await server.call_tool("list_manufacturers", {"query": "board"})
        data = json.loads(res.content[0].text)
        assert data["count"] == 1
        assert data["manufacturers"][0]["Name"] == "BoardMaker Inc"

        res_all = await server.call_tool("list_manufacturers", {})
        assert json.loads(res_all.content[0].text)["count"] == 2

        res_sup = await server.call_tool("list_suppliers", {"query": "mcmaster"})
        sup_data = json.loads(res_sup.content[0].text)
        assert sup_data["count"] == 1
        assert sup_data["suppliers"][0]["Company Name"] == "McMaster"

        res_contacts = await server.call_tool("list_contacts", {"supplier": "DigiKey"})
        contacts_data = json.loads(res_contacts.content[0].text)
        assert contacts_data["count"] == 1
        assert contacts_data["contacts"][0]["Name"] == "Ari Cohen"

        res_active = await server.call_tool("list_contacts", {"active_only": True})
        active_data = json.loads(res_active.content[0].text)
        assert [c["id"] for c in active_data["contacts"]] == [11]

        res_q = await server.call_tool("list_contacts", {"query": "retired"})
        assert [c["id"] for c in json.loads(res_q.content[0].text)["contacts"]] == [12]

        res_bad = await server.call_tool("list_contacts", {"supplier": "NoSuchSupplier"})
        assert "error" in json.loads(res_bad.content[0].text)

    asyncio.run(_test())


def test_create_and_update_manufacturer_tools(directory_client):
    async def _test():
        server = create_mcp_server(directory_client)

        res = await server.call_tool("create_manufacturer", {
            "name": "Acme Corp",
            "notes": "Sheet metal",
            "website": "https://acme.example",
            "suppliers": ["DigiKey", "2"]
        })
        data = json.loads(res.content[0].text)
        assert "Successfully created manufacturer" in data["message"]
        payload = directory_client.create_manufacturer.call_args[0][0]
        assert payload["Name"] == "Acme Corp"
        assert payload["Notes"] == "Sheet metal"
        assert payload["Website"] == "https://acme.example"
        assert payload["Suppliers"] == [1, 2]

        res_upd = await server.call_tool("update_manufacturer", {
            "manufacturer": "BoardMaker Inc",
            "name": "BoardMaker Ltd",
            "suppliers": []
        })
        upd = json.loads(res_upd.content[0].text)
        assert "Successfully updated manufacturer" in upd["message"]
        assert upd["updated_fields"] == ["Name", "Suppliers"]
        args = directory_client.update_manufacturer.call_args[0]
        assert args[0] == 2
        assert args[1]["Suppliers"] == []

        # Numeric row ID resolution
        res_id = await server.call_tool("update_manufacturer", {"manufacturer": "1", "notes": "in house"})
        assert json.loads(res_id.content[0].text)["updated_fields"] == ["Notes"]

    asyncio.run(_test())


def test_directory_create_validation(directory_client):
    async def _test():
        server = create_mcp_server(directory_client)

        res = await server.call_tool("create_manufacturer", {"name": "   "})
        assert "required" in json.loads(res.content[0].text)["error"]

        res_sup = await server.call_tool("create_manufacturer", {
            "name": "Acme Corp", "suppliers": ["Ghost Supplier"]
        })
        err = json.loads(res_sup.content[0].text)["error"]
        assert "link_row" in err and "Ghost Supplier" in err

        res_no_name = await server.call_tool("create_supplier", {"company_name": ""})
        assert "required" in json.loads(res_no_name.content[0].text)["error"]

        res_imp = await server.call_tool("create_supplier", {
            "company_name": "Mouser", "imports_from": ["Ghost Mfg"]
        })
        err_imp = json.loads(res_imp.content[0].text)["error"]
        assert "link_row" in err_imp and "Ghost Mfg" in err_imp

        res_con = await server.call_tool("create_supplier", {
            "company_name": "Mouser", "contacts": ["Nobody Here"]
        })
        err_con = json.loads(res_con.content[0].text)["error"]
        assert "link_row" in err_con and "Nobody Here" in err_con

        res_contact = await server.call_tool("create_contact", {"name": " "})
        assert "required" in json.loads(res_contact.content[0].text)["error"]

        res_unknown_sup = await server.call_tool("create_contact", {
            "name": "Noa Bar", "suppliers": ["Ghost Supplier"]
        })
        assert "link_row" in json.loads(res_unknown_sup.content[0].text)["error"]

        # Unknown targets are reported, never raised
        for tool, args in (
            ("update_manufacturer", {"manufacturer": "Nope"}),
            ("update_supplier", {"supplier": "Nope"}),
            ("update_contact", {"contact": "Nope"}),
        ):
            res_missing = await server.call_tool(tool, args)
            assert "not found" in json.loads(res_missing.content[0].text)["error"], tool

        for tool, key in (
            ("delete_manufacturer", "manufacturer"),
            ("delete_supplier", "supplier"),
            ("delete_contact", "contact"),
        ):
            res_del = await server.call_tool(tool, {key: "Nope"})
            del_data = json.loads(res_del.content[0].text)
            assert del_data["ok"] is False
            assert "not found" in del_data["error"]

    asyncio.run(_test())


def test_delete_manufacturer_reports_affected_items(directory_client):
    async def _test():
        server = create_mcp_server(directory_client)

        res = await server.call_tool("delete_manufacturer", {"manufacturer": "BoardMaker Inc"})
        data = json.loads(res.content[0].text)

        assert data["ok"] is True
        assert data["action"] == "deleted"
        assert data["manufacturer"] == {"id": 2, "name": "BoardMaker Inc"}
        assert data["affected_count"] == 2
        assert [i["id"] for i in data["affected_items"]] == [1, 3]
        assert data["affected_items"][0] == {
            "id": 1, "full_pn": "ASY-TOP-001 Rev.A", "name": "Top Main Assembly"
        }
        assert data["affected_items"][1] == {
            "id": 3, "full_pn": "ME-FAST-001", "name": "M3x8mm Screw"
        }
        for item in data["affected_items"]:
            assert "role" not in item

        directory_client.delete_manufacturer.assert_called_once_with(2)

        # A manufacturer with BOM links reports them, not an empty payload
        res_second = await server.call_tool("delete_manufacturer", {"manufacturer": "ERA In-House"})
        second = json.loads(res_second.content[0].text)
        assert second["ok"] is True
        assert second["affected_count"] == 1
        assert [i["id"] for i in second["affected_items"]] == [4]
        assert second["affected_items"][0]["full_pn"] == "EL-PCBA-001 Rev.1"

    asyncio.run(_test())


def test_create_and_update_supplier_tools(directory_client):
    async def _test():
        server = create_mcp_server(directory_client)

        res = await server.call_tool("create_supplier", {
            "company_name": "Mouser",
            "notes": "online",
            "online_store": True,
            "url": "https://mouser.example",
            "imports_from": ["BoardMaker Inc"],
            "contacts": ["Dana Lee"]
        })
        data = json.loads(res.content[0].text)
        assert "Successfully created supplier" in data["message"]
        payload = directory_client.create_supplier.call_args[0][0]
        assert payload["Company Name"] == "Mouser"
        assert payload["Online Store"] is True
        assert payload["URL"] == "https://mouser.example"
        assert payload["Imports From"] == [2]
        assert payload["Contacts"] == [11]

        res_upd = await server.call_tool("update_supplier", {
            "supplier": "DigiKey",
            "company_name": "DigiKey Corp",
            "online_store": False,
            "contacts": []
        })
        upd = json.loads(res_upd.content[0].text)
        assert "Successfully updated supplier" in upd["message"]
        assert upd["updated_fields"] == ["Company Name", "Online Store", "Contacts"]
        args = directory_client.update_supplier.call_args[0]
        assert args[0] == 1
        assert args[1]["Contacts"] == []

    asyncio.run(_test())


def test_delete_supplier_reports_affected_items(directory_client):
    async def _test():
        server = create_mcp_server(directory_client)

        res = await server.call_tool("delete_supplier", {"supplier": "DigiKey"})
        data = json.loads(res.content[0].text)

        assert data["ok"] is True
        assert data["supplier"] == {"id": 1, "name": "DigiKey"}
        # DigiKey is listed on manufacturer #2 (BoardMaker Inc); items 1 and 3 use it.
        assert [i["id"] for i in data["affected_items"]] == [1, 3]
        assert data["affected_count"] == 2
        assert data["affected_manufacturers"] == [{"id": 2, "name": "BoardMaker Inc"}]
        assert data["affected_contacts"] == [{"id": 12, "name": "Ari Cohen"}]
        for item in data["affected_items"]:
            assert set(item.keys()) == {"id", "full_pn", "name"}

        directory_client.delete_supplier.assert_called_once_with(1)

    asyncio.run(_test())


def test_contact_crud_tools(directory_client):
    async def _test():
        server = create_mcp_server(directory_client)

        res = await server.call_tool("create_contact", {
            "name": "Noa Bar",
            "email": "noa@acme.example",
            "phone": "555-0199",
            "suppliers": ["DigiKey"]
        })
        data = json.loads(res.content[0].text)
        assert "Successfully created contact" in data["message"]
        payload = directory_client.create_contact.call_args[0][0]
        assert payload["Name"] == "Noa Bar"
        assert payload["Email"] == "noa@acme.example"
        assert payload["Phone number"] == "555-0199"
        assert payload["Active"] is True
        assert payload["Suppliers"] == [1]

        res_upd = await server.call_tool("update_contact", {
            "contact": "Dana Lee", "active": False, "suppliers": ["McMaster"]
        })
        upd = json.loads(res_upd.content[0].text)
        assert "Successfully updated contact" in upd["message"]
        assert upd["updated_fields"] == ["Active", "Suppliers"]
        args = directory_client.update_contact.call_args[0]
        assert args[0] == 11
        assert args[1]["Active"] is False
        assert args[1]["Suppliers"] == [2]

        res_del = await server.call_tool("delete_contact", {"contact": "11"})
        deleted = json.loads(res_del.content[0].text)
        assert deleted["ok"] is True
        assert deleted["contact"] == {"id": 11, "name": "Dana Lee"}
        # Contacts are not referenced by BOM items.
        assert deleted["affected_items"] == []
        assert deleted["affected_count"] == 0
        assert deleted["affected_suppliers"] == [{"id": 2, "name": "McMaster"}]
        directory_client.delete_contact.assert_called_once_with(11)

    asyncio.run(_test())


def test_access_log_redacts_url_tokens():
    import logging
    from app.mcp_server import RedactTokenFilter, _redact_tokens, create_mcp_app

    assert _redact_tokens("/mcp?token=s3cr3t&x=1") == "/mcp?token=REDACTED&x=1"
    assert _redact_tokens("/sse?foo=1&api_key=abc") == "/sse?foo=1&api_key=REDACTED"
    assert _redact_tokens("/health") == "/health"

    create_mcp_app(create_mcp_server(MagicMock()), auth_token="tok")
    access = logging.getLogger("uvicorn.access")
    assert sum(isinstance(f, RedactTokenFilter) for f in access.filters) == 1
    create_mcp_app(create_mcp_server(MagicMock()), auth_token="tok")
    assert sum(isinstance(f, RedactTokenFilter) for f in access.filters) == 1

    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1,
                               '%s - "%s %s HTTP/%s" %d', ("1.2.3.4", "GET", "/sse?token=s3cr3t", "1.1", 200), None)
    RedactTokenFilter().filter(record)
    assert "s3cr3t" not in record.getMessage()


def test_mcp_server_without_token_logs_that_it_refuses_everything(caplog):
    import logging
    from app.mcp_server import create_mcp_app
    with caplog.at_level(logging.WARNING, logger="app.mcp_server"):
        create_mcp_app(create_mcp_server(MagicMock()), auth_token="")
    assert any(r.levelno == logging.CRITICAL and "refuses every request" in r.getMessage()
               for r in caplog.records)


def test_create_mcp_sse_app_without_token_fails_closed(mock_client):
    from starlette.testclient import TestClient
    from app.mcp_server import create_mcp_sse_app
    app = create_mcp_sse_app(create_mcp_server(mock_client), host="127.0.0.1", auth_token="")
    assert TestClient(app).get("/sse").status_code == 401


def test_unified_mcp_app_without_token_fails_closed(mock_client):
    from starlette.testclient import TestClient
    from app.mcp_server import create_mcp_app
    app = create_mcp_app(create_mcp_server(mock_client), host="127.0.0.1", auth_token="")
    with TestClient(app) as c:
        assert c.get("/health").status_code == 200
        assert c.get("/sse").status_code == 401
        assert c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 401
