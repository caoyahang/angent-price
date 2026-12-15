"""定价辅助计算：酒店当前配置房量。"""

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
