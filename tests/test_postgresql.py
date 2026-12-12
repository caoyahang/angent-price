import asyncio
import json
import os
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from semantic_mcp.connection import business_engine, local_database_url
from semantic_mcp.samples import FIXTURES
from semantic_mcp.server import build_server

pytestmark = pytest.mark.pg


@pytest.fixture(scope="module")
def pg_engine():
    config = os.environ.get("SEMANTIC_TEST_LOCAL_CONFIG")
    if not config:
        pytest.skip("未设置 SEMANTIC_TEST_LOCAL_CONFIG")
    engine = business_engine(local_database_url(Path(config)))
    try:
        try:
            with engine.connect() as conn:
                assert conn.execute(text("SHOW transaction_read_only")).scalar_one() == "on"
        except OperationalError as exc:
            if getattr(exc.orig, "sqlstate", None) == "53300" or "too many connections" in str(exc.orig).lower():
                pytest.fail("PostgreSQL 连接数已达上限，请释放闲置连接后重试。", pytrace=False)
            pytest.fail("PostgreSQL 只读连接检查失败，请核对配置、权限及数据库连通性。", pytrace=False)
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def pg_call(ontology, pg_engine):
    server = build_server(ontology, pg_engine)

    def call(tool, **args):
        result = asyncio.run(server.call_tool(tool, args))
        assert not result.is_error
        return result.structured_content

    return call


@pytest.mark.parametrize("day,hour", [("2026-12-03", 8), ("2026-12-05", 20), ("2026-12-05", 21)])
def test_hour_slot_matches_frozen_sample(pg_call, day, hour):
    source = FIXTURES / "frozen" / "otb_hourly_35_20261212.json"
    rows = json.loads(source.read_text(encoding="utf-8"))["rows"]
    result = pg_call("query_otb", hotel_id=35, stay_date="2026-12-12",
                     observation={"kind": "capture_slot", "capture_date": day, "capture_hour": hour})
    if "no_hourly_snapshot" in result["quality_flags"]:
        pytest.skip("源数据已清理，以冻结样本为准")
    slot = {row["sub_market"]: row for row in rows if (row["capture_date"], row["capture_hour"]) == (day, hour)}
    expected_market_rows = [(slot[key]["id"], slot[key]["otb_rooms"]) for key in ("DIS", "OTA")]
    assert [(r["source_id"], r["rooms"]) for r in result["online_evidence"]] == expected_market_rows
    assert result["online_rooms"] == sum(rooms for _, rooms in expected_market_rows)
    total = result["total_evidence"]
    assert (total["source_id"], total["rooms"]) == (slot["_HOTEL_TOTAL_"]["id"], slot["_HOTEL_TOTAL_"]["otb_rooms"])
    assert "historical_visibility_unverified" in result["quality_flags"]


@pytest.mark.parametrize("hotel,flag", [(38, "mapping_not_reconciled"), (39, "segment_mapping_missing"),
                                        (33, "segment_membership_disputed")])
def test_latest_slot_uses_active_market_tree(pg_call, pg_engine, hotel, flag):
    result = pg_call("query_otb", hotel_id=hotel, stay_date="2026-12-17", observation={"kind": "latest"})
    assert flag in result["quality_flags"]
    nodes = result["segment_tree"]
    parents = {node["parent"] for node in nodes}
    markets = {market for node in nodes if node["code"] not in parents for market in node["market_codes"]}
    assert result["market_scope"] == sorted(markets)
    if result["online_rooms"] is None:
        assert result["online_missing_reason"]
    else:
        assert result["online_rooms"] == sum(row["rooms"] for row in result["online_evidence"])
    with pg_engine.connect() as conn:
        for row in result["online_evidence"]:
            assert conn.execute(text("SELECT 1 FROM etl.otb_hourly_snapshots WHERE id = :id"),
                                {"id": row["source_id"]}).scalar_one() == 1


@pytest.mark.parametrize("query", ["北京泛太平洋", "35"])
def test_hotel_lookup(pg_call, query):
    assert pg_call("get_entity", entity_type="hotel", query=query)["matches"][0]["hotel_id"] == 35


def test_unknown_hotel(pg_call):
    with pytest.raises(ToolError, match="请先用 get_entity"):
        pg_call("query_otb", hotel_id=999999, stay_date="2026-12-12", observation={"kind": "latest"})


def test_legacy_decision_query(pg_call):
    try:
        exact = pg_call("get_entity", entity_type="decision", source_id=145719)["matches"][0]
    except ToolError as exc:
        if "没有 source_id=145719" in str(exc):
            pytest.skip("源数据已清理，以冻结样本为准")
        raise
    assert exact["source_id"] == 145719 and exact["source"]["explanation_id"] == 83681
    assert exact["observations"]["latest_otb"] == 90 and exact["data_quality"]["is_otb_incomplete"] is True
    assert exact["explanation"]["prompt_chars"] == 11743
    assert exact["explanation"]["raw_response_chars"] == 1557
    result = pg_call("get_entity", entity_type="decision", hotel_id=35, stay_date="2026-12-12",
                     before="2026-12-03T00:30:00Z")
    assert result["matches"][0] == exact


def test_configured_rooms(pg_call):
    result = pg_call("configured_room_count", hotel_id=35)
    assert result["value"] == 220
    assert result["quality_flags"] == ["config_current_only"]


@pytest.mark.parametrize("before,included", [
    ("2026-12-03T00:11:37.735776Z", True),
    ("2026-12-03T00:11:37.735775Z", False),
])
def test_legacy_before_includes_equal_capture_time(pg_call, before, included):
    try:
        pg_call("get_entity", entity_type="decision", source_id=145719)
    except ToolError as exc:
        if "没有 source_id=145719" in str(exc):
            pytest.skip("源数据已清理，以冻结样本为准")
        raise
    result = pg_call("get_entity", entity_type="decision", hotel_id=35, stay_date="2026-12-12", before=before)
    assert any(match["source_id"] == 145719 for match in result["matches"]) is included


@pytest.mark.parametrize("entry", ["python", "mcp"])
def test_stay_evidence_matches_pan_pacific_retained_page(ontology, pg_engine, entry):
    from decimal import Decimal

    from revmoment_ontology import CaptureSlotObservation, query_stay_evidence

    slot = CaptureSlotObservation(capture_date="2026-12-10", capture_hour=13)
    arguments = dict(hotel_id=35, stay_date="2026-12-12", observation=slot)
    if entry == "python":
        result = query_stay_evidence(ontology, pg_engine, **arguments).model_dump(mode="json")
    else:

        async def production_call():
            import httpx2
            from mcp import ClientSession
            from mcp.client.streamable_http import streamable_http_client

            server = build_server(ontology, pg_engine)
            app = server.streamable_http_app(json_response=True, stateless_http=True)
            async with (
                app.router.lifespan_context(app),
                httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app)) as client,
                streamable_http_client("http://127.0.0.1:8765/mcp", http_client=client) as streams,
                ClientSession(*streams) as session,
            ):
                await session.initialize()
                advertised = {tool.name for tool in (await session.list_tools()).tools}
                assert "query_stay_evidence" in advertised
                assert "calculate_case_metric" not in advertised
                args = {**arguments, "observation": slot.model_dump(mode="json")}
                assert {"list_ontology", "get_metric"} <= advertised
                catalog = await session.call_tool("list_ontology", {"kind": "metric"})
                assert not catalog.is_error
                assert {r["id"] for r in catalog.structured_content["matches"]} == {m.id for m in ontology.metrics}
                metric = await session.call_tool("get_metric", {**args, "metric_id": "transient_otb_pace"})
                assert not metric.is_error
                assert float(metric.structured_content["value"]) == pytest.approx(112 / 145.125)
                response = await session.call_tool("query_stay_evidence", args)
                assert not response.is_error, response.content
                return response.structured_content

        result = asyncio.run(production_call())
    assert result["first_visible_at"] is None
    market = result["market_otb"]
    assert [market["values"][key] for key in ("online", "offline", "group", "hotel_total")] == [55, 57, 11, 123]
    assert any(row["id"] == 11970127 for row in market["rows"])
    pace = result["transient_pace"]["values"]
    assert pace["sample_count"] == 16 and pace["transient_rooms"] == 112
    assert Decimal(pace["historical_mean"]) == Decimal("145.125")
    assert Decimal(pace["pace_ratio"]).quantize(Decimal("0.0001")) == Decimal("0.7717")
    assert result["model_prediction"]["rows"][0]["id"] == 212200
    assert result["model_prediction"]["values"]["rooms"] == 142
    empirical = result["empirical_prediction"]
    assert empirical["values"]["rooms"] == 142.5
    assert empirical["values"]["display_rooms"] == 143
    assert empirical["values"]["markets"] == {"online": 70.5, "offline": 61.0, "group": 11.0}
    assert sorted(row["id"] for row in empirical["rows"]) == [69189, 69190, 69191, 69192]
    rooms = result["room_balance"]
    assert rooms["values"]["displayed_otb_rooms"] == 121
    assert rooms["values"]["book_balance"] == 99
    assert rooms["values"]["unmapped_otb_rooms"] == 2
    dt = next(row for row in rooms["rows"] if row["room_type"] == "DT")
    assert (dt["id"], dt["config_id"], dt["book_balance"], dt["sellable_rooms"]) == (5340898, 699, 2, None)
    quote = result["posted_prices"]["rows"][0]
    assert (quote["id"], quote["platform"], Decimal(quote["price"])) == (1004703, "meituan", 1051)
    assert result["posted_prices"]["values"]["currency"] is None
    limits = result["price_limits"]
    assert limits["values"]["scope"] == "offline_walkin" and limits["values"]["action_decision"] is None
    assert limits["rows"][0]["id"] == 3 and limits["rows"][0]["full_house_rooms"] == 220
    assert [210, 1200] in limits["rows"][0]["walkin_otb_tier"]["tiers"]


def test_production_semantics(pg_call):
    args = dict(hotel_id=35, stay_date="2026-12-12",
                observation=dict(kind="capture_slot", capture_date="2026-12-10", capture_hour=13))
    stay = pg_call("query_stay_evidence", **args)
    assert stay["competitor_quotes"]["rows"]
    assert stay["competitor_quotes"]["values"]["anchor"] is None
    assert stay["inventory"]["values"]["sellable_rooms"] is None
    assert stay["execution"]["values"]["effective_price"] is None
    assert stay["sales_target"]["values"]["online_target_rooms"] is None
    assert {"currency_unknown", "prediction_after_slot", "comparison_unverified"} <= set(stay["quality_flags"])
    assert all("未登记的质量标志" not in note for note in stay["quality_notes"])
    for metric, expected in {"online_otb": 55, "offline_otb": 57, "group_otb": 11, "hotel_otb": 123,
                             "room_balance": 99, "model_forecast_rooms": 142, "empirical_forecast_rooms": 142.5,
                             "historical_transient_mean": 145.125, "transient_otb_pace": 112 / 145.125}.items():
        value = pg_call("get_metric", metric_id=metric, **args)
        assert float(value["value"]) == pytest.approx(expected)
        assert value["usage"] == "reconciliation_only" and value["available_at"] is None
        assert "currency_unknown" not in value["quality_flags"]


def test_second_property_scope(pg_call):
    args = dict(hotel_id=38, stay_date="2026-12-17",
                observation=dict(kind="capture_slot", capture_date="2026-12-10", capture_hour=13))
    stay = pg_call("query_stay_evidence", **args)
    otb = pg_call("query_otb", **args)
    assert stay["hotel_id"] == 38
    assert stay["market_otb"]["values"]["online"] == otb["online_rooms"]
    assert stay["market_otb"]["values"]["hotel_total"] == otb["total_rooms"]
    assert "mapping_not_reconciled" in stay["quality_flags"]


def test_net_pickup_retained_total(pg_call):
    def slot(hour):
        return dict(kind="capture_slot", capture_date="2026-12-05", capture_hour=hour)
    result = pg_call("query_net_pickup", hotel_id=35, stay_date="2026-12-12",
                     start_slot=slot(20), end_slot=slot(21))
    assert result["net_pickup_rooms"] == -2
