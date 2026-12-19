"""Collect fingerprints for named SQL executed during a decision call."""
from contextvars import ContextVar
from functools import cache
from hashlib import sha256
from pathlib import Path

SQL_DIR = Path(__file__).parent / "sql"
fingerprints = ContextVar("fingerprints", default=None)


@cache
def _load(name):
    return (SQL_DIR / f"{name}.sql").read_text(encoding="utf-8")


def load_sql(name: str) -> str:
    query = _load(name)
    active = fingerprints.get()
    if active is not None:
        active[name] = sha256(query.encode()).hexdigest()
    return query
