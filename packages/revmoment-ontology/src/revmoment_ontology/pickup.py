"""Net change in one market's retained room counts between two capture slots."""

from datetime import date, datetime, timezone
from typing import Literal

from pydantic import AwareDatetime, BaseModel
from sqlalchemy import Date, DateTime, bindparam, text
from sqlalchemy.engine import Engine

from .entities import require_hotel
from .ontology import Ontology
from .otb import CaptureSlotObservation
from .otb_source import MarketRow
from .parsing import parse_date, timestamp_evidence
from .queries import load_sql
from .results import Result


class PickupEndpoint(BaseModel):
    slot: CaptureSlotObservation
    rooms: int | None = None
    evidence: list[MarketRow]
    missing_reason: Literal["missing_market_row", "duplicate_market_snapshot", "missing_room_count",
                            "negative_room_count"] | None = None


class NetPickupResult(Result):
    hotel_id: int
    hotel_name: str
    stay_date: date
    market: str
    start: PickupEndpoint
    end: PickupEndpoint
    unit: Literal["rooms"] = "rooms"
    net_pickup_rooms: int | None
    retrieved_at: AwareDatetime
    first_visible_at: AwareDatetime | None = None
    visibility: Literal["historical_visibility_unverified"] = "historical_visibility_unverified"
    attribution_note: str = "小时档只能证明房量净变化。核实取消、改期或其他调整需要订单变更明细。"


def _endpoint(slot: CaptureSlotObservation, rows: list[MarketRow]) -> PickupEndpoint:
    if not rows:
        return PickupEndpoint(slot=slot, evidence=rows, missing_reason="missing_market_row")
    if len(rows) > 1:
        return PickupEndpoint(slot=slot, evidence=rows, missing_reason="duplicate_market_snapshot")
    rooms = rows[0].rooms
    if rooms is None:
        return PickupEndpoint(slot=slot, evidence=rows, missing_reason="missing_room_count")
    if rooms < 0:
        return PickupEndpoint(slot=slot, evidence=rows, missing_reason="negative_room_count")
    return PickupEndpoint(slot=slot, evidence=rows, rooms=rooms)


def query_net_pickup(ontology: Ontology, engine: Engine, *, hotel_id: int, stay_date: str,
                     start_slot: CaptureSlotObservation, end_slot: CaptureSlotObservation,
                     market: str | None = None) -> NetPickupResult:
    """Compare two retained slots in the whole hotel or one exact source market."""
    if type(hotel_id) is not int or hotel_id <= 0:
        raise ValueError("hotel_id 应为正整数。")
    day = parse_date("stay_date", stay_date)
    start_slot = CaptureSlotObservation.model_validate(start_slot)
    end_slot = CaptureSlotObservation.model_validate(end_slot)
    start_key = start_slot.capture_date, start_slot.capture_hour
    end_key = end_slot.capture_date, end_slot.capture_hour
    if start_key >= end_key:
        raise ValueError("起始档必须早于结束档。")
    source = ontology.sources.table("otb_hourly")
    market_code = source.hotel_total_market if market is None else market.strip()
    if not market_code:
        raise ValueError("请提供非空的源市场代码，查全店时省略 market。")
    hotel = require_hotel(engine, hotel_id)
    query = text(load_sql("net_pickup_slots")).bindparams(
        bindparam("stay_date", type_=Date), bindparam("start_date", type_=Date), bindparam("end_date", type_=Date),
    ).columns(capture_date=Date, created_at=DateTime, updated_at=DateTime)
    evidence = {start_key: [], end_key: []}
    with engine.connect() as conn:
        for row in conn.execute(query, {"hotel_id": hotel_id, "stay_date": day, "market": market_code,
                                       "start_date": start_key[0], "start_hour": start_key[1],
                                       "end_date": end_key[0], "end_hour": end_key[1]}).mappings():
            evidence[row["capture_date"], row["capture_hour"]].append(
                MarketRow(source=source.table, source_id=row["id"], market=row["sub_market"], rooms=row["otb_rooms"],
                          **timestamp_evidence({key: row[key] for key in ("created_at", "updated_at")},
                                               ontology.sources, "otb_hourly"))
            )
    start = _endpoint(start_slot, evidence[start_key])
    end = _endpoint(end_slot, evidence[end_key])
    delta = end.rooms - start.rooms if start.rooms is not None and end.rooms is not None else None
    flags = ["historical_visibility_unverified", "batch_first_visibility_unverified"]
    if start.evidence or end.evidence:
        flags.append("source_timestamp_timezone_unverified")
    return NetPickupResult(hotel_id=hotel_id, hotel_name=hotel["hotel_name"], stay_date=day, market=market_code,
                           start=start, end=end, net_pickup_rooms=delta, retrieved_at=datetime.now(timezone.utc),
                           ontology_version=ontology.version, quality_flags=flags,
                           quality_notes=ontology.flag_notes(flags))
