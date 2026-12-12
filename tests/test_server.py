import asyncio

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from semantic_mcp.server import build_server, overview


def test_tools_and_resource_registered(ontology, engine):
    mcp = build_server(ontology, engine)
    tools = {t.name for t in asyncio.run(mcp.list_tools())}
    assert tools == {"list_ontology", "describe", "query_otb", "query_net_pickup", "query_comparable_quotes", "get_entity",
                     "configured_room_count", "breakeven_volume_lift"}
    resources = {str(r.uri) for r in asyncio.run(mcp.list_resources())}
    assert "ontology://overview" in resources


def test_overview_marks_drafts(ontology):
    text = overview(ontology)
    assert "（草案）" in text
    assert "pickup_pace" in text


@pytest.mark.parametrize("query, ids, ambiguous", [
    ("北京泛太平洋", [35], False), ("北京泛太平洋酒店", [35], False),
    ("上海泛太平洋酒店", [9001], False), ("泛太平洋", [35, 9001], True),
    ("停用示例", [9002], False), ("35", [35], False), ("泛_平洋", [], False),
])
def test_get_entity_hotel(ontology, hotel_directory_engine, query, ids, ambiguous):
    mcp = build_server(ontology, hotel_directory_engine)
    result = asyncio.run(mcp.call_tool("get_entity", {"entity_type": "hotel", "query": query}))
    result = result.structured_content
    assert [item["hotel_id"] for item in result["matches"]] == ids
    assert result["ambiguous"] is ambiguous
    if ids == [9002]:
        assert result["matches"][0]["is_active"] is False


def test_hotel_lookup_follows_database_name(ontology, hotel_directory_engine):
    mcp = build_server(ontology, hotel_directory_engine)

    def lookup(name):
        result = asyncio.run(mcp.call_tool("get_entity", {"entity_type": "hotel", "query": name}))
        return result.structured_content["matches"]

    assert lookup("北京泛太平洋")[0]["hotel_id"] == 35
    with hotel_directory_engine.begin() as conn:
        conn.exec_driver_sql("UPDATE public.hotel_basic_config SET hotel_name = ? WHERE hotel_id = ?",
                             ("北京试点新名酒店", 35))
    assert lookup("北京泛太平洋") == []
    assert lookup("北京试点新名")[0]["hotel_id"] == 35

    with hotel_directory_engine.begin() as conn:
        conn.exec_driver_sql("UPDATE public.hotel_basic_config SET is_active = FALSE WHERE hotel_id = 35")
    assert lookup("北京试点新名")[0]["is_active"] is False


@pytest.mark.parametrize("hotel_id, message", [(1, "请先用 get_entity"), (9002, "未启用")])
def test_otb_rejects_unknown_or_inactive_hotel(ontology, hotel_directory_engine, hotel_id, message):
    mcp = build_server(ontology, hotel_directory_engine)
    with pytest.raises(ToolError, match=message):
        asyncio.run(mcp.call_tool("query_otb", {
            "hotel_id": hotel_id, "stay_date": "2026-12-12", "observation": {"kind": "latest"},
        }))


def test_tool_schemas_expose_current_backend_capabilities(ontology, engine):
    from sqlalchemy import create_engine

    with_pg = create_engine("postgresql+psycopg://")
    try:
        for db, competitor_available in [(engine, True), (with_pg, False)]:
            server = build_server(ontology, db)
            tools = {item.name: item for item in asyncio.run(server.list_tools())}
            for tool in tools.values():
                assert tool.annotations.read_only_hint is True
                assert tool.annotations.open_world_hint is False
                assert tool.output_schema["properties"]
                assert tool.output_schema["additionalProperties"] is False
                assert {"call_id", "decision_id"} <= tool.output_schema["properties"].keys()
            entity_type = tools["get_entity"].input_schema["properties"]["entity_type"]
            assert entity_type["type"] == "string" and entity_type["enum"] == ["hotel", "decision"]
            assert ("query_comparable_quotes" in tools) is competitor_available
            assert "query_otb" in tools
            variants = tools["query_otb"].input_schema["properties"]["observation"]
            assert "observation" in tools["query_otb"].input_schema["required"]
            assert variants
    finally:
        with_pg.dispose()


def test_describe_returns_source_ledger(ontology, engine):
    server = build_server(ontology, engine)
    response = asyncio.run(server.call_tool("describe", {"concept": "online_otb"})).structured_content
    metric = response["matches"][0]
    assert "etl.otb_hourly_snapshots" in {source["table"] for source in metric["source_tables"]}
    assert metric["reconciliations"][0]["hotel_id"] == 35
    assert metric["open_issues"][0]["node"] == "DIR"
    snapshot = asyncio.run(server.call_tool("describe", {"concept": "otb_snapshot"})).structured_content
    assert snapshot["matches"][0]["key"] == ["hotel_id", "stay_date", "capture_date", "capture_hour", "sub_market"]
