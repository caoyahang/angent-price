import asyncio

import pytest
from sqlalchemy import create_engine

from revmoment_ontology import (
    describe, list_ontology, supports_operating, supports_posted_prices,
    supports_revenue_moments, supports_strategy, supports_traffic,
)
from revmoment_ontology.operating import _parse_month
from revmoment_ontology.strategy import _probability
from revmoment_ontology.traffic import _parse_value
from semantic_mcp.server import build_server

NEW_TOOLS = {
    "query_operating_actuals", "query_monthly_overview", "query_last_year_same_period",
    "query_posted_prices", "query_strategy_dashboard", "query_revenue_moments", "query_traffic",
    "query_pricing_decision", "query_team_orders",
}
NEW_ROUTE_METRICS = {
    "query_operating_actuals": ["actual_adr", "actual_room_revenue"],
    "query_monthly_overview": ["monthly_room_revenue", "monthly_adr"],
    "query_last_year_same_period": ["last_year_adr"],
    "query_posted_prices": ["own_ota_listing_price", "competitor_ota_listing_price",
                            "bar_price", "competitor_price_change"],
    "query_strategy_dashboard": ["fillup_probability", "full_house_target_rooms"],
    "query_revenue_moments": ["revenue_moment_full_house_value", "revenue_moment_low_price_gain_value",
                              "revenue_marker_count", "low_price_gain"],
    "query_pricing_decision": ["predicted_occupancy_rate", "pricing_ota_price", "pricing_online_transient_pickup"],
    "query_team_orders": ["team_order_reserved_rooms"],
    "query_traffic": ["traffic_exposure", "traffic_conversion_rate"],
}


@pytest.mark.parametrize("query, expected_id", [
    ("细分市场组", "market_group"),
    ("线下散客", "offline_transient"),
    ("收益时刻", "revenue_moment"),
    ("满房概率", "fillup_probability"),
    ("actual_adr", "actual_adr"),
    ("低价多收", "low_price_gain"),
    ("团队订单", "team_order"),
])
def test_describe_new_concepts(ontology, query, expected_id):
    result = describe(ontology, query)
    if expected_id is None:
        assert result["matches"] == []
    else:
        assert result["matches"][0]["id"] == expected_id


def test_new_tools_only_on_postgresql(ontology, engine):
    pg = create_engine("postgresql+psycopg://")
    try:
        assert all(fn(pg) for fn in (supports_operating, supports_posted_prices,
                                     supports_strategy, supports_revenue_moments, supports_traffic))
        assert not any(fn(engine) for fn in (supports_operating, supports_posted_prices,
                                             supports_strategy, supports_revenue_moments, supports_traffic))
        pg_tools = {tool.name: tool for tool in asyncio.run(build_server(ontology, pg).list_tools())}
        assert NEW_TOOLS <= pg_tools.keys()
        for name in NEW_TOOLS:
            tool = pg_tools[name]
            assert tool.annotations.read_only_hint is True
            assert tool.annotations.open_world_hint is False
            assert tool.output_schema["additionalProperties"] is False
            assert {"call_id", "decision_id"} <= tool.output_schema["properties"].keys()
        sample_tools = {tool.name for tool in asyncio.run(build_server(ontology, engine).list_tools())}
        assert NEW_TOOLS.isdisjoint(sample_tools)
        registry = {row["id"]: row for row in list_ontology(ontology, pg).matches}
        for tool, metrics in NEW_ROUTE_METRICS.items():
            for metric in metrics:
                assert {"tool": tool, "mode": "source"} in registry[metric]["routes"]
        assert all(path["tool"] in pg_tools for row in registry.values() for path in row["routes"])
    finally:
        pg.dispose()


def test_parse_month_and_traffic_value_edges():
    assert _parse_month("2026-12") == (2026, 12)
    with pytest.raises(ValueError):
        _parse_month("2026-13")
    assert _parse_value("1,234.5")[:2] == (1234.5, True)
    assert _parse_value("50.00%")[:2] == (50.0, True)
    value, parsed, raw, kind = _parse_value("4/6")
    assert (value, parsed, raw, kind) == (None, False, "4/6", "text")


def test_probability_edge_cases():
    assert _probability({"online_task_remaining": 0}, None) == 1.0
    assert _probability({"online_task_remaining": 10}, 4.0) == pytest.approx(0.4)
    assert _probability({"online_task_remaining": 10}, 20.0) == 1.0
    assert _probability({"online_task_remaining": 10}, None) is None
    assert _probability(None, 5.0) is None
