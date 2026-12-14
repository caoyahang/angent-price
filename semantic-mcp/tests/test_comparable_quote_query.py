from decimal import Decimal

import pytest
from sqlalchemy import create_engine

from revmoment_ontology.quotes import query_comparable_quotes, supports_comparable_quotes


def quotes(ontology, engine, **overrides):
    request = dict(hotel_id=35, product_id="P35-STD", stay_date="2026-12-12",
                   as_of="2026-12-05T11:30:00+08:00")
    return query_comparable_quotes(ontology, engine, **{**request, **overrides})


def test_uncertain_fx_never_relabels_price_or_recovers_old_cny_quote(ontology, sample_engine):
    with sample_engine.begin() as conn:
        conn.exec_driver_sql("UPDATE quote_observation SET price=150, currency='USD' WHERE quote_id='q6'")
    result = quotes(ontology, sample_engine)
    assert result.target_currency == "CNY" and result.anchor is None
    assert result.missing_reason and result.included == []
    excluded = {entry.quote.quote_id: entry for entry in result.excluded if entry.quote}
    foreign = excluded["q6"]
    assert foreign.reason_code == "currency_mismatch"
    assert foreign.quote.price.model_dump(mode="json") == {"amount": "150.00", "currency": "USD"}
    assert "q5" not in excluded
    assert excluded["q3"].reason_code == "not_bookable"
    assert excluded["q4"].reason_code == "product_terms_mismatch"
    assert excluded["q4"].mismatch_fields == ["cancel_policy"]


def test_visible_cny_quote_wins_even_if_different_currency_has_lower_number(ontology, sample_engine):
    with sample_engine.begin() as conn:
        conn.exec_driver_sql("UPDATE quote_observation SET price=99, currency='USD' WHERE quote_id='q2'")
    result = quotes(ontology, sample_engine, as_of="2026-12-05T11:00:00+08:00")
    assert result.anchor.model_dump(mode="json") == {"amount": "1260.00", "currency": "CNY"}
    assert [q.quote_id for q in result.included] == ["q5"]
    assert result.missing_reason is None


def test_late_quote_enters_only_at_first_visibility(ontology, sample_engine):
    before = quotes(ontology, sample_engine, as_of="2026-12-05T11:19:59+08:00")
    assert [q.quote_id for q in before.included] == ["q5"]
    assert all(not x.quote or x.quote.quote_id != "q6" for x in before.excluded)
    result = quotes(ontology, sample_engine, as_of="2026-12-05T03:20:00Z")
    assert [q.quote_id for q in result.included] == ["q6"]
    q = result.included[0]
    assert q.observed_at.isoformat() == "2026-12-05T02:50:00+00:00"
    assert q.available_at == result.as_of
    assert q.mapping_id == 2 and q.relationship_id == 2
    assert result.anchor.amount == Decimal("1150.00")


def test_foreign_hotel_product_is_rejected(ontology, sample_engine):
    with pytest.raises(ValueError, match="没有登记房价产品"):
        quotes(ontology, sample_engine, product_id="P101-STD")


def test_registered_mapping_cannot_override_mismatching_terms(ontology, sample_engine):
    with sample_engine.begin() as conn:
        conn.exec_driver_sql("UPDATE rate_product SET meal='含早', occupancy=1 WHERE product_id='P102-STD'")
    result = quotes(ontology, sample_engine)
    assert result.anchor is None
    excluded = next(x for x in result.excluded if x.product_id == "P102-STD")
    assert excluded.mapping_id == 2
    assert excluded.reason_code == "product_terms_mismatch"
    assert excluded.mismatch_fields == ["meal", "occupancy"]
    assert excluded.quote.terms.meal != result.subject_terms.meal


def test_relationships_must_be_effective_and_already_registered(ontology, sample_engine):
    with sample_engine.begin() as conn:
        conn.exec_driver_sql("UPDATE product_comparability SET recorded_at='2026-12-08' WHERE id=2")
        conn.exec_driver_sql("UPDATE hotel_competitor SET recorded_at='2026-12-08' WHERE id=1")
    result = quotes(ontology, sample_engine)
    assert result.anchor is None
    assert all(x.competitor_hotel_id not in (101, 104) for x in result.excluded)
    row = next(x for x in result.excluded if x.competitor_hotel_id == 102)
    assert row.reason_code == "no_comparable_product" and row.mapping_id is None


def test_future_observation_and_other_stay_do_not_leak(ontology, sample_engine):
    with sample_engine.begin() as conn:
        conn.exec_driver_sql("UPDATE quote_observation SET observed_at='2026-12-05 04:00:00' WHERE quote_id='q6'")
    result = quotes(ontology, sample_engine)
    assert [q.quote_id for q in result.included] == ["q5"]
    assert not {"q9", "q6"} & {x.quote.quote_id for x in result.excluded if x.quote}


def test_low_tier_uses_highest_current_comparable_quote(ontology, sample_engine):
    with sample_engine.begin() as conn:
        conn.exec_driver_sql("UPDATE hotel_competitor SET tier='low' WHERE id=2")
    result = quotes(ontology, sample_engine, tier="low")
    assert result.aggregation == "max"
    assert {q.quote_id for q in result.included} == {"q6", "q7"}
    assert result.anchor.amount == Decimal("1150.00")


def test_unmapped_source_or_timestamp_without_timezone(ontology, sample_engine):
    engine = create_engine("postgresql+psycopg://")
    try:
        assert not supports_comparable_quotes(engine)
        with pytest.raises(ValueError, match="PostgreSQL 报价表"):
            quotes(ontology, engine)
    finally:
        engine.dispose()
    with pytest.raises(ValueError, match="必须带时区"):
        quotes(ontology, sample_engine, as_of="2026-12-05T11:30:00")


def test_sqlite_without_quote_tables_cannot_offer_comparable_quotes(ontology):
    engine = create_engine("sqlite://")
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("CREATE TABLE otb_hourly_snapshots (id INTEGER)")
        assert not supports_comparable_quotes(engine)
        with pytest.raises(ValueError, match="当前连接无法查询可比报价"):
            quotes(ontology, engine)
    finally:
        engine.dispose()


@pytest.mark.parametrize("new_tier,expected", [("high", Decimal("1150.00")), ("low", None)])
def test_overlapping_relationships(ontology, sample_engine, new_tier, expected):
    with sample_engine.begin() as conn:
        conn.exec_driver_sql("""
            INSERT INTO hotel_competitor
                (id, subject_hotel_id, competitor_hotel_id, tier, valid_from, recorded_at, source)
            VALUES (12, 35, 102, ?, '2026-11-01', '2026-11-01', '重复登记')
        """, (new_tier,))
    result = quotes(ontology, sample_engine)
    if expected is not None:
        assert result.anchor.amount == expected
        assert [q.quote_id for q in result.included] == ["q6"]
    else:
        assert result.anchor is None
        conflict = next(x for x in result.excluded if x.competitor_hotel_id == 102)
        assert conflict.reason_code == "conflicting_competitor_tier"
        assert conflict.conflicting_relationship_ids == [2, 12]
