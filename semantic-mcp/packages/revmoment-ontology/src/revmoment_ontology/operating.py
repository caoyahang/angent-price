"""静态经营实际、页面同口径月度概览与去年同期查询。"""

from __future__ import annotations

import calendar
import math
import re
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.engine import Engine

from .entities import require_hotel
from .ontology import Ontology
from .parsing import parse_date
from .queries import load_sql
from .results import Result
from .serialization import clean


class OperatingActualsResult(Result):
    hotel_id: int
    hotel_name: str
    start_date: date
    end_date: date
    source: str
    rows: list[dict[str, Any]] = Field(default_factory=list)


class MonthlyOverviewResult(Result):
    hotel_id: int
    hotel_name: str
    month: str
    is_current_month: bool
    actual_end_date: date
    days_in_month: int
    total_rooms: int | None
    overview: dict[str, Any]
    evidence: list[dict[str, Any]] = Field(default_factory=list)


class LastYearResult(Result):
    hotel_id: int
    hotel_name: str
    target_date: date | None = None
    aligned_date: date | None = None
    match_method: str | None = None
    match_source: str | None = None
    actual: dict[str, Any] | None = None
    rows: list[dict[str, Any]] = Field(default_factory=list)


def supports_operating(engine: Engine | None) -> bool:
    return engine is not None and engine.dialect.name == "postgresql"


def _safe_sum(values) -> float:
    return sum(float(v) for v in values if v is not None and not (isinstance(v, float) and math.isnan(v)))


def _safe_avg(values) -> float:
    valid = [float(v) for v in values if v is not None and not (isinstance(v, float) and math.isnan(v))]
    return sum(valid) / len(valid) if valid else 0.0


def _parse_month(month: str) -> tuple[int, int]:
    if not isinstance(month, str) or not re.fullmatch(r"\d{4}-\d{2}", month):
        raise ValueError(f"month 应为 YYYY-MM，例如 2026-12；收到 {month}")
    year, month_num = map(int, month.split("-"))
    if not 1 <= month_num <= 12:
        raise ValueError(f"month 月份应在 01-12；收到 {month}")
    return year, month_num


def _month_bounds(year: int, month_num: int) -> tuple[date, date, int]:
    days = calendar.monthrange(year, month_num)[1]
    return date(year, month_num, 1), date(year, month_num, days), days


def _total_market(ontology: Ontology) -> str:
    return ontology.sources.table("otb_hourly").hotel_total_market or "_HOTEL_TOTAL_"


def _connect(engine: Engine):
    if not supports_operating(engine):
        raise ValueError("该经营查询需要 PostgreSQL 业务库。")
    return engine.connect()


def _query(conn, name: str, params: dict) -> list[dict]:
    return [dict(row) for row in conn.execute(text(load_sql(name)), params).mappings().all()]


def _missing_fields(row: dict) -> list[str]:
    keys = ("room_occupied", "occ", "adr", "revpar", "room_revenue")
    return [key for key in keys if row.get(key) is None]


def query_operating_actuals(ontology: Ontology, engine: Engine, hotel_id: int,
                            start_date: str, end_date: str) -> OperatingActualsResult:
    hotel = require_hotel(engine, hotel_id)
    start = parse_date("start_date", start_date)
    end = parse_date("end_date", end_date)
    if end < start:
        raise ValueError("end_date 不能早于 start_date。")
    if (end - start).days > 1000:
        raise ValueError("查询区间过长，请缩小到 1000 天以内。")
    flags = ["source_history_unverified"]
    with _connect(engine) as conn:
        rows = _query(conn, "operating_actuals", {
            "hotel_id": hotel_id, "total_market": _total_market(ontology),
            "start_date": start, "end_date": end,
        })
    rows = [clean(row) for row in rows]
    for row in rows:
        missing = _missing_fields(row)
        if missing:
            row["missing_fields"] = missing
    if not rows:
        flags.append("static_data_missing")
    elif any(row.get("missing_fields") for row in rows):
        flags.append("operating_field_missing")
    return OperatingActualsResult(
        hotel_id=hotel_id, hotel_name=hotel["hotel_name"], start_date=start, end_date=end,
        source="public.static_data", rows=rows, ontology_version=ontology.version,
        quality_flags=list(dict.fromkeys(flags)), quality_notes=ontology.flag_notes(list(dict.fromkeys(flags))),
    )


def _aligned_last_year(conn, target: date) -> tuple[date, str, str]:
    row = conn.execute(text(load_sql("last_year_mapping")), {"target_date": target}).mappings().first()
    if row and row["matched_date"]:
        return row["matched_date"], row.get("match_method") or "historical_date_matching", "historical_date_matching"
    iso_year, iso_week, iso_weekday = target.isocalendar()
    try:
        aligned = date.fromisocalendar(iso_year - 1, iso_week, iso_weekday)
    except ValueError:
        aligned = date.fromisocalendar(iso_year - 1, 52, iso_weekday)
    return aligned, "ISO同周同星期回退", "iso_week_fallback"


def _monthly_stats(conn, total_market: str, hotel_id: int, year: int, month_num: int,
                   total_rooms: int, today: date, end_date: date | None = None) -> tuple[dict, dict]:
    month_start, month_end, days = _month_bounds(year, month_num)
    stats_end = end_date or month_end
    sd = _query(conn, "monthly_static", {
        "hotel_id": hotel_id, "total_market": total_market,
        "month_start": month_start, "month_end": stats_end,
    })
    budget = _query(conn, "monthly_budget", {
        "hotel_id": hotel_id, "month_start": month_start, "month_end": month_end,
    })
    predictions = _query(conn, "monthly_predictions", {
        "hotel_id": hotel_id, "total_market": total_market, "today": today,
        "month_start": month_start, "month_end": month_end,
    })
    mon_room_revenue = _safe_sum([p["room_revenue"] for p in sd])
    mon_avg_occ = _safe_avg([p["occ"] for p in sd])
    mon_avg_adr = _safe_avg([p["adr"] for p in sd])
    mon_revpar = _safe_avg([p["revpar"] for p in sd])
    mon_budget_revenue = _safe_sum([p["predict_budget_revenue"] for p in budget])
    mon_budget_occ = _safe_avg([p["predict_budget_occ"] for p in budget])
    mon_budget_adr = _safe_avg([p["predict_budget_adr"] for p in budget])
    mon_budget_revpar = _safe_avg([p["predict_budget_revpar"] for p in budget])
    past_sd = [p for p in sd if p["date"] < today]
    future_pred = [p for p in predictions if p["target_date"] >= today]
    actual_revenue = _safe_sum([p["room_revenue"] for p in past_sd])
    future_revenue = _safe_sum([p["predicted_room_revenue"] for p in future_pred])
    predicted_revenue = actual_revenue + future_revenue

    def nights(rows, occ_key, rooms_key):
        total = 0.0
        for p in rows:
            rooms = p.get(rooms_key)
            if rooms is None:
                occ = p.get(occ_key)
                rooms = float(occ) * total_rooms if (occ is not None and total_rooms) else 0
            total += float(rooms or 0)
        return total

    total_pred_nights = nights(past_sd, "occ", "room_occupied") + nights(future_pred, "predicted_OCC", "predicted_room_occupied")
    capacity = days * total_rooms if total_rooms else 0
    predicted_occ = total_pred_nights / capacity if capacity else 0
    predicted_adr = predicted_revenue / total_pred_nights if total_pred_nights else 0
    predicted_revpar = predicted_revenue / capacity if capacity else 0
    actual_orders = _safe_sum([p["room_occupied"] for p in sd if p["room_occupied"] is not None])
    dynamic = _query(conn, "monthly_dynamic_latest", {
        "hotel_id": hotel_id, "total_market": total_market,
        "month_start": month_start, "month_end": stats_end, "cutoff": None,
    })
    on_hand_orders = _safe_sum([p["otb"] for p in dynamic if p["otb"] is not None])
    data = {
        "mon_room_revenue": round(float(mon_room_revenue), 2),
        "mon_avg_OCC": round(float(mon_avg_occ), 4),
        "mon_avg_ADR": round(float(mon_avg_adr)),
        "mon_RevPAR": round(float(mon_revpar)),
        "mon_budget_room_revenue": round(float(mon_budget_revenue), 2),
        "mon_budget_avg_OCC": round(float(mon_budget_occ), 4),
        "mon_budget_avg_ADR": round(float(mon_budget_adr)),
        "mon_budget_RevPAR": round(float(mon_budget_revpar)),
        "mon_predicted_room_revenue": round(float(predicted_revenue), 2),
        "mon_predicted_avg_OCC": round(float(predicted_occ), 4),
        "mon_predicted_avg_ADR": round(float(predicted_adr)),
        "mon_predicted_RevPAR": round(float(predicted_revpar)),
        "mon_actual_orders": int(actual_orders),
        "mon_on_hand_orders": int(on_hand_orders),
    }
    evidence = {
        "static_rows": len(sd), "static_sum_rule": "sum all static_data rows from month start to end date",
        "budget_rows": len(budget), "forecast_rows": len(predictions),
        "prediction_rule": "past actual static room_revenue + today/future latest prediction_output",
        "budget_rule": "predict_budget_data full month",
    }
    return data, evidence


def _comp_by_date(conn, hotel_id: int, month_start: date, month_end: date) -> dict[date, float]:
    rows = _query(conn, "monthly_comp_house_use", {
        "hotel_id": hotel_id, "month_start": month_start,
        "month_end_exclusive": month_end + timedelta(days=1),
    })
    result = {}
    for row in rows:
        day = row["day"]
        result[day if isinstance(day, date) else date.fromisoformat(str(day)[:10])] = float(row["comp_rooms"] or 0)
    return result


def _mixed_otb(conn, total_market: str, hotel_id: int, year: int, month_num: int,
               total_rooms: int, split_date: date) -> dict:
    month_start, month_end, days = _month_bounds(year, month_num)
    split = min(split_date, month_end)
    static_rows = _query(conn, "monthly_static", {
        "hotel_id": hotel_id, "total_market": total_market,
        "month_start": month_start, "month_end": month_end,
    })
    latest_static: dict[date, dict] = {}
    for row in static_rows:  # ordered date asc, id asc; keep latest id per date
        latest_static[row["date"]] = row
    dynamic_rows = []
    if split < month_end:
        dynamic_rows = _query(conn, "monthly_dynamic_latest", {
            "hotel_id": hotel_id, "total_market": total_market,
            "month_start": month_start, "month_end": month_end, "cutoff": split,
        })
    latest_dynamic = {row["target_date"]: row for row in dynamic_rows if row["target_date"] > split}
    comp = _comp_by_date(conn, hotel_id, month_start, month_end)
    revenues, occs, adrs, revpars, nights_list = [], [], [], [], []
    day = month_start
    while day <= month_end:
        comp_rooms = comp.get(day, 0.0)
        if day <= split:
            row = latest_static.get(day)
            if row:
                nights = max(0.0, float(row["room_occupied"] or 0) - comp_rooms)
                revenue = float(row["room_revenue"] or 0)
                revenues.append(revenue)
                nights_list.append(nights)
                occs.append(nights / float(total_rooms) if total_rooms else 0.0)
                adrs.append(revenue / nights if nights > 0 else 0.0)
                revpars.append(revenue / float(total_rooms) if total_rooms else 0.0)
        else:
            row = latest_dynamic.get(day)
            if row:
                nights = max(0.0, float(row["otb"] or 0) - comp_rooms)
                revenue = float(row["reserved_room_revenue"] or 0) + float(row["block_room_revenue"] or 0)
                revenues.append(revenue)
                nights_list.append(nights)
                occs.append(nights / float(total_rooms) if total_rooms else 0.0)
                adr = (float(row["reserved_adr"]) if row.get("reserved_adr") is not None
                       else (revenue / nights if nights > 0 else 0.0))
                revpar = (float(row["reserved_revpar"]) if row.get("reserved_revpar") is not None
                          else (revenue / float(total_rooms) if total_rooms else 0.0))
                adrs.append(adr)
                revpars.append(revpar)
        day += timedelta(days=1)
    total_nights = _safe_sum(nights_list)
    total_revenue = _safe_sum(revenues)
    capacity = float(total_rooms) * days if total_rooms else 0.0
    return {
        "mon_otb_room_revenue": round(float(total_revenue), 2),
        "mon_otb_avg_OCC": round(float(total_nights / capacity) if capacity else 0.0, 4),
        "mon_otb_avg_ADR": round(float(total_revenue / total_nights) if total_nights else 0.0),
        "mon_otb_RevPAR": round(float(total_revenue / capacity)) if capacity else 0,
        "mon_otb_room_nights": int(total_nights),
    }


def _monthly_otb(conn, total_market: str, hotel_id: int, year: int, month_num: int, total_rooms: int) -> dict:
    month_start, month_end, days = _month_bounds(year, month_num)
    rows = _query(conn, "monthly_dynamic_latest", {
        "hotel_id": hotel_id, "total_market": total_market,
        "month_start": month_start, "month_end": month_end, "cutoff": None,
    })
    revenue = _safe_sum([
        float(x["reserved_room_revenue"] or 0) + float(x["block_room_revenue"] or 0)
        for x in rows if x["reserved_room_revenue"] is not None or x["block_room_revenue"] is not None
    ])
    comp = _comp_by_date(conn, hotel_id, month_start, month_end)
    nights = _safe_sum([
        max(0.0, float(x["otb"] or 0) - float(comp.get(x["target_date"], 0) or 0))
        for x in rows
    ])
    capacity = float(total_rooms) * days if total_rooms else 0.0
    return {
        "mon_otb_room_revenue": round(float(revenue), 2),
        "mon_otb_avg_OCC": round(float(nights / capacity) if capacity else 0.0, 4),
        "mon_otb_avg_ADR": round(float(revenue / nights) if nights else 0.0),
        "mon_otb_RevPAR": round(float(revenue / capacity)) if capacity else 0,
        "mon_otb_room_nights": int(nights),
    }


def query_monthly_overview(ontology: Ontology, engine: Engine, hotel_id: int, month: str) -> MonthlyOverviewResult:
    hotel = require_hotel(engine, hotel_id)
    year, month_num = _parse_month(month)
    total_rooms = int(hotel.get("total_rooms") or 0)
    total_market = _total_market(ontology)
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    is_current = today.year == year and today.month == month_num
    month_start, month_end, days = _month_bounds(year, month_num)
    flags = ["source_history_unverified"]
    evidence: list[dict[str, Any]] = []
    with _connect(engine) as conn:
        if is_current:
            row = conn.execute(text("""
                SELECT MAX(date) AS max_date FROM public.static_data
                WHERE hotel_id = :hotel_id AND sub_market_name = :total_market
                  AND date >= :month_start AND date < :next_month_start AND date <= :today
            """), {"hotel_id": hotel_id, "total_market": total_market, "month_start": month_start,
                   "next_month_start": month_end + timedelta(days=1), "today": today}).mappings().first()
            actual_end = row["max_date"] if row and row["max_date"] else today
            if actual_end > month_end:
                actual_end = month_end
            current_data, ev1 = _monthly_stats(conn, total_market, hotel_id, year, month_num,
                                               total_rooms, today, end_date=actual_end)
            current_otb = _mixed_otb(conn, total_market, hotel_id, year, month_num, total_rooms, actual_end)
            ly_year = year - 1
            ly_data, ev2 = _monthly_stats(conn, total_market, hotel_id, ly_year, month_num, total_rooms, today)
            aligned, match_method, _ = _aligned_last_year(conn, actual_end)
            ly_start, ly_end, _ = _month_bounds(ly_year, month_num)
            ly_sd = _query(conn, "monthly_static", {
                "hotel_id": hotel_id, "total_market": total_market,
                "month_start": ly_start, "month_end": aligned,
            })
            ly_data["mon_actual_orders"] = int(_safe_sum([p["room_occupied"] for p in ly_sd if p["room_occupied"] is not None]))
            ly_dyn = _query(conn, "monthly_dynamic_latest", {
                "hotel_id": hotel_id, "total_market": total_market,
                "month_start": ly_start, "month_end": aligned, "cutoff": None,
            })
            ly_data["mon_on_hand_orders"] = int(_safe_sum([p["otb"] for p in ly_dyn if p["otb"] is not None]))
            ly_otb = _mixed_otb(conn, total_market, hotel_id, ly_year, month_num, total_rooms, aligned)
            evidence.extend([
                {"section": "current", **ev1, "actual_end_date": actual_end.isoformat()},
                {"section": "last_year", **ev2, "aligned_date": aligned.isoformat(), "match_method": match_method,
                 "aligned_rule": "actual_end_date last year via historical_date_matching/ISO"},
            ])
        else:
            current_data, ev1 = _monthly_stats(conn, total_market, hotel_id, year, month_num, total_rooms, today)
            ly_year = year - 1
            ly_data, ev2 = _monthly_stats(conn, total_market, hotel_id, ly_year, month_num, total_rooms, today)
            current_otb = _monthly_otb(conn, total_market, hotel_id, year, month_num, total_rooms)
            ly_otb = _monthly_otb(conn, total_market, hotel_id, ly_year, month_num, total_rooms)
            aligned = None
            actual_end = month_end
            evidence.extend([{"section": "current", **ev1}, {"section": "last_year", **ev2}])
        if year == 1:
            prev_month = None
        elif month_num > 1:
            prev_month = f"{year}-{month_num - 1:02d}"
        else:
            prev_month = f"{year - 1}-12"
        py, pm = _parse_month(prev_month)
        last_month_data, _ = _monthly_stats(conn, total_market, hotel_id, py, pm, total_rooms, today)
        ly_start, ly_end, _ = _month_bounds(year - 1, month_num)
        has_ly = conn.execute(text(load_sql("last_year_dynamic_exists")), {
            "hotel_id": hotel_id, "month_start": ly_start, "month_end": ly_end,
        }).first() is not None
        budget_rows = ev1.get("budget_rows", 0)
        if budget_rows == 0:
            flags.append("monthly_budget_missing")
        if is_current and actual_end < month_end:
            flags.append("monthly_partial_history")
        if ev1.get("static_rows", 0) == 0:
            flags.append("static_data_missing")
    def ratio(numerator, denominator):
        return round(float(numerator) / float(denominator), 2) if denominator else 0
    overview = {
        "current": {
            "mon_room_revenue": current_data["mon_room_revenue"],
            "mon_avg_OCC": current_data["mon_avg_OCC"],
            "mon_avg_ADR": current_data["mon_avg_ADR"],
            "mon_RevPAR": current_data["mon_RevPAR"],
            "real_last_radio": ratio(current_data["mon_room_revenue"], ly_data["mon_room_revenue"]),
            "real_budget_radio": ratio(current_data["mon_room_revenue"], current_data["mon_budget_room_revenue"]),
            "mon_actual_orders": current_data["mon_actual_orders"],
            "mon_on_hand_orders": current_data["mon_on_hand_orders"],
        },
        "current_budget": {
            "mon_budget_room_revenue": current_data["mon_budget_room_revenue"],
            "mon_budget_avg_OCC": current_data["mon_budget_avg_OCC"],
            "mon_budget_avg_ADR": current_data["mon_budget_avg_ADR"],
            "mon_budget_RevPAR": current_data["mon_budget_RevPAR"],
        },
        "current_forecast": {
            "mon_predicted_room_revenue": current_data["mon_predicted_room_revenue"],
            "mon_predicted_avg_OCC": current_data["mon_predicted_avg_OCC"],
            "mon_predicted_avg_ADR": current_data["mon_predicted_avg_ADR"],
            "mon_predicted_RevPAR": current_data["mon_predicted_RevPAR"],
        },
        "current_month_otb": {
            "mon_otb_room_revenue": current_otb["mon_otb_room_revenue"],
            "mon_otb_avg_OCC": current_otb["mon_otb_avg_OCC"],
            "mon_otb_avg_ADR": current_otb["mon_otb_avg_ADR"],
            "mon_otb_RevPAR": current_otb["mon_otb_RevPAR"],
            "mon_otb_room_nights": current_otb["mon_otb_room_nights"],
            "otb_budget_radio": ratio(current_otb["mon_otb_room_revenue"], current_data["mon_budget_room_revenue"]),
            "otb_last_radio": (ratio(current_otb["mon_otb_room_revenue"], ly_otb["mon_otb_room_revenue"])
                               if has_ly else None),
        },
        "last_month": {
            "last_mon_room_revenue": last_month_data["mon_room_revenue"],
            "last_mon_avg_OCC": last_month_data["mon_avg_OCC"],
            "last_mon_avg_ADR": last_month_data["mon_avg_ADR"],
            "last_mon_RevPAR": last_month_data["mon_RevPAR"],
        },
        "last_year_same_month": {
            "last_year_same_room_revenue": ly_data["mon_room_revenue"],
            "last_year_same_avg_OCC": ly_data["mon_avg_OCC"],
            "last_year_same_avg_ADR": ly_data["mon_avg_ADR"],
            "last_year_same_RevPAR": ly_data["mon_RevPAR"],
            "last_year_same_actual_orders": ly_data["mon_actual_orders"],
            "last_year_same_on_hand_orders": ly_data["mon_on_hand_orders"],
        },
        "last_year_same_month_otb": ({
            "last_year_same_month_otb_room_revenue": ly_otb["mon_otb_room_revenue"],
            "last_year_same_month_otb_avg_OCC": ly_otb["mon_otb_avg_OCC"],
            "last_year_same_month_otb_avg_ADR": ly_otb["mon_otb_avg_ADR"],
            "last_year_same_month_otb_RevPAR": ly_otb["mon_otb_RevPAR"],
            "last_year_same_month_otb_room_nights": ly_otb["mon_otb_room_nights"],
        } if has_ly else None),
        "has_last_year_data": has_ly,
        "last_year_aligned_date": aligned.isoformat() if aligned else None,
    }
    if is_current and aligned and not ly_sd:
        flags.append("last_year_data_missing")
    flags = list(dict.fromkeys(flags))
    return MonthlyOverviewResult(
        hotel_id=hotel_id, hotel_name=hotel["hotel_name"], month=month,
        is_current_month=is_current, actual_end_date=actual_end, days_in_month=days,
        total_rooms=total_rooms, overview=clean(overview), evidence=evidence,
        ontology_version=ontology.version, quality_flags=flags, quality_notes=ontology.flag_notes(flags),
    )


def _actual_dict(row: dict | None) -> dict[str, Any] | None:
    if not row:
        return None
    return {key: clean(row.get(key)) for key in (
        "room_occupied", "occ", "adr", "revpar", "room_revenue",
        "meal_revenue", "total_revenue", "available_rooms", "bad_rooms",
    )}


def query_last_year_same_period(ontology: Ontology, engine: Engine, hotel_id: int,
                                target_date: str | None = None, start_date: str | None = None,
                                end_date: str | None = None) -> LastYearResult:
    hotel = require_hotel(engine, hotel_id)
    if target_date:
        start = end = parse_date("target_date", target_date)
    else:
        if not start_date:
            raise ValueError("请提供 target_date 或 start_date/end_date。")
        start = parse_date("start_date", start_date)
        end = parse_date("end_date", end_date) if end_date else start
    if end < start:
        raise ValueError("end_date 不能早于 start_date。")
    if (end - start).days > 366:
        raise ValueError("去年同期查询区间请控制在 366 天以内。")
    total_market = _total_market(ontology)
    days = [start + timedelta(days=offset) for offset in range((end - start).days + 1)]
    flags = ["source_history_unverified"]
    with _connect(engine) as conn:
        aligned_pairs = []
        for day in days:
            aligned, method, source = _aligned_last_year(conn, day)
            aligned_pairs.append((day, aligned, method, source))
            if source == "iso_week_fallback":
                flags.append("last_year_mapping_missing")
        min_aligned = min(p[1] for p in aligned_pairs)
        max_aligned = max(p[1] for p in aligned_pairs)
        actual_rows = _query(conn, "operating_actuals", {
            "hotel_id": hotel_id, "total_market": total_market,
            "start_date": min_aligned, "end_date": max_aligned,
        })
        by_date = {row["date"]: row for row in actual_rows}
    rows = []
    for day, aligned, method, source in aligned_pairs:
        row = by_date.get(aligned)
        actual = _actual_dict(row)
        if actual is None:
            flags.append("last_year_data_missing")
        elif any(v is None for v in (actual.get("room_revenue"), actual.get("adr"), actual.get("occ"))):
            flags.append("operating_field_missing")
        rows.append({
            "target_date": day.isoformat(), "aligned_date": aligned.isoformat(),
            "match_method": method, "match_source": source, "actual": actual,
            "missing_reason": None if actual else "对齐后的去年日期没有 static_data 全店汇总行。",
        })
    single = rows[0] if len(rows) == 1 else None
    flags = list(dict.fromkeys(flags))
    return LastYearResult(
        hotel_id=hotel_id, hotel_name=hotel["hotel_name"],
        target_date=start if single else None,
        aligned_date=parse_date("aligned_date", single["aligned_date"]) if single else None,
        match_method=single["match_method"] if single else None,
        match_source=single["match_source"] if single else None,
        actual=single["actual"] if single else None,
        rows=rows, ontology_version=ontology.version,
        quality_flags=flags, quality_notes=ontology.flag_notes(flags),
    )
