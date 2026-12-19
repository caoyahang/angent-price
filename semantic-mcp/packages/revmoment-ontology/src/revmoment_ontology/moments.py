"""收益时刻：信号→打标→日归因→结算的查询与机制说明。"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import Field
from sqlalchemy import text
from sqlalchemy.engine import Engine

from .competitor_alerts import build_alert_summary, evaluate_alerts
from .entities import require_hotel
from .ontology import Ontology
from .parsing import parse_date
from .queries import load_sql
from .results import Result
from .serialization import clean

LOCAL_ZONE = ZoneInfo("Asia/Shanghai")
ROW_LIMIT = 500
LEDGER_LIMIT = 2000

LIFECYCLE = [
    {
        "stage": "1. 信号生成",
        "tables": ["public.rev_signal", "public.revenue_moment_signal_override"],
        "explanation": "AI/规则按抵达日 target_date 输出收益信号：signal_type=low_price_volume（低价多收）或 full_house_premium（满房溢价）；"
                       "时刻价值统一结算口径：低价多收 =（抵达日线上散客进单量 − 多收基准）× 线上散客平均房价，满房溢价 = 线上散客净增进单量 ×（终局价 − 锚定价）；"
                       "不使用“降价保本所需增量”或净贡献/保本表述；"
                       "带 capture_date/dba/direction/suggested_action/projection/evidence/confidence/reasoning/model/review_status/rule_verdict。"
                       "人工软覆盖写入 revenue_moment_signal_override 按 (target_date, signal_type) 改变有效状态，不删除或改写原始信号行。",
    },
    {
        "stage": "2. 打标",
        "tables": ["public.revenue_moment_marker"],
        "explanation": "对抵达日 arrival_date 生成收益时刻标记：marker_type=FULL_HOUSE（满房溢价）或 LOW_PRICE_GAIN（低价多收），"
                       "status=ACTIVE 参与结算、CANCELLED 不参与；锚价 anchor_ota_price 取首次打标时刻的 OTA 挂牌价，"
                       "并记录 ota_platform/ota_source_table/ota_source_id/ota_captured_at/marker_snapshot/calc_version/marked_by/marked_at；取消记录 cancel_* 字段。",
    },
    {
        "stage": "3. 日归因台账",
        "tables": ["public.revenue_moment_daily_ledger"],
        "explanation": "按 marker_id 逐日记录 observation_date 的 public_pickup_rooms（当日线上散客增量进单）、"
                       "observed_ota_price、anchor_ota_price、price_delta、daily_value（日价值 = 价差 × 当日线上散客增量进单，按 data_quality/calculation_detail 标注质量）、calculated_at。"
                       "低价多收(LOW_PRICE_GAIN)按“（抵达日线上散客进单量 − 多收基准）× 线上散客平均房价”口径解释，不按净贡献/保本反推。",
    },
    {
        "stage": "4. 结算与收益时刻行",
        "tables": ["public.rev_moment"],
        "explanation": "按 hotel_id+arrival_date 幂等重算结算，写入收益时刻行：moment_time、moment_type（chain 链上点 / chain_realized 已实现终局 / "
                       "terminal 终局 / final_position 最终立场）、role、ai_price/pre_price/final_price、exec_status、reaffirm_count、window_end、context、result；"
                       "价值字段 value_pool（realized 已实现 / opportunity 机会）、confidence、calc_method（M1-M6/UNI）、value_amount（CNY）、ai_correct、"
                       "assumptions、source_table/source_id、settled_at。未结算时 value_amount 留空；按 moment_type 分拆：raise 为满房溢价时刻价值，cut 为低价多收时刻价值。"
                       "统一结算 compute_unified_settlement：满房（OCC>=90%）的 raise 终局 = max(抵达日线上散客OTB − 锚定日OTB, 0) × (终局价 − 锚定价) 且价差<=0时记0；"
                       "非满房且降价的 cut 终局 = 线上散客平均房价 ×（抵达日线上散客进单量 − 多收基准），进单量<=基准时记0；"
                       "role=chain 仅时间轴展示、value_amount 为空，settled_count 只统计 value_amount 非空的 terminal/final_position 行。"
                       "每条行附 settlement_detail 明细（公式、锚定价/终局价、净增进单量或增量进单/多收基准、线上均价、结果 OCC/ADR/房量）。",
    },
    {
        "stage": "5. 读取与本工具口径",
        "tables": [],
        "explanation": "本工具按 arrival_date（或 start_date/end_date 区间）并行返回 rev_moment、markers、signals（按 target_date）、overrides（按 target_date）"
                       "与 marker 关联的 daily_ledger，并按抵达日汇总已实现/机会价值与未结算数量；"
                       "同时按抵达日区间实时返回竞对价格变动告警 competitor_price_alerts（platform_price 每个生效竞对最近两批有效价 + 门店阈值，"
                       "涨价 high / 降价 lower）及规则说明 competitor_price_alert_summary。",
    },
]


class RevenueMomentsResult(Result):
    hotel_id: int
    hotel_name: str
    start_date: date | None = None
    end_date: date | None = None
    arrival_date: date | None = None
    summary: dict[str, Any]
    by_arrival_date: list[dict[str, Any]] = Field(default_factory=list)
    moments: list[dict[str, Any]] = Field(default_factory=list)
    markers: list[dict[str, Any]] = Field(default_factory=list)
    signals: list[dict[str, Any]] = Field(default_factory=list)
    overrides: list[dict[str, Any]] = Field(default_factory=list)
    ledger: list[dict[str, Any]] = Field(default_factory=list)
    ledger_summary: dict[str, Any]
    competitor_price_alerts: list[dict[str, Any]] = Field(default_factory=list)
    competitor_price_alert_summary: dict[str, Any] = Field(default_factory=dict)
    low_price_gain: dict[str, Any] = Field(default_factory=dict)
    lifecycle: list[dict[str, Any]]
    notes: list[str] = Field(default_factory=list)


def supports_revenue_moments(engine: Engine | None) -> bool:
    return engine is not None and engine.dialect.name == "postgresql"


def _connect(engine: Engine):
    if not supports_revenue_moments(engine):
        raise ValueError("该收益时刻查询需要 PostgreSQL 业务库。")
    return engine.connect()


def _many(conn, name: str, params: dict) -> list[dict]:
    return [dict(row) for row in conn.execute(text(load_sql(name)), params).mappings().all()]


def _as_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _sum_moment_type(rows: list[dict], moment_type: str) -> float:
    return round(sum(float(row["value_amount"]) for row in rows
                     if row.get("moment_type") == moment_type and row.get("value_amount") is not None), 2)


def _sum_values(rows: list[dict], pool: str | None = None) -> float:
    total = 0.0
    for row in rows:
        if pool is not None and row.get("value_pool") != pool:
            continue
        value = row.get("value_amount")
        if value is not None:
            total += float(value)
    return round(total, 2)


def _maybe_json(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return None
    return value


def _clip(value: Any, limit: int) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + "…"
    return value


COMPACT_SIGNAL_CAP = 30
COMPACT_MOMENT_CAP = 30


def _compact_projection(value: Any) -> Any:
    data = _maybe_json(value)
    if not isinstance(data, dict):
        return _clip(data, 80)
    out: dict[str, Any] = {}
    for key, item in data.items():
        if isinstance(item, (int, float, bool)) or item is None:
            out[key] = item
        elif isinstance(item, str):
            out[key] = _clip(item, 40)
        elif isinstance(item, dict):
            numeric = {k: v for k, v in item.items()
                       if isinstance(v, (int, float, bool)) or v is None}
            if numeric:
                out[key] = numeric
    return out


def _compact_evidence(value: Any) -> Any:
    data = _maybe_json(value)
    if isinstance(data, dict) and isinstance(data.get("cited"), list):
        return {"cited": [_clip(str(item), 60) for item in data["cited"][:1]]}
    if isinstance(data, (dict, list)):
        return data
    return _clip(data, 80)


def _compact_signal_rows(signals: list[dict]) -> tuple[list[dict], dict[str, int]]:
    meaningful = [row for row in signals
                  if str(row.get("signal_type") or "").strip().lower() not in {"", "none", "null"}]
    meaningful.sort(key=lambda row: (str(row.get("target_date") or ""),
                                     str(row.get("capture_date") or "")), reverse=True)
    kept = meaningful[:COMPACT_SIGNAL_CAP]
    compacted = []
    for row in kept:
        compacted.append({
            "id": row.get("id"),
            "target_date": clean(row.get("target_date")),
            "capture_date": clean(row.get("capture_date")),
            "signal_type": row.get("signal_type"),
            "direction": row.get("direction"),
            "suggested_action": _clip(row.get("suggested_action"), 60),
            "projection": _compact_projection(row.get("projection")),
            "evidence": _compact_evidence(row.get("evidence")),
            "confidence": row.get("confidence"),
            "reasoning": _clip(row.get("reasoning"), 60),
            "review_status": row.get("review_status"),
            "rule_verdict": row.get("rule_verdict"),
        })
    return compacted, {
        "omitted_none": len(signals) - len(meaningful),
        "omitted_cap": max(0, len(meaningful) - len(kept)),
    }


def _compact_low_price_gain(low_price_gain: dict[str, Any]) -> dict[str, Any]:
    compacted = {key: value for key, value in low_price_gain.items()
                 if key not in {"markers", "signals"}}
    compacted["markers"] = [
        {key: row.get(key) for key in ("id", "arrival_date", "marker_type", "status",
                                       "anchor_ota_price", "ota_platform", "marked_at")}
        for row in (low_price_gain.get("markers") or [])[:10]
    ]
    compacted["signals"] = [
        {
            "signal_id": row.get("signal_id"),
            "target_date": row.get("target_date"),
            "capture_date": row.get("capture_date"),
            "projection": _compact_projection(row.get("projection")),
        }
        for row in (low_price_gain.get("signals") or [])[:10]
    ]
    compacted["compact"] = True
    return compacted


def _cap_rows(rows: list[dict], limit: int) -> list[dict]:
    return rows[:limit]


def _settlement_detail(row: dict) -> dict[str, Any]:
    role = row.get("role")
    if role == "chain" or row.get("value_amount") is None:
        return {
            "settled": False,
            "role": role,
            "value_amount": clean(row.get("value_amount")),
            "note": "链上决策点/未结算行不计金额，收益由终局(terminal)或最终立场(final_position)行一次性结算。",
        }
    a = _maybe_json(row.get("assumptions")) or {}
    r = _maybe_json(row.get("result")) or {}
    detail: dict[str, Any] = {
        "settled": True,
        "role": role,
        "calc_method": row.get("calc_method"),
        "value_pool": row.get("value_pool"),
        "value_amount": clean(row.get("value_amount")),
        "formula": a.get("formula"),
        "branch": a.get("branch"),
        "anchor_price": clean(a.get("anchor_price")),
        "final_price": clean(a.get("final_price")),
        "anchor_date": clean(a.get("anchor_date")),
        "data_quality": a.get("data_quality"),
        "result": {
            "adr": r.get("adr"),
            "occ": r.get("occ"),
            "capacity": r.get("capacity"),
            "rooms_sold": r.get("rooms_sold"),
        },
    }
    components: list[dict[str, Any]] = []
    if row.get("moment_type") == "cut":
        delta = a.get("delta_pickup")
        base = a.get("baseline_mean")
        actual = (round(float(base) + float(delta), 2)
                  if base is not None and delta is not None else cleanup_num(a.get("net_pickup")))
        avg = None
        amount = row.get("value_amount")
        if amount is not None and delta is not None and float(delta) > 0:
            avg = round(float(amount) / float(delta), 2)
        detail.update({
            "definition": "低价多收 = 线上散客平均房价 ×（抵达日线上散客进单量 − 多收基准）",
            "delta_pickup": cleanup_num(delta),
            "baseline_mean": cleanup_num(base),
            "online_otb_pickup": actual,
            "online_avg_price": avg,
            "anchor_price": clean(a.get("anchor_price")),
            "final_price": clean(a.get("final_price")),
        })
        if actual is not None:
            components.append({"name": "抵达日线上散客进单量", "value": actual})
        if base is not None:
            components.append({"name": "多收基准", "value": cleanup_num(base)})
        if avg is not None:
            components.append({"name": "线上散客平均房价", "value": avg})
        if a.get("anchor_price") is not None and a.get("final_price") is not None:
            components.append({"name": "价差", "value": round(float(a["final_price"]) - float(a["anchor_price"]), 2)})
    elif row.get("moment_type") == "raise":
        net = a.get("net_pickup")
        anchor = a.get("anchor_price")
        final = a.get("final_price")
        delta_price = (round(float(final) - float(anchor), 2)
                       if anchor is not None and final is not None else None)
        detail.update({
            "definition": "满房溢价 = 线上散客净增进单量 ×（终局价 − 锚定价）",
            "net_pickup": cleanup_num(net),
            "price_delta": delta_price,
        })
        if net is not None:
            components.append({"name": "线上散客净增进单量", "value": cleanup_num(net)})
        if delta_price is not None:
            components.append({"name": "价差", "value": delta_price})
        if anchor is not None:
            components.append({"name": "锚定价", "value": cleanup_num(anchor)})
        if final is not None:
            components.append({"name": "终局价", "value": cleanup_num(final)})
    detail["components"] = components
    return detail


def cleanup_num(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return round(float(value), 4)
    return value


def _low_price_gain(signals: list[dict], markers: list[dict]) -> dict[str, Any]:
    lp_signals = [row for row in signals
                  if str(row.get("signal_type") or "").lower() in {"low_price_volume", "low_price_gain"}]
    lp_markers = [row for row in markers
                  if "LOW_PRICE" in str(row.get("marker_type") or "").upper()]
    active = [row for row in lp_markers if str(row.get("status") or "").upper() == "ACTIVE"]
    projections = []
    for row in lp_signals:
        proj = _maybe_json(row.get("projection"))
        evidence = _maybe_json(row.get("evidence"))
        projections.append({
            "signal_id": row.get("id"),
            "target_date": clean(row.get("target_date")),
            "capture_date": clean(row.get("capture_date")),
            "projection": clean(proj) if proj is not None else clean(row.get("projection")),
            "evidence": clean(evidence) if evidence is not None else None,
        })
    return {
        "definition": "低价多收时刻价值 =（抵达日线上散客进单量 − 多收基准）× 线上散客平均房价；与 HRMS 统一结算 compute_unified_settlement 口径一致",
        "formula": "（抵达日线上散客进单量 − 多收基准）× 线上散客平均房价",
        "full_house_formula": "线上散客净增进单量 ×（终局价 − 锚定价），满房（OCC>=90%）且价差>0 时记功",
        "settlement_caliber": "terminal/final_position 行按 calc_method=UNI 统一结算：非满房降价且实际线上进单超过基准时按本公式记功（未超基准记 0）；chain 链上行不计金额",
        "excluded_terminology": ["降价保本所需增量", "净贡献保本"],
        "signal_count": len(lp_signals),
        "marker_count": len(lp_markers),
        "active_marker_count": len(active),
        "markers": clean(lp_markers),
        "signals": projections,
        "price_band_forecast_available": False,
        "missing_reason": "price_band_forecast_unavailable",
        "projection_note": "信号 projection 中的 est_increment/counterfactual_basis/delta_revpar_formula 仅作历史证据保留，"
                           "口径解释以“（抵达日线上散客进单量 − 多收基准）× 线上散客平均房价”为准，不使用降价保本或净贡献表述。",
    }


def query_revenue_moments(ontology: Ontology, engine: Engine, hotel_id: int,
                          arrival_date: str | None = None, start_date: str | None = None,
                          end_date: str | None = None, compact: bool = False) -> RevenueMomentsResult:
    hotel = require_hotel(engine, hotel_id)
    single = None
    start = end = None
    if arrival_date:
        single = parse_date("arrival_date", arrival_date)
        start = end = single
    elif start_date or end_date:
        if not start_date:
            raise ValueError("请提供 arrival_date，或同时/单独提供 start_date（end_date 缺省等于 start_date）。")
        start = parse_date("start_date", start_date)
        end = parse_date("end_date", end_date) if end_date else start
        if end < start:
            raise ValueError("end_date 不能早于 start_date。")
        if (end - start).days > 366:
            raise ValueError("收益时刻查询区间请控制在 366 天以内。")
    flags = ["source_history_unverified"]
    notes = ["信号按 target_date 过滤，标记/收益时刻按 arrival_date 过滤，人工覆盖按 target_date 过滤。"]
    alert_rows: list[dict] = []
    with _connect(engine) as conn:
        if start is None:
            bounds = conn.execute(text(load_sql("moments_date_bounds")), {"hotel_id": hotel_id}).mappings().first()
            max_date = _as_date(bounds["max_date"]) if bounds else None
            if max_date is None:
                notes.append("未指定日期且没有 rev_moment 数据，竞对价格变动告警返回空。")
                return RevenueMomentsResult(
                    hotel_id=hotel_id, hotel_name=hotel["hotel_name"], start_date=None, end_date=None,
                    arrival_date=None, summary={"moments_count": 0, "markers_count": 0, "signals_count": 0,
                                                "overrides_count": 0, "settled_count": 0, "unsettled_count": 0,
                                                "realized_value": 0.0, "opportunity_value": 0.0, "total_value": 0.0,
                                                "full_house_value": 0.0, "low_price_gain_value": 0.0,
                                                "competitor_price_alerts_count": 0,
                                                "competitor_price_alerts_high_count": 0,
                                                "competitor_price_alerts_lower_count": 0},
                    ledger_summary={"rows": 0, "daily_value_sum": 0.0},
                    competitor_price_alerts=[],
                    competitor_price_alert_summary=build_alert_summary([], hotel_id),
                    low_price_gain=_low_price_gain([], []), lifecycle=LIFECYCLE, notes=notes,
                    ontology_version=ontology.version, quality_flags=flags,
                    quality_notes=ontology.flag_notes(flags),
                )
            end = max_date
            start = max_date - timedelta(days=29)
            notes.append("未指定日期，默认返回最近 30 个自然日（截至该酒店 rev_moment 最新 arrival_date）。")
        params = {"hotel_id": hotel_id, "start_date": start, "end_date": end, "row_limit": ROW_LIMIT}
        moments = _many(conn, "moments_range", params)
        markers = _many(conn, "moment_markers_range", params)
        signals = _many(conn, "moment_signals_range", params)
        overrides = _many(conn, "moment_overrides_range", params)
        alert_rows = _many(conn, "competitor_price_alerts", {
            "hotel_id": hotel_id, "start_date": start, "end_date": end, "as_of": None,
        })
        marker_ids = [row["id"] for row in markers if row.get("id") is not None]
        ledger = []
        if marker_ids:
            ledger = _many(conn, "moment_ledger_by_ids", {
                "marker_ids": marker_ids, "row_limit": LEDGER_LIMIT,
            })
    for label, rows in (("moments", moments), ("markers", markers), ("signals", signals), ("overrides", overrides)):
        if len(rows) >= ROW_LIMIT:
            notes.append(f"{label} 返回达到上限 {ROW_LIMIT} 行，结果可能被截断，请缩小日期区间。")
    if len(ledger) >= LEDGER_LIMIT:
        notes.append(f"ledger 返回达到上限 {LEDGER_LIMIT} 行，结果可能被截断。")
    alerts = evaluate_alerts(alert_rows, hotel_id)
    alerts_summary = build_alert_summary(alerts, hotel_id, start, end)
    notes.append("竞对价格变动告警按 HRMS 竞对价格对比告警口径实时计算：platform_price role=competitor 且 price>=0，"
                 "每个生效竞对取 capture_date 最近两批，变化比例严格大于阈值才触发（涨价 high / 降价 lower，单边未配置回退 1%）；"
                 "阈值与排序规则见 competitor_price_alert_summary.rule。")
    for row in moments:
        row["settlement_detail"] = _settlement_detail(row)
    settled = [row for row in moments if row.get("value_amount") is not None]
    unsettled = [row for row in moments if row.get("value_amount") is None]
    active_markers = [row for row in markers if str(row.get("status") or "").upper() == "ACTIVE"]
    summary = {
        "moments_count": len(moments),
        "settled_count": len(settled),
        "unsettled_count": len(unsettled),
        "realized_value": _sum_values(moments, "realized"),
        "opportunity_value": _sum_values(moments, "opportunity"),
        "total_value": _sum_values(moments),
        "full_house_value": _sum_moment_type(moments, "raise"),
        "low_price_gain_value": _sum_moment_type(moments, "cut"),
        "markers_count": len(markers),
        "active_markers_count": len(active_markers),
        "cancelled_markers_count": len(markers) - len(active_markers),
        "signals_count": len(signals),
        "overrides_count": len(overrides),
        "competitor_price_alerts_count": len(alerts),
        "competitor_price_alerts_high_count": alerts_summary["high_count"],
        "competitor_price_alerts_lower_count": alerts_summary["lower_count"],
        "value_pool_counts": {
            str(pool or "none"): sum(1 for row in moments if row.get("value_pool") == pool)
            for pool in sorted({row.get("value_pool") for row in moments}, key=lambda x: str(x))
        },
        "review_status_counts": {
            str(status or "none"): sum(1 for row in signals if row.get("review_status") == status)
            for status in sorted({row.get("review_status") for row in signals}, key=lambda x: str(x))
        },
    }
    day_keys = sorted({
        day for day in (
            [_as_date(row.get("arrival_date")) for row in moments]
            + [_as_date(row.get("arrival_date")) for row in markers]
            + [_as_date(row.get("target_date")) for row in signals]
            + [_as_date(row.get("target_date")) for row in overrides]
            + [_as_date(row.get("date")) for row in alerts]
        ) if day is not None
    })
    by_day = []
    for day in day_keys:
        day_moments = [row for row in moments if _as_date(row.get("arrival_date")) == day]
        day_markers = [row for row in markers if _as_date(row.get("arrival_date")) == day]
        day_signals = [row for row in signals if _as_date(row.get("target_date")) == day]
        day_overrides = [row for row in overrides if _as_date(row.get("target_date")) == day]
        day_alerts = [row for row in alerts if _as_date(row.get("date")) == day]
        day_active = [row for row in day_markers if str(row.get("status") or "").upper() == "ACTIVE"]
        by_day.append({
            "date": day.isoformat(),
            "moments_count": len(day_moments),
            "settled_count": sum(1 for row in day_moments if row.get("value_amount") is not None),
            "realized_value": _sum_values(day_moments, "realized"),
            "opportunity_value": _sum_values(day_moments, "opportunity"),
            "total_value": _sum_values(day_moments),
            "full_house_value": _sum_moment_type(day_moments, "raise"),
            "low_price_gain_value": _sum_moment_type(day_moments, "cut"),
            "markers_count": len(day_markers),
            "active_markers_count": len(day_active),
            "signals_count": len(day_signals),
            "overrides_count": len(day_overrides),
            "competitor_price_alerts_count": len(day_alerts),
            "competitor_price_alerts_high_count": sum(
                1 for row in day_alerts if row.get("comparison_type") == "high"),
            "competitor_price_alerts_lower_count": sum(
                1 for row in day_alerts if row.get("comparison_type") == "lower"),
        })
    ledger_summary = {
        "rows": len(ledger),
        "daily_value_sum": round(sum(float(row["daily_value"]) for row in ledger
                                     if row.get("daily_value") is not None), 2),
        "marker_ids": len({row.get("marker_id") for row in ledger}),
    }
    if unsettled:
        flags.append("moment_value_unset")
    if markers:
        flags.append("anchor_ota_priority")
    low_price_gain = _low_price_gain(signals, markers)
    if low_price_gain["signal_count"] or low_price_gain["marker_count"]:
        flags.append("price_band_forecast_unavailable")
    flags = list(dict.fromkeys(flags))
    if compact:
        compact_signals, omitted = _compact_signal_rows(signals)
        compact_note = ("compact 模式：signals 仅保留 signal_type 非空信号并截断 reasoning/evidence/"
                        "suggested_action/projection 等长文本")
        if omitted["omitted_none"]:
            compact_note += f"；已省略 {omitted['omitted_none']} 条 signal_type=none"
        if omitted["omitted_cap"]:
            compact_note += f"；按 target_date/capture_date 倒序仅保留最近 {COMPACT_SIGNAL_CAP} 条非空信号，另有 {omitted['omitted_cap']} 条省略"
        compact_note += "；完整数据请传 compact=false。"
        notes.append(compact_note)
        sorted_moments = sorted(moments, key=lambda row: str(row.get("arrival_date") or ""), reverse=True)
        if len(sorted_moments) > COMPACT_MOMENT_CAP:
            notes.append(f"compact 模式：moments 按 arrival_date 倒序仅保留最近 {COMPACT_MOMENT_CAP} 条（共 {len(sorted_moments)} 条，汇总见 summary/by_arrival_date）。")
        moments_out = _cap_rows(clean(sorted_moments), COMPACT_MOMENT_CAP)
        markers_out = _cap_rows(clean(markers), 30)
        signals_out = compact_signals
        overrides_out = _cap_rows(clean(overrides), 30)
        ledger_out = _cap_rows(clean(ledger), 20)
        alerts_out = _cap_rows(clean(alerts), 30)
        low_price_gain_out = _compact_low_price_gain(low_price_gain)
    else:
        moments_out = clean(moments)
        markers_out = clean(markers)
        signals_out = clean(signals)
        overrides_out = clean(overrides)
        ledger_out = clean(ledger)
        alerts_out = clean(alerts)
        low_price_gain_out = low_price_gain
    return RevenueMomentsResult(
        hotel_id=hotel_id, hotel_name=hotel["hotel_name"], start_date=start, end_date=end,
        arrival_date=single, summary=summary, by_arrival_date=by_day,
        moments=moments_out, markers=markers_out, signals=signals_out,
        overrides=overrides_out, ledger=ledger_out, ledger_summary=ledger_summary,
        competitor_price_alerts=alerts_out,
        competitor_price_alert_summary=clean(alerts_summary),
        low_price_gain=low_price_gain_out, lifecycle=LIFECYCLE, notes=notes,
        ontology_version=ontology.version,
        quality_flags=flags, quality_notes=[*ontology.flag_notes(flags), *notes],
    )
