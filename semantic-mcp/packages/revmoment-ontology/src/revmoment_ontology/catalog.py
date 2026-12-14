"""Backend-specific discovery and projections of retained stay evidence."""

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Literal

from pydantic import AwareDatetime
from sqlalchemy.engine import Engine

from .case_metrics import FORMULAS
from .ontology import Metric, Ontology
from .otb import CaptureSlotObservation
from .quote_source import supports_comparable_quotes
from .results import DescribeResult, Result
from .stay_evidence import EvidenceSection, read_sections, supports_stay_evidence

Kind = Literal["metric", "entity", "relation", "concept", "influence", "source"]
# The first section contains the result. Additional sections carry its inputs.
PROJECTIONS = {
    "online_otb": ("online", "market_otb"),
    "offline_otb": ("offline", "market_otb"),
    "group_otb": ("group", "market_otb"),
    "hotel_otb": ("hotel_total", "market_otb"),
    "historical_transient_mean": ("historical_mean", "transient_pace", "market_otb"),
    "transient_otb_pace": ("pace_ratio", "transient_pace", "market_otb"),
    "model_forecast_rooms": ("rooms", "model_prediction"),
    "empirical_forecast_rooms": ("rooms", "empirical_prediction"),
    "room_balance": ("book_balance", "room_balance"),
}


def routes(metric_id, engine, sample):
    result = []
    if metric_id == "breakeven_volume_lift":
        result.append({"tool": metric_id, "mode": "calculation"})
    if engine is not None:
        direct = {"online_otb": "query_otb", "hotel_otb": "query_otb",
                  "net_pickup_rooms": "query_net_pickup", "configured_room_count": "configured_room_count"}
        if metric_id in direct:
            result.append({"tool": direct[metric_id], "mode": "sample" if sample else "source"})
    if metric_id in PROJECTIONS and supports_stay_evidence(engine):
        result.append({"tool": "get_metric", "metric_id": metric_id, "mode": "reconciliation_only"})
    tiers = {"high_tier_min_comparable_price": "high", "low_tier_max_comparable_price": "low"}
    if metric_id in tiers and supports_comparable_quotes(engine):
        result.append({"tool": "query_comparable_quotes", "tier": tiers[metric_id], "mode": "sample"})
    if sample and metric_id in FORMULAS:
        result.append({"tool": "calculate_case_metric", "mode": "workbook"})
    return result


def list_ontology(ontology: Ontology, engine: Engine | None, *, kind: Kind = "metric",
                  sample: bool = False) -> DescribeResult:
    if kind == "source":
        return DescribeResult(query=kind, ontology_version=ontology.version,
                              matches=[row.model_dump(mode="json") for row in ontology.sources.tables],
                              hint="登记范围包括样本和业务源表。查询能力以指标 routes 为准。")
    matches = []
    for item in ontology.items():
        if ontology.kind_of(item) != kind:
            continue
        entry = dict(id=item.id, name=item.name, kind=kind, status=item.status)
        if isinstance(item, Metric):
            paths = routes(item.id, engine, sample)
            entry.update(unit=item.unit, inputs=item.inputs, sources=item.sources,
                         routes=paths, query_supported=bool(paths))
            if item.id in FORMULAS:
                spec = FORMULAS[item.id]
                entry["workbook_formula"] = dict(expression=spec.expression, inputs=list(spec.inputs))
        matches.append(entry)
    return DescribeResult(query=kind, matches=matches, ontology_version=ontology.version,
                          hint="入口表示服务支持该查询，具体房量或价格仍可能缺项。用 describe 查口径和关联。")


class MetricEvidence(Result):
    metric_id: str
    unit: str
    value: int | Decimal | None
    hotel_id: int
    stay_date: date
    observation: CaptureSlotObservation
    available_at: None = None
    retrieved_at: AwareDatetime
    usage: Literal["reconciliation_only"] = "reconciliation_only"
    missing_reason: str | None
    evidence: dict[str, EvidenceSection]


def get_metric(ontology: Ontology, engine: Engine, *, metric_id: str, hotel_id: int, stay_date: str,
               observation: CaptureSlotObservation) -> MetricEvidence:
    metric = ontology.metric(metric_id)
    if metric_id not in PROJECTIONS:
        raise ValueError("该指标不支持留存档查询，请通过 list_ontology 查看当前连接的 routes。")
    key, *names = PROJECTIONS[metric_id]
    _, evidence = read_sections(ontology, engine, hotel_id=hotel_id, stay_date=stay_date,
                                observation=observation, requested=tuple(names))
    section = evidence[names[0]]
    value = section.values[key]
    flags = list(dict.fromkeys(["historical_visibility_unverified",
                                *(f for part in evidence.values() for f in part.quality_flags)]))
    reason = None
    if value is None:
        reason_key = "total_missing_reason" if key == "hotel_total" else f"{key}_missing_reason"
        reason = section.values.get(reason_key) or section.missing_reason or "来源缺失、重复或口径冲突，请核对证据。"
    return MetricEvidence(metric_id=metric_id, unit=metric.unit, value=value, hotel_id=hotel_id,
                          stay_date=stay_date, observation=observation, retrieved_at=datetime.now(timezone.utc),
                          evidence=evidence, missing_reason=reason, quality_flags=flags,
                          quality_notes=ontology.flag_notes(flags), ontology_version=ontology.version)
