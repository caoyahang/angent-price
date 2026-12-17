"""按页面口径查询本店与竞对某入住日的 OTA 挂牌价。"""

from __future__ import annotations

import json
import math
from datetime import date, datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import Field
from sqlalchemy import text
from sqlalchemy.engine import Engine

from .competitor_alerts import build_alert_summary, evaluate_alerts
from .entities import require_hotel
from .ontology import Ontology
from .parsing import parse_as_of, parse_date
from .queries import load_sql
from .results import Result
from .serialization import clean

LOCAL_ZONE = ZoneInfo("Asia/Shanghai")
STALE_HOURS = 48


class PostedPricesResult(Result):
    hotel_id: int
    hotel_name: str
    stay_date: date
    as_of: datetime | None = None
    self_platform: str
    competitor_platform_source: str | None = None
    platform_resolution: dict[str, Any]
    self_price: dict[str, Any] | None = None
    bar_price: dict[str, Any] | None = None
    competitors: list[dict[str, Any]] = Field(default_factory=list)
    competitor_price_changes: list[dict[str, Any]] = Field(default_factory=list)
    competitor_price_alerts: list[dict[str, Any]] = Field(default_factory=list)
    competitor_price_alert_summary: dict[str, Any] = Field(default_factory=dict)
    competitor_capture_date: str | None = None
    tier_source: str | None = None
    tier1: list[str] = Field(default_factory=list)
    tier2: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


def supports_posted_prices(engine: Engine | None) -> bool:
    return engine is not None and engine.dialect.name == "postgresql"


def _connect(engine: Engine):
    if not supports_posted_prices(engine):
        raise ValueError("该挂牌价查询需要 PostgreSQL 业务库。")
    return engine.connect()


def _one(conn, name: str, params: dict) -> dict | None:
    row = conn.execute(text(load_sql(name)), params).mappings().first()
    return dict(row) if row else None


def _many(conn, name: str, params: dict) -> list[dict]:
    return [dict(row) for row in conn.execute(text(load_sql(name)), params).mappings().all()]


def _aware(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=LOCAL_ZONE)
    return value


def _positive_number(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or number <= 0:
        return None
    return number


def _resolve_self_platform(conn, hotel_id: int) -> tuple[str, dict]:
    sources = _one(conn, "hotel_price_sources", {"hotel_id": hotel_id}) or {}
    execution = sources.get("execution_price_source")
    competitor = sources.get("competitor_price_source")
    raw = execution or competitor or "ctrip"
    platform = str(raw).strip().lower()
    resolution = {
        "source_table": "public.hotel_basic_config",
        "execution_price_source": execution,
        "competitor_price_source": competitor,
        "pricing_execution_mode": sources.get("pricing_execution_mode"),
        "rule": "本店挂牌价平台取 execution_price_source，缺省回退 competitor_price_source，再缺省 ctrip",
        "resolved_platform": platform,
    }
    return platform, resolution


def _query_tiers(conn, hotel_id: int, own_price: float | None) -> tuple[list[str], list[str], str]:
    row = _one(conn, "tier_config_latest", {"hotel_id": hotel_id})
    if row:
        try:
            tier1 = [str(x) for x in json.loads(row["tier1_competitors"] or "[]")]
            tier2 = [str(x) for x in json.loads(row["tier2_competitors"] or "[]")]
        except (TypeError, ValueError):
            tier1, tier2 = [], []
        if tier1 or tier2:
            return tier1, tier2, "tiered_anchor_config"
    rows = _many(conn, "competitor_latest_prices", {"hotel_id": hotel_id})
    if not rows:
        return [], [], "none"
    names = [row["compet_hotel_name"] for row in rows if row.get("compet_hotel_name")]
    priced = [(row["compet_hotel_name"], float(row["price"]))
              for row in rows if row.get("compet_hotel_name") and row.get("price")]
    if own_price is None or own_price <= 0:
        return [], names, "auto_tier_own_price_missing"
    if not priced:
        return [], names, "auto_tier_no_price"
    tier1 = [name for name, price in priced if price > own_price]
    tier2 = [name for name, price in priced if price < own_price]
    return tier1, tier2, "auto_tier_own_bar_price"


def _build_bar_price(self_price: dict[str, Any] | None, platform: str) -> dict[str, Any] | None:
    if not self_price or self_price.get("price") is None:
        return None
    return {
        "value": round(float(self_price["price"]), 2),
        "definition": "酒店基础房型在指定平台公开的最低房价（BAR 价），用于竞对自动分层与价差比较",
        "platform": platform,
        "room_type": self_price.get("room_type"),
        "method": self_price.get("method"),
        "source_table": self_price.get("source_table"),
        "capture_date": self_price.get("capture_date"),
        "captured_at": self_price.get("captured_at"),
        "base_room_type_verified": False,
        "quality_flag": "bar_source_unverified",
    }


def _date_of(value: Any) -> date | None:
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


def _ctrip_self(conn, hotel_id: int, stay: date, as_of: datetime | None,
                cutoff_local: datetime) -> dict[str, Any] | None:
    row = _one(conn, "self_ctrip_price", {
        "hotel_id": hotel_id, "stay_date": stay, "cutoff_local": cutoff_local,
    })
    if not row:
        return None
    raw = row["ctrip_price"]
    raw_float = float(raw) if raw is not None else None
    closed = raw_float == -1
    price = None if closed or raw_float is None else raw_float
    list_price = _positive_number(row.get("ctrip_list_price"))
    if list_price is None:
        list_row = _one(conn, "posted_price_self_list", {
            "hotel_id": hotel_id, "stay_date": stay, "platform": "ctrip", "as_of": as_of,
        })
        list_price = _positive_number(list_row.get("list_price")) if list_row else None
    captured = _aware(row.get("capture_date"))
    return {
        "platform": "ctrip",
        "source_table": "etl.pricing",
        "method": "ctrip_latest_capture",
        "room_type": "hotel_level",
        "raw_price": raw_float,
        "price": price,
        "list_price": list_price,
        "closed": closed,
        "capture_date": clean(row.get("capture_date")),
        "captured_at": clean(row.get("capture_date")),
        "update_time": clean(row.get("update_time")),
        "_captured_aware": captured,
    }


def _platform_self(conn, hotel_id: int, stay: date, platform: str,
                   as_of: datetime | None) -> dict[str, Any] | None:
    rows = _many(conn, "posted_price_self", {
        "hotel_id": hotel_id, "stay_date": stay, "platform": platform, "as_of": as_of,
    })
    if not rows:
        return None
    all_row = next((row for row in rows if row.get("room_type") == "all"), None)
    picked = all_row or rows[0]
    raw_price = float(picked["price"]) if picked.get("price") is not None else None
    if all_row is not None:
        closed = raw_price is not None and raw_price <= 0
        price = None if closed or raw_price is None else raw_price
        method = "platform_price_latest_batch_all"
        room_type = all_row.get("room_type")
    else:
        prices = [float(row["price"]) for row in rows if row.get("price") is not None]
        positives = [value for value in prices if value > 0]
        if positives:
            raw_price = sum(positives) / len(positives)
            price = raw_price
            closed = False
        else:
            raw_price = prices[0] if prices else None
            price = None
            closed = any(value <= 0 for value in prices)
        method = "platform_price_latest_batch_avg"
        room_type = "multi_room_average"
    list_values = [float(row["list_price"]) for row in rows
                   if row.get("list_price") is not None and float(row["list_price"]) > 0]
    list_price = (sum(list_values) / len(list_values)) if list_values else None
    if list_price is None:
        list_row = _one(conn, "posted_price_self_list", {
            "hotel_id": hotel_id, "stay_date": stay, "platform": platform, "as_of": as_of,
        })
        list_price = _positive_number(list_row.get("list_price")) if list_row else None
    captured = _aware(picked.get("captured_at")) or _aware(picked.get("capture_date"))
    return {
        "platform": platform,
        "source_table": "public.platform_price",
        "method": method,
        "room_type": room_type,
        "raw_price": raw_price,
        "price": price,
        "list_price": list_price,
        "closed": closed,
        "capture_date": clean(picked.get("capture_date")),
        "captured_at": clean(picked.get("captured_at") or picked.get("capture_date")),
        "update_time": clean(picked.get("update_time")),
        "batch_row_count": len(rows),
        "_captured_aware": captured,
    }


def query_posted_prices(ontology: Ontology, engine: Engine, hotel_id: int, stay_date: str,
                        platform: str | None = None,
                        as_of: str | None = None) -> PostedPricesResult:
    hotel = require_hotel(engine, hotel_id)
    stay = parse_date("stay_date", stay_date)
    cutoff = parse_as_of(as_of) if as_of else None
    cutoff_local = (cutoff.astimezone(LOCAL_ZONE).replace(tzinfo=None)
                    if cutoff else datetime.now(LOCAL_ZONE).replace(tzinfo=None))
    now_ref = cutoff or datetime.now(timezone.utc)
    own_platform_hint = platform.strip().lower() if platform else None
    flags: list[str] = ["source_history_unverified", "config_current_only"]
    notes: list[str] = []
    with _connect(engine) as conn:
        self_platform, resolution = _resolve_self_platform(conn, hotel_id)
        if own_platform_hint:
            resolution["requested_platform"] = own_platform_hint
            resolution["hint_effect"] = "仅标注用户提示，本店价格仍按酒店配置平台读取"
        if self_platform == "ctrip":
            self_price = _ctrip_self(conn, hotel_id, stay, cutoff, cutoff_local)
            if self_price is None:
                self_price = _platform_self(conn, hotel_id, stay, "ctrip", cutoff)
                if self_price is not None:
                    self_price["fallback"] = "etl.pricing 无记录，回退 platform_price(role=self, platform=ctrip)"
        else:
            self_price = _platform_self(conn, hotel_id, stay, self_platform, cutoff)
        cap_date = cutoff.astimezone(LOCAL_ZONE).date() if cutoff else datetime.now(LOCAL_ZONE).date()
        comp_rows = _many(conn, "posted_price_competitors", {
            "hotel_id": hotel_id, "stay_date": stay, "cap_date": cap_date,
        })
        own_price = None
        if self_price is not None and not self_price.get("closed"):
            own_price = self_price.get("price")
        bar_price = _build_bar_price(self_price, self_platform)
        tier1, tier2, tier_source = _query_tiers(conn, hotel_id, own_price)
        latest_comp_cap = max(
            (d for d in (_date_of(row.get("capture_date")) for row in comp_rows) if d is not None),
            default=None,
        )
        prev_rows = _many(conn, "posted_price_competitors_prev", {
            "hotel_id": hotel_id, "stay_date": stay, "before_date": latest_comp_cap,
        }) if latest_comp_cap else []
        prev_by_id = {row["compet_id"]: float(row["price"]) for row in prev_rows
                      if row.get("price") is not None}
        previous_capture = clean(prev_rows[0].get("capture_date")) if prev_rows else None
        alert_rows = _many(conn, "competitor_price_alerts", {
            "hotel_id": hotel_id, "start_date": stay, "end_date": stay, "as_of": cutoff,
        })

    if self_price is None:
        flags.append("platform_price_missing")
        notes.append(f"{self_platform} 平台上该入住日没有可读的本店挂牌价记录。")
    else:
        if self_price.get("closed"):
            flags.append("listing_closed")
            notes.append("最新记录 price<=0（通常为 -1 关房），不是可售价格。")
        captured = self_price.pop("_captured_aware", None)
        if captured is not None:
            age_hours = (now_ref - captured).total_seconds() / 3600.0
            if age_hours > STALE_HOURS:
                flags.append("listing_stale")
                notes.append(f"本店挂牌价抓取距今约 {age_hours:.1f} 小时，超过 {STALE_HOURS} 小时。")
    if bar_price is not None:
        flags.append("bar_source_unverified")
    competitors = []
    for row in comp_rows:
        avg = float(row["price"]) if row.get("price") is not None else None
        if avg is None:
            continue
        name = row.get("compet_hotel_name") or str(row.get("compet_id"))
        tier = "tier1" if name in tier1 else ("tier2" if name in tier2 else "unassigned")
        prev_price = prev_by_id.get(row.get("compet_id"))
        change = round(avg - prev_price, 2) if prev_price is not None else None
        change_rate = (round((avg - prev_price) / prev_price, 4)
                       if prev_price is not None and prev_price > 0 else None)
        competitors.append({
            "compet_id": row.get("compet_id"),
            "compet_hotel_name": name,
            "price": round(avg, 2),
            "page_round_price": int(round(avg)),
            "tier": tier,
            "capture_date": clean(row.get("capture_date")),
            "captured_at": clean(row.get("captured_at")),
            "previous_price": round(prev_price, 2) if prev_price is not None else None,
            "previous_capture_date": previous_capture,
            "price_change": change,
            "price_change_rate": change_rate,
        })
    if not competitors:
        flags.append("platform_price_missing")
        notes.append("截至该时点没有有效竞对挂牌价（etl.compet_hotel_pricing 无正价记录）。")
    competitor_price_changes = []
    for item in competitors:
        entry = {
            "compet_id": item["compet_id"],
            "compet_hotel_name": item["compet_hotel_name"],
            "current_price": item["price"],
            "current_capture_date": item["capture_date"],
            "previous_price": item.get("previous_price"),
            "previous_capture_date": item.get("previous_capture_date"),
            "price_change": item.get("price_change"),
            "price_change_rate": item.get("price_change_rate"),
            "available": item.get("price_change") is not None,
        }
        if item.get("price_change") is None:
            entry["missing_reason"] = "缺少上一有效采集批次或价格为关房，无法计算变化"
        competitor_price_changes.append(entry)
    notes.append("竞对价按页面口径：etl.compet_hotel_pricing 关联有效竞对关系，取目标日不晚于截止日的最近采集日，"
                 "按单个竞对求平均价；分层名单只有当前配置，非历史版本。")
    notes.append("低阶竞对指报价低于本酒店公开价（基础房型最低公开价 BAR 价）的竞对；自动分层按本店最新公开价与竞对最近价比较，"
                 "高于本店价为高阶、低于本店价为低阶、相等不归层。")
    if bar_price is not None:
        notes.append("BAR 价取本店当前平台最低公开价；源表无法逐房型识别基础房型时保留该价并标注 bar_source_unverified。")
    notes.append("competitor_price_changes 为同一竞对最近两个有效采集批次的公开价格变化，用于需求强弱中的竞争酒店公开市场价格变化输入；缺上一批次时留空。")
    alerts = evaluate_alerts(alert_rows, hotel_id)
    alerts_summary = build_alert_summary(alerts, hotel_id, stay, stay)
    notes.append("competitor_price_alerts 按 HRMS 竞对价格对比告警口径实时计算："
                 "platform_price 中 role=competitor 且 price>=0，每个生效竞对取 capture_date 最近两批，"
                 "变化比例严格大于阈值才告警（latest>previous 为 high 涨价，latest<previous 为 lower 降价）；"
                 "阈值取 hotel_compet_relationship.threshold_lc_price_ratio_upper/lower，单边未配置回退 1%，"
                 "详见 competitor_price_alert_summary.rule；与 competitor_price_changes 的 etl 日级均价口径不同。")
    flags = list(dict.fromkeys(flags))
    competitor_capture = competitors[0]["capture_date"] if competitors else None
    return PostedPricesResult(
        hotel_id=hotel_id, hotel_name=hotel["hotel_name"], stay_date=stay, as_of=cutoff,
        self_platform=self_platform,
        competitor_platform_source=(resolution.get("competitor_price_source") or None),
        platform_resolution=resolution, self_price=clean(self_price),
        bar_price=clean(bar_price), competitors=competitors,
        competitor_price_changes=competitor_price_changes,
        competitor_price_alerts=alerts,
        competitor_price_alert_summary=alerts_summary,
        competitor_capture_date=competitor_capture,
        tier_source=tier_source, tier1=tier1, tier2=tier2, notes=notes,
        ontology_version=ontology.version, quality_flags=flags,
        quality_notes=[*ontology.flag_notes(flags), *notes],
    )
