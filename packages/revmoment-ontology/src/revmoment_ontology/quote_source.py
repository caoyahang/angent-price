"""Decode synthetic SQLite records into a single as-of product and offer snapshot."""

from dataclasses import dataclass
from datetime import date, datetime, timezone

from sqlalchemy import Boolean, Date, DateTime, Numeric, bindparam, inspect, text
from sqlalchemy.engine import Engine, RowMapping

from .queries import load_sql
from .quote_types import CompetitorProduct, Money, ProductTerms, QuoteEvidence

_QUOTE_TABLES = {"hotel", "rate_product", "hotel_competitor", "product_comparability", "quote_observation"}


def supports_comparable_quotes(engine: Engine | None) -> bool:
    return (engine is not None and engine.dialect.name == "sqlite"
            and _QUOTE_TABLES.issubset(inspect(engine).get_table_names()))


@dataclass(frozen=True)
class Candidate:
    product: CompetitorProduct
    quote: QuoteEvidence | None
    conflicts: list[int]
    latest_observation_tied: bool


@dataclass(frozen=True)
class OfferSnapshot:
    subject_terms: ProductTerms
    candidates: list[Candidate]


def _terms(row: RowMapping, prefix: str = "") -> ProductTerms:
    return ProductTerms(**{field: row[prefix + field] for field in ProductTerms.model_fields})


def _candidate(row: RowMapping) -> Candidate:
    product = CompetitorProduct(
        competitor_hotel_id=row["competitor_hotel_id"], competitor_name=row["competitor_name"],
        relationship_id=row["relationship_id"], product_id=row["product_id"], mapping_id=row["mapping_id"],
        terms=_terms(row) if row["product_id"] is not None else None,
    )
    quote = None
    if row["quote_id"] is not None:
        quote = QuoteEvidence(
            **product.model_dump(), quote_id=row["quote_id"], bookable=row["bookable"], source=row["source"],
            price=Money(amount=row["price"], currency=row["currency"]),
            observed_at=row["observed_at"].replace(tzinfo=timezone.utc),
            available_at=row["available_at"].replace(tzinfo=timezone.utc),
        )
    conflicts = sorted(map(int, row["active_relationship_ids"].split(","))) if row["tier_count"] > 1 else []
    return Candidate(product=product, quote=quote, conflicts=conflicts,
                     latest_observation_tied=(row["simultaneous_quotes"] or 0) > 1)


def read_offer_snapshot(engine: Engine, hotel_id: int, product_id: str, stay_date: date,
                        as_of: datetime, tier: str) -> OfferSnapshot | None:
    query = text(load_sql("comparable_quote_snapshot")).bindparams(
        bindparam("stay_date", type_=Date), bindparam("as_of", type_=DateTime),
    ).columns(price=Numeric(10, 2), observed_at=DateTime, available_at=DateTime,
              bookable=Boolean, tax_included=Boolean, subject_tax_included=Boolean)
    # This source stores both instants as UTC without a timezone suffix.
    args = {"hotel_id": hotel_id, "product_id": product_id, "stay_date": stay_date,
            "as_of": as_of.replace(tzinfo=None), "tier": tier}
    with engine.connect() as conn:
        rows = conn.execute(query, args).mappings().all()
    if not rows:
        return None
    return OfferSnapshot(
        subject_terms=_terms(rows[0], "subject_"),
        candidates=[_candidate(row) for row in rows if row["relationship_id"] is not None],
    )
