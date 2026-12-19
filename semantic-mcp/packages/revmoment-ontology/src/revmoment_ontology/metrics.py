"""定价辅助计算：酒店当前配置房量、同币种试价的房费收入保本比例。"""

from math import isfinite

from sqlalchemy.engine import Engine

from .entities import require_hotel
from .ontology import Ontology
from .results import ScalarResult


def configured_room_count(ontology: Ontology, engine: Engine, hotel_id: int) -> ScalarResult:
    hotel = require_hotel(engine, hotel_id)
    source = ontology.sources.table("hotel_config")
    rooms = hotel["total_rooms"]
    flags = ["config_current_only"]
    return ScalarResult(
        metric="configured_room_count", unit="rooms", hotel_id=hotel_id, value=rooms,
        missing_reason="酒店基础配置未登记总房间数。" if rooms is None else None,
        evidence=[{"source": source.table, "source_id": hotel_id, "column": "total_rooms", "rooms": rooms}],
        ontology_version=ontology.version, quality_flags=flags, quality_notes=ontology.flag_notes(flags),
    )


def breakeven_volume_lift(ontology: Ontology, current_price: float, candidate_price: float) -> ScalarResult:
    """两个输入使用相同币种、税费和渠道口径。"""
    if not all(isfinite(p) and p > 0 for p in (current_price, candidate_price)):
        raise ValueError("两个价格均须为有限正数")
    if candidate_price >= current_price:
        raise ValueError("候选价须低于现价才能计算降价保本门槛")
    flags = ["assumes_same_commission_no_other_costs"]
    return ScalarResult(
        metric="breakeven_volume_lift", unit="ratio", value=round(current_price / candidate_price - 1, 4),
        evidence=[{"formula": "现价 ÷ 候选价 − 1", "current_price": current_price,
                   "candidate_price": candidate_price}],
        ontology_version=ontology.version, quality_flags=flags, quality_notes=["假设两种价格佣金率相同，未计其他变动成本及退订重订。该结果用于房费收入的初步对照。"],
    )
