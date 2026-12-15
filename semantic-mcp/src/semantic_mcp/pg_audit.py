"""PostgreSQL 工具调用留痕：写入独立审计库（如 revmoment_ai.audit）。"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import MetaData, create_engine, text
from sqlalchemy.engine import Engine, URL

from .schema import tool_call_log as _tool_call_log


def audit_engine(db_url: URL) -> Engine:
    """只写连接池：不加只读事务，允许向审计库写入。"""
    db_url = db_url.set(drivername="postgresql+psycopg")
    connect_args = {
        "sslmode": db_url.query.get("sslmode", "require"),
        "connect_timeout": 5,
        "application_name": "revmoment_semantic_mcp_audit",
        "options": "-c statement_timeout=5000",
    }
    return create_engine(db_url, connect_args=connect_args, pool_pre_ping=True, pool_recycle=3600)


class PgCallLog:
    """把工具调用留痕写入审计库的指定 schema（默认 audit.tool_call_log）。"""

    def __init__(self, engine: Engine, schema: str = "audit") -> None:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", schema):
            raise ValueError(f"非法 schema 名: {schema!r}")
        self.engine = engine
        self.schema = schema
        metadata = MetaData()
        self.table = _tool_call_log.to_metadata(metadata, schema=schema)
        with engine.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))
        metadata.create_all(engine)

    def save(self, tool: str, arguments: dict[str, Any], result: dict[str, Any],
             ontology_version: str, decision_id: str | None) -> dict[str, Any]:
        result = {**result, "call_id": str(uuid4())}
        if decision_id is not None:
            result["decision_id"] = decision_id
        with self.engine.begin() as conn:
            conn.execute(self.table.insert().values(
                call_id=result["call_id"],
                decision_id=decision_id,
                tool=tool,
                arguments=arguments,
                result=result,
                ontology_version=ontology_version,
                called_at=datetime.now(timezone.utc).replace(tzinfo=None),
            ))
        return result
