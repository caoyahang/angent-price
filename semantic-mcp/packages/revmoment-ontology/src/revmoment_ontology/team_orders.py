"""团队订单：团队询价、预订房量、预订房型关联与状态。"""

from __future__ import annotations

import json
from typing import Any

from pydantic import Field
from sqlalchemy import text
from sqlalchemy.engine import Engine

from .entities import require_hotel
from .ontology import Ontology
from .parsing import parse_date
from .queries import load_sql
from .results import Result
from .serialization import clean

MAX_LIMIT = 500
ROOM_TYPE_MISSING = "team_order_room_type_missing"


class TeamOrdersResult(Result):
    hotel_id: int
    hotel_name: str
    filters: dict[str, Any]
    count: int
    orders: list[dict[str, Any]] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


def supports_team_orders(engine: Engine | None) -> bool:
    return engine is not None and engine.dialect.name == "postgresql"


def _connect(engine: Engine):
    if not supports_team_orders(engine):
        raise ValueError("该团队订单查询需要 PostgreSQL 业务库。")
    return engine.connect()


def _parse_report(raw: Any) -> tuple[dict[str, Any] | None, bool, Any]:
    if raw is None:
        return None, False, None
    if isinstance(raw, dict):
        return raw, False, None
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", errors="replace")
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return None, True, raw[:500]
        if isinstance(parsed, dict):
            return parsed, False, None
        return None, True, raw[:500]
    return None, True, str(raw)[:500]


def _collect_room_types(report: dict[str, Any]) -> list[Any]:
    keys = ("reserved_room_types", "room_types", "roomTypes", "booked_room_types", "reservedRoomTypes")
    found: list[Any] = []
    sources = [report]
    for head_key in ("suggest_head12", "suggestHead12"):
        head = report.get(head_key)
        if isinstance(head, dict):
            sources.append(head)
    for source in sources:
        for key in keys:
            value = source.get(key)
            if value in (None, "", [], {}):
                continue
            if isinstance(value, list):
                found.extend(value)
            else:
                found.append(value)
    return found


def _derived_calculations(report: dict[str, Any]) -> dict[str, Any]:
    derived: dict[str, Any] = {}
    sources: list[tuple[str, dict[str, Any]]] = [("root", report)]
    for head_key in ("suggest_head12", "suggestHead12"):
        head = report.get(head_key)
        if isinstance(head, dict):
            sources.append((head_key, head))
    for source_name, source in sources:
        for key, value in source.items():
            lowered = str(key).lower()
            if any(token in lowered for token in ("replac", "replace")) or "置换" in str(key) or "替换" in str(key):
                derived.setdefault(key, value)
    return derived


def _report_summary(report: dict[str, Any] | None, parse_error: bool, raw_preview: Any) -> dict[str, Any]:
    if report is None:
        return {
            "parse_error": parse_error,
            "raw_preview": raw_preview,
            "reserved_room_types": [],
            "room_type_missing_reason": ROOM_TYPE_MISSING,
            "derived_calculations": {},
            "derived_note": "置换房量/替换成本等为询价报告中的派生计算，不是独立节点。",
        }
    head = report.get("suggest_head12") if "suggest_head12" in report else report.get("suggestHead12")
    daily = report.get("daily_data")
    daily_days = len(daily) if isinstance(daily, (list, dict)) else None
    room_types = _collect_room_types(report)
    return {
        "parse_error": False,
        "suggest_head12": clean(head),
        "suggest_gross": clean(report.get("suggest_gross")),
        "daily_data_days": daily_days,
        "has_revenue_optimization": "revenue_optimization" in report,
        "has_ai_enhancement": "aiEnhancement" in report or "ai_enhancement" in report,
        "report_keys": sorted(str(key) for key in report.keys()),
        "reserved_room_types": clean(room_types),
        "room_type_missing_reason": None if room_types else ROOM_TYPE_MISSING,
        "derived_calculations": clean(_derived_calculations(report)),
        "derived_note": "置换房量/替换成本等为询价报告中的派生计算，不是独立节点。",
    }


def query_team_orders(ontology: Ontology, engine: Engine, hotel_id: int,
                      start_date: str | None = None, end_date: str | None = None,
                      status: str | None = None, inquiry_id: int | None = None,
                      limit: int = 100) -> TeamOrdersResult:
    hotel = require_hotel(engine, hotel_id)
    start = parse_date("start_date", start_date) if start_date else None
    end = parse_date("end_date", end_date) if end_date else None
    if start and end and end < start:
        raise ValueError("end_date 不能早于 start_date。")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise ValueError("limit 须为正整数。")
    limit = min(limit, MAX_LIMIT)
    status_value = status.strip() if isinstance(status, str) and status.strip() else None
    if inquiry_id is not None and (isinstance(inquiry_id, bool) or not isinstance(inquiry_id, int)):
        raise ValueError("inquiry_id 须为整数。")
    flags = ["source_history_unverified"]
    notes = [
        "团队订单状态口径 = 团队询价数据（inquiry_report）+ 预订房间数量（room_count）+ 预订房型关联 + status。",
        "询价报告中的置换房量/替换成本为派生计算，不是独立节点；不按房量或价格反推预订房型。",
    ]
    with _connect(engine) as conn:
        rows = [dict(row) for row in conn.execute(text(load_sql("team_orders")), {
            "hotel_id": hotel_id, "start_date": start, "end_date": end,
            "status": status_value, "inquiry_id": inquiry_id, "row_limit": limit + 1,
        }).mappings().all()]
    truncated = len(rows) > limit
    if truncated:
        rows = rows[:limit]
        notes.append(f"返回达到 limit={limit} 行，结果可能被截断，请缩小筛选范围。")
    orders = []
    missing_room_types = 0
    parse_errors = 0
    for row in rows:
        report, parse_error, raw_preview = _parse_report(row.get("inquiry_report"))
        summary = _report_summary(report, parse_error, raw_preview)
        if parse_error:
            parse_errors += 1
        if not summary.get("reserved_room_types"):
            missing_room_types += 1
        orders.append({
            "inquiry_id": row.get("id"),
            "status": row.get("status"),
            "team_name": row.get("team_name"),
            "team_type": row.get("team_type"),
            "room_count": clean(row.get("room_count")),
            "people_count": clean(row.get("people_count")),
            "checkin_time": clean(row.get("checkin_time")),
            "checkout_time": clean(row.get("checkout_time")),
            "suggest_group_price": clean(row.get("suggest_group_price")),
            "inquiry_time": clean(row.get("inquiry_time")),
            "venue_revenue": clean(row.get("venue_revenue")),
            "catering_revenue": clean(row.get("catering_revenue")),
            "banquet_revenue": clean(row.get("banquet_revenue")),
            "sales_person": row.get("sales_person"),
            "reserved_room_types": summary.get("reserved_room_types") or [],
            "room_type_missing_reason": summary.get("room_type_missing_reason"),
            "inquiry_report_summary": summary,
        })
    if missing_room_types:
        flags.append(ROOM_TYPE_MISSING)
        notes.append("public.inquiry 源表未提供预订房型字段，部分或全部订单 reserved_room_types 为空并标注 team_order_room_type_missing。")
    if parse_errors:
        notes.append(f"{parse_errors} 条 inquiry_report 无法解析为结构化 JSON，保留原始文本预览并标注 parse_error。")
    if not orders:
        notes.append("筛选范围内没有团队询价/订单记录。")
    filters = {
        "start_date": start,
        "end_date": end,
        "status": status_value,
        "inquiry_id": inquiry_id,
        "limit": limit,
        "truncated": truncated,
    }
    flags = list(dict.fromkeys(flags))
    return TeamOrdersResult(
        hotel_id=hotel_id, hotel_name=hotel["hotel_name"], filters=filters,
        count=len(orders), orders=clean(orders), notes=notes,
        ontology_version=ontology.version, quality_flags=flags,
        quality_notes=[*ontology.flag_notes(flags), *notes],
    )
