"""Read same-property retained evidence for reconciliation."""

from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import text
from sqlalchemy.engine import Engine

from .entities import require_hotel
from .ontology import Ontology
from .otb import CaptureSlotObservation, retained_counts
from .otb_source import parse_retained_slot
from .parsing import parse_date, source_zone
from .queries import load_sql
from .results import Result
from .serialization import clean


class EvidenceSection(BaseModel):
    source: str
    usage: Literal["reconciliation_only"] = "reconciliation_only"
    quality_flags: list[str] = Field(default_factory=list)
    missing_reason: str | None = None
    values: dict[str, Any] = Field(default_factory=dict)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class StayEvidenceResult(Result):
    hotel_id: int
    hotel_name: str
    stay_date: date
    observation: CaptureSlotObservation
    retrieved_at: AwareDatetime
    days_before_arrival: int
    first_visible_at: None = None
    source_checks: EvidenceSection
    market_otb: EvidenceSection
    transient_pace: EvidenceSection
    model_prediction: EvidenceSection
    empirical_prediction: EvidenceSection
    room_balance: EvidenceSection
    posted_prices: EvidenceSection
    price_limits: EvidenceSection
    competitor_quotes: EvidenceSection
    execution: EvidenceSection
    inventory: EvidenceSection
    sales_target: EvidenceSection


_DISPLAY_GROUPS = {
    "线上散客": "online",
    "线下散客": "offline",
    "团队": "group",
}


def supports_stay_evidence(engine: Engine | None) -> bool:
    return engine is not None and engine.dialect.name == "postgresql"


def _groups(tree, total_market, roots):
    codes = defaultdict(list)
    for row in tree:
        codes[row["segment_code"]].append(row)

    def leaves(code, seen):
        if code in seen or len(codes[code]) != 1:
            return None
        children = [row["segment_code"] for row in tree if row["parent_code"] == code]
        markets = codes[code][0]["market_codes"]
        if not children:
            if isinstance(markets, list) and all(isinstance(v, str) and v and v != total_market for v in markets):
                return set(markets) or None
            return None
        nested = [leaves(child, seen | {code}) for child in children]
        return set().union(*nested) if all(nested) else None

    return {name: leaves(code, set()) for name, code in roots.items() if name != "online"}


def _market_evidence(ontology, hotel_id, slot, tree, rows):
    snapshot = parse_retained_slot(ontology.sources, hotel_id, tree, rows)
    otb = retained_counts(ontology, hotel_id, snapshot, slot)
    groups = _groups(tree, ontology.sources.table("otb_hourly").hotel_total_market,
                     ontology.sources.roots(hotel_id).model_dump())
    groups["online"] = set(otb["market_scope"])
    counts = defaultdict(list)
    for row in rows:
        counts[row["sub_market"]].append(row["otb_rooms"])

    def total(markets):
        if not markets or any(len(counts[k]) != 1 or counts[k][0] is None or counts[k][0] < 0 for k in markets):
            return None
        return sum(counts[k][0] for k in markets)

    overlaps = {name for name, scope in groups.items() if scope and
                any(scope & other for key, other in groups.items() if key != name and other)}
    values = {name: total(scope) if name not in overlaps else None for name, scope in groups.items()}
    values["online"] = otb["online_rooms"]
    values["hotel_total"] = otb["total_rooms"]
    flags = list(otb["quality_flags"])
    if overlaps:
        flags.append("market_overlap")
    for name in ("offline", "group"):
        if not groups[name]:
            flags.append("segment_mapping_missing")
        for code in groups[name] or ():
            if len(counts[code]) > 1:
                flags.append("duplicate_market_snapshot")
            if any(v is not None and v < 0 for v in counts[code]):
                flags.append("negative_room_count")
    values["overlapping_groups"] = sorted(overlaps)
    values["online_missing_reason"] = otb["online_missing_reason"]
    values["total_missing_reason"] = otb["total_missing_reason"]
    values["markets"] = {name: sorted(scope or []) for name, scope in groups.items()}
    values["mapping_rows"] = tree
    notes = list(otb["quality_notes"])
    if any(values[key] is None for key in (*groups, "hotel_total")):
        notes.append("空值表示映射冲突、缺档、重复或异常在手。")
        flags.append("segment_market_data_missing")
    return EvidenceSection(source="etl.otb_hourly_snapshots + public.hotel_segment_tree",
                           rows=rows, values=values, notes=notes, quality_flags=list(dict.fromkeys(flags)))


def _pace(market, historical, lead_days):
    values = market.values
    numerator = (values["online"] + values["offline"]
                 if not values["overlapping_groups"] and values["online"] is not None and values["offline"] is not None else None)
    denominator = sum(Decimal(row["rooms"]) for row in historical) / 16 if len(historical) == 16 else None
    ratio = Decimal(numerator) / denominator if numerator is not None and denominator and denominator > 0 else None
    return EvidenceSection(
        source='public.dynamic_input."OTB" + 指定档散客在手',
        rows=historical,
        quality_flags=["pace_unavailable"] if ratio is None else [],
        missing_reason=("散客在手缺项或市场重叠" if numerator is None else
                        "不足16个完整历史日" if len(historical) != 16 else
                        "历史均值非正" if not denominator else None),
        values=dict(days_before_arrival=lead_days, transient_rooms=numerator, historical_mean=denominator,
                    sample_count=len(historical), pace_ratio=ratio),
        notes=["同星期、同提前天数，取观测日前已抵达且客源齐全的最近16个留存日，排除团队。",
               "历史不足16日、均值为零或当前散客缺项时，Pace 留空。历史日值首次可见时间待核。"],
    )


def _prediction(rows, *, empirical, slot_end, zone=None, total_market):
    source = "public.prediction_empirical_output" if empirical else "public.prediction_output"
    group_rows = defaultdict(list)
    for row in rows:
        group_rows[row["sub_market_name"]].append(row)
    totals = group_rows[total_market]
    rooms = totals[0]["rooms"] if len(totals) == 1 else None
    notes = ["同观测日的最新留存版本。预测批次、历史可见时间和页面选版仍待核。"]
    flags = []

    def late(value):
        if value is None:
            return False
        if value.tzinfo is None:
            value = value.replace(tzinfo=zone or slot_end.tzinfo)
        return value.astimezone(timezone.utc) >= slot_end.astimezone(timezone.utc)

    if zone is not None and any(row.get(k) and row[k].tzinfo is None
                                for row in rows for k in ("created_at", "updated_at")):
        flags.append("source_timestamp_timezone_unverified")
    if any(late(row.get(key)) for row in rows for key in ("updated_at", "created_at")):
        flags.append("prediction_after_slot")
        notes.append("有源行更新时间晚于请求小时档。仅用于同日留存对账，不可当作该档已知预测。")
    markets = {
        key: group_rows[label][0]["rooms"] if len(group_rows[label]) == 1 else None
        for label, key in _DISPLAY_GROUPS.items()
    }
    segment_sum = (float(sum(Decimal(str(value)) for value in markets.values()))
                   if all(value is not None for value in markets.values()) else None)
    segment_sum_display = (int(Decimal(str(segment_sum)).quantize(Decimal(1), rounding=ROUND_HALF_UP))
                           if segment_sum is not None else None)
    difference = (float(Decimal(str(rooms)) - Decimal(str(segment_sum)))
                  if rooms is not None and segment_sum is not None else None)
    capture_dates = {clean(row.get("capture_date")) for row in rows if row.get("capture_date") is not None}
    capture_date = next(iter(capture_dates)) if len(capture_dates) == 1 else None
    values = {
        "rooms": rooms,
        "display_rooms": int(Decimal(str(rooms)).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        if rooms is not None else None,
        "markets": markets,
        "segment_sum": segment_sum,
        "segment_sum_display": segment_sum_display,
        "total_minus_segment_sum": difference,
        "total_segment_consistent": (difference == 0) if difference is not None else None,
        "capture_date": capture_date,
        "total_caliber": ("实证预测全店总量行（prediction_empirical_output 的 _HOTEL_TOTAL_，对应日历页面主数）"
                          if empirical else
                          "模型预测全店总量行（prediction_output 的 _HOTEL_TOTAL_，对应日历页面主数）"),
        "segment_sum_caliber": "细分市场口径：线上散客+线下散客+团队三行分别预测之和，与全店总量分别建模，不互相替代",
    }
    if rooms is None:
        flags.append("forecast_unavailable")
        notes.append("总量行缺失或重复。")
    notes.append("values.rooms/display_rooms 为全店总量口径（日历页面主数），values.markets 与 segment_sum 为细分市场口径；"
                 "两口径分别建模或经近窗同步取整时可能不一致，以 total_minus_segment_sum 与 total_segment_consistent 核对。")
    if empirical:
        notes.append("实证预测 markets 为原值，display 字段按四舍五入取整。")
    else:
        notes.append("prediction_output 的近期窗口 _HOTEL_TOTAL_ 行可能由实证同步覆盖，分市场行独立留存，引用时核对 capture_date 与更新时间。")
    return EvidenceSection(source=source, rows=rows, values=values, notes=notes, quality_flags=list(dict.fromkeys(flags)))


def _room_balance(rows):
    types = defaultdict(list)
    for row in rows:
        types[row["room_type"]].append(row)
    visible = [row for row in rows if row["config_id"] is not None]
    duplicate = any(len(group) != 1 for group in types.values())

    def sum_known(selected, field):
        return sum(row[field] for row in selected) if selected and not duplicate and all(
            row[field] is not None for row in selected
        ) else None

    for row in rows:
        row["book_balance"] = (row["room_count"] - row["otb_rooms"] if not duplicate and
                               row["room_count"] is not None and row["otb_rooms"] is not None else None)
    capacity, occupied = (sum_known(visible, field) for field in ("room_count", "otb_rooms"))
    return EvidenceSection(
        source="public.room_type_forecast + public.hotel_room_type",
        quality_flags=["sellable_unverified"] + (["balance_unavailable"] if capacity is None or occupied is None else []),
        rows=rows,
        values=dict(configured_rooms_in_batch=capacity, displayed_otb_rooms=occupied,
                    all_batch_otb_rooms=sum_known(rows, "otb_rooms"),
                    unmapped_otb_rooms=sum_known([row for row in rows if row["config_id"] is None], "otb_rooms"),
                    book_balance=capacity - occupied if capacity is not None and occupied is not None else None),
        notes=["账面余量使用观测日房型批次和当前启用配置。批次未覆盖的房型不计入合计。",
               "原始 sellable_rooms 单独提供。账面余量不等于扣除停用、锁房和渠道约束后的实际可售。"],
    )


def _posted_prices(rows):
    candidates = defaultdict(list)
    for row in rows:
        candidates[(row["platform"], row["room_type"])].append(row)
    latest, ambiguous = [], []
    for key, group in candidates.items():
        lead = group[0]
        tied = [row for row in group if (row["capture_date"], row["captured_at"]) ==
                (lead["capture_date"], lead["captured_at"])]
        if len(tied) > 1:
            ambiguous.extend(tied)
        else:
            latest.append(lead)
    return EvidenceSection(
        source="public.platform_price",
        rows=latest + ambiguous,
        quality_flags=["currency_unknown", "execution_unverified"] + (["ambiguous_listing"] if ambiguous else []),
        values=dict(currency=None, ambiguous_source_ids=[row["id"] for row in ambiguous]),
        notes=["按渠道及源房型取观测日内、指定小时结束前已抓取的最后一行。",
               "币种在原报价行未登记。挂牌抓取是市场观测，经理采纳、下发和渠道生效另查。"],
    )


def _limits(rows, total, slot_end):
    row = rows[0] if len(rows) == 1 else None
    tier = row["walkin_otb_tier"] if row and isinstance(row["walkin_otb_tier"], dict) else {}
    tiers = tier.get("tiers")
    # A current configuration is never silently applied to an older archive slot.
    contemporaneous = bool(row and row["updated_at"] and row["updated_at"] < slot_end)
    candidates = [
        (limit[0], limit[1]) for limit in (tiers if isinstance(tiers, list) else [])
        if isinstance(limit, list) and len(limit) == 2 and all(type(n) in {int, float} for n in limit)
        and total is not None and total >= limit[0]
    ]
    return EvidenceSection(
        source="public.threshold_table",
        rows=rows,
        values=dict(scope="offline_walkin", enabled=tier.get("enabled"),
                    otb_tier_reference=max(candidates)[1] if contemporaneous and tier.get("enabled") is True and candidates else None,
                    otb_tier_threshold=max(candidates)[0] if contemporaneous and tier.get("enabled") is True and candidates else None,
                    historical_effectivity_verified=False, action_decision=None),
        notes=["返回当前登记配置。参考阶梯只按全店在手计算。pred_occ 是预测入住率参数，不能用在手入住占比判定。历史触发和动作执行均留空。"],
    )


def _quote_link(row):
    """Compare only the same captured Ctrip row. Never backfill a platform price."""
    if not row["relation_ids"]:
        return "no_active_relation"
    if row["platform"] != "ctrip" or row["room_type"] != "all":
        return "not_same_feed"
    if row["platform_after_slot"] is not False:
        return "platform_revision_unverified"
    if not row["etl_ids"]:
        return "no_etl_match"
    if len(row["etl_ids"]) != 1:
        return "ambiguous_etl"
    if row["etl_after_slot"]:
        return "etl_updated_after_slot"
    if not row["etl_updated_at"]:
        return "etl_time_unknown"
    price, bar = row["price"], row["etl_bar"]
    if price is None:
        return "platform_null"
    if bar is None:
        return "etl_null"
    if price <= 0 or bar <= 0:
        return "nonpositive"
    return "same_amount" if Decimal(str(price)) == Decimal(str(bar)) else "amount_conflict"


def _platform_coverage(config, listings, competitors):
    """Keep own listings separate, even when the two configured channels coincide."""
    target = config["competitor_price_source"]
    channels = {r["platform"] for r in listings + competitors}
    channels.update((target, config["execution_price_source"]))
    return [
        dict(platform=platform, configured_competitor_source=platform == target,
             own_listing_rows=sum(r["platform"] == platform for r in listings),
             competitor_rows=sum(r["platform"] == platform for r in competitors),
             competitor_ids=sorted({r["competitor_hotel_id"] for r in competitors
                                    if r["platform"] == platform and r["competitor_hotel_id"] is not None}))
        for platform in sorted(p for p in channels if p)
    ]


def _source_checks(read, balance, competitors, inventory, execution, listing_rows):
    observations = read("stay_ota_observations")
    for row in observations:
        if row["suggestion_link"] != "matched":
            row["suggested_price"] = None
        row["prior_amount_matches"] = (
            row["actual_price"] == row["prior_listing_price"]
            if row["actual_price"] is not None and row["prior_listing_price"] is not None else None
        )
    for row in competitors.rows:
        row["etl_check"] = _quote_link(row)
    config, = read("hotel_price_sources")
    receipts, = read("stay_receipt_sources")
    platforms = _platform_coverage(config, listing_rows, competitors.rows)
    flags = ["config_current_only", "execution_unverified", "sellable_unverified", "comparison_unverified"]
    if any(p["configured_competitor_source"] and not p["competitor_rows"] for p in platforms):
        flags.append("configured_competitor_feed_missing_in_slot")
    if balance.rows and all(r["sellable_rooms"] is None for r in balance.rows):
        flags.append("forecast_sellable_all_null")
    mappings = read("stay_room_mapping")
    inventory_ids, mapping_ids = defaultdict(list), defaultdict(list)
    for row in inventory.rows:
        if row["scope"] == "room_type":
            inventory_ids[row["room_type_code"]].append(row["id"])
    for row in mappings:
        mapping_ids[row["hrms_room_type"]].append(row["id"])
    return EvidenceSection(
        source=("public.ota_execution_log + public.sys_sugg_price + public.pricing_review_order + "
                "public.pricing_review_audit_log + public.platform_price + public.bar_price_dispatch + "
                "public.bar_price_dispatch_log + public.dynamic_input + public.room_type_mapping + "
                "public.hotel_basic_config + public.room_type_forecast + public.hotel_room_type + "
                "public.room_type_inventory + etl.room_inventory + public.hotel_compet_relationship + "
                "public.price_command + etl.compet_hotel_pricing + public.rpa_ingest_log + public.bar_price_final"),
        values={
            "configured_platforms": {k: config[k] for k in ("execution_price_source", "competitor_price_source")},
            "current_dispatch_config": {k: config[k] for k in (
                "pricing_execution_mode", "price_dispatch_enabled", "execution_platform_enabled")},
            "hotel_ingest_batches": read("stay_rpa_ingest"),
            "platform_coverage": platforms,
            "receipt_sources_through_slot": receipts,
            "ota_observations": observations,
            "dispatch_logs": read("stay_dispatch"),
            "command_count": len(execution.rows),
            "inventory_row_count": len(inventory.rows),
            "hotel_daily_inputs": read("stay_inventory_inputs"),
            "current_room_mappings": mappings,
            "room_forecast_rows": len(balance.rows),
            "room_balances": [
                {**{k: row[k] for k in ("id", "room_type", "config_id", "room_count", "otb_rooms",
                                        "book_balance", "sellable_rooms", "captured_at")},
                 "inventory_ids": inventory_ids[row["room_type"]],
                 "mapping_ids": mapping_ids[row["room_type"]]}
                for row in balance.rows
            ],
            "forecast_sellable_present": sum(row["sellable_rooms"] is not None for row in balance.rows),
            "competitor_checks": [
                {k: row[k] for k in ("id", "competitor_hotel_id", "platform", "room_type", "price",
                                     "relation_ids", "etl_ids", "etl_updated_at", "etl_bar", "etl_check")}
                for row in competitors.rows
            ],
        },
        notes=[
            "hotel_ingest_batches 仅统计观测日截至档末的全店接口批次，按本地时区解释 ts。无抵达日和行级批次键，成功行数不能证明可售字段已填。",
            "platform_coverage 按当日档内本店和竞对原始行分别计数，含缺价行。下发总开关和执行平台开关均为当前配置，不能反推历史执行。",
            "receipt_sources_through_slot 按同店、同抵达日跨日查至档末，含未匹配下发单的日志。非空响应、核验值和最终 BAR 均须另核生效范围与状态。",
            "仅对账。OTA 日志的 review_order_id 是候选建议 ID。按同店、抵达日、任务及观测时版本校验，再核同平台审核和发布审计。没有匹配不表示从未发布。",
            "prior_listing 为快照前最近的同平台 all 挂牌，可能跨日。发布、跟价和金额相同均不能证明渠道生效。",
            "日级剩余、房型预测和当前映射不能证明渠道可售。竞对按当前关系核对同次携程采集，ETL 版本晚于小时档时只保留标识和更新时间，不回填金额，不证明同条件可订。",
        ],
        quality_flags=flags,
    )


def read_sections(ontology: Ontology, engine: Engine, *, hotel_id: int, stay_date: str,
                  observation: CaptureSlotObservation, requested: tuple[str, ...] = ()) -> tuple[dict, dict[str, EvidenceSection]]:
    """Return independently timestamped production evidence for one retained observation."""
    if not supports_stay_evidence(engine):
        raise ValueError("生产定价证据查询需要 PostgreSQL。")
    if type(hotel_id) is not int or hotel_id <= 0:
        raise ValueError("hotel_id 应为正整数。")
    day = parse_date("stay_date", stay_date)
    slot = CaptureSlotObservation.model_validate(observation)
    capture_day = slot.capture_date
    lead_days = (day - capture_day).days
    if lead_days < 0:
        raise ValueError("观测日须不晚于抵达日。")
    hotel = require_hotel(engine, hotel_id)
    day_start = datetime.combine(capture_day, time(), source_zone(ontology.sources, "otb_hourly")[0])
    total_market = ontology.sources.table("otb_hourly").hotel_total_market
    slot_end = day_start + timedelta(hours=slot.capture_hour + 1)
    params = dict(hotel_id=hotel_id, stay_date=day, capture_day=capture_day,
                  capture_hour=slot.capture_hour, total_market=total_market, day_start=day_start, slot_end=slot_end,
                  source_tz=day_start.tzinfo.key)
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
        def read(name, **overrides):
            return [dict(row) for row in conn.execute(text(load_sql(name)), {**params, **overrides}).mappings()]

        sections = {}
        if not requested or "market_otb" in requested or "transient_pace" in requested:
            market = _market_evidence(ontology, hotel_id, slot, read("stay_market_tree"), read("stay_market_snapshot"))
            sections["market_otb"] = market
        if not requested or "transient_pace" in requested:
            scopes = market.values["markets"]
            transient = sorted(set(scopes["online"]) | set(scopes["offline"]))
            comparable = market.values["online"] is not None and market.values["offline"] is not None
            historical = (read("stay_pace_reference", earliest_stay_date=capture_day - timedelta(days=364),
                               lead_days=lead_days, weekday=day.isoweekday(), markets=transient, market_count=len(transient))
                          if comparable and not market.values["overlapping_groups"] else [])
            sections["transient_pace"] = _pace(market, historical, lead_days)
        for name, empirical in (("model", False), ("empirical", True)):
            section = name + "_prediction"
            if not requested or section in requested:
                sections[section] = _prediction(
                    read("stay_" + section), empirical=empirical, slot_end=slot_end,
                    zone=source_zone(ontology.sources, "stay_" + name)[0], total_market=total_market)
        if not requested or "room_balance" in requested:
            sections["room_balance"] = _room_balance(read("stay_room_forecast"))
            sections["room_balance"].quality_flags.append("config_current_only")
        if requested:
            return hotel, sections
        listing_rows = read("stay_posted_prices")
        listings = _posted_prices(listing_rows)
        limits = _limits(read("stay_price_limits"), market.values["hotel_total"], slot_end)
        competitors = EvidenceSection(
            source=("public.platform_price + public.compet_hotel_basic + public.tiered_anchor_config + "
                    "public.hotel_compet_relationship + etl.compet_hotel_pricing"),
            rows=read("stay_competitors"), values=dict(current_tiers=read("stay_tiers"), anchor=None, currency=None),
            quality_flags=["comparison_unverified", "currency_unknown", "config_current_only"],
            missing_reason="当前名单不能证明历史分层。缺产品条款映射、原币、可订状态和首次可见时间，禁止计算锚价。")
        execution = EvidenceSection(
            source="public.price_command", rows=read("stay_commands"), values=dict(effective_price=None),
            quality_flags=["execution_unverified"], missing_reason="当日档前指令及核验值不能单独证明产品渠道生效价。")
        inventory = EvidenceSection(
            source="public.room_type_inventory + etl.room_inventory", rows=read("stay_inventory"),
            values=dict(sellable_rooms=None), quality_flags=["sellable_unverified"],
            missing_reason="当前全店及房型可用数缺少历史版本、渠道约束与可售口径确认。")
        sections["source_checks"] = _source_checks(
            read, sections["room_balance"], competitors, inventory, execution, listing_rows)
        target = EvidenceSection(
            source="public.market_segment_budget", rows=read("stay_budget"),
            values=dict(online_target_rooms=None), quality_flags=["target_unverified"],
            missing_reason="当前预算间夜不能代替指定抵达日线上目标。")
    limits.quality_flags = ["config_current_only"]
    sections.update(posted_prices=listings, price_limits=limits, competitor_quotes=competitors,
                    execution=execution, inventory=inventory, sales_target=target)
    return hotel, sections


def query_stay_evidence(ontology: Ontology, engine: Engine, *, hotel_id: int, stay_date: str,
                        observation: CaptureSlotObservation) -> StayEvidenceResult:
    hotel, sections = read_sections(ontology, engine, hotel_id=hotel_id, stay_date=stay_date, observation=observation)
    flags = list(dict.fromkeys(flag for section in sections.values() for flag in section.quality_flags))
    slot = CaptureSlotObservation.model_validate(observation)
    day = parse_date("stay_date", stay_date)
    return StayEvidenceResult(hotel_id=hotel_id, hotel_name=hotel["hotel_name"], stay_date=day, observation=slot,
                              days_before_arrival=(day - slot.capture_date).days, retrieved_at=datetime.now(timezone.utc),
                              ontology_version=ontology.version, quality_flags=flags,
                              quality_notes=ontology.flag_notes(flags), **sections)
