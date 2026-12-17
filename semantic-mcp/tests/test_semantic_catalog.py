import asyncio
from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import create_engine

from revmoment_ontology import Ontology, describe, list_ontology
from revmoment_ontology.case_metrics import FORMULAS
from revmoment_ontology.catalog import PROJECTIONS
from revmoment_ontology.stay_evidence import EvidenceSection, _pace, _prediction, _market_evidence
from semantic_mcp.server import build_server


def test_dependency_graph_and_units(ontology):
    info = describe(ontology, "transient_otb_pace")["matches"][0]
    assert set(info["inputs"]) == {"online_otb", "offline_otb", "historical_transient_mean"}
    assert info["dependencies"]["otb_snapshot"]["kind"] == "entity"
    assert all(ontology.metric(k).unit == v.unit for k, v in FORMULAS.items())
    assert all(ontology.metric(k).sources for k in PROJECTIONS)
    invalid = ontology.model_dump(by_alias=True)
    invalid["metrics"][0]["inputs"].append(invalid["metrics"][0]["id"])
    with pytest.raises(ValueError, match="成环"):
        Ontology.model_validate(invalid)


def test_catalog_routes_follow_backend(ontology, engine):
    server = build_server(ontology, engine, sample_note="样本")
    result = asyncio.run(server.call_tool("list_ontology", {})).structured_content
    metrics = {row["id"]: row for row in result["matches"]}
    assert metrics["high_tier_min_comparable_price"]["routes"][0]["tier"] == "high"
    assert not metrics["pickup_pace"]["query_supported"]
    assert metrics["transient_otb_pace"]["routes"][0]["mode"] == "workbook"
    pg = create_engine("postgresql+psycopg://")
    try:
        tools = {tool.name for tool in asyncio.run(build_server(ontology, pg).list_tools())}
        registry = {row["id"]: row for row in list_ontology(ontology, pg).matches}
        assert all(path["tool"] in tools for row in registry.values() for path in row["routes"])
        assert not registry["high_tier_min_comparable_price"]["query_supported"]
        assert registry["transient_otb_pace"]["routes"][0]["tool"] == "get_metric"
    finally:
        pg.dispose()


@pytest.mark.parametrize("updated,late", [
    ("2026-12-10T07:00:00+00:00", True), ("2026-12-10T05:59:59+00:00", False),
    ("2026-12-10T06:00:00+00:00", True), ("2026-12-10T14:00:00", True),
    ("2026-12-10T15:00:00+10:00", False)])
def test_prediction_time(updated, late):
    result = _prediction([dict(sub_market_name="total", rooms=142, updated_at=datetime.fromisoformat(updated))],
                         empirical=False, total_market="total", slot_end=datetime.fromisoformat("2026-12-10T14:00:00+08:00"))
    assert ("prediction_after_slot" in result.quality_flags) is late
    assert result.usage == "reconciliation_only"


@pytest.mark.parametrize("n,rooms,expected", [(15, 10, None), (16, 0, None), (16, 10, Decimal("0.5"))])
def test_pace_requires_full_history(n, rooms, expected):
    market = EvidenceSection(source="test", values=dict(online=3, offline=2, overlapping_groups=[]))
    result = _pace(market, [dict(rooms=rooms)] * n, 2)
    assert result.values["pace_ratio"] == expected
    assert bool(result.missing_reason) == (expected is None)


def test_configured_roots_and_overlap(ontology):
    from revmoment_ontology import CaptureSlotObservation
    from revmoment_ontology.ontology import MarketRoots
    custom = ontology.model_copy(deep=True)
    custom.sources.hotel_market_roots[123] = MarketRoots(online="A", offline="B", group="C")
    slot = CaptureSlotObservation(capture_date="2026-12-10", capture_hour=13)
    tree = [dict(segment_code=k, parent_code=None, segment_name=k, market_codes=[m], created_at=None, updated_at=None)
            for k, m in [("A", "M"), ("B", "M"), ("C", "G")]]
    rows = [dict(id=i, sub_market=k, otb_rooms=2, created_at=None, updated_at=None,
                 capture_date=slot.capture_date, capture_hour=13)
            for i, k in enumerate(["M", "G", "_HOTEL_TOTAL_"])]
    market = _market_evidence(custom, 123, slot, tree, rows)
    assert market.values["online"] == 2 and market.values["offline"] is None
    assert "market_overlap" in market.quality_flags
    assert _pace(market, [dict(rooms=10)] * 16, 2).values["pace_ratio"] is None


def test_empirical_values_keep_market_and_rounding():
    rows = [dict(sub_market_name=k, rooms=v) for k, v in
            [("all", 142.5), ("线上散客", 70.5), ("线下散客", 61), ("团队", 11)]]
    section = _prediction(rows, empirical=True, total_market="all",
                          slot_end=datetime.fromisoformat("2026-12-10T14:00:00+08:00"))
    assert section.values["markets"] == {"online": 70.5, "offline": 61, "group": 11}
    assert (section.values["rooms"], section.values["display_rooms"]) == (142.5, 143)


def test_prediction_returns_total_and_segment_sum_caliber():
    rows = [
        dict(sub_market_name="_HOTEL_TOTAL_", rooms=172, capture_date="2026-12-15T08:00:00"),
        dict(sub_market_name="线上散客", rooms=93, capture_date="2026-12-16T08:00:00"),
        dict(sub_market_name="线下散客", rooms=68, capture_date="2026-12-16T08:00:00"),
        dict(sub_market_name="团队", rooms=12, capture_date="2026-12-16T08:00:00"),
    ]
    section = _prediction(rows, empirical=False, total_market="_HOTEL_TOTAL_",
                          slot_end=datetime.fromisoformat("2026-12-16T14:00:00+08:00"))
    values = section.values
    assert values["rooms"] == 172
    assert values["markets"] == {"online": 93, "offline": 68, "group": 12}
    assert values["segment_sum"] == 173
    assert values["total_minus_segment_sum"] == -1
    assert values["total_segment_consistent"] is False
    assert values["capture_date"] is None


def test_forecast_dashboard_reports_segment_sum_difference():
    from revmoment_ontology.strategy import _forecast
    rows = [
        dict(capture_date="2026-12-15", sub_market_name="_HOTEL_TOTAL_", rooms=172),
        dict(capture_date="2026-12-16", sub_market_name="线上散客", rooms=93),
        dict(capture_date="2026-12-16", sub_market_name="线下散客", rooms=68),
        dict(capture_date="2026-12-16", sub_market_name="团队", rooms=12),
    ]
    forecast = _forecast(rows, "rooms")
    assert forecast["total_rooms"] == 172
    assert forecast["segment_sum_rooms"] == 173
    assert forecast["total_minus_segment_sum"] == -1
    assert forecast["total_segment_consistent"] is False
    assert forecast["total_capture_date"] != forecast["segment_capture_date"]


def test_source_discovery(ontology, engine):
    sources = list_ontology(ontology, engine, kind="source").matches
    assert {s["id"] for s in sources} >= {"tier_config", "competitor_directory", "posted_price", "inventory"}
    assert all(s["visibility"] for s in sources)
