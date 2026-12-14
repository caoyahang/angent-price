"""Rooms on the books for one stay date, with separate retained-slot and historical questions."""

from collections import defaultdict
from datetime import date, datetime, time, timezone
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter, field_validator
from sqlalchemy.engine import Engine

from .entities import require_hotel
from .ontology import Ontology
from .otb_source import MarketRow, RetainedSlot, SegmentNode, read_retained_slot
from .parsing import parse_as_of, parse_date, source_zone
from .results import CaptureSlot, Result
from .segments import apply_ledger, branch_markets, market_subtotal


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class LatestObservation(Observation):
    kind: Literal["latest"] = "latest"


class CaptureSlotObservation(Observation):
    kind: Literal["capture_slot"] = "capture_slot"
    capture_date: date
    capture_hour: int = Field(strict=True, ge=0, le=23)

    @field_validator("capture_date", mode="before")
    @classmethod
    def valid_date(cls, value):
        if type(value) is date:
            return value
        return parse_date("capture_date", value)


class AsOfObservation(Observation):
    kind: Literal["as_of"] = "as_of"
    as_of: AwareDatetime

    @field_validator("as_of", mode="before")
    @classmethod
    def valid_instant(cls, value):
        if isinstance(value, datetime):
            return value
        return parse_as_of(value)


OtbObservation = Annotated[LatestObservation | CaptureSlotObservation | AsOfObservation, Field(discriminator="kind")]
_OBSERVATION = TypeAdapter(OtbObservation)
_VISIBILITY_REASON = "小时档记录当前留存的房量。整批快照首次可见时间及历史修订版本未经核实，无法还原决策截止时已知的房量。"


class BranchSubtotal(BaseModel):
    code: str
    name: str
    markets: list[str]
    subtotal: int | None = Field(ge=0)
    missing_markets: list[str]
    disputed: bool
    issue_ids: list[str]


class ExcludedMarket(BaseModel):
    market: str | None = None
    segment: str | None = None
    source_ids: list[int] = Field(default_factory=list)
    reason: str


class OtbResult(Result):
    hotel_id: int
    hotel_name: str
    stay_date: date
    observation: OtbObservation
    unit: Literal["rooms"] = "rooms"
    capture_slot: CaptureSlot | None = None
    retrieved_at: AwareDatetime
    visibility: Literal["historical_visibility_unverified"] = "historical_visibility_unverified"
    visibility_reason: str = _VISIBILITY_REASON
    online_rooms: int | None = Field(default=None, ge=0)
    total_rooms: int | None = Field(default=None, ge=0)
    online_missing_reason: str | None = None
    total_missing_reason: str | None = None
    online_evidence: list[MarketRow] = Field(default_factory=list)
    total_evidence: MarketRow | None = None
    segment_root: str
    market_scope: list[str] = Field(default_factory=list)
    segment_tree: list[SegmentNode] = Field(default_factory=list)
    branch_subtotals: list[BranchSubtotal] = Field(default_factory=list)
    excluded: list[ExcludedMarket] = Field(default_factory=list)


def retained_counts(ontology: Ontology, hotel_id: int, snapshot: RetainedSlot,
                     observation: LatestObservation | CaptureSlotObservation) -> dict:
    root = ontology.sources.roots(hotel_id).online
    nodes, children = snapshot.nodes, snapshot.children
    total_market = ontology.sources.table("otb_hourly").hotel_total_market
    if not total_market:
        raise ValueError("小时快照源缺少全店汇总代码。")
    scope = sorted(branch_markets(root, nodes, children) - {total_market}) if nodes else []
    flags = ["historical_visibility_unverified", "segment_mapping_current_only"]
    excluded = []
    reason = None
    if not nodes:
        flags.append("segment_not_defined")
        reason = f"门店树没有启用的分市场节点 {root}。"
    elif not scope:
        flags.append("segment_mapping_missing")
        reason = "线上散客节点没有登记可加总的市场代码。"
    for node in nodes.values():
        if not children[node.code] and not node.market_codes:
            if "segment_mapping_missing" not in flags:
                flags.append("segment_mapping_missing")
            reason = "门店树存在未登记市场代码的末级节点。"
            excluded.append(ExcludedMarket(segment=node.code, reason=f"{node.name}缺少市场代码。"))

    if isinstance(observation, CaptureSlotObservation):
        slot_start = datetime.combine(observation.capture_date, time(observation.capture_hour),
                                      source_zone(ontology.sources, "otb_hourly")[0])
        # Source wall times and the capture slot are interpreted in the same local zone.
        if any(datetime.fromisoformat(raw) > slot_start for node in nodes.values()
               for raw in (node.created_at, node.updated_at) if raw):
            flags.append("segment_mapping_changed_after_capture")

    by_market = defaultdict(list)
    for row in snapshot.market_rows:
        by_market[row.market].append(row)
    rooms: dict[str, int] = {}
    evidence = []
    missing_markets = []
    for market in scope:
        rows = by_market[market]
        evidence.extend(rows)
        if len(rows) > 1:
            message = "该小时档市场记录重复。"
        elif not rows or rows[0].rooms is None:
            missing_markets.append(market)
            message = "该小时档缺少记录或房数。"
        elif rows[0].rooms < 0:
            message = "该小时档市场在手房数为负。"
            reason = reason or message
        else:
            rooms[market] = rows[0].rooms
            continue
        excluded.append(ExcludedMarket(market=market, source_ids=[r.source_id for r in rows], reason=message))
    if snapshot.slot is None:
        flags.append("no_hourly_snapshot")
        reason = reason or "未找到所请求的小时档。"
    else:
        flags.extend(["source_timestamp_timezone_unverified", "batch_first_visibility_unverified"])
        if len(rooms) < len(scope):
            if missing_markets:
                flags.append("segment_market_data_missing")
            reason = reason or "该小时档存在缺行、重复市场行或空房数。"

    online_rooms = None if reason else sum(rooms.values())
    total_rows = by_market[total_market]
    total = total_rows[0] if len(total_rows) == 1 else None
    total_rooms = None
    total_reason = None
    if any(len(by_market[m]) > 1 for m in [*scope, total_market]):
        flags.append("duplicate_market_snapshot")
    if any(row.rooms is not None and row.rooms < 0 for row in evidence + total_rows):
        flags.append("negative_room_count")
    if total is None or total.rooms is None:
        total_reason = "该小时档全店汇总行重复。" if len(total_rows) > 1 else "该小时档缺少全店汇总行或房数。"
    elif total.rooms < 0:
        total_reason = "该小时档全店汇总房数为负。"
    else:
        total_rooms = total.rooms
    if total_reason:
        flags.append("hotel_total_unavailable")
        excluded.append(ExcludedMarket(market=total_market, source_ids=[r.source_id for r in total_rows], reason=total_reason))
    if any(r.updated_at_raw and r.created_at_raw and r.updated_at_raw > r.created_at_raw for r in evidence + total_rows):
        flags.append("revised_after_capture")

    branches = []
    for code in children[root]:
        markets, missing, subtotal = market_subtotal(code, nodes, children, rooms, total_market)
        branches.append({"code": code, "name": nodes[code].name, "markets": markets,
                         "subtotal": subtotal, "missing_markets": missing, "disputed": False, "issue_ids": []})
    notes = []
    apply_ledger(ontology.sources, hotel_id, scope, nodes, children, branches, online_rooms, flags, notes, rooms, total_market)
    return dict(capture_slot=snapshot.slot, online_rooms=online_rooms, total_rooms=total_rooms,
                online_missing_reason=reason, total_missing_reason=total_reason,
                online_evidence=evidence, total_evidence=total, market_scope=scope, excluded=excluded,
                segment_tree=list(nodes.values()), branch_subtotals=branches, quality_flags=flags,
                quality_notes=[*notes, *ontology.flag_notes(flags)])


def query_otb(ontology: Ontology, engine: Engine, *, hotel_id: int, stay_date: str,
              observation: OtbObservation) -> OtbResult:
    """Read online and hotel-wide room counts, at their common hotel and stay-date grain."""
    if type(hotel_id) is not int or hotel_id <= 0:
        raise ValueError("hotel_id 应为正整数。")
    day = parse_date("stay_date", stay_date)
    selected = _OBSERVATION.validate_python(observation)
    hotel = require_hotel(engine, hotel_id)
    if isinstance(selected, AsOfObservation):
        flags = ["historical_visibility_unverified"]
        counts = dict(online_missing_reason=_VISIBILITY_REASON, total_missing_reason=_VISIBILITY_REASON,
                      quality_flags=flags, quality_notes=ontology.flag_notes(flags))
    else:
        slot = selected if isinstance(selected, CaptureSlotObservation) else None
        snapshot = read_retained_slot(engine, ontology.sources, hotel_id, day,
                                      slot.capture_date if slot else None, slot.capture_hour if slot else None)
        counts = retained_counts(ontology, hotel_id, snapshot, selected)
    return OtbResult(hotel_id=hotel_id, hotel_name=hotel["hotel_name"], stay_date=day,
                     segment_root=ontology.sources.roots(hotel_id).online, observation=selected, ontology_version=ontology.version,
                     retrieved_at=datetime.now(timezone.utc), **counts)
