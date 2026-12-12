"""Build a local SQLite service from frozen evidence and isolated synthetic scenarios."""

import json
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import Date, DateTime, create_engine
from sqlalchemy.pool import StaticPool

from revmoment_ontology import CaseMetricEvidence
from revmoment_ontology.schema import metadata

FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures"
SAMPLE_NOTE = "样本服务，数据为冻结样本、合成数据和虚构酒店。"

TABLES = {
    "public.hotel_basic_config": "hotel_id INTEGER PRIMARY KEY, hotel_name TEXT, city_name TEXT, is_active BOOLEAN, total_rooms INTEGER",
    "public.hotel_segment_tree": (
        "hotel_id INTEGER, segment_code TEXT, segment_name TEXT, parent_code TEXT, "
        "level INTEGER, sort_order INTEGER, is_active BOOLEAN, created_at TIMESTAMP, "
        "updated_at TIMESTAMP, market_codes TEXT"
    ),
    "etl.otb_hourly_snapshots": (
        "id INTEGER PRIMARY KEY, hotel_id INTEGER, target_date DATE, capture_date DATE, "
        "capture_hour INTEGER, sub_market TEXT, otb_rooms INTEGER, created_at TIMESTAMP, updated_at TIMESTAMP"
    ),
    "public.sys_sugg_price": (
        'id INTEGER PRIMARY KEY, hotel_id INTEGER, target_date DATE, capture_date TIMESTAMP, task_id TEXT, '
        '"system_suggested_BAR_price" NUMERIC, "BAR_price" NUMERIC, pricing_context TEXT'
    ),
    "public.sys_sugg_price_explanation": "id INTEGER PRIMARY KEY, task_id TEXT, pricing_strategy TEXT, extra_data TEXT",
}


def load_sample_engine(directory: Path = FIXTURES, *, quote_counterexample: bool = False):
    def read(group, name):
        return json.loads((directory / group / f"{name}.json").read_text(encoding="utf-8"))

    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    metadata.create_all(engine)
    synthetic = read("synthetic", "business_synthetic")
    legacy = read("frozen", "legacy_decisions_35_20261212")
    snapshots = (read("frozen", "otb_hourly_35_20261212")["rows"] +
                 read("frozen", "otb_hourly_latest_20261217")["rows"])
    datasets = {
        "public.hotel_basic_config": read("frozen", "hotel_basic_config")["rows"] + synthetic["hotel_basic_config"],
        "public.hotel_segment_tree": read("frozen", "segment_tree")["rows"] + synthetic["hotel_segment_tree"],
        "etl.otb_hourly_snapshots": snapshots + synthetic["otb_hourly_snapshots"],
        "public.sys_sugg_price": legacy["decisions"],
        "public.sys_sugg_price_explanation": [
            {"id": row["id"], "task_id": row["task_id"], "pricing_strategy": row["pricing_strategy"],
             "extra_data": {"constraint_guardrail": row["constraint_guardrail"]}}
            for row in legacy["explanations"]
        ],
    }
    with engine.begin() as conn:
        conn.exec_driver_sql("ATTACH DATABASE ':memory:' AS public")
        conn.exec_driver_sql("ATTACH DATABASE ':memory:' AS etl")
        for name, ddl in TABLES.items():
            conn.exec_driver_sql(f"CREATE TABLE {name} ({ddl})")
            rows = datasets[name]
            if not rows:
                continue
            columns = ", ".join(f'"{key}"' for key in rows[0])
            placeholders = ", ".join("?" for _ in rows[0])
            conn.exec_driver_sql(f"INSERT INTO {name} ({columns}) VALUES ({placeholders})", [
                tuple(sqlite_value(key, row[key]) for key in rows[0]) for row in rows
            ])
        for name, rows in read("synthetic", "quotes_synthetic").items():
            table = metadata.tables[name]
            for row in rows:
                for column in table.columns:
                    if isinstance(column.type, DateTime) and row[column.name] is not None:
                        row[column.name] = datetime.fromisoformat(row[column.name])
                    elif isinstance(column.type, Date) and row[column.name] is not None:
                        row[column.name] = date.fromisoformat(row[column.name])
            conn.execute(table.insert(), rows)
        if quote_counterexample:
            conn.exec_driver_sql("UPDATE quote_observation SET price = 150, currency = 'USD' WHERE quote_id = 'q6'")
    return engine


def sqlite_value(key, value):
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    if key in {"capture_date", "created_at", "updated_at"} and isinstance(value, str) and "T" in value:
        return datetime.fromisoformat(value).isoformat(sep=" ", timespec="microseconds")
    return value


def load_workbook_case_metrics() -> dict[str, list[CaseMetricEvidence]]:
    path = FIXTURES / "workbook" / "case_metrics.json"
    cases: dict[str, list[CaseMetricEvidence]] = {}
    for row in json.loads(path.read_text(encoding="utf-8")):
        evidence = CaseMetricEvidence.model_validate(row)
        cases.setdefault(evidence.case_id, []).append(evidence)
    return cases
