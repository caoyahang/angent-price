import asyncio

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from revmoment_ontology import CaptureSlotObservation, LatestObservation, query_otb
from semantic_mcp.server import build_server


def otb(ontology, engine, hotel, stay, observation):
    return query_otb(ontology, engine, hotel_id=hotel, stay_date=stay,
                     observation=observation).model_dump(mode="json")


def test_synthetic_hotel_capture_slot(ontology, sample_engine):
    result = otb(ontology, sample_engine, 9003, "2026-12-12",
                 CaptureSlotObservation(capture_date="2026-12-03", capture_hour=8))
    assert result["observation"]["kind"] == "capture_slot"
    assert result["online_rooms"] == 91
    assert result["total_rooms"] is None
    assert "historical_visibility_unverified" in result["quality_flags"]


@pytest.mark.parametrize("hotel,stay,flag", [
    (33, "2026-12-17", "segment_market_data_missing"),
    (39, "2026-12-17", "segment_mapping_missing"),
    (9004, "2026-12-17", "segment_not_defined"),
])
def test_missing_market_data(ontology, sample_engine, hotel, stay, flag):
    result = otb(ontology, sample_engine, hotel, stay, LatestObservation())
    assert result["online_rooms"] is None and result["online_missing_reason"]
    assert flag in result["quality_flags"]
    if hotel == 33:
        assert {row["market"] for row in result["excluded"]} == set(result["market_scope"]) - {"OTA", "RAC"}
        assert "segment_membership_disputed" in result["quality_flags"]
        assert any("未出合计" in note and "DIR" in note for note in result["quality_notes"])


def test_segment_ledger_and_explicit_zero(ontology, sample_engine):
    reconciled = otb(ontology, sample_engine, 35, "2026-12-17", LatestObservation())
    assert "mapping_not_reconciled" not in reconciled["quality_flags"]
    with sample_engine.begin() as conn:
        conn.exec_driver_sql("""
            INSERT INTO public.hotel_segment_tree
            (hotel_id, segment_code, segment_name, parent_code, market_codes, is_active)
            VALUES (35, 'NEW', '新增市场', 'Subtotal_Public', '["NEW"]', TRUE)
        """)
    changed = otb(ontology, sample_engine, 35, "2026-12-17", LatestObservation())
    assert "mapping_not_reconciled" in changed["quality_flags"]
    assert any("新增 NEW" in note for note in changed["quality_notes"])
    result = otb(ontology, sample_engine, 38, "2026-12-17", LatestObservation())
    assert result["market_scope"] == ["INTA", "OTA", "PKGR", "RFBR", "RFOR", "WHOF", "WKIN"]
    assert any(row["rooms"] == 0 for row in result["online_evidence"])
    assert result["online_rooms"] == sum(row["rooms"] for row in result["online_evidence"])
    assert "mapping_not_reconciled" in result["quality_flags"]
    for hotel, stay in [(33, "2026-12-31"), (9003, "2026-12-12")]:
        result = otb(ontology, sample_engine, hotel, stay, LatestObservation())
        assert result["online_rooms"] == 91
        branches = {branch["code"]: branch for branch in result["branch_subtotals"]}
        assert branches["DIR"]["subtotal"] == 36 and branches["ONL"]["subtotal"] == 55
        assert branches["DIR"]["disputed"] == (hotel == 33)
        assert ("segment_membership_disputed" in result["quality_flags"]) == (hotel == 33)
        if hotel == 33:
            assert any("当前合计含 DIR 分支 36 间" in note for note in result["quality_notes"])


def test_decision_lookup_and_before(ontology, sample_engine):
    server = build_server(ontology, sample_engine)

    def lookup(**kwargs):
        return asyncio.run(server.call_tool("get_entity", {"entity_type": "decision", **kwargs})).structured_content

    exact = lookup(source_id=145719)
    picked = exact["matches"][0]
    assert picked == lookup(task_id="ark_20261203_081137_35_20261212")["matches"][0]
    assert picked["observations"]["latest_otb"] == 90
    assert picked["observations"]["segment_otb_trend_endpoints"]["OTA"]["value"] == 30
    assert picked["observations"]["segment_otb_trend_endpoints"]["DIS"]["value"] == 8
    assert picked["data_quality"]["is_otb_incomplete"] is True
    assert picked["data_quality"]["otb_effective_date"] == "2026-12-02"
    assert picked["prices"]["system_suggested_BAR_price"] == 1099
    assert picked["prices"]["BAR_price"] == 1088
    assert picked["explanation"]["pricing_strategy"] == "ark"
    assert picked["explanation"]["constraint_guardrail_empty"] is True
    assert {"legacy_flag_semantics_unverified", "capture_time_semantics_unverified",
            "price_semantics_unverified"} <= set(exact["quality_flags"])

    args = {"hotel_id": 35, "stay_date": "2026-12-12"}
    results = lookup(**args)["matches"]
    assert len(results) == 20
    assert [r["source"]["capture_date_raw"] for r in results] == sorted(
        (r["source"]["capture_date_raw"] for r in results), reverse=True)
    assert any(r["source_id"] != 145719 and r["data_quality"]["is_otb_incomplete"] is not True for r in results)
    for result in results:
        for group in ("source", "observations", "data_quality", "prices", "explanation"):
            assert result[group]["source_id"] == result["source_id"]
    earlier = lookup(**args, before="2026-12-02T23:30:00Z")
    assert all(r["source_id"] != 145719 for r in earlier["matches"])
    later = lookup(**args, before="2026-12-03T00:30:00Z")
    assert later["matches"][0]["source_id"] == 145719
    assert any("capture_date 不晚于 before" in note and "源表原值" in note for note in later["quality_notes"])
    with pytest.raises(ToolError, match="没有 source_id=1"):
        lookup(source_id=1)


def test_slot_flags_changes_to_rows_and_mapping(ontology, sample_engine):
    with sample_engine.begin() as conn:
        conn.exec_driver_sql("UPDATE etl.otb_hourly_snapshots SET updated_at = '2026-12-04 08:10:00' "
                             "WHERE id = 10782802")
        conn.exec_driver_sql("""
            UPDATE public.hotel_segment_tree SET updated_at = '2026-12-04 09:00:00'
            WHERE hotel_id = 35 AND segment_code = 'Subtotal_Public'
        """)
    result = otb(ontology, sample_engine, 35, "2026-12-12",
                 CaptureSlotObservation(capture_date="2026-12-03", capture_hour=8))
    assert result["online_rooms"] == 38
    assert {"revised_after_capture", "segment_mapping_changed_after_capture"} <= set(result["quality_flags"])
    evidence = next(row for row in result["online_evidence"] if row["source_id"] == 10782802)
    assert evidence["updated_at_raw"] == "2026-12-04T08:10:00"
    assert evidence["updated_at"] == "2026-12-04T08:10:00+08:00"


@pytest.mark.parametrize("before,included", [
    ("2026-12-03T00:11:37.735776Z", True),
    ("2026-12-03T00:11:37.735775Z", False),
])
def test_before_includes_equal_capture_time(ontology, sample_engine, before, included):
    server = build_server(ontology, sample_engine)
    result = asyncio.run(server.call_tool("get_entity", {
        "entity_type": "decision", "hotel_id": 35, "stay_date": "2026-12-12", "before": before,
    })).structured_content
    assert any(match["source_id"] == 145719 for match in result["matches"]) is included
    assert any("capture_date 不晚于 before" in note for note in result["quality_notes"])


@pytest.mark.parametrize("missing_rooms", [False, True])
def test_open_issue_on_leaf_reports_its_own_subtotal(ontology, sample_engine, missing_rooms):
    from revmoment_ontology.ontology import OpenIssue

    issue = OpenIssue(id="leaf_membership", hotel_id=9003, metric="online_otb", node="CTI",
                      question="员工市场是否计入线上散客", owner="门店经理", status="open",
                      opened_on="2026-12-10", document="测试")
    sources = ontology.sources.model_copy(update={"open_issues": [issue]})
    ontology = ontology.model_copy(update={"sources": sources})
    if missing_rooms:
        with sample_engine.begin() as conn:
            conn.exec_driver_sql("""
                UPDATE etl.otb_hourly_snapshots SET otb_rooms = NULL
                WHERE hotel_id = 9003 AND sub_market = 'CTI'
            """)
    result = otb(ontology, sample_engine, 9003, "2026-12-12", LatestObservation())
    branches = {branch["code"]: branch for branch in result["branch_subtotals"]}
    assert branches["DIR"]["disputed"] is True
    assert branches["DIR"]["issue_ids"] == ["leaf_membership"]
    assert branches["ONL"]["disputed"] is False
    note = next(note for note in result["quality_notes"] if "CTI（酒店内部员工）" in note)
    if missing_rooms:
        assert "有缺项未计小计" in note and "当前合计含" not in note
    else:
        assert "当前合计含 CTI（酒店内部员工） 11 间" in note
