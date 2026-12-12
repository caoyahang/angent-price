"""Business objects returned by the comparable public-rate query."""

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field

from .results import Result

Tier = Literal["high", "low"]
REPORTING_CURRENCY = "CNY"


class Money(BaseModel):
    amount: Decimal
    currency: str


class ProductTerms(BaseModel):
    room_type: str
    channel: str
    meal: str
    cancel_policy: str
    tax_included: bool
    occupancy: int

    def differences(self, other: "ProductTerms") -> list[str]:
        return [field for field in ProductTerms.model_fields if getattr(self, field) != getattr(other, field)]


class CompetitorProduct(BaseModel):
    competitor_hotel_id: int
    competitor_name: str
    relationship_id: int
    product_id: str | None
    mapping_id: int | None
    terms: ProductTerms | None


class QuoteEvidence(CompetitorProduct):
    product_id: str
    terms: ProductTerms
    quote_id: str
    price: Money
    bookable: bool
    observed_at: AwareDatetime
    available_at: AwareDatetime
    source: str


class QuoteExclusion(CompetitorProduct):
    reason_code: Literal[
        "product_terms_mismatch", "no_comparable_product", "no_visible_quote", "conflicting_competitor_tier",
        "ambiguous_latest_quote", "invalid_quote_time", "not_bookable", "currency_mismatch", "invalid_price",
    ]
    reason: str
    conflicting_relationship_ids: list[int] = Field(default_factory=list)
    mismatch_fields: list[str] = Field(default_factory=list)
    quote: QuoteEvidence | None = None


class ComparableQuoteResult(Result):
    hotel_id: int
    stay_date: date
    product_id: str
    subject_terms: ProductTerms
    as_of: AwareDatetime
    tier: Tier
    target_currency: Literal["CNY"] = REPORTING_CURRENCY
    aggregation: Literal["min", "max"]
    anchor: Money | None
    included: list[QuoteEvidence]
    excluded: list[QuoteExclusion]
    missing_reason: str | None
