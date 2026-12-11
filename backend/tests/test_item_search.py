"""Item search rules (app/item_search.py), kept in step with frontend/src/explorer/search.js."""
from app.item_search import (
    match_rank, normalize_text, row_matches, search_rows, strip_dividers, value_text,
)

ROW = {
    "id": 128,
    "Part Number": "40-00057",
    "Revision": "A",
    "Full PN": "40-00057 Rev.A",
    "Item description": "R1, R2, R3, R4 CRGCQ1206F39R",
    "External Part Number": "Resistor 39R 1%",
    "Manufacturer": [{"id": 19, "value": "TE Connectivity"}],
    "Notes": "Use 10µF bypass",
    "Search helper": "40-00057 Resistor",
}


def test_value_text_handles_baserow_shapes():
    assert value_text(None) == ""
    assert value_text([{"id": 1, "value": "A"}, {"id": 2, "value": "B"}]) == "A B"
    assert value_text({"id": 3, "value": "Production Use"}) == "Production Use"
    assert value_text(4.5) == "4.5"


def test_normalize_folds_micro_and_ohm():
    assert normalize_text("10µF") == "10uf"
    assert normalize_text("10μF") == "10uf"
    assert normalize_text("10kΩ") == "10kohm"   # Ohm sign U+2126
    assert normalize_text("10kΩ") == "10kohm"   # Greek capital omega
    assert strip_dividers("40-00057 Rev.A") == "4000057reva"


def test_infix_and_link_fields_match():
    assert row_matches(ROW, "1206")
    assert row_matches(ROW, "te connectivity")
    assert row_matches(ROW, "TE 1206")
    assert row_matches(ROW, "10uf")
    assert not row_matches(ROW, "capacitor")


def test_divider_insensitive_part_numbers():
    assert row_matches(ROW, "4000057")
    assert row_matches(ROW, "40 00057")
    assert row_matches(ROW, "40-00057 rev.a")


def test_any_mode():
    assert not row_matches(ROW, "capacitor 1206")
    assert row_matches(ROW, "capacitor 1206", mode="any")


def test_empty_query_matches_everything():
    assert row_matches(ROW, "")
    assert row_matches(ROW, "   ")


def test_rank_exact_pn_first():
    assert match_rank(ROW, "40-00057") == 0
    assert match_rank(ROW, "4000057") == 0
    assert match_rank(ROW, "40-000") == 1
    assert match_rank(ROW, "1206") == 2


def test_search_rows_orders_and_limits():
    rows = [
        {"id": 1, "Part Number": "40-00157", "Item description": "mentions 40-00057"},
        {"id": 2, "Part Number": "40-00057", "Revision": "B"},
        {"id": 3, "Part Number": "40-00057", "Revision": "A"},
        {"id": 4, "Part Number": "10-00001", "Item description": "unrelated"},
    ]
    assert [r["id"] for r in search_rows(rows, "40-00057")] == [3, 2, 1]
    assert [r["id"] for r in search_rows(rows, "40-00057", limit=1)] == [3]


def test_rows_with_missing_or_odd_fields_do_not_crash():
    rows = [{"id": 1}, {"id": 2, "Part Number": None, "Notes": None, "Manufacturer": []},
            {"id": 3, "Revision": {"id": 1, "value": "C"}}]
    assert [r["id"] for r in search_rows(rows, "c")] == [3]
