"""Queries against the business entity tables."""

from sqlalchemy import text
from sqlalchemy.engine import Engine

from .decisions import LEGACY_FLAGS, find_decisions
from .ontology import Ontology
from .queries import load_sql
from .results import EntityResult


def find_hotel(engine: Engine | None, query: str) -> tuple[list[dict], bool, str | None]:
    query = query.strip()
    if not query or engine is None:
        return [], False, "请提供酒店名称或数字 ID，并确认已连接业务数据库。"
    numeric = query.isdecimal()
    lookup_id = int(query.lstrip("0") or "0") if numeric and len(query.lstrip("0")) <= 10 else None
    if numeric and (lookup_id is None or lookup_id > 2_147_483_647):
        return [], False, "未找到该酒店，请核对酒店 ID。"
    short_name = query.removesuffix("酒店")
    escaped = query.replace("!", "!!").replace("%", "!%").replace("_", "!_")
    with engine.connect() as conn:
        rows = conn.execute(text(load_sql("find_hotel")), {
            "lookup_id": lookup_id, "query": query, "short_name": short_name,
            "full_name": f"{short_name}酒店", "pattern": f"%{escaped}%" if len(query) >= 2 else None,
        }).mappings().all()
    matches = [{
        "entity_type": "hotel", "hotel_id": row["hotel_id"], "name": row["name"],
        "city": row["city"], "is_active": bool(row["is_active"]),
        "match": ("id", "exact", "short_name", "contains")[row["rank"] - 1],
        "source": "public.hotel_basic_config",
    } for row in rows[:20]]
    ambiguous = bool(rows and rows[0]["active_matches"] > 1)
    hints = []
    if ambiguous:
        hints.append("匹配到多家酒店，请先向用户确认是哪一家，再取数")
    if len(rows) > 20:
        hints.append("仅显示前 20 条，请缩小查询范围")
    if not rows:
        hints.append("未找到酒店，请核对名称或 ID")
    return matches, ambiguous, "。".join(hints) or None


def require_hotel(engine: Engine | None, hotel_id: int) -> dict:
    if engine is None:
        raise ValueError("该指标需要连接业务数据库")
    with engine.connect() as conn:
        hotel = conn.execute(text("""
            SELECT hotel_id, hotel_name, is_active, total_rooms
            FROM public.hotel_basic_config WHERE hotel_id = :hotel_id
        """), {"hotel_id": hotel_id}).mappings().one_or_none()
    if hotel is None:
        raise ValueError(f"没有 hotel_id={hotel_id} 的酒店，请先用 get_entity 按酒店名称查询 ID")
    if not hotel["is_active"]:
        raise ValueError(f"酒店 {hotel_id}（{hotel['hotel_name']}）未启用，暂不提供数据")
    return dict(hotel)


def get_entity(ontology: Ontology, engine: Engine | None, entity_type: str, *,
               query: str | None = None, source_id: int | None = None,
               task_id: str | None = None, hotel_id: int | None = None,
               stay_date: str | None = None, before: str | None = None) -> dict:
    """按业务主键或名称查询酒店和历史定价决策。"""
    flags, notes = [], []
    ambiguous = False
    if entity_type == "hotel":
        if not query or not query.strip():
            raise ValueError("酒店查询需要 query，例如北京泛太平洋")
        matches, ambiguous, hint = find_hotel(engine, query)
    elif entity_type == "decision":
        matches, hint, notes = find_decisions(
            ontology, engine, source_id=source_id, task_id=task_id,
            hotel_id=hotel_id, stay_date=stay_date, before=before,
        )
        flags = LEGACY_FLAGS
    else:
        raise ValueError(f"暂不支持 entity_type={entity_type}，例如 entity_type=hotel 或 decision")
    return EntityResult(
        entity_type=entity_type, query=query, matches=matches, ambiguous=ambiguous,
        hint=hint, quality_flags=flags, quality_notes=[*notes, *ontology.flag_notes(flags)],
        ontology_version=ontology.version,
    ).model_dump()
