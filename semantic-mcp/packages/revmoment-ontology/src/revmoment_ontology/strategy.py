"""AI 策略仪表盘：OTB、相似日实证、满房任务与满房概率推导。"""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import Field
from sqlalchemy import text
from sqlalchemy.engine import Engine

from .entities import require_hotel
from .ontology import Ontology
from .parsing import parse_date
from .queries import load_sql
from .results import Result
from .serialization import clean

LOCAL_ZONE = ZoneInfo("Asia/Shanghai")
SEGMENT_LABELS = ("线上散客", "线下散客", "团队")
FALLBACK_RULES = {
    "XMS": {"公开市场散客": ["TRA"], "线下散客": ["COR", "WHO", "TRO"], "团队": ["GOC", "LEI"]},
    "Cambridge": {"公开市场散客": ["Subtotal_Public"], "线下散客": ["Subtotal_Offline"], "团队": ["Group"]},
}


class StrategyDashboardResult(Result):
    hotel_id: int
    hotel_name: str
    stay_date: date
    anchor_date: date
    dba: int
    scopes: dict[str, list[str]]
    current_otb: dict[str, Any]
    capacity: dict[str, Any]
    price_policy: dict[str, Any] = Field(default_factory=dict)
    demand_signals: dict[str, Any] = Field(default_factory=dict)
    similar_days: dict[str, Any] | None = None
    model_forecast: dict[str, Any] | None = None
    empirical_forecast: dict[str, Any] | None = None
    fillup: dict[str, Any]
    derivation: dict[str, Any]
    assumptions: list[str] = Field(default_factory=list)


def supports_strategy(engine: Engine | None) -> bool:
    return engine is not None and engine.dialect.name == "postgresql"


def _connect(engine: Engine):
    if not supports_strategy(engine):
        raise ValueError("该策略仪表盘查询需要 PostgreSQL 业务库。")
    return engine.connect()


def _many(conn, name: str, params: dict) -> list[dict]:
    return [dict(row) for row in conn.execute(text(load_sql(name)), params).mappings().all()]


def _one(conn, name: str, params: dict) -> dict | None:
    row = conn.execute(text(load_sql(name)), params).mappings().first()
    return dict(row) if row else None


def _maybe_json(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return value
    return value


def _descendants(parent_of: dict[str, str | None], root: str) -> list[str]:
    out = [root]
    changed = True
    while changed:
        changed = False
        for code, parent in parent_of.items():
            if parent in out and code not in out:
                out.append(code)
                changed = True
    return out


def _rule_groups(conn, hotel_id: int) -> dict[str, list[str]]:
    adapter = _one(conn, "hotel_adapter_type", {"hotel_id": hotel_id})
    adapter_type = adapter.get("adapter_type") if adapter else None
    rule_key = adapter_type or "Cambridge"
    rows = _many(conn, "segment_rules", {"adapter_type": rule_key})
    if rows:
        mapping = {row["display_category"]: list(row["segment_codes"] or []) for row in rows}
    else:
        mapping = {k: list(v) for k, v in FALLBACK_RULES.get(rule_key, FALLBACK_RULES["Cambridge"]).items()}
    key_of = {"公开市场散客": "online", "线上散客": "online", "线下散客": "offline", "团队": "group"}
    groups = {"online": [], "offline": [], "group": []}
    for category, codes in mapping.items():
        key = key_of.get(category)
        if key:
            groups[key].extend(codes)
    return groups


def _segment_scopes(conn, hotel_id: int) -> dict[str, list[str]]:
    nodes = _many(conn, "segment_tree_nodes", {"hotel_id": hotel_id})
    parent_of = {row["segment_code"]: row["parent_code"] for row in nodes}
    rule = _rule_groups(conn, hotel_id)
    if nodes:
        online = _descendants(parent_of, "Subtotal_Public")
        offline = _descendants(parent_of, "Offline_FIT")
        group = _descendants(parent_of, "Group")
        assigned = set(online) | set(offline) | set(group)
        for target, extra in ((online, rule["online"]), (offline, rule["offline"]), (group, rule["group"])):
            for seg in extra:
                if seg not in assigned:
                    target.append(seg)
                    assigned.add(seg)
        other = [code for code in parent_of if code not in online and code not in offline
                 and code not in group and code not in {"_HOTEL_TOTAL_", "HSE"}
                 and code not in ("Subtotal_Public", "Offline_FIT", "Group")]
    elif rule["online"] or rule["offline"] or rule["group"]:
        online, offline, group, other = rule["online"], rule["offline"], rule["group"], []
    else:
        online = ["Subtotal_Public"]
        offline = ["COR", "WHO", "TRO", "Subtotal_Offline"]
        group = ["Group"]
        other = []
    present = {row["sub_market_name"] for row in _many(conn, "hotel_sub_markets", {"hotel_id": hotel_id})}

    def effective(codes: list[str]) -> list[str]:
        found = [code for code in codes if code in present]
        leaves = []
        for code in found:
            cur = parent_of.get(code)
            seen = set()
            has_descendant = False
            while cur and cur not in seen:
                if cur in found:
                    has_descendant = True
                    break
                seen.add(cur)
                cur = parent_of.get(cur)
            if not has_descendant:
                leaves.append(code)
        return leaves

    return {
        "online": effective(online),
        "offline": effective(offline),
        "group": effective(group),
        "other": effective(other),
    }


def _round_rooms(value: Any) -> int | None:
    if value is None:
        return None
    return int(Decimal(str(value)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _forecast(rows: list[dict], rooms_key: str) -> dict[str, Any] | None:
    if not rows:
        return None
    batches: dict[Any, dict[str, Any]] = {}
    for row in rows:
        cap = row["capture_date"]
        batches.setdefault(cap, {}).setdefault(row["sub_market_name"], row.get(rooms_key))
    total_caps = [cap for cap, values in batches.items() if values.get("_HOTEL_TOTAL_") is not None]
    seg_caps = [cap for cap, values in batches.items()
                if any(values.get(name) is not None for name in SEGMENT_LABELS)]
    total_cap = max(total_caps) if total_caps else None
    seg_cap = max(seg_caps) if seg_caps else None
    total_value = batches[total_cap].get("_HOTEL_TOTAL_") if total_cap is not None else None
    seg_values = batches.get(seg_cap, {}) if seg_cap is not None else {}
    online = seg_values.get("线上散客")
    offline = seg_values.get("线下散客")
    team = seg_values.get("团队")
    complete = all(value is not None for value in (online, offline, team))
    segment_sum = (float(sum(Decimal(str(value)) for value in (online, offline, team)))
                   if complete else None)
    total_rooms = float(total_value) if total_value is not None else None
    difference = (round(total_rooms - segment_sum, 4)
                  if total_rooms is not None and segment_sum is not None else None)
    return {
        "total_rooms": total_rooms,
        "total_display_rooms": _round_rooms(total_value),
        "total_capture_date": clean(total_cap),
        "segment_capture_date": clean(seg_cap),
        "online_rooms": float(online) if online is not None else None,
        "offline_rooms": float(offline) if offline is not None else None,
        "team_rooms": float(team) if team is not None else None,
        "segment_sum_rooms": segment_sum,
        "segment_sum_display_rooms": _round_rooms(segment_sum),
        "complete": complete,
        "total_minus_segment_sum": difference,
        "total_segment_consistent": (difference == 0) if difference is not None else None,
        "caliber": {
            "total": "全店总量口径（_HOTEL_TOTAL_ 行，对应日历页面主数）；批次见 total_capture_date",
            "segment_sum": "细分市场口径（线上散客+线下散客+团队三行之和）；批次见 segment_capture_date",
            "note": "全店总量与细分市场分别建模且可能来自不同批次，不能互相替代；满房概率/线上任务使用分市场预测，"
                    "预测入住率主口径使用所选预测的全店总量。",
        },
    }


def _similar_days(conn, ontology: Ontology, hotel_id: int, stay: date, anchor_date: date,
                  scopes: dict[str, list[str]], current_otb: float,
                  sellable: float) -> tuple[dict[str, Any] | None, int, dict[str, Any]]:
    total_market = ontology.sources.table("otb_hourly").hotel_total_market or "_HOTEL_TOTAL_"
    dba = max((stay - anchor_date).days, 0)
    if dba == 0:
        dba = 1
    online_segs = scopes.get("online") or ["__NONE__"]
    team_segs = scopes.get("group") or ["__NONE__"]
    base_half = sellable * 0.1
    rows: list[dict] = []
    widened = 0
    bands: list[float] = []
    for factor in (1, 2, 3):
        low = current_otb - base_half * factor
        high = current_otb + base_half * factor
        bands = [low, high]
        rows = _many(conn, "strategy_similar_days", {
            "hotel_id": hotel_id, "stay_date": stay, "anchor_date": anchor_date,
            "dba": dba, "total_market": total_market,
            "online_segs": online_segs, "team_segs": team_segs,
            "lo": low, "hi": high,
        })
        if len(rows) >= 2 or factor == 3:
            widened = factor - 1 if factor > 1 else 0
            break
    evidence = {"dba": dba, "band_low": round(bands[0], 2), "band_high": round(bands[1], 2),
                "widened": widened, "raw_row_count": len(rows)}
    samples = []
    for row in rows:
        d_otb = row.get("otb_d")
        final = row.get("otb_final")
        pickup = row.get("pickup")
        if d_otb is None or final is None or pickup is None:
            continue
        if abs(float(pickup)) < 1e-9 and abs(float(d_otb) - float(final)) < 1e-9:
            continue
        ota_d, ota_f = row.get("ota_d"), row.get("ota_final")
        team_d, team_f = row.get("team_d"), row.get("team_final")
        ota_pickup_raw, team_pickup_raw = row.get("ota_pickup"), row.get("team_pickup")
        ota_pickup = int(ota_pickup_raw) if ota_pickup_raw is not None else None
        team_pickup = int(team_pickup_raw) if team_pickup_raw is not None else None
        if ota_pickup is None:
            offline_pickup = None
        elif team_pickup is not None:
            offline_pickup = int(float(pickup) - float(ota_pickup_raw) - float(team_pickup_raw))
        else:
            offline_pickup = int(float(pickup) - float(ota_pickup_raw))
        samples.append({
            "target": str(row["target_date"])[:10],
            "dow": int(row["dow"]) if row.get("dow") is not None else None,
            "otb_at_dba": int(d_otb),
            "final_otb": int(final),
            "pickup": int(pickup),
            "ota_pickup": ota_pickup,
            "offline_pickup": offline_pickup,
            "team_pickup": team_pickup,
            "ota_at_dba": int(ota_d) if ota_d is not None else None,
            "ota_final": int(ota_f) if ota_f is not None else None,
            "team_at_dba": int(round(team_d)) if team_d is not None else None,
            "team_final": int(round(team_f)) if team_f is not None else None,
            "offline_at_dba": int(round(float(d_otb) - float(ota_d))) if ota_d is not None else None,
            "offline_final": int(round(float(final) - float(ota_f))) if ota_f is not None else None,
            "filled": float(final) >= sellable,
        })
    evidence["sample_count"] = len(samples)
    if len(samples) < 2:
        return None, dba, evidence
    pickups = sorted(s["pickup"] for s in samples)
    ota_picks = sorted(s["ota_pickup"] for s in samples if s["ota_pickup"] is not None)
    off_picks = sorted(s["offline_pickup"] for s in samples if s["offline_pickup"] is not None)
    team_picks = sorted(s["team_pickup"] for s in samples if s["team_pickup"] is not None)
    n, n_ota, n_team = len(pickups), len(ota_picks), len(team_picks)
    similar = {
        "samples": samples,
        "sample_count": n,
        "pickup_median": pickups[n // 2],
        "pickup_min": pickups[0],
        "pickup_max": pickups[-1],
        "pickup_mean": round(sum(pickups) / n, 1),
        "ota_pickup_median": ota_picks[n_ota // 2] if n_ota else None,
        "online_pickup_mean": round(sum(ota_picks) / n_ota, 1) if n_ota else None,
        "online_pickup_min": ota_picks[0] if n_ota else None,
        "online_pickup_max": ota_picks[-1] if n_ota else None,
        "ota_pickup_range": [ota_picks[0], ota_picks[-1]] if n_ota else None,
        "offline_pickup_median": off_picks[len(off_picks) // 2] if off_picks else None,
        "offline_pickup_range": [off_picks[0], off_picks[-1]] if off_picks else None,
        "team_pickup_median": team_picks[n_team // 2] if n_team else None,
        "team_pickup_mean": round(sum(team_picks) / n_team, 1) if n_team else None,
        "team_pickup_range": [team_picks[0], team_picks[-1]] if n_team else None,
        "sufficient": n >= 4,
        "widened": widened,
        "calendar_matched": False,
        "calendar_kind": None,
        "day_type": None,
        "day_type_matched": False,
        "stratified": False,
    }
    return similar, dba, {**evidence, "dba": dba}


def _online_task(sellable: float | None, offline: float | None, team: float | None,
                 current_online_otb: float | None) -> dict[str, Any] | None:
    if any(value is None for value in (sellable, offline, team, current_online_otb)):
        return None
    online_target = max(0, int(round(float(sellable) - float(offline) - float(team))))
    remaining = max(0, online_target - int(round(float(current_online_otb))))
    return {"online_target_rooms": online_target, "online_task_remaining": remaining}


def _probability(task: dict[str, Any] | None, online_mean: float | None) -> float | None:
    if task is None:
        return None
    if task["online_task_remaining"] == 0:
        return 1.0
    if online_mean is None:
        return None
    return max(0.0, min(1.0, float(online_mean) / float(task["online_task_remaining"])))


def query_strategy_dashboard(ontology: Ontology, engine: Engine, hotel_id: int, stay_date: str,
                             anchor_date: str | None = None) -> StrategyDashboardResult:
    hotel = require_hotel(engine, hotel_id)
    stay = parse_date("stay_date", stay_date)
    anchor = parse_date("anchor_date", anchor_date) if anchor_date else datetime.now(LOCAL_ZONE).date()
    if (stay - anchor).days < 0:
        raise ValueError("stay_date 不能早于 anchor_date。")
    assumptions = [
        "满房目标基数取 threshold_table.full_house_rooms（>0 时），否则 hotel_basic_config.total_rooms；可售量再扣最新 HSE 自用房且至少 1 间。",
        "相似日取同 DBA（T-0 回退 T-1，即 T+1 提前期）、全店 OTB 在可售量±10% 内的历史已发生抵达日；样本不足 2 个时逐级放宽到 ±20%/±30%。",
        "v1 相似日未复刻页面的节假日池分层、日型分层与加权扩展，也未附带 price_at_dba 当时价。",
        "模型预测取 prediction_output 最新批次，实证预测取 prediction_empirical_output 最新批次；实证齐全且总量与模型偏差不超过总房量 15pp 时优先实证，否则用模型。",
        "全店总量（_HOTEL_TOTAL_，对应日历页面主数）与线上/线下/团队三市场之和分别建模，可能来自不同批次或取整不完全一致；"
        "返回 total_minus_segment_sum 与 total_segment_consistent，两口径不可互相替代。",
        "满房概率与线上进单任务使用分市场预测（线上/线下/团队），预测入住率主口径使用所选预测的全店总量。",
        "实证概率口径统一使用可售量（与模型一致），而非页面旧批量分支的 total_rooms。",
        "酒店配置、分层名单、满房阈值均为当前快照，非历史版本。",
        "门店限价、线下抑制参数与繁忙日阈值仅作用价格边界或线下散客，与线上最终目标、满房线上散客进单目标数无关联，单独返回在 price_policy 中。",
        "需求强弱由进单节奏、需求预测数据（模型与实证）和竞争酒店公开市场价格变化共同推断，见 demand_signals。",
    ]
    flags = ["source_history_unverified", "heuristic_probability", "config_current_only"]
    with _connect(engine) as conn:
        scopes = _segment_scopes(conn, hotel_id)
        snapshot = _many(conn, "strategy_latest_snapshot", {
            "hotel_id": hotel_id, "stay_date": stay, "anchor_date": anchor,
        })
        hse_row = _one(conn, "strategy_hse_latest", {
            "hotel_id": hotel_id, "stay_date": stay, "anchor_date": anchor,
        })
        threshold = _one(conn, "strategy_limits", {"hotel_id": hotel_id})
        model_rows = _many(conn, "strategy_model_forecast", {
            "hotel_id": hotel_id, "stay_date": stay, "anchor_date": anchor,
        })
        empirical_rows = _many(conn, "strategy_empirical_forecast", {
            "hotel_id": hotel_id, "stay_date": stay, "anchor_date": anchor,
        })

    online_set = set(scopes["online"])
    offline_set = set(scopes["offline"])
    group_set = set(scopes["group"])
    total_market = ontology.sources.table("otb_hourly").hotel_total_market or "_HOTEL_TOTAL_"
    total_values, online_values, offline_values, group_values, other_values = [], [], [], [], []
    breakdown: dict[str, float] = {}
    latest_capture = None
    latest_capture_datetime = None
    for row in snapshot:
        name = row["sub_market_name"]
        value = row.get("otb")
        if value is None:
            continue
        number = float(value)
        breakdown[name] = breakdown.get(name, 0.0) + number
        if row.get("capture_date") is not None:
            latest_capture = row["capture_date"]
            latest_capture_datetime = row.get("capture_datetime") or latest_capture_datetime
        if name == total_market:
            total_values.append(number)
        elif name == "HSE":
            continue
        elif name in online_set:
            online_values.append(number)
        elif name in offline_set:
            offline_values.append(number)
        elif name in group_set:
            group_values.append(number)
        else:
            other_values.append(number)
    current_total = max(total_values) if total_values else None
    current_online = sum(online_values) if snapshot else None
    current_offline = sum(offline_values) if snapshot else None
    current_group = sum(group_values) if snapshot else None
    current_other = sum(other_values) if snapshot else None
    hse_otb = float(hse_row["otb"]) if hse_row and hse_row.get("otb") is not None else None
    total_rooms = int(hotel.get("total_rooms") or 0) or None
    threshold_rooms = threshold.get("full_house_rooms") if threshold else None
    full_house = int(threshold_rooms) if threshold_rooms and int(threshold_rooms) > 0 else total_rooms
    if full_house is None:
        sellable = None
    else:
        sellable = float(full_house)
        if hse_otb:
            sellable = max(1.0, sellable - hse_otb)
    current_otb = {
        "capture_date": clean(latest_capture),
        "capture_datetime": clean(latest_capture_datetime),
        "total_otb": current_total,
        "online_otb": current_online,
        "offline_otb": current_offline,
        "group_otb": current_group,
        "other_otb": current_other,
        "hse_otb": hse_otb,
        "breakdown": [{"sub_market_name": name, "otb": value} for name, value in sorted(breakdown.items())],
    }
    capacity = {
        "total_rooms": total_rooms,
        "full_house_target_rooms": full_house,
        "threshold_full_house_rooms": int(threshold_rooms) if threshold_rooms else None,
        "threshold_source": "threshold_table.full_house_rooms" if threshold_rooms and int(threshold_rooms) > 0 else "hotel_basic_config.total_rooms",
        "hse_otb": hse_otb,
        "sellable_rooms": sellable,
        "remaining_rooms": max(0.0, sellable - current_total) if (sellable is not None and current_total is not None) else None,
    }
    similar = None
    similar_evidence: dict[str, Any] = {}
    dba = 1
    if sellable is not None and current_total is not None:
        with _connect(engine) as conn:
            similar, dba, similar_evidence = _similar_days(
                conn, ontology, hotel_id, stay, anchor, scopes, current_total, sellable)
        if similar is None:
            flags.append("similar_day_samples_insufficient")
        elif not similar["sufficient"]:
            flags.append("similar_day_samples_insufficient")
    else:
        flags.append("similar_day_samples_insufficient")
    model_forecast = _forecast(model_rows, "rooms")
    empirical_forecast = _forecast(empirical_rows, "empirical_rooms")
    if model_forecast is None or not model_forecast["complete"]:
        flags.append("segment_forecast_missing")
    online_pickup_mean = similar.get("online_pickup_mean") if similar else None
    pickup_mean_total = similar.get("pickup_mean") if similar else None
    model_task = _online_task(
        sellable,
        model_forecast.get("offline_rooms") if model_forecast else None,
        model_forecast.get("team_rooms") if model_forecast else None,
        current_online,
    )
    empirical_task = _online_task(
        sellable,
        empirical_forecast.get("offline_rooms") if empirical_forecast else None,
        empirical_forecast.get("team_rooms") if empirical_forecast else None,
        current_online,
    )
    model_prob = _probability(model_task, online_pickup_mean)
    empirical_prob = _probability(empirical_task, online_pickup_mean)
    empirical_usable = bool(
        empirical_forecast and empirical_forecast.get("total_rooms") is not None
        and empirical_forecast.get("offline_rooms") is not None
        and empirical_forecast.get("team_rooms") is not None
    )
    gap_pp = None
    if (empirical_forecast and model_forecast and total_rooms
            and empirical_forecast.get("total_rooms") is not None
            and model_forecast.get("total_rooms") is not None):
        gap_pp = abs(empirical_forecast["total_rooms"] - model_forecast["total_rooms"]) / float(total_rooms)
    if empirical_usable and (gap_pp is None or gap_pp <= 0.15):
        selected_source = "empirical"
        selected_prob = empirical_prob
        selection_reason = "实证预测齐全且与模型总量偏差在总房量15pp内"
    elif model_forecast and model_forecast.get("complete"):
        selected_source = "model"
        selected_prob = model_prob
        selection_reason = "模型分市场预测齐全，作为主口径"
    elif empirical_usable:
        selected_source = "empirical"
        selected_prob = empirical_prob
        selection_reason = "仅实证预测齐全"
    else:
        selected_source = None
        selected_prob = None
        selection_reason = "模型与实证分市场预测均不齐全"
    if selected_prob is None and model_prob is not None:
        selected_source = selected_source or "model"
        selected_prob = model_prob
    elif selected_prob is None and empirical_prob is not None:
        selected_source = selected_source or "empirical"
        selected_prob = empirical_prob
    legacy_prob = None
    if (pickup_mean_total and capacity["remaining_rooms"]):
        legacy_prob = max(0.0, min(1.0, float(pickup_mean_total) / float(capacity["remaining_rooms"])))
    if selected_prob is None:
        flags.append("missing_parameter")
    fillup = {
        "probability": clean(selected_prob),
        "selected_source": selected_source,
        "selection_reason": selection_reason,
        "model_probability": clean(model_prob),
        "empirical_probability": clean(empirical_prob),
        "legacy_probability": clean(legacy_prob),
        "online_pickup_mean": online_pickup_mean,
        "pickup_mean_total": pickup_mean_total,
        "forecast_caliber": "segment_markets（线上散客+线下散客+团队），不使用全店总量替代",
        "formula": "probability=1 if online_task_remaining==0 else clamp(online_pickup_mean/online_task_remaining,0,1)",
        "note": "启发式参考概率：相似日实证线上进单均值 ÷ 满房目标扣除线下/团队预测与当前线上OTB后的线上任务；同时返回全部输入与推导，便于核对。",
    }
    derivation = {
        "anchor_date": anchor.isoformat(),
        "dba": dba,
        "similar_day_evidence": clean(similar_evidence),
        "online_target_formula": "max(0, round(sellable_rooms - offline_forecast - team_forecast))",
        "online_task_formula": "max(0, online_target_rooms - round(current_online_otb))",
        "model_online_task": model_task,
        "empirical_online_task": empirical_task,
        "empirical_vs_model_total_gap_pp": round(gap_pp, 4) if gap_pp is not None else None,
        "empirical_usable": empirical_usable,
        "legacy_formula": "clamp(pickup_mean_total / max(sellable_rooms - current_total_otb,0), 0, 1)",
    }
    price_policy = {
        "source_table": "public.threshold_table",
        "walkin_otb_tier": _maybe_json(threshold.get("walkin_otb_tier")) if threshold else None,
        "offline_suppress_params": _maybe_json(threshold.get("offline_suppress_params")) if threshold else None,
        "bar_lower_threshold": clean(threshold.get("bar_lower_threshold")) if threshold else None,
        "bar_upper_threshold": clean(threshold.get("bar_upper_threshold")) if threshold else None,
        "calendar_occ_busy_lower": clean(threshold.get("calendar_occ_busy_lower")) if threshold else None,
        "full_house_rooms": int(threshold_rooms) if threshold_rooms else None,
        "updated_at": clean(threshold.get("updated_at")) if threshold else None,
        "linked_to_online_target": False,
        "definition": "门店限价、线下抑制参数与繁忙日阈值仅作用价格边界或线下散客，与线上最终目标、满房线上散客进单目标数无关联。",
        "note": "当前登记配置，非历史版本；不参与线上任务与满房概率计算。",
    }
    demand_signals = {
        "inputs": [
            {
                "id": "pickup_pace",
                "source": "similar_days",
                "online_pickup_mean": online_pickup_mean,
                "pickup_mean_total": pickup_mean_total,
                "sample_count": similar.get("sample_count") if similar else 0,
            },
            {
                "id": "model_forecast_rooms",
                "source": "strategy_model_forecast",
                "value": model_forecast,
            },
            {
                "id": "empirical_forecast_rooms",
                "source": "strategy_empirical_forecast",
                "value": empirical_forecast,
            },
            {
                "id": "competitor_price_change",
                "source": "query_posted_prices.competitor_price_changes / competitor_price_alerts",
                "value": None,
                "note": "竞争酒店公开市场价格变化需调用 query_posted_prices 获取 competitor_price_changes（原始两批变化）"
                        "与 competitor_price_alerts（按门店阈值触发的涨价/降价告警）；本工具不重复查询竞对价。",
            },
        ],
        "definition": "需求强弱由进单节奏、需求预测数据和竞争酒店公开市场价格变化共同推断；门店限价与线下抑制配置不参与。",
    }
    flags = list(dict.fromkeys(flags))
    return StrategyDashboardResult(
        hotel_id=hotel_id, hotel_name=hotel["hotel_name"], stay_date=stay, anchor_date=anchor,
        dba=dba, scopes=scopes, current_otb=clean(current_otb), capacity=clean(capacity),
        price_policy=clean(price_policy), demand_signals=clean(demand_signals),
        similar_days=clean(similar), model_forecast=model_forecast,
        empirical_forecast=empirical_forecast, fillup=clean(fillup),
        derivation=clean(derivation), assumptions=assumptions,
        ontology_version=ontology.version, quality_flags=flags,
        quality_notes=ontology.flag_notes(flags),
    )
