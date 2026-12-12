"""Read a property's current market tree and the rows of one retained observation slot."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
import json
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import Date, DateTime, bindparam, text
from sqlalchemy.engine import Engine

from .ontology import Sources
from .parsing import timestamp_evidence
from .queries import load_sql
from .results import CaptureSlot


class SourceTimes(BaseModel):
    created_at_raw: str | None
    updated_at_raw: str | None
    created_at: str | None
    updated_at: str | None
    timezone: str
    timezone_source: str
    timezone_status: Literal["verified", "unverified"]


class MarketRow(SourceTimes):
    source: str
    source_id: int
    market: str
    rooms: int | None


class SegmentNode(SourceTimes):
    code: str
    name: str
    parent: str | None
    market_codes: list[str]


@dataclass(frozen=True)
class RetainedSlot:
    slot: CaptureSlot | None
    market_rows: list[MarketRow]
    nodes: dict[str, SegmentNode]
    children: dict[str, list[str]]


def read_retained_slot(engine: Engine, sources: Sources, hotel_id: int, stay_date: date,
                       capture_date: date | None, capture_hour: int | None) -> RetainedSlot:
    tree_query = text(load_sql("segment_subtree")).columns(created_at=DateTime, updated_at=DateTime)
    slot_query = text(load_sql("segment_otb")).bindparams(
        bindparam("stay_date", type_=Date), bindparam("capture_date", type_=Date),
    ).columns(capture_date=Date, created_at=DateTime, updated_at=DateTime)

    with engine.connect() as conn:
        if conn.dialect.name == "postgresql":
            conn = conn.execution_options(isolation_level="REPEATABLE READ")
        tree = conn.execute(tree_query, {"hotel_id": hotel_id, "root_code": sources.roots(hotel_id).online}).mappings().all()
        rows = conn.execute(slot_query, {"hotel_id": hotel_id, "stay_date": stay_date,
                                         "capture_date": capture_date, "capture_hour": capture_hour}).mappings().all()

    return parse_retained_slot(sources, hotel_id, tree, rows)


def parse_retained_slot(sources, hotel_id, tree, rows):
    """Use only the online subtree even when the caller loaded all markets."""
    root = sources.roots(hotel_id).online
    descendants = defaultdict(list)
    for row in tree:
        descendants[row["parent_code"]].append(row["segment_code"])
    selected = set()
    pending = [root]
    while pending:
        code = pending.pop()
        if code not in selected:
            selected.add(code)
            pending.extend(descendants[code])
    nodes = {}
    children = defaultdict(list)
    for row in tree:
        code = row["segment_code"]
        if code not in selected:
            continue
        if code in nodes:
            raise ValueError(f"门店树节点 {code} 重复，请核对节点与父级。")
        markets = row["market_codes"]
        if isinstance(markets, str):
            markets = json.loads(markets)
        nodes[code] = SegmentNode(
            code=code, name=row["segment_name"], parent=row["parent_code"], market_codes=markets or [],
            **timestamp_evidence({k: row[k] for k in ("created_at", "updated_at")}, sources, "segment_tree"),
        )
        if code != root:
            children[row["parent_code"]].append(code)
    if root in nodes and nodes[root].parent in nodes:
        raise ValueError("门店树的线上散客节点存在循环，请核对父级。")

    slot = None
    if rows:
        slot = CaptureSlot(capture_date=rows[0]["capture_date"].isoformat(), capture_hour=rows[0]["capture_hour"])
    source = sources.table("otb_hourly")
    market_rows = [MarketRow(source=source.table, source_id=row["id"], market=row["sub_market"], rooms=row["otb_rooms"],
                             **timestamp_evidence({k: row[k] for k in ("created_at", "updated_at")}, sources, "otb_hourly"))
                   for row in rows]
    return RetainedSlot(slot, market_rows, nodes, children)
