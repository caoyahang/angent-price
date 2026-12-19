"""定价决策：触发条件、预测入住率、OTB、竞对价差、进单目标与定价经营结果。"""

from __future__ import annotations

from datetime import date
from typing import Any

from pydantic import Field
from sqlalchemy import text
from sqlalchemy.engine import Engine

from .ontology import Ontology
from .parsing import parse_date
from .posted_prices import query_posted_prices
from .queries import load_sql
from .results import Result
from .serialization import clean
from .strategy import query_strategy_dashboard


class PricingDecisionResult(Result):
    hotel_id: int
    hotel_name: str
    stay_date: date
    anchor_date: date
    decision_inputs: dict[str, Any]
    trigger_conditions: dict[str, Any]
    predicted_occupancy: dict[str, Any]
    otb: dict[str, Any]
    market_group_otb: dict[str, Any]
    competitor_price_gap: dict[str, Any]
    online_transient_target: dict[str, Any]
    pricing_operating_result: dict[str, Any]
    price_band_online_pickup_forecast: dict[str, Any]
    notes: list[str] = Field(default_factory=list)


def supports_pricing_decision(engine: Engine | None) -> bool:
    return engine is not None and engine.dialect.name == "postgresql"


def _connect(engine: Engine):
    if not supports_pricing_decision(engine):
        raise ValueError("该定价决策查询需要 PostgreSQL 业务库。")
    return engine.connect()


def _pick_forecast(strategy) -> tuple[str | None, dict[str, Any] | None]:
    forecasts = {"model": strategy.model_forecast, "empirical": strategy.empirical_forecast}
    selected = strategy.fillup.get("selected_source")
    forecast = forecasts.get(selected) if selected else None
    if forecast is not None and forecast.get("total_rooms") is not None:
        return selected, forecast
    for candidate in ("empirical", "model"):
        candidate_forecast = forecasts.get(candidate)
        if candidate_forecast and candidate_forecast.get("total_rooms") is not None:
            return candidate, candidate_forecast
    return None, None


def query_pricing_decision(ontology: Ontology, engine: Engine, hotel_id: int, stay_date: str,
                           anchor_date: str | None = None) -> PricingDecisionResult:
    stay = parse_date("stay_date", stay_date)
    anchor = parse_date("anchor_date", anchor_date) if anchor_date else None
    strategy = query_strategy_dashboard(ontology, engine, hotel_id, stay_date=stay.isoformat(),
                                        anchor_date=anchor.isoformat() if anchor else None)
    posted = query_posted_prices(ontology, engine, hotel_id, stay_date=stay.isoformat())

    source, forecast = _pick_forecast(strategy)
    forecast_total = forecast.get("total_rooms") if forecast else None
    sellable_rooms = strategy.capacity.get("sellable_rooms")
    occupancy_value = (round(float(forecast_total) / float(sellable_rooms), 4)
                       if forecast_total is not None and sellable_rooms and float(sellable_rooms) > 0
                       else None)
    predicted_occupancy = {
        "value": occupancy_value,
        "selected_source": source,
        "forecast_total_rooms": forecast_total,
        "forecast_total_capture_date": forecast.get("total_capture_date") if forecast else None,
        "forecast_segment_sum_rooms": forecast.get("segment_sum_rooms") if forecast else None,
        "forecast_caliber": "分子取所选预测的全店总量行（_HOTEL_TOTAL_，对应日历页面主数），不是细分市场三行之和；"
                            "细分市场之和见 forecast_segment_sum_rooms，二者分别建模可能不同。",
        "sellable_rooms": sellable_rooms,
        "formula": "预测入住售房数（模型或齐全实证预测）÷ 可售房间数",
        "missing_reason": None if occupancy_value is not None else "预测终值或可售房间数缺失，无法计算预测入住率",
        "note": "可售房间数=满房目标房量扣最新 HSE 自用/免房，最小为 1；用于定价决策的预测入住率输入，非实际入住率；门店限价与线下抑制配置不参与分母口径。",
    }

    current_otb = strategy.current_otb
    otb = clean(current_otb)
    market_group_otb = {
        "online_group": current_otb.get("online_otb"),
        "offline_group": current_otb.get("offline_otb"),
        "team_group": current_otb.get("group_otb"),
        "hse": current_otb.get("hse_otb"),
        "capture_date": current_otb.get("capture_date"),
        "capture_datetime": current_otb.get("capture_datetime"),
        "scopes": strategy.scopes,
        "definition": "细分市场组在手：按门店树线上散客 Subtotal_Public、线下散客 Offline_FIT、团队 Group 各组内末级市场代码去重加总。",
        "note": "细分市场组之间互斥，不能把组名当细分市场代码；门店限价/线下抑制配置不参与。",
    }

    own_price = posted.self_price.get("price") if posted.self_price else None
    bar_price = posted.bar_price.get("value") if posted.bar_price else None
    tier1_prices = [row["price"] for row in posted.competitors if row.get("tier") == "tier1"]
    tier2_prices = [row["price"] for row in posted.competitors if row.get("tier") == "tier2"]
    all_prices = [row["price"] for row in posted.competitors if row.get("price") is not None]
    high_min = min(tier1_prices) if tier1_prices else None
    low_max = max(tier2_prices) if tier2_prices else None
    comp_avg = round(sum(all_prices) / len(all_prices), 2) if all_prices else None
    gap_high = round(own_price - high_min, 2) if own_price is not None and high_min is not None else None
    gap_low = round(own_price - low_max, 2) if own_price is not None and low_max is not None else None
    competitor_price_gap = {
        "own_ota_price": own_price,
        "bar_price": bar_price,
        "high_tier_min_comparable_price": high_min,
        "low_tier_max_comparable_price": low_max,
        "competitor_avg_price": comp_avg,
        "high_tier_competitor_prices": sorted(round(p, 2) for p in tier1_prices),
        "low_tier_competitor_prices": sorted(round(p, 2) for p in tier2_prices),
        "unassigned_competitors": [row.get("compet_hotel_name") for row in posted.competitors
                                   if row.get("tier") == "unassigned"],
        "gap_vs_high_tier": gap_high,
        "gap_vs_low_tier": gap_low,
        "tier1_competitors": posted.tier1,
        "tier2_competitors": posted.tier2,
        "tier_source": posted.tier_source,
        "reference_band": {
            "low_reference": low_max,
            "high_reference": high_min,
            "competitor_avg_price": comp_avg,
            "is_hard_limit": False,
            "note": "高阶最低价 / 低阶最高价只是价格带参考锚，不是硬性锁死区间；定价可在护栏内突破或灵活试探。",
        },
        "flexibility": {
            "single_step_up_cap": round(own_price * 1.05, 2) if own_price is not None else None,
            "down_floor_formula": "max(低阶竞对最高价 × 90%, 标识基准价 × 85%)；两者都缺时 OTA 现行价 × 90%",
            "down_floor_from_tier": round(low_max * 0.9, 2) if low_max is not None else None,
            "allowed_flexible_actions": ["向下试探", "向上试探"],
            "note": "无标识等时刻可依据供需与相似日增量进单统计在护栏内向上/向下试探；突破价差带需写明依据。",
        },
        "definition": "本店 OTA 公开价 − 高阶竞对最低可比价 / 低阶竞对最高可比价；分层优先取 tiered_anchor_config 配置名单，缺失时按竞对价高于/低于本店公开价自动分层。",
        "note": "低阶竞对指公开报价低于本店公开价（基础房型最低公开价 BAR 价）的竞对；当前分层名单与配置非历史版本；分层价仅作参考锚，不是硬性边界。",
    }

    derivation = strategy.derivation
    selected = strategy.fillup.get("selected_source")
    task = None
    if selected == "empirical":
        task = derivation.get("empirical_online_task")
    elif selected == "model":
        task = derivation.get("model_online_task")
    if task is None:
        task = derivation.get("empirical_online_task") or derivation.get("model_online_task")
    online_transient_target = {
        "selected_source": selected,
        "online_target_rooms": task.get("online_target_rooms") if task else None,
        "online_task_remaining": task.get("online_task_remaining") if task else None,
        "model_online_task": derivation.get("model_online_task"),
        "empirical_online_task": derivation.get("empirical_online_task"),
        "formula": "满房线上散客进单目标 = max(0, round(sellable_rooms - offline_forecast - team_forecast))；"
                   "剩余任务 = max(0, target - round(current_online_otb))",
        "note": "门店限价、线下抑制配置与繁忙日阈值不参与本目标计算。",
    }

    online_segs = strategy.scopes.get("online") or ["__NONE__"]
    with _connect(engine) as conn:
        pickup_rows = [dict(row) for row in conn.execute(text(load_sql("pricing_online_pickup")), {
            "hotel_id": hotel_id, "stay_date": stay,
            "online_segs": online_segs, "anchor_date": strategy.anchor_date,
        }).mappings().all()]
    latest = pickup_rows[0] if pickup_rows else None
    previous = pickup_rows[1] if len(pickup_rows) > 1 else None
    latest_otb = float(latest["online_otb"]) if latest and latest.get("online_otb") is not None else None
    previous_otb = float(previous["online_otb"]) if previous and previous.get("online_otb") is not None else None
    pickup = round(latest_otb - previous_otb, 2) if latest_otb is not None and previous_otb is not None else None
    pricing_operating_result = {
        "definition": "定价经营结果 = 观测日 OTA 价格 + 线上散客进单数；是实际观测结果，不是未来预测。",
        "ota_price": own_price,
        "ota_price_platform": posted.self_platform,
        "ota_price_capture_date": posted.self_price.get("capture_date") if posted.self_price else None,
        "ota_price_execution_verified": False,
        "online_transient_pickup": pickup,
        "latest_capture_date": clean(latest.get("capture_date")) if latest else None,
        "previous_capture_date": clean(previous.get("capture_date")) if previous else None,
        "latest_online_otb": latest_otb,
        "previous_online_otb": previous_otb,
        "note": "OTA 价格为公开挂牌/观测价，不能单独证明实际执行生效；线上散客进单数取同一抵达日最近两个采集批次的线上市场在手差额，"
                "缺上一批次时留空不推断。",
    }

    price_band_online_pickup_forecast = {
        "value": None,
        "available": False,
        "definition": "按定价所选价格带预测的线上散客进单量；不是全店终值预测。",
        "missing_reason": "price_band_forecast_unavailable",
        "similar_day_online_pickup_mean_reference": strategy.fillup.get("online_pickup_mean"),
        "note": "留存表未直接保存按定价价格带预测的线上散客进单量，需定价模型按价格带计算；不以相似日全店进单均值替代。",
    }

    trigger_conditions = clean(strategy.price_policy)
    decision_inputs = {
        "definition": "定价决策输入：触发条件 + 预测入住率 + 在手订单数(OTB) + 细分市场组在手订单数 + 竞对价格差 + 满房线上散客进单目标数。",
        "items": [
            {"id": "trigger_conditions", "field": "trigger_conditions"},
            {"id": "predicted_occupancy_rate", "field": "predicted_occupancy"},
            {"id": "otb", "field": "otb"},
            {"id": "market_group_otb", "field": "market_group_otb"},
            {"id": "competitor_price_gap", "field": "competitor_price_gap"},
            {"id": "full_house_online_transient_target_rooms", "field": "online_transient_target"},
        ],
        "note": "门店限价、线下抑制参数与繁忙日阈值只作用价格边界或线下散客，与线上最终目标和满房任务无关联。",
    }

    flags = ["source_history_unverified", "config_current_only", "execution_unverified",
             "price_band_forecast_unavailable"]
    for flag in posted.quality_flags:
        if flag in {"bar_source_unverified", "platform_price_missing", "listing_closed", "listing_stale"}:
            flags.append(flag)
    if occupancy_value is None:
        flags.append("missing_parameter")
    flags = list(dict.fromkeys(flags))
    notes = [
        "触发条件取当前门店配置 threshold_table，非历史版本；门店限价/线下抑制配置与线上最终目标无关联。",
        "竞对价差按本店 OTA 公开价与高阶最低/低阶最高划分组价差；低阶竞对定义为报价低于本店 BAR 价；高阶最低价/低阶最高价仅是参考锚，不是硬性锁死区间，可在护栏内突破或试探。",
        "定价经营结果为观测结果（OTA 价格 + 线上散客进单数），OTA 价格未证明实际生效，带 execution_unverified。",
        "价格带线上散客进单量预测未在留存表直接提供，留空并标注 price_band_forecast_unavailable。",
    ]
    if "bar_source_unverified" in posted.quality_flags:
        notes.append("BAR 价仅能取全店/酒店级最低公开价，未逐房型识别基础房型，带 bar_source_unverified。")
    return PricingDecisionResult(
        hotel_id=hotel_id, hotel_name=strategy.hotel_name, stay_date=stay,
        anchor_date=strategy.anchor_date, decision_inputs=decision_inputs,
        trigger_conditions=trigger_conditions, predicted_occupancy=predicted_occupancy,
        otb=otb, market_group_otb=market_group_otb, competitor_price_gap=competitor_price_gap,
        online_transient_target=online_transient_target,
        pricing_operating_result=pricing_operating_result,
        price_band_online_pickup_forecast=price_band_online_pickup_forecast,
        notes=notes, ontology_version=ontology.version, quality_flags=flags,
        quality_notes=[*ontology.flag_notes(flags), *notes],
    )
