"""Reproduce workbook calculations from the inputs recorded for a single case."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Callable

from pydantic import BaseModel, Field

from .ontology import Ontology
from .results import Result

Number = Decimal | None


@dataclass(frozen=True)
class Formula:
    inputs: tuple[str, ...]
    unit: str
    expression: str
    evaluate: Callable[..., Decimal]
    denominator: str | None = None


def ratio(numerator: Decimal, denominator: Decimal) -> Decimal:
    return numerator / denominator


def difference(first: Decimal, second: Decimal) -> Decimal:
    return first - second


FORMULAS = {
    "forecast_remaining_rooms": Formula(("forecast_final", "otb_rooms"), "rooms", "预测终值 − 同范围在手", difference),
    "market_forecast_total": Formula(("online_final", "offline_final", "group_final"), "rooms",
                                     "线上终值 + 线下终值 + 团队终值", lambda a, b, c: a + b + c),
    "legacy_task_coverage": Formula(("mean_all_market_pickup", "remaining_hotel_rooms"), "ratio",
                                    "全市场参考进单均值 ÷ 全店剩余", ratio, "remaining_hotel_rooms"),
    "online_remaining_rooms": Formula(("online_target", "online_otb"), "rooms", "线上目标 − 线上在手", difference),
    "online_target_rooms": Formula(("hotel_target", "offline_final", "group_otb"), "rooms",
                                   "max(0, 满房目标 − 线下终值 − 团队在手)", lambda a, b, c: max(Decimal(0), a - b - c)),
    "online_task_coverage": Formula(("mean_online_pickup", "online_remaining", "offline_otb", "group_otb"), "ratio",
                                    "线上参考进单均值 ÷ 线上剩余任务，限制在 0–1",
                                    lambda a, b, _c, _d: min(Decimal(1), max(Decimal(0), a / b)), "online_remaining"),
    "transient_otb_pace": Formula(("online_otb", "offline_otb", "historical_transient_mean"), "ratio",
                                   "(线上在手 + 线下在手) ÷ 历史散客平均在手", lambda a, b, c: (a + b) / c,
                                   "historical_transient_mean"),
    "competitor_price_gap": Formula(("own_cny", "reference_cny"), "CNY", "本店价 − 同条件参照价", difference),
    "quote_change_rate": Formula(("previous_cny", "current_cny"), "ratio", "(新报价 − 原报价) ÷ 原报价",
                                 lambda a, b: (b - a) / a, "previous_cny"),
    "room_balance": Formula(("room_base", "occupied_rooms"), "rooms", "所选口径房量 − 已占房量", difference),
    "band_task_gap": Formula(("online_remaining", "p25_real_pickup"), "rooms",
                             "线上剩余任务 − 已登记的真实样本P25", difference),
    "budget_attainment": Formula(("actual_room_revenue", "budget_room_revenue"), "ratio",
                                "实际客房收入 ÷ 同期同口径预算", ratio, "budget_room_revenue"),
    "occupancy_rate": Formula(("sold_room_nights", "available_room_nights"), "ratio",
                             "售出间夜 ÷ 可售间夜", ratio, "available_room_nights"),
    "average_daily_rate": Formula(("room_revenue", "sold_room_nights"), "CNY",
                                "客房收入 ÷ 售出间夜", ratio, "sold_room_nights"),
    "revpar": Formula(("room_revenue", "available_room_nights"), "CNY",
                      "客房收入 ÷ 可售间夜", ratio, "available_room_nights"),
}


class CaseMetricEvidence(BaseModel):
    case_id: str
    metric: str
    scope: str
    source: str
    related_sources: list[str] = Field(default_factory=list)
    observed_context: str
    inputs: dict[str, Decimal | None]


class CaseMetricResult(Result):
    case_id: str
    metric: str
    scope: str
    source: str
    related_sources: list[str] = Field(default_factory=list)
    observed_context: str
    first_visible_at: str | None = None
    formula: str
    inputs: dict[str, Decimal | None]
    unit: str
    value: Number
    missing_reason: str | None
    expert_status: str = "draft"


def calculate_case_metric(ontology: Ontology, evidence: CaseMetricEvidence) -> CaseMetricResult:
    """Calculate against case inputs. Missing, zero-denominator and true zero are distinct."""
    if evidence.metric not in FORMULAS:
        raise ValueError(f"未知案例指标 {evidence.metric}。")
    spec = FORMULAS[evidence.metric]
    inputs = {key: evidence.inputs.get(key) for key in spec.inputs}
    missing = [key for key, value in inputs.items() if value is None]
    denominator = inputs.get(spec.denominator) if spec.denominator else None
    if any(value is not None and not value.is_finite() for value in inputs.values()):
        raise ValueError("案例输入必须为有限实数。")
    if missing:
        reason = "缺少输入：" + "、".join(missing)
    elif denominator is not None and denominator <= 0:
        reason = f"分母 {spec.denominator} 为零或非正数。"
    else:
        reason = None
    flags = ["historical_visibility_unverified"]
    return CaseMetricResult(
        case_id=evidence.case_id, metric=evidence.metric, scope=evidence.scope, source=evidence.source,
        related_sources=evidence.related_sources, observed_context=evidence.observed_context, formula=spec.expression, inputs=inputs, unit=spec.unit,
        value=None if reason else spec.evaluate(*inputs.values()), missing_reason=reason,
        ontology_version=ontology.version, quality_flags=flags, quality_notes=ontology.flag_notes(flags),
    )
