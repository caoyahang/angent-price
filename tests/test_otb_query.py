import pytest
from pydantic import TypeAdapter, ValidationError

from revmoment_ontology.otb import CaptureSlotObservation, OtbObservation, query_otb


def test_duplicate_market_rows_block_only_the_affected_count(ontology, sample_engine):
    source_id = 10782802
    duplicate_id = 99000001
    with sample_engine.begin() as connection:
        connection.exec_driver_sql("""
            INSERT INTO etl.otb_hourly_snapshots
                (id, hotel_id, target_date, capture_date, capture_hour, sub_market, otb_rooms, created_at, updated_at)
            SELECT ?, hotel_id, target_date, capture_date, capture_hour, sub_market, otb_rooms, created_at, updated_at
            FROM etl.otb_hourly_snapshots WHERE id = ?
        """, (duplicate_id, source_id))

    result = query_otb(ontology, sample_engine, hotel_id=35, stay_date="2026-12-12",
                       observation=CaptureSlotObservation(capture_date="2026-12-03", capture_hour=8))
    assert result.online_rooms is None and "重复" in result.online_missing_reason
    duplicate = next(row for row in result.excluded if row.market == "OTA")
    assert duplicate.source_ids == [source_id, duplicate_id]
    assert result.total_rooms == 90 and result.total_missing_reason is None


def test_duplicate_hotel_total_does_not_replace_online_evidence(ontology, sample_engine):
    with sample_engine.begin() as connection:
        connection.exec_driver_sql("""
            INSERT INTO etl.otb_hourly_snapshots
                (id, hotel_id, target_date, capture_date, capture_hour, sub_market, otb_rooms, created_at, updated_at)
            SELECT 99000002, hotel_id, target_date, capture_date, capture_hour, sub_market, 87, created_at, updated_at
            FROM etl.otb_hourly_snapshots WHERE id = 10782793
        """)

    result = query_otb(ontology, sample_engine, hotel_id=35, stay_date="2026-12-12",
                       observation=CaptureSlotObservation(capture_date="2026-12-03", capture_hour=8))
    assert result.online_rooms == 38
    assert result.total_evidence is None and result.total_rooms is None and "重复" in result.total_missing_reason
    assert next(row for row in result.excluded if row.market == "_HOTEL_TOTAL_").source_ids == [10782793, 99000002]


@pytest.mark.parametrize("source_id,invalid_total", [(10782802, False), (10782793, True)])
def test_negative_rooms_invalidate_only_their_own_count(ontology, sample_engine, source_id, invalid_total):
    with sample_engine.begin() as connection:
        connection.exec_driver_sql("UPDATE etl.otb_hourly_snapshots SET otb_rooms = -1 WHERE id = ?", (source_id,))

    result = query_otb(ontology, sample_engine, hotel_id=35, stay_date="2026-12-12",
                       observation=CaptureSlotObservation(capture_date="2026-12-03", capture_hour=8))
    assert "negative_room_count" in result.quality_flags
    assert any(row.source_ids == [source_id] and "负" in row.reason for row in result.excluded)
    if invalid_total:
        assert result.online_rooms == 38 and result.online_missing_reason is None
        assert result.total_rooms is None and "负" in result.total_missing_reason
        assert (result.total_evidence.source_id, result.total_evidence.rooms) == (source_id, -1)
    else:
        assert result.online_rooms is None and "负" in result.online_missing_reason
        assert result.total_rooms == 90 and result.total_missing_reason is None
        assert next(row for row in result.online_evidence if row.source_id == source_id).rooms == -1
        assert {b.code: b.subtotal for b in result.branch_subtotals} == {"DIS": 8, "OTA": None}


@pytest.mark.parametrize("observation", [
    {"kind": "as_of", "as_of": "2026-12-03T08:00:00"},
    {"kind": "capture_slot", "capture_date": "2026-12-03", "capture_hour": True},
    {"kind": "capture_slot", "capture_date": "2026-12-03", "capture_hour": 24},
    {"kind": "latest", "as_of": "2026-12-03T08:00:00+08:00"},
    {"kind": "capture_slot", "capture_date": "2026-12-03"},
])
def test_ambiguous_or_invalid_observations_are_rejected(observation):
    with pytest.raises(ValidationError):
        TypeAdapter(OtbObservation).validate_python(observation)
