"""Public-rate comparisons for one hotel product and decision instant."""

from sqlalchemy.engine import Engine

from .ontology import Ontology
from .parsing import parse_as_of, parse_date
from .quote_source import Candidate, read_offer_snapshot, supports_comparable_quotes
from .quote_types import (
    REPORTING_CURRENCY, ComparableQuoteResult, ProductTerms, QuoteEvidence, QuoteExclusion, Tier,
)


def classify(subject: ProductTerms, candidate: Candidate) -> QuoteEvidence | QuoteExclusion:
    product, quote = candidate.product, candidate.quote
    if candidate.conflicts:
        return QuoteExclusion(**product.model_dump(), reason_code="conflicting_competitor_tier",
                              reason="该竞对同时有不同的有效分层，需核实登记记录",
                              conflicting_relationship_ids=candidate.conflicts)
    terms = product.terms
    differences = subject.differences(terms) if terms else []
    if differences:
        code, reason = "product_terms_mismatch", "产品条件不同：" + "、".join(differences)
    elif product.mapping_id is None:
        code, reason = "no_comparable_product", "没有登记与本店产品可比的产品"
    elif candidate.latest_observation_tied:
        code, reason = "ambiguous_latest_quote", "同产品的最新抓取时间和首次可见时间均并列，无法唯一确定报价"
    elif quote is None:
        code, reason = "no_visible_quote", "截至该时点没有可见的报价"
    elif quote.observed_at > quote.available_at:
        code, reason = "invalid_quote_time", "首次可见时间早于抓取时间，报价时序待核"
    elif not quote.bookable:
        code, reason = "not_bookable", "最新观测不可订"
    elif quote.price.currency != REPORTING_CURRENCY:
        code, reason = "currency_mismatch", f"原币 {quote.price.currency} 与 CNY 不同，缺少已确认的换算口径"
    elif quote.price.amount < 0:
        code, reason = "invalid_price", "房价金额为负，原始记录待核"
    else:
        return quote
    return QuoteExclusion(**product.model_dump(), quote=quote, reason_code=code, reason=reason, mismatch_fields=differences)


def query_comparable_quotes(ontology: Ontology, engine: Engine, *, hotel_id: int, stay_date: str,
                            product_id: str, as_of: str, tier: Tier = "high") -> ComparableQuoteResult:
    """取决策时点高阶竞对最低价或低阶竞对最高价，并返回纳入和排除的证据。"""
    if tier not in {"high", "low"}:
        raise ValueError("tier 应为 high 或 low")
    if isinstance(hotel_id, bool) or not isinstance(hotel_id, int) or hotel_id <= 0:
        raise ValueError("hotel_id 应为正整数")
    if not isinstance(product_id, str) or not product_id.strip():
        raise ValueError("请指定本店公开房价产品 product_id")
    if not supports_comparable_quotes(engine):
        raise ValueError("当前连接无法查询可比报价。PostgreSQL 报价表和首次可见时间映射待核。")
    stay = parse_date("stay_date", stay_date)
    cutoff = parse_as_of(as_of)
    snapshot = read_offer_snapshot(engine, hotel_id, product_id, stay, cutoff, tier)
    if snapshot is None:
        raise ValueError(f"酒店 {hotel_id} 没有登记房价产品 {product_id}")
    included, excluded = [], []
    for offer in snapshot.candidates:
        candidate = classify(snapshot.subject_terms, offer)
        if isinstance(candidate, QuoteExclusion):
            excluded.append(candidate)
        else:
            included.append(candidate)
    anchor = None
    flags = []
    if included:
        choose = min if tier == "high" else max
        anchor = choose((item.price for item in included), key=lambda money: money.amount)
    else:
        flags.append("no_comparable_quote")
        if not excluded:
            flags.append("no_competitor_in_tier")
    return ComparableQuoteResult(
        hotel_id=hotel_id, stay_date=stay, product_id=product_id, subject_terms=snapshot.subject_terms,
        as_of=cutoff, tier=tier, aggregation="min" if tier == "high" else "max",
        included=included, excluded=excluded, anchor=anchor,
        missing_reason=None if anchor else "该层没有符合可比条件的可见、可订人民币报价。",
        quality_flags=flags, ontology_version=ontology.version,
        quality_notes=["SQLite 合成报价样本中，同一产品 ID 的售卖条款固定；生产接入须核实历史条款版本。",
                       *ontology.flag_notes(flags)],
    )
