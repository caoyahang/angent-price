"""本机试点的工具调用留存。"""

import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4


class CallLog:
    def __init__(self, path: Path) -> None:
        self.path = path
        fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS tool_call_log (
                    call_id TEXT PRIMARY KEY, decision_id TEXT, tool TEXT NOT NULL,
                    arguments TEXT NOT NULL, result TEXT NOT NULL,
                    ontology_version TEXT NOT NULL, called_at TEXT NOT NULL
                )
            """)

    def save(self, tool: str, arguments: dict[str, Any], result: dict[str, Any],
             ontology_version: str, decision_id: str | None) -> dict[str, Any]:
        result = {**result, "call_id": str(uuid4())}
        if decision_id is not None:
            result["decision_id"] = decision_id
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("""
                INSERT INTO tool_call_log
                    (call_id, decision_id, tool, arguments, result, ontology_version, called_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                result["call_id"], decision_id, tool, json.dumps(arguments, ensure_ascii=False),
                json.dumps(result, ensure_ascii=False), ontology_version,
                datetime.now(timezone.utc).isoformat(),
            ))
        return result
