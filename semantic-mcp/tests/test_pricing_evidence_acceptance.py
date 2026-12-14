"""Acceptance against the frozen 12 December stay and controlled quote counterexamples."""

import asyncio
from decimal import Decimal

import httpx2
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from pydantic import BaseModel

from revmoment_ontology import AsOfObservation, CaptureSlotObservation, query_comparable_quotes, query_net_pickup, query_otb
from semantic_mcp.samples import SAMPLE_NOTE
from semantic_mcp.server import build_server

STAY = {"hotel_id": 35, "stay_date": "2026-12-12"}
PRODUCT = {**STAY, "product_id": "P35-STD", "tier": "high"}


async def call_mcp(ontology, engine, tool_name, arguments):
    server = build_server(ontology, engine, sample_note=SAMPLE_NOTE)
    app = server.streamable_http_app(json_response=True, stateless_http=True)
    async with (
        app.router.lifespan_context(app),
        httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app)) as client,
        streamable_http_client("http://127.0.0.1:8765/mcp", http_client=client) as streams,
        ClientSession(*streams) as session,
    ):
        await session.initialize()
        advertised = await session.list_tools()
        assert tool_name in {tool.name for tool in advertised.tools}
        response = await session.call_tool(tool_name, arguments)
        assert not response.is_error, response.content
        return response.structured_content


@pytest.fixture(params=["python", "mcp"])
def query(request, ontology, sample_engine):
    """Run each golden expectation against each public entry point separately."""
    def run(function, **arguments):
        if request.param == "python":
            return function(ontology, sample_engine, **arguments).model_dump(mode="json")
        payload = {key: value.model_dump(mode="json") if isinstance(value, BaseModel) else value
                   for key, value in arguments.items()}
        return asyncio.run(call_mcp(ontology, sample_engine, function.__name__, payload))
    return run


@pytest.mark.parametrize("day,hour,total,online_source_ids,total_source_id", [
    ("2026-12-03", 8, 90, [10782797, 10782802], 10782793),
    ("2026-12-05", 20, 99, [11158593, 11158598], 11158589),
    ("2026-12-05", 21, 97, [11168785, 11168790], 11168781),
])
def test_frozen_capture_slot(query, ontology, day, hour, total, online_source_ids, total_source_id):
    result = query(query_otb, **STAY, observation=CaptureSlotObservation(capture_date=day, capture_hour=hour))
    assert (result["online_rooms"], result["total_rooms"]) == (38, total)
    assert result["capture_slot"] == {"capture_date": day, "capture_hour": hour}
    assert sorted(row["source_id"] for row in result["online_evidence"]) == online_source_ids
    assert result["total_evidence"]["source_id"] == total_source_id
    assert result["visibility"] == "historical_visibility_unverified"
    assert result["ontology_version"] == ontology.version


def test_historical_cutoff_cannot_use_storage_timestamps(query, sample_engine):
    # Both source timestamps exist on the exact rows used in the 38/90 comparison.
    with sample_engine.connect() as conn:
        count = conn.exec_driver_sql("""
            SELECT COUNT(*) FROM etl.otb_hourly_snapshots
            WHERE id IN (10782797, 10782802, 10782793)
              AND created_at IS NOT NULL AND updated_at IS NOT NULL
        """).scalar_one()
    assert count == 3
    result = query(query_otb, **STAY, observation=AsOfObservation(as_of="2026-12-03T12:00:00+08:00"))
    assert result["online_rooms"] is None and result["total_rooms"] is None
    assert result["capture_slot"] is None
    assert result["online_evidence"] == [] and result["total_evidence"] is None
    assert result["visibility"] == "historical_visibility_unverified"
    assert result["visibility_reason"]


def assert_anchor(result, amount, included):
    assert result["target_currency"] == "CNY"
    assert {quote["quote_id"] for quote in result["included"]} == set(included)
    assert all(quote["price"]["currency"] == "CNY" for quote in result["included"])
    if amount is None:
        assert result["anchor"] is None
        assert result["missing_reason"]
    else:
        assert result["anchor"]["currency"] == "CNY"
        assert Decimal(result["anchor"]["amount"]) == amount


def excluded_quotes(result):
    return {item["quote"]["quote_id"]: item for item in result["excluded"] if item["quote"] is not None}


def test_usd_price_cannot_win_a_cny_comparison(query, sample_engine):
    with sample_engine.begin() as conn:
        conn.exec_driver_sql("UPDATE quote_observation SET price = 150, currency = 'USD' WHERE quote_id = 'q2'")
    result = query(query_comparable_quotes, **PRODUCT, as_of="2026-12-05T11:00:00+08:00")
    # q1 is an older CNY quote for q2's product. q6 has not yet arrived.
    assert_anchor(result, 1260, ["q5"])
    excluded = excluded_quotes(result)["q2"]
    assert excluded["reason_code"] == "currency_mismatch"
    assert excluded["quote"]["price"]["currency"] == "USD"
    assert Decimal(excluded["quote"]["price"]["amount"]) == 150


def test_no_cny_quotes_and_no_fx_rate(query, sample_engine):
    with sample_engine.begin() as conn:
        conn.exec_driver_sql("UPDATE quote_observation SET currency = 'USD' WHERE quote_id IN ('q2', 'q5')")
    result = query(query_comparable_quotes, **PRODUCT, as_of="2026-12-05T11:00:00+08:00")
    assert_anchor(result, None, [])
    excluded = excluded_quotes(result)
    for quote_id in ("q2", "q5"):
        assert excluded[quote_id]["reason_code"] == "currency_mismatch"
        assert excluded[quote_id]["quote"]["price"]["currency"] == "USD"


def test_original_150_usd_counterexample(query, sample_engine):
    with sample_engine.begin() as conn:
        conn.exec_driver_sql("UPDATE quote_observation SET price = 150, currency = 'USD' WHERE quote_id = 'q6'")
    result = query(query_comparable_quotes, **PRODUCT, as_of="2026-12-05T11:30:00+08:00")
    assert_anchor(result, None, [])
    excluded = excluded_quotes(result)
    assert excluded["q6"]["reason_code"] == "currency_mismatch"
    assert Decimal(excluded["q6"]["quote"]["price"]["amount"]) == 150
    assert excluded["q6"]["quote"]["price"]["currency"] == "USD"
    assert excluded["q3"]["reason_code"] == "not_bookable"


@pytest.mark.parametrize("as_of,amount,included", [
    ("2026-12-05T11:19:59+08:00", 1260, ["q5"]),
    ("2026-12-05T11:20:00+08:00", 1150, ["q6"]),
])
def test_first_visible_time_and_latest_availability(query, as_of, amount, included):
    result = query(query_comparable_quotes, **PRODUCT, as_of=as_of)
    # q6 was observed at 10:50 but first visible at 11:20. q3 closed A's earlier bookable quote q2.
    assert_anchor(result, amount, included)
    excluded = excluded_quotes(result)
    assert excluded["q3"]["reason_code"] == "not_bookable"
    if "q6" not in included:
        assert "q6" not in excluded


def test_registration_cannot_override_incompatible_cancellation_terms(query, sample_engine):
    with sample_engine.begin() as conn:
        # Deliberately register the cheap non-refundable product against a refundable one.
        conn.exec_driver_sql("""
            INSERT INTO product_comparability
                (subject_product_id, competitor_product_id, valid_from, recorded_at, basis)
            VALUES ('P35-STD', 'P101-NR', '2026-10-01', '2026-10-01', '验收反例')
        """)
    result = query(query_comparable_quotes, **PRODUCT, as_of="2026-12-05T11:00:00+08:00")
    assert_anchor(result, 1180, ["q2", "q5"])
    assert excluded_quotes(result)["q4"]["reason_code"] == "product_terms_mismatch"


@pytest.mark.parametrize("original,copy_id,price,bookable,anchor,included", [
    ("q3", "z-copy", 29, True, 1150, ["q6"]),       # Conflicting price and availability.
    ("q6", "a-copy", 1150, True, None, []),          # Same money and terms, still no source ordering.
])
def test_latest_quotes_tied_on_both_instants(query, sample_engine, original, copy_id, price,
                                             bookable, anchor, included):
    with sample_engine.begin() as conn:
        conn.exec_driver_sql("""
            INSERT INTO quote_observation
                (quote_id, product_id, stay_date, price, currency, bookable, observed_at, available_at, source)
            SELECT ?, product_id, stay_date, ?, currency, ?, observed_at, available_at, source
            FROM quote_observation WHERE quote_id = ?
        """, (copy_id, price, bookable, original))
    result = query(query_comparable_quotes, **PRODUCT, as_of="2026-12-05T11:30:00+08:00")
    assert_anchor(result, anchor, included)
    tied = [item["quote"] for item in result["excluded"] if item["reason_code"] == "ambiguous_latest_quote"]
    assert {q["quote_id"] for q in tied} == {original, copy_id}
    assert len({(q["observed_at"], q["available_at"]) for q in tied}) == 1
    copy = next(q for q in tied if q["quote_id"] == copy_id)
    assert Decimal(copy["price"]["amount"]) == price and copy["price"]["currency"] == "CNY"
    assert copy["bookable"] == bookable

PICKUP = {
    **STAY,
    "start_slot": CaptureSlotObservation(capture_date="2026-12-05", capture_hour=20),
    "end_slot": CaptureSlotObservation(capture_date="2026-12-05", capture_hour=21),
}


@pytest.mark.parametrize("market,start,end,ids", [
    (None, 99, 97, [11158589, 11168781]),
    ("WHO", 8, 6, [11158601, 11168793]),
    ("OTA", 30, 30, [11158598, 11168790]),
])
def test_frozen_net_pickup(query, market, start, end, ids):
    result = query(query_net_pickup, **PICKUP, market=market)
    assert (result["start"]["rooms"], result["end"]["rooms"], result["net_pickup_rooms"]) == (start, end, end - start)
    assert result["unit"] == "rooms"
    assert result["first_visible_at"] is None and result["visibility"] == "historical_visibility_unverified"
    assert "订单变更明细" in result["attribution_note"]
    for key, expected_id in zip(("start", "end"), ids, strict=True):
        endpoint = result[key]
        assert endpoint["slot"] == PICKUP[f"{key}_slot"].model_dump(mode="json")
        assert len(endpoint["evidence"]) == 1
        assert endpoint["evidence"][0]["source_id"] == expected_id
        assert endpoint["evidence"][0]["source"] == "etl.otb_hourly_snapshots"
        assert endpoint["evidence"][0]["created_at_raw"]
        assert endpoint["missing_reason"] is None


@pytest.mark.parametrize("change,reason,ids", [
    ("DELETE FROM etl.otb_hourly_snapshots WHERE id = 11168793", "missing_market_row", []),
    ("UPDATE etl.otb_hourly_snapshots SET otb_rooms = NULL WHERE id = 11168793", "missing_room_count", [11168793]),
    ("UPDATE etl.otb_hourly_snapshots SET otb_rooms = -1 WHERE id = 11168793", "negative_room_count", [11168793]),
    ("""INSERT INTO etl.otb_hourly_snapshots
        SELECT 99999999, hotel_id, target_date, capture_date, capture_hour,
               sub_market, otb_rooms, created_at, updated_at
        FROM etl.otb_hourly_snapshots WHERE id = 11168793""",
     "duplicate_market_snapshot", [11168793, 99999999]),
])
def test_net_pickup_endpoint_failure(query, sample_engine, change, reason, ids):
    with sample_engine.begin() as conn:
        conn.exec_driver_sql(change)
    result = query(query_net_pickup, **PICKUP, market="WHO")
    assert result["start"]["rooms"] == 8
    assert result["end"]["missing_reason"] == reason
    assert result["end"]["rooms"] is None and result["net_pickup_rooms"] is None
    assert [row["source_id"] for row in result["end"]["evidence"]] == ids


@pytest.mark.parametrize("case_id,expected", [
    ("BC-05", ("156",)),
    ("BC-10", ("0.4780",)),
    ("BC-11", ("59", "31", "28", "0")),
    ("BC-14", ("0.1721", "0.0533")),
    ("BC-20", ("143", "19")),
    ("BC-21", ("93", "0.1667", "0.1979")),
    ("BC-22", ("0.7719",)),
    ("BC-23", ("-305", "-167")),
    ("BC-24", ("99", "97", "2")),
    ("BC-26", (None,)),
    ("BC-27", ("80.5",)),
])
@pytest.mark.parametrize("entry", ["python", "mcp"])
def test_workbook_case_calculations(entry, ontology, sample_engine, case_id, expected):
    from revmoment_ontology import calculate_case_metric
    from semantic_mcp.samples import load_workbook_case_metrics

    if entry == "python":
        results = [calculate_case_metric(ontology, row).model_dump(mode="json")
                   for row in load_workbook_case_metrics()[case_id]]
    else:
        response = asyncio.run(call_mcp(ontology, sample_engine, "calculate_case_metric", {"case_id": case_id}))
        results = response["results"]
        assert SAMPLE_NOTE in response["quality_notes"]
    assert len(results) == len(expected)
    for row, want in zip(results, expected, strict=True):
        assert row["case_id"] == case_id
        assert row["source"].endswith("range=A" + str(int(case_id[3:]) + 2))
        assert row["formula"] and row["observed_context"] and row["first_visible_at"] is None
        if want is None:
            assert row["value"] is None
            assert row["inputs"]["budget_room_revenue"] == "0"
            assert "分母" in row["missing_reason"]
        else:
            quantizer = Decimal(1).scaleb(Decimal(want).as_tuple().exponent)
            assert Decimal(row["value"]).quantize(quantizer) == Decimal(want)
            assert row["missing_reason"] is None


def test_workbook_zero_and_missing_budget_are_distinct(ontology):
    from revmoment_ontology import calculate_case_metric
    from semantic_mcp.samples import load_workbook_case_metrics

    evidence = load_workbook_case_metrics()["BC-26"][0]
    missing = calculate_case_metric(ontology, evidence.model_copy(update={"inputs": {
        **evidence.inputs, "budget_room_revenue": None,
    }}))
    assert missing.value is None and "缺少输入" in missing.missing_reason


def test_selectable_usd_profile(ontology):
    from semantic_mcp.samples import load_sample_engine

    engine = load_sample_engine(quote_counterexample=True)
    try:
        result = asyncio.run(call_mcp(ontology, engine, "query_comparable_quotes", {
            **PRODUCT, "as_of": "2026-12-05T11:30:00+08:00",
        }))
    finally:
        engine.dispose()
    assert_anchor(result, None, [])
    q6 = excluded_quotes(result)["q6"]
    assert q6["reason_code"] == "currency_mismatch"
    assert Decimal(q6["quote"]["price"]["amount"]) == 150
    assert q6["quote"]["price"]["currency"] == "USD"
