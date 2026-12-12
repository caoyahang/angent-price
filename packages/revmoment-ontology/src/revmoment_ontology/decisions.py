"""Read legacy decisions, preserving each record's provenance and known limitations."""

import json

from sqlalchemy import Date, DateTime, bindparam, text

from .parsing import parse_as_of, parse_date, source_local, timestamp_evidence

LEGACY_FLAGS = [
    "legacy_flag_semantics_unverified", "capture_time_semantics_unverified", "price_semantics_unverified",
]


def find_decisions(ontology, engine, *, source_id, task_id, hotel_id, stay_date, before):
    exact = source_id is not None or task_id is not None
    arguments = {}
    if exact:
        if (source_id is not None and task_id is not None) or any(
            value is not None for value in (hotel_id, stay_date, before)
        ):
            raise ValueError("精确查询只传 source_id 或 task_id，例如 source_id=123456")
        key, value, column = ("source_id", source_id, "id") if source_id is not None else ("task_id", task_id, "task_id")
        if isinstance(value, str) and not value.strip():
            raise ValueError("task_id 不能为空，例如 ark_20261203_081137_123_20261212")
        where = f"s.{column} = :lookup"
        arguments["lookup"] = value
    else:
        if hotel_id is None or stay_date is None:
            raise ValueError("旧决策列表需要 hotel_id 和 stay_date，例如 hotel_id=123、stay_date=2026-12-12")
        arguments = {"hotel_id": hotel_id, "stay_date": parse_date("stay_date", stay_date)}
        where = "s.hotel_id = :hotel_id AND s.target_date = :stay_date"
        if before is not None:
            arguments["before"] = source_local(parse_as_of(before, "before"), ontology.sources, "legacy_decision")
            where += " AND s.capture_date <= :before"

    if engine is None:
        raise ValueError("旧决策查询需要连接业务数据库")
    if engine.dialect.name == "postgresql":
        guardrail = "NULLIF(e.extra_data -> 'constraint_guardrail', 'null'::jsonb)"
        prompt = "LENGTH(e.extra_data ->> 'prompt')"
        response = "LENGTH(e.extra_data ->> 'raw_response')"
    else:
        guardrail = "json_extract(e.extra_data, '$.constraint_guardrail')"
        prompt = "LENGTH(json_extract(e.extra_data, '$.prompt'))"
        response = "LENGTH(json_extract(e.extra_data, '$.raw_response'))"
    statement = text(f"""
        WITH selected AS (
            SELECT s.id, s.hotel_id, s.target_date, s.capture_date, s.task_id,
                   s."system_suggested_BAR_price", s."BAR_price", s.pricing_context
            FROM public.sys_sugg_price s WHERE {where}
            ORDER BY s.capture_date DESC NULLS LAST, s.id DESC LIMIT 21
        )
        SELECT s.*, e.id AS explanation_id, e.pricing_strategy,
               {guardrail} IS NULL AS guardrail_empty, {prompt} AS prompt_chars, {response} AS raw_response_chars
        FROM selected s
        LEFT JOIN public.sys_sugg_price_explanation e ON e.id = (
            SELECT MAX(x.id) FROM public.sys_sugg_price_explanation x WHERE x.task_id = s.task_id
        )
        ORDER BY s.capture_date DESC NULLS LAST, s.id DESC
    """)
    if "before" in arguments:
        statement = statement.bindparams(bindparam("before", type_=DateTime))
    if "stay_date" in arguments:
        statement = statement.bindparams(bindparam("stay_date", type_=Date))
    statement = statement.columns(target_date=Date, capture_date=DateTime)
    with engine.connect() as conn:
        rows = conn.execute(statement, arguments).mappings().all()
    if exact and not rows:
        raise ValueError(f"没有 {key}={value} 的旧决策记录")
    if exact and len(rows) > 1:
        raise ValueError(f"{key}={value} 对应多条旧决策，请使用唯一的 source_id 精确查询")
    notes = []
    if before is not None:
        notes.append("before 换算到源表时区后，取 capture_date 不晚于 before 的记录，按源表原值筛选。生成或可见时间语义待核。")
    hint = "只返回前 20 条。可用更早的 before 缩小时间范围，精确记录请用 source_id 或 task_id 查询。" if len(rows) > 20 else None
    return [decision_match(ontology, row) for row in rows[:20]], hint, notes


def decision_match(ontology, row):
    context = row["pricing_context"] or {}
    if isinstance(context, str):
        context = json.loads(context)
    excluded = []
    source_id = row["id"]

    def observation(*path):
        result = context
        for key in path:
            result = result.get(key) if isinstance(result, dict) else None
        if result is None:
            excluded.append({"path": ".".join(("pricing_context", *path)),
                             "source_id": source_id, "reason": "旧决策上下文没有该字段的值"})
        return result

    base = "otb_and_prediction"
    markets = observation(base, "segment_mapping", "public_segments")
    trends = observation(base, "segment_otb_trends")
    endpoints = {}
    for market in markets or []:
        points = trends.get(market) if isinstance(trends, dict) else None
        point = points[-1] if isinstance(points, list) and points and isinstance(points[-1], dict) else {}
        endpoints[market] = {"value": point.get("value"), "capture_date": point.get("capture_date")}
        for key, value in endpoints[market].items():
            if value is None:
                excluded.append({"path": f"pricing_context.{base}.segment_otb_trends.{market}[-1].{key}",
                                 "source_id": source_id, "reason": "旧决策上下文没有该趋势末点字段"})
    return {
        "entity_type": "decision", "source_id": source_id,
        "hotel_id": row["hotel_id"], "stay_date": row["target_date"].isoformat(),
        "source": {"source_id": source_id, "table": "public.sys_sugg_price",
                   "task_id": row["task_id"], "explanation_id": row["explanation_id"],
                   "explanation_table": "public.sys_sugg_price_explanation",
                   **timestamp_evidence({"capture_date": row["capture_date"]}, ontology.sources, "legacy_decision")},
        "observations": {
            "source_id": source_id, "latest_otb": observation(base, "latest_otb"),
            "latest_prediction": observation(base, "latest_prediction"), "public_segments": markets,
            "segment_otb_trend_endpoints": endpoints,
            "collected_at": observation("observation_metadata", "collected_at"),
        },
        "data_quality": {"source_id": source_id, "is_otb_incomplete": observation(base, "is_otb_incomplete"),
                         "otb_effective_date": observation(base, "otb_effective_date")},
        "prices": {"source_id": source_id,
                   **{key: float(row[key]) if row[key] is not None else None
                      for key in ("system_suggested_BAR_price", "BAR_price")},
                   "note": "旧建议价格字段，渠道、产品和实际生效状态待核，不能当作执行价。"},
        "explanation": {"source_id": source_id, "pricing_strategy": row["pricing_strategy"],
                        "constraint_guardrail_empty": bool(row["guardrail_empty"]) if row["explanation_id"] else None,
                        "prompt_chars": row["prompt_chars"], "raw_response_chars": row["raw_response_chars"]},
        "excluded": excluded,
    }
