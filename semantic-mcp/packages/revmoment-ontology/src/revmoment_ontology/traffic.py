"""OTA 平台流量观测查询。"""

from __future__ import annotations

from datetime import date, datetime, timezone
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
ROW_LIMIT = 1000


class TrafficResult(Result):
    hotel_id: int
    hotel_name: str
    target_date: date | None = None
    filters: dict[str, Any]
    latest_only: bool
    rows: list[dict[str, Any]] = Field(default_factory=list)
    available_dimensions: dict[str, list[str]]
    notes: list[str] = Field(default_factory=list)


def supports_traffic(engine: Engine | None) -> bool:
    return engine is not None and engine.dialect.name == "postgresql"


def _connect(engine: Engine):
    if not supports_traffic(engine):
        raise ValueError("该流量查询需要 PostgreSQL 业务库。")
    return engine.connect()


def _parse_value(raw: Any) -> tuple[float | None, bool, str | None, str]:
    if raw is None:
        return None, False, None, "missing"
    text_value = str(raw).strip()
    if not text_value:
        return None, False, None, "missing"
    try:
        return float(text_value.replace(",", "")), True, None, "number"
    except ValueError:
        pass
    if text_value.endswith("%"):
        try:
            return float(text_value[:-1].replace(",", "")), True, "%", "percent"
        except ValueError:
            pass
    return None, False, text_value, "text"


def _time_key(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=LOCAL_ZONE)
    return datetime.min.replace(tzinfo=timezone.utc)


def query_traffic(ontology: Ontology, engine: Engine, hotel_id: int,
                  target_date: str | None = None, platform: str | None = None,
                  scope: str | None = None, period: str | None = None,
                  metric: str | None = None, latest_only: bool = True) -> TrafficResult:
    hotel = require_hotel(engine, hotel_id)
    target = parse_date("target_date", target_date) if target_date else None
    flags = ["source_history_unverified"]
    notes = [
        "platform_traffic 的 value 为文本原值：数值解析为 parsed_value，百分比去掉 % 后解析，排名/分式/文本保留 raw_text 并标注 value_kind=text。",
        "latest_only=true 时按 (platform, metric, scope, period, target_date) 取 captured_at 最新一行。",
        "流量采集按酒店/平台覆盖；无记录时返回 no_traffic_data，而不是 0。",
    ]
    filters = {"platform": platform, "scope": scope, "period": period, "metric": metric}
    with _connect(engine) as conn:
        if target is None:
            row = conn.execute(text(load_sql("traffic_latest_target")),
                               {"hotel_id": hotel_id}).mappings().first()
            target = row["target_date"] if row and row.get("target_date") else None
            if target is None:
                flags = list(dict.fromkeys([*flags, "no_traffic_data"]))
                return TrafficResult(
                    hotel_id=hotel_id, hotel_name=hotel["hotel_name"], target_date=None,
                    filters=filters, latest_only=latest_only, rows=[],
                    available_dimensions={"platform": [], "metric": [], "scope": [], "period": []},
                    notes=["该酒店在 public.platform_traffic 没有任何记录。", *notes],
                    ontology_version=ontology.version, quality_flags=flags,
                    quality_notes=[*ontology.flag_notes(flags), *notes],
                )
        raw_rows = [dict(row) for row in conn.execute(text(load_sql("traffic_rows")), {
            "hotel_id": hotel_id, "target_date": target,
            "platform": platform, "scope": scope, "period": period, "metric": metric,
            "row_limit": ROW_LIMIT,
        }).mappings().all()]
    if len(raw_rows) >= ROW_LIMIT:
        notes.append(f"返回达到上限 {ROW_LIMIT} 行，结果可能被截断，请增加过滤条件。")
    parsed_rows = []
    any_unparsed = False
    for row in raw_rows:
        parsed_value, is_parsed, raw_text, kind = _parse_value(row.get("value"))
        if kind == "text":
            any_unparsed = True
        parsed_rows.append({
            **row,
            "parsed_value": parsed_value,
            "raw_text": None if kind == "missing" else (raw_text if kind == "text" else str(row.get("value")).strip()),
            "value_kind": kind,
            "parse_ok": is_parsed,
        })
    if latest_only:
        best: dict[tuple, dict] = {}
        sort_keys: dict[tuple, tuple] = {}
        for row in parsed_rows:
            key = (row.get("platform"), row.get("metric"), row.get("scope"),
                   row.get("period"), row.get("target_date"))
            sort_key = (_time_key(row.get("captured_at")), row.get("id") or 0)
            if key not in best or sort_key > sort_keys[key]:
                best[key] = row
                sort_keys[key] = sort_key
        result_rows = list(best.values())
    else:
        result_rows = parsed_rows
    result_rows.sort(key=lambda row: (
        str(row.get("platform") or ""), str(row.get("metric") or ""),
        str(row.get("scope") or ""), str(row.get("period") or ""),
        -1 * (row.get("id") or 0),
    ))
    if not result_rows:
        flags.append("no_traffic_data")
        notes.append(f"酒店 {hotel_id} 在 {target} 没有匹配过滤条件的流量行。")
    if any_unparsed:
        flags.append("traffic_value_unparsed")
    dimensions = {
        "platform": sorted({str(row["platform"]) for row in parsed_rows if row.get("platform")}),
        "metric": sorted({str(row["metric"]) for row in parsed_rows if row.get("metric")}),
        "scope": sorted({str(row["scope"]) for row in parsed_rows if row.get("scope")}),
        "period": sorted({str(row["period"]) for row in parsed_rows if row.get("period")}),
    }
    flags = list(dict.fromkeys(flags))
    return TrafficResult(
        hotel_id=hotel_id, hotel_name=hotel["hotel_name"], target_date=target,
        filters=filters, latest_only=latest_only, rows=clean(result_rows),
        available_dimensions=dimensions, notes=notes,
        ontology_version=ontology.version, quality_flags=flags,
        quality_notes=[*ontology.flag_notes(flags), *notes],
    )
