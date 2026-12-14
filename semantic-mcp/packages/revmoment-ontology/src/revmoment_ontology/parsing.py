"""Validate tool arguments and normalize business timestamps."""

import re
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo


def parse_date(name: str, value: str) -> date:
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise ValueError(f"{name} 应为 YYYY-MM-DD，例如 2026-12-12；收到 {value}")


def parse_as_of(value: str, name: str = "as_of") -> datetime:
    example = "例如 2026-12-05T18:00:00+08:00"
    try:
        dt = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} 应为 ISO 8601 时间，{example}；收到 {value}") from None
    if dt.tzinfo is None:
        raise ValueError(f"{name} 必须带时区，{example}；收到 {value}")
    return dt.astimezone(timezone.utc)


def source_zone(sources, source_id):
    source = next((item for item in sources.tables if item.id == source_id), None)
    if source is None or source.timezone == "default":
        if not sources.defaults.timezone:
            raise ValueError(f"源表 {source_id} 未登记时区，平台默认时区也尚未配置")
        return ZoneInfo(sources.defaults.timezone), "defaults.timezone", sources.defaults.status
    return ZoneInfo(source.timezone), f"{source.id}.timezone", source.status


def source_local(instant, sources, source_id):
    zone, _, _ = source_zone(sources, source_id)
    return instant.astimezone(zone).replace(tzinfo=None)


def timestamp_evidence(values, sources, source_id):
    zone, origin, status = source_zone(sources, source_id)
    evidence = {"timezone": zone.key, "timezone_source": origin, "timezone_status": status}
    for name, value in values.items():
        evidence[f"{name}_raw"] = value.isoformat() if value else None
        evidence[name] = (value.astimezone(zone) if value.tzinfo else value.replace(tzinfo=zone)).isoformat() if value else None
    return evidence
