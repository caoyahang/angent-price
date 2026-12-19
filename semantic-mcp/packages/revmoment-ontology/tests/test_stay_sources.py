"""Retained checks are not product or price attestations."""

from decimal import Decimal

import pytest

from revmoment_ontology.decision_policy import VERSION, project, readable_version
from revmoment_ontology.stay_evidence import _platform_coverage, _quote_link


@pytest.mark.parametrize(("override", "status"), [
    ({}, "same_amount"),
    ({"platform_after_slot": True}, "platform_revision_unverified"),
    ({"platform": "other"}, "not_same_feed"),
    ({"room_type": "DT"}, "not_same_feed"),
    ({"relation_ids": None}, "no_active_relation"),
    ({"etl_ids": None}, "no_etl_match"),
    ({"etl_ids": [1, 2]}, "ambiguous_etl"),
    ({"etl_after_slot": True, "etl_bar": None}, "etl_updated_after_slot"),
    ({"etl_updated_at": None}, "etl_time_unknown"),
    ({"price": None}, "platform_null"),
    ({"price": -1}, "nonpositive"),
    ({"etl_bar": 11.7}, "amount_conflict"),
])
def test_quote_link(override, status):
    row = dict(platform_after_slot=False, platform="ctrip", room_type="all", relation_ids=[3], price=Decimal("11.60"),
               etl_ids=[1], etl_updated_at="2026-01-01", etl_after_slot=False, etl_bar=11.6)
    assert _quote_link(row | override) == status


@pytest.mark.parametrize("mode", ["live", "blind"])
def test_reconciliation_details_do_not_reach_pricing(mode):
    ctx = dict(mode=mode, product={"product_id": "mock"}, source_env="business",
               decision_as_of="2026-12-18T11:00:00+08:00")
    raw = dict(ontology_version=VERSION, source_checks={"values": {"ota_observations": [{"actual_price": 888}]}})
    visible, fields = project("query_stay_evidence", {"hotel_id": 35}, raw, ctx)
    assert "source_checks" not in visible and "888" not in str(fields)
    for key in ("effective_price", "sellable_inventory", "anchor"):
        assert visible[key] is None and fields["/" + key]["allowed"] == ["missing"]
    assert readable_version({"ontology": "0.9.4", "policy": "decision-fields-2", "response_schema": "1"})


def test_coverage_keeps_channels_and_roles_separate():
    config = {"execution_price_source": "a", "competitor_price_source": "a"}
    own = [{"platform": "a"}]
    peers = [{"platform": "b", "competitor_hotel_id": 1}] * 2
    assert _platform_coverage(config, own, peers) == [
        dict(platform="a", configured_competitor_source=True, own_listing_rows=1,
             competitor_rows=0, competitor_ids=[]),
        dict(platform="b", configured_competitor_source=False, own_listing_rows=0,
             competitor_rows=2, competitor_ids=[1]),
    ]
    assert _platform_coverage(dict(execution_price_source=None, competitor_price_source=None), [], []) == []
    assert readable_version({"ontology": "0.9.5", "policy": "decision-fields-2", "response_schema": "1"})
