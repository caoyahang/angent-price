"""Export the approved business evidence with the service's read-only connection."""

import argparse
import json
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from semantic_mcp.connection import business_engine, local_database_url

ROOT = Path(__file__).resolve().parents[1]
OTB_COLUMNS = "id, hotel_id, target_date, capture_date, capture_hour, sub_market, otb_rooms, created_at, updated_at"
QUERIES = {
    "otb_hourly_35_20261212": f"""
        SELECT {OTB_COLUMNS} FROM etl.otb_hourly_snapshots
        WHERE hotel_id = 35 AND target_date = DATE '2026-12-12'
          AND (capture_date, capture_hour) IN
              ((DATE '2026-12-03', 8), (DATE '2026-12-05', 20), (DATE '2026-12-05', 21))
        ORDER BY capture_date, capture_hour, sub_market
    """,
    "otb_hourly_latest_20261217": f"""
        WITH slots AS (
            SELECT DISTINCT ON (hotel_id) hotel_id, target_date, capture_date, capture_hour
            FROM etl.otb_hourly_snapshots
            WHERE hotel_id IN (33, 35, 38) AND target_date = DATE '2026-12-17'
            ORDER BY hotel_id, capture_date DESC, capture_hour DESC
        )
        SELECT {OTB_COLUMNS} FROM etl.otb_hourly_snapshots
        JOIN slots USING (hotel_id, target_date, capture_date, capture_hour)
        ORDER BY hotel_id, sub_market
    """,
    "segment_tree": """
        SELECT hotel_id, segment_code, segment_name, parent_code, level, sort_order,
               is_active, created_at, updated_at, market_codes
        FROM public.hotel_segment_tree WHERE hotel_id IN (33, 35, 38, 39)
        ORDER BY hotel_id, level, sort_order, segment_code
    """,
    "hotel_basic_config": """
        SELECT hotel_id, hotel_name, city_name, is_active, total_rooms
        FROM public.hotel_basic_config ORDER BY hotel_id
    """,
}
DECISIONS = """
    SELECT s.id, s.hotel_id, s.target_date, s.capture_date, s.task_id,
           s."system_suggested_BAR_price", s."BAR_price",
           jsonb_build_object(
               'otb_and_prediction', jsonb_build_object(
                   'latest_otb', s.pricing_context #> '{otb_and_prediction,latest_otb}',
                   'latest_prediction', s.pricing_context #> '{otb_and_prediction,latest_prediction}',
                   'segment_mapping', jsonb_build_object('public_segments',
                       s.pricing_context #> '{otb_and_prediction,segment_mapping,public_segments}'),
                   'segment_otb_trends', s.pricing_context #> '{otb_and_prediction,segment_otb_trends}',
                   'is_otb_incomplete', s.pricing_context #> '{otb_and_prediction,is_otb_incomplete}',
                   'otb_effective_date', s.pricing_context #> '{otb_and_prediction,otb_effective_date}'
               ),
               'observation_metadata', jsonb_build_object(
                   'collected_at', s.pricing_context #> '{observation_metadata,collected_at}')
           ) AS pricing_context
    FROM public.sys_sugg_price s
    JOIN public.sys_sugg_price anchor ON anchor.id = 145719
      AND s.hotel_id = anchor.hotel_id AND s.target_date = anchor.target_date
    ORDER BY s.capture_date, s.id
"""
EXPLANATIONS = """
    SELECT e.id, e.task_id, e.pricing_strategy,
           e.extra_data -> 'constraint_guardrail' AS constraint_guardrail
    FROM public.sys_sugg_price_explanation e
    WHERE EXISTS (
        SELECT 1 FROM public.sys_sugg_price s
        JOIN public.sys_sugg_price anchor ON anchor.id = 145719
          AND s.hotel_id = anchor.hotel_id AND s.target_date = anchor.target_date
        WHERE s.task_id = e.task_id
    )
    ORDER BY e.id
"""


def serialize(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    raise TypeError(type(value).__name__)


def fetch(conn, sql):
    try:
        return [dict(row) for row in conn.execute(text(sql)).mappings()]
    except SQLAlchemyError as exc:
        state = getattr(getattr(exc, "orig", None), "sqlstate", None)
        raise ValueError(f"样本查询失败，SQLSTATE={state or '未知'}") from exc


def check_targets(output: Path, names, *, force: bool = False) -> None:
    paths = [output / f"{name}.json" for name in names]
    existing = [path.name for path in paths if path.exists() or path.is_symlink()]
    if existing and not force:
        raise ValueError(f"拒绝覆盖已有样本：{'、'.join(existing)}。请用 --output 指向新目录，或加 --force。")


def validate_samples(files: dict) -> None:
    rows = files["otb_hourly_35_20261212"]["rows"]
    markets = {"DIS", "OTA", "_HOTEL_TOTAL_"}
    required_slots = (("2026-12-03", 8), ("2026-12-05", 20), ("2026-12-05", 21))
    for day, hour in required_slots:
        slot = {row["sub_market"]: row for row in rows
                if row["hotel_id"] == 35 and str(row["target_date"]) == "2026-12-12"
                and str(row["capture_date"]) == day and row["capture_hour"] == hour}
        missing = sorted(markets - slot.keys())
        if missing:
            raise ValueError(f"{day} {hour:02d} 时档缺少市场行：{'、'.join(missing)}。")
        if (day, hour) == required_slots[0]:
            expected = {"DIS": (10782797, 8), "OTA": (10782802, 30), "_HOTEL_TOTAL_": (10782793, 90)}
            if any((slot[market]["id"], slot[market]["otb_rooms"]) != expected[market] for market in markets):
                raise ValueError("08 时档对账源行 ID 或房数已变更，请核查。")

    legacy = files["legacy_decisions_35_20261212"]
    decisions = legacy["decisions"]
    anchor = next((row for row in decisions if row["id"] == 145719), None)
    if anchor is None:
        raise ValueError("首笔旧建议 145719 已缺失，请核查。")
    if not any(row["id"] != anchor["id"] and row["hotel_id"] == anchor["hotel_id"]
               and row["target_date"] == anchor["target_date"] for row in decisions):
        raise ValueError("首笔旧建议的同店同抵达日样本不足两笔。")
    if not anchor["task_id"] or not any(row["task_id"] == anchor["task_id"] for row in legacy["explanations"]):
        raise ValueError("首笔旧建议 145719 缺少同 task_id 的解释记录。")


def write_samples(output: Path, files: dict, exported_at: str, *, force: bool = False) -> None:
    validate_samples(files)
    check_targets(output, files, force=force)
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".freeze-", dir=output) as temporary:
        staging = Path(temporary)
        for name, data in files.items():
            path = staging / f"{name}.json"
            path.write_text(json.dumps({"exported_at": exported_at, **data}, default=serialize,
                                       ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        for name in files:
            filename = f"{name}.json"
            destination = output / filename
            if force:
                (staging / filename).replace(destination)
            else:
                # Publish the complete file without overwriting a target created since the check.
                try:
                    destination.hardlink_to(staging / filename)
                except FileExistsError:
                    check_targets(output, [name])
                    raise


def export(config: Path, output: Path, *, force: bool = False) -> None:
    check_targets(output, [*QUERIES, "legacy_decisions_35_20261212"], force=force)
    engine = business_engine(local_database_url(config))
    try:
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
            exported_at = datetime.now(timezone.utc).isoformat()
            files = {}
            for name, sql in QUERIES.items():
                rows = fetch(conn, sql)
                files[name] = {"sql": sql.strip(), "row_count": len(rows), "rows": rows}
            decisions = fetch(conn, DECISIONS)
            explanations = fetch(conn, EXPLANATIONS)
            files["legacy_decisions_35_20261212"] = {
                "sql": {"decisions": DECISIONS.strip(), "explanations": EXPLANATIONS.strip()},
                "row_count": {"decisions": len(decisions), "explanations": len(explanations)},
                "decisions": decisions,
                "explanations": explanations,
            }
    finally:
        engine.dispose()

    write_samples(output, files, exported_at, force=force)
    for name, data in files.items():
        print(f"{name}.json {data['row_count']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local-config", type=Path, default=ROOT / ".screct")
    parser.add_argument("--output", type=Path, default=ROOT / "tests" / "fixtures" / "frozen")
    parser.add_argument("--force", action="store_true", help="允许替换指定输出目录中已有的同名样本")
    args = parser.parse_args()
    try:
        export(args.local_config, args.output, force=args.force)
    except ValueError as exc:
        parser.exit(1, f"{exc}\n")
    except (OSError, KeyError, SQLAlchemyError) as exc:
        parser.exit(1, f"冻结失败（{type(exc).__name__}）。请检查配置、连接及源表权限。\n")
