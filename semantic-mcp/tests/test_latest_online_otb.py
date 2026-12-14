import asyncio
import json
import sqlite3
from contextlib import closing

import httpx2
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from semantic_mcp.audit import CallLog
from semantic_mcp.server import build_server


@pytest.fixture
def snapshot_engine(hotel_directory_engine):
    engine = hotel_directory_engine
    with engine.begin() as conn:
        conn.exec_driver_sql("""
            CREATE TABLE public.hotel_segment_tree (
                hotel_id INTEGER, segment_code TEXT, segment_name TEXT, parent_code TEXT,
                market_codes TEXT, is_active BOOLEAN, created_at TIMESTAMP, updated_at TIMESTAMP
            )
        """)
        conn.exec_driver_sql("""
            INSERT INTO public.hotel_segment_tree VALUES
                (35, 'Subtotal_Public', '线上散客', NULL, '["OTA","DIS"]', TRUE, NULL, NULL)
        """)
        conn.exec_driver_sql("ATTACH DATABASE ':memory:' AS etl")
        conn.exec_driver_sql("""
            CREATE TABLE etl.otb_hourly_snapshots (
                id INTEGER PRIMARY KEY, hotel_id INTEGER, target_date DATE,
                capture_date DATE, capture_hour INTEGER, sub_market TEXT, otb_rooms INTEGER,
                created_at TIMESTAMP, updated_at TIMESTAMP
            )
        """)
        conn.exec_driver_sql("""
            INSERT INTO etl.otb_hourly_snapshots VALUES
                (1, 35, '2026-12-12', '2026-12-10', 8, 'OTA', 30, '2026-12-10 08:10:00', NULL),
                (2, 35, '2026-12-12', '2026-12-10', 8, 'DIS', 8,  '2026-12-10 08:10:00', NULL),
                (3, 35, '2026-12-12', '2026-12-10', 9, 'OTA', 35, '2026-12-10 09:10:00', NULL),
                (4, 35, '2026-12-12', '2026-12-10', 9, 'DIS', 0,  '2026-12-10 09:10:00', NULL),
                (5, 35, '2026-12-12', '2026-12-10', 9, '_HOTEL_TOTAL_', 99, '2026-12-10 09:10:00', NULL),
                (6, 36, '2026-12-12', '2026-12-10', 10, 'OTA', 70, '2026-12-10 10:10:00', NULL),
                (7, 35, '2026-12-13', '2026-12-10', 10, 'OTA', 80, '2026-12-10 10:10:00', NULL)
        """)
    return engine


REQUEST = {"hotel_id": 35, "stay_date": "2026-12-12", "observation": {"kind": "latest"}}


def test_latest_snapshot_through_streamable_http(ontology, snapshot_engine, tmp_path):
    log = CallLog(tmp_path / "calls.sqlite3")
    server = build_server(ontology, snapshot_engine, log)
    app = server.streamable_http_app(json_response=True, stateless_http=True)

    async def call_tools():
        async with app.router.lifespan_context(app):
            async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app)) as client:
                async with streamable_http_client("http://127.0.0.1:8765/mcp", http_client=client,
                                                  terminate_on_close=False) as streams:
                    async with ClientSession(streams[0], streams[1]) as session:
                        await session.initialize()
                        tools = await session.list_tools()
                        assert {"query_otb", "get_entity"} <= {tool.name for tool in tools.tools}
                        hotel = await session.call_tool("get_entity", {"entity_type": "hotel", "query": "北京泛太平洋"})
                        assert not hotel.is_error
                        matches = hotel.structured_content["matches"]
                        assert len(matches) == 1
                        assert hotel.structured_content["entity_type"] == "hotel"
                        assert matches[0]["hotel_id"] == 35
                        result = await session.call_tool("query_otb", {**REQUEST, "hotel_id": matches[0]["hotel_id"]})
                        assert not result.is_error
                        return result.structured_content

    result = asyncio.run(call_tools())
    assert result["online_rooms"] == 35
    assert result["capture_slot"]["capture_hour"] == 9
    assert result["total_rooms"] == 99
    assert [row["source_id"] for row in result["online_evidence"]] == [4, 3]
    assert result["online_evidence"][0]["rooms"] == 0
    with closing(sqlite3.connect(log.path)) as conn:
        decision, response = conn.execute(
            "SELECT decision_id, result FROM tool_call_log WHERE tool = ?", ("query_otb",),
        ).fetchone()
    assert decision == result["decision_id"]
    assert json.loads(response) == result


def test_latest_snapshot_preserves_missing_market_and_historical_boundary(ontology, snapshot_engine):
    with snapshot_engine.begin() as conn:
        conn.exec_driver_sql("DELETE FROM etl.otb_hourly_snapshots WHERE id = 4")
    server = build_server(ontology, snapshot_engine)
    result = asyncio.run(server.call_tool("query_otb", REQUEST)).structured_content
    assert result["capture_slot"]["capture_hour"] == 9
    assert result["online_rooms"] is None
    assert result["excluded"][0]["market"] == "DIS"

    historical = asyncio.run(server.call_tool("query_otb", {
        **REQUEST, "observation": {"kind": "as_of", "as_of": "2026-12-10T08:15:00+08:00"},
    })).structured_content
    assert historical["online_rooms"] is None
    assert historical["quality_flags"] == ["historical_visibility_unverified"]
