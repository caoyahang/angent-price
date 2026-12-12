"""Read local connection settings and open a read-only business database connection."""

import re
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine, URL


def local_database_url(directory: Path) -> URL:
    settings = {}
    for line in (directory / "db-info.txt").read_text(encoding="utf-8-sig").splitlines():
        row = re.fullmatch(r"\s*(Host|Port|Database|User)\s*[:：=]\s*(.+?)\s*", line, re.IGNORECASE)
        if row:
            settings[row[1].lower()] = row[2]
    return URL.create("postgresql+psycopg", username=settings["user"], host=settings["host"],
                      port=int(settings["port"]), database=settings["database"],
                      password=(directory / "db-pwd.txt").read_text().rstrip("\r\n"))


def business_engine(db_url: URL) -> Engine:
    connect_args = {}
    if db_url.get_backend_name() == "postgresql":
        db_url = db_url.set(drivername="postgresql+psycopg")
        connect_args = {
            "sslmode": db_url.query.get("sslmode", "require"),
            "connect_timeout": 5,
            "application_name": "revmoment_semantic_mcp",
            "options": "-c default_transaction_read_only=on -c statement_timeout=5000 -c lock_timeout=1000",
        }
    return create_engine(db_url, connect_args=connect_args, pool_pre_ping=True, pool_recycle=3600)
