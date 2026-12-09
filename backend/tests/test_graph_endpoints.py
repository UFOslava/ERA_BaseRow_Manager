"""Tests for the /api/bom/graph endpoints.

Covers both the Flask routes (mocking BaserowClient) and the BaserowClient
methods themselves (mocking requests.get).
"""
import pytest
from unittest.mock import patch, MagicMock
from app.main import create_app
from app.baserow_client import BaserowClient


# ---------------------------------------------------------------------------
# Shared mock data helpers
# ---------------------------------------------------------------------------

def _bom_resp(rows):
    m = MagicMock()
    m.status_code = 200
    m.json.return_value = {"results": rows, "next": None}
    m.raise_for_status.return_value = None
    return m


def _assembly_resp(edges):
    m = MagicMock()
    m.status_code = 200
    m.json.return_value = {"results": edges, "next": None}
    m.raise_for_status.return_value = None
    return m


# ---------------------------------------------------------------------------
# Route-level tests (mock BaserowClient entirely)
# ---------------------------------------------------------------------------

@patch('app.main.BaserowClient')
def test_get_graph_children_success(mock_cls):
    """GET /api/bom/graph/<id>/children returns children list."""
    mock_instance = mock_cls.return_value
    children = [
        {
            "id": 2,
            "part_number": "40-00001",
            "description": "Capacitor",
            "state": "Engineering Use",
            "pn_tag": {"name": "Electrical COTS", "color": "#06b6d4"},
            "image_url": "https://example.com/img.jpg",
            "child_count": 0,
            "edge_id": 10,
            "quantity": 3,
            "length": 0.0
        }
    ]
    mock_instance.get_graph_children.return_value = children

    app = create_app()
    with app.test_client() as test_client:
        response = test_client.get('/api/bom/graph/1/children')
        assert response.status_code == 200
        assert response.json == children
        mock_instance.get_graph_children.assert_called_once_with(1, mode='structural')


@patch('app.main.BaserowClient')
def test_get_graph_children_empty(mock_cls):
    """GET /api/bom/graph/<id>/children returns empty list for leaf nodes."""
    mock_instance = mock_cls.return_value
    mock_instance.get_graph_children.return_value = []

    app = create_app()
    with app.test_client() as test_client:
        response = test_client.get('/api/bom/graph/99/children')
        assert response.status_code == 200
        assert response.json == []
        mock_instance.get_graph_children.assert_called_once_with(99, mode='structural')


@patch('app.main.BaserowClient')
def test_get_graph_children_handles_exception(mock_cls):
    """GET /api/bom/graph/<id>/children returns 500 when the client raises."""
    mock_instance = mock_cls.return_value
    mock_instance.get_graph_children.side_effect = RuntimeError("timeout")

    app = create_app()
    with app.test_client() as test_client:
        response = test_client.get('/api/bom/graph/5/children')
        assert response.status_code == 500
        assert "error" in response.json

@patch('app.main.BaserowClient')
def test_get_graph_parents_success(mock_cls):
    """GET /api/bom/graph/<id>/parents returns parents list."""
    mock_instance = mock_cls.return_value
    parents = [
        {
            "id": 1,
            "part_number": "30-00001",
            "description": "Parent Assembly",
            "state": "Production Use",
            "pn_tag": {"name": "Mechanical Custom", "color": "#8b5cf6"},
            "image_url": "https://example.com/img.jpg",
            "child_count": 5,
            "edge_id": 10,
            "quantity": 2,
            "length": 0.0
        }
    ]
    mock_instance.get_graph_parents.return_value = parents

    app = create_app()
    with app.test_client() as test_client:
        response = test_client.get('/api/bom/graph/2/parents')
        assert response.status_code == 200
        assert response.json == parents
        mock_instance.get_graph_parents.assert_called_once_with(2)

@patch('app.main.BaserowClient')
def test_get_graph_parents_empty(mock_cls):
    """GET /api/bom/graph/<id>/parents returns empty list for root nodes."""
    mock_instance = mock_cls.return_value
    mock_instance.get_graph_parents.return_value = []

    app = create_app()
    with app.test_client() as test_client:
        response = test_client.get('/api/bom/graph/1/parents')
        assert response.status_code == 200
        assert response.json == []
        mock_instance.get_graph_parents.assert_called_once_with(1)

@patch('app.main.BaserowClient')
def test_get_graph_parents_handles_exception(mock_cls):
    """GET /api/bom/graph/<id>/parents returns 500 when the client raises."""
    mock_instance = mock_cls.return_value
    mock_instance.get_graph_parents.side_effect = RuntimeError("timeout")

    app = create_app()
    with app.test_client() as test_client:
        response = test_client.get('/api/bom/graph/5/parents')
        assert response.status_code == 500
        assert "error" in response.json



# ---------------------------------------------------------------------------
# BaserowClient unit tests (mock requests.get)
# ---------------------------------------------------------------------------

@patch('app.baserow_client.requests.get')
def test_get_graph_children_basic(mock_get):
    """get_graph_children returns the correct children for a given item_id."""
    bom_rows = [
        {
            "id": 1,
            "Part Number": "30-00001",
            "Item description": "Assembly",
            "State": [{"value": "Production Use"}],
            "Image": []
        },
        {
            "id": 2,
            "Part Number": "40-00002",
            "Item description": "Resistor",
            "State": [{"value": "Engineering Use"}],
            "Image": [{"url": "https://cdn.example.com/res.jpg"}]
        },
        {
            "id": 3,
            "Part Number": "40-00003",
            "Item description": "Capacitor",
            "State": [],
            "Image": []
        }
    ]
    assembly_edges = [
        {
            "id": 10,
            "Item": [{"id": 1}],
            "Contains": [{"id": 2}],
            "Amount of Times": 4,
            "Measurement": None
        },
        {
            "id": 11,
            "Item": [{"id": 1}],
            "Contains": [{"id": 3}],
            "Amount of Times": 1,
            "Measurement": 150.0
        }
    ]

    mock_get.side_effect = [_bom_resp(bom_rows), _assembly_resp(assembly_edges)]

    client = BaserowClient()
    result = client.get_graph_children(1)

    assert len(result) == 2
    # Sorted by id: child 2 first, then child 3
    c2 = result[0]
    assert c2["id"] == 2
    assert c2["part_number"] == "40-00002"
    assert c2["quantity"] == 4
    assert c2["length"] == 0.0
    assert c2["edge_id"] == 10
    assert c2["image_url"] == "https://cdn.example.com/res.jpg"
    assert c2["child_count"] == 0
    assert c2["state"] == "Engineering Use"

    c3 = result[1]
    assert c3["id"] == 3
    assert c3["quantity"] == 1
    assert c3["length"] == 150.0
    assert c3["edge_id"] == 11
    assert c3["image_url"] is None


@patch('app.baserow_client.requests.get')
def test_get_graph_children_counts_grandchildren(mock_get):
    """child_count reflects how many direct children the child itself has."""
    bom_rows = [
        {"id": 1, "Part Number": "30-00001", "Item description": "Root", "State": [], "Image": []},
        {"id": 2, "Part Number": "30-00002", "Item description": "Sub-assembly", "State": [], "Image": []},
        {"id": 3, "Part Number": "40-00003", "Item description": "Part A", "State": [], "Image": []},
        {"id": 4, "Part Number": "40-00004", "Item description": "Part B", "State": [], "Image": []},
    ]
    assembly_edges = [
        # Root -> Sub-assembly
        {"id": 10, "Item": [{"id": 1}], "Contains": [{"id": 2}], "Amount of Times": 1, "Measurement": None},
        # Sub-assembly -> Part A
        {"id": 11, "Item": [{"id": 2}], "Contains": [{"id": 3}], "Amount of Times": 2, "Measurement": None},
        # Sub-assembly -> Part B
        {"id": 12, "Item": [{"id": 2}], "Contains": [{"id": 4}], "Amount of Times": 3, "Measurement": None},
    ]

    mock_get.side_effect = [_bom_resp(bom_rows), _assembly_resp(assembly_edges)]

    client = BaserowClient()
    result = client.get_graph_children(1)  # children of Root

    assert len(result) == 1
    sub = result[0]
    assert sub["id"] == 2
    assert sub["child_count"] == 2  # Sub-assembly has 2 children


@patch('app.baserow_client.requests.get')
def test_get_graph_children_no_children(mock_get):
    """get_graph_children returns empty list for a leaf item."""
    bom_rows = [
        {"id": 5, "Part Number": "40-00005", "Item description": "Leaf", "State": [], "Image": []}
    ]
    assembly_edges = []

    mock_get.side_effect = [_bom_resp(bom_rows), _assembly_resp(assembly_edges)]

    client = BaserowClient()
    result = client.get_graph_children(5)
    assert result == []


@patch('app.baserow_client.requests.get')
def test_get_graph_children_skips_unknown_bom_ids(mock_get):
    """get_graph_children silently skips edges referencing missing BOM rows."""
    bom_rows = [
        {"id": 1, "Part Number": "30-00001", "Item description": "Root", "State": [], "Image": []}
        # child id 999 is NOT in bom_rows intentionally
    ]
    assembly_edges = [
        {"id": 20, "Item": [{"id": 1}], "Contains": [{"id": 999}], "Amount of Times": 1, "Measurement": None}
    ]

    mock_get.side_effect = [_bom_resp(bom_rows), _assembly_resp(assembly_edges)]

    client = BaserowClient()
    result = client.get_graph_children(1)
    # The child references a BOM id not in bom_map -- must be skipped
    assert result == []


@patch('app.baserow_client.requests.get')
def test_get_graph_parents_basic(mock_get):
    """get_graph_parents returns the correct parents for a given item_id."""
    bom_rows = [
        {"id": 1, "Part Number": "30-00001", "Item description": "Parent A", "State": [], "Image": []},
        {"id": 2, "Part Number": "30-00002", "Item description": "Parent B", "State": [], "Image": []},
        {"id": 3, "Part Number": "40-00003", "Item description": "Child Item", "State": [], "Image": []}
    ]
    assembly_edges = [
        {"id": 10, "Item": [{"id": 1}], "Contains": [{"id": 3}], "Amount of Times": 2, "Measurement": None},
        {"id": 11, "Item": [{"id": 2}], "Contains": [{"id": 3}], "Amount of Times": 1, "Measurement": 50.0}
    ]

    mock_get.side_effect = [_bom_resp(bom_rows), _assembly_resp(assembly_edges)]

    client = BaserowClient()
    result = client.get_graph_parents(3)

    assert len(result) == 2
    # Sorted by id: parent 1 first, then parent 2
    p1 = result[0]
    assert p1["id"] == 1
    assert p1["part_number"] == "30-00001"
    assert p1["quantity"] == 2
    assert p1["length"] == 0.0
    assert p1["edge_id"] == 10
    assert p1["child_count"] == 1 # Has 1 child (item 3)

    p2 = result[1]
    assert p2["id"] == 2
    assert p2["part_number"] == "30-00002"
    assert p2["quantity"] == 1
    assert p2["length"] == 50.0
    assert p2["edge_id"] == 11
    assert p2["child_count"] == 1
