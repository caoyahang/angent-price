"""竞对价格变动告警：按 HRMS 竞对价格对比告警口径实时评估 platform_price 最近两批。"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from .serialization import clean

ALERT_DEFAULT_RATIO = 0.01


def alert_rule() -> dict[str, Any]:
    return {
        "comparison": "abs((latest_price - previous_price) / previous_price) 严格大于对应阈值才触发："
                      "latest_price > previous_price 为 high（涨价），latest_price < previous_price 为 lower（降价）；"
                      "相等或未超阈值不返回。",
        "batches": "每个生效竞对按 public.platform_price 的 capture_date 倒序取最近两批（同一时刻按 id 倒序稳定排序），"
                   "price IS NOT NULL 且 price >= 0（price=-1 关房排除）；缺上一批或上一批为 0 不告警。",
        "thresholds": "public.hotel_compet_relationship.threshold_lc_price_ratio_upper/lower 为小数比例（0.05 即 5%）；"
                      "单边未配置时回退默认 0.01（1%）。",
        "percentage": "percentage=abs((latest_price - previous_price) / previous_price)，保留 4 位小数，"
                      "与 HRMS 页面竞对价格对比告警口径一致。",
        "source_tables": ["public.platform_price", "public.hotel_compet_relationship", "public.compet_hotel_basic"],
    }


def _as_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _format_time(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value)


def _date_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)[:10]


def evaluate_alerts(rows: list[dict], hotel_id: int) -> list[dict[str, Any]]:
    alerts: list[dict[str, Any]] = []
    for row in rows:
        latest = _as_float(row.get("latest_price"))
        previous = _as_float(row.get("previous_price"))
        if latest is None or previous is None or previous <= 0:
            continue
        configured_upper = _as_float(row.get("upper_threshold"))
        configured_lower = _as_float(row.get("lower_threshold"))
        upper = configured_upper if configured_upper is not None else ALERT_DEFAULT_RATIO
        lower = configured_lower if configured_lower is not None else ALERT_DEFAULT_RATIO
        ratio = abs((latest - previous) / previous)
        if latest > previous and ratio > upper:
            comparison_type = "high"
        elif latest < previous and ratio > lower:
            comparison_type = "lower"
        else:
            continue
        alerts.append({
            "hotel_id": hotel_id,
            "date": _date_text(row.get("target_date")),
            "compet_id": row.get("compet_id"),
            "competitor_name": row.get("compet_hotel_name") or str(row.get("compet_id")),
            "latest_price": latest,
            "previous_price": previous,
            "comparison_type": comparison_type,
            "percentage": float(round(ratio, 4)),
            "capture_time": _format_time(row.get("latest_capture")),
            "previous_capture_time": _format_time(row.get("previous_capture")),
            "thresholds": {
                "upper": upper,
                "lower": lower,
                "configured_upper": configured_upper,
                "configured_lower": configured_lower,
                "default_ratio": ALERT_DEFAULT_RATIO,
            },
        })
    return alerts


def build_alert_summary(alerts: list[dict], hotel_id: int,
                        start_date: date | None = None,
                        end_date: date | None = None) -> dict[str, Any]:
    return {
        "hotel_id": hotel_id,
        "start_date": clean(start_date),
        "end_date": clean(end_date),
        "alert_count": len(alerts),
        "high_count": sum(1 for item in alerts if item["comparison_type"] == "high"),
        "lower_count": sum(1 for item in alerts if item["comparison_type"] == "lower"),
        "definition": "竞对价格变动告警（BAR 纵向价格对比）：按门店竞对阈值判定涨价 high / 降价 lower 的触发项，"
                      "对应 HRMS get_competitor_price_comparison 页面告警。",
        "rule": alert_rule(),
        "note": "实时按 public.platform_price 计算，不读取可能陈旧的 alert_info.BAR_compet_log 缓存快照；"
                "percentage 为绝对变化比例。",
    }
