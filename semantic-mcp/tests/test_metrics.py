"""Quotes in the historical sample at successive observation cutoffs."""

from decimal import Decimal

import pytest

from revmoment_ontology import query_comparable_quotes


@pytest.mark.parametrize("tier,as_of,amount,quote_ids", [
    ("high", "2026-12-05T10:00:00+08:00", 1218, {"q1", "q5"}),
    ("high", "2026-12-05T11:00:00+08:00", 1180, {"q2", "q5"}),
    ("high", "2026-12-05T11:30:00+08:00", 1150, {"q6"}),
    ("low", "2026-12-05T11:00:00+08:00", 838, {"q7"}),
])
def test_anchor_from_eligible_quotes(ontology, engine, tier, as_of, amount, quote_ids):
    result = query_comparable_quotes(ontology, engine, hotel_id=35, stay_date="2026-12-12",
                                     product_id="P35-STD", as_of=as_of, tier=tier)
    assert result.anchor.amount == Decimal(amount)
    assert result.anchor.currency == "CNY"
    assert {quote.quote_id for quote in result.included} == quote_ids


def test_new_relationship_effective_on_december_6(ontology, engine):
    result = query_comparable_quotes(ontology, engine, hotel_id=35, stay_date="2026-12-12",
                                     product_id="P35-STD", as_of="2026-12-06T12:00:00+08:00")
    assert result.anchor.amount == 900
    assert result.anchor.currency == "CNY"


def test_quote_cutoff_requires_timezone(ontology, engine):
    with pytest.raises(ValueError, match="必须带时区"):
        query_comparable_quotes(ontology, engine, hotel_id=35, stay_date="2026-12-12",
                                product_id="P35-STD", as_of="2026-12-05T10:00:00")
