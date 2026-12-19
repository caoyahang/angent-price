"""One archive database per service process. Business startup never defaults to Docker."""

import json
import os
from ipaddress import ip_address
from pathlib import Path

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / ".local/database.json"
TABLES = (
    "decision.decision_run", "decision.decision_evidence", "decision.decision_judgment",
    "decision.decision_candidate", "decision.decision_result", "audit.mcp_call_log",
    "audit.rejected_write",
)
UPDATES = {
    "decision.decision_run": "status closed_at manifest manifest_hash close_reason",
    "audit.mcp_call_log": "status ended_at elapsed_ms error_code snapshot visible snapshot_hash "
                          "visible_hash fields finish_hash versions",
}
_runtime_dsn = None


def business_dsn():
    exception = None
    if "DECISION_DATABASE_URL" in os.environ:
        try:
            params = conninfo_to_dict(os.environ["DECISION_DATABASE_URL"])
        except psycopg.Error:
            raise ValueError("DECISION_DATABASE_URL 格式错误") from None
    else:
        try:
            params = json.loads(CONFIG.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise ValueError("请检查 decision-service/.local/database.json 是否存在且为有效 JSON") from None
        if not isinstance(params, dict) or set(params) - {
            "host", "hostaddr", "port", "dbname", "user", "password", "sslmode", "sslrootcert",
            "channel_binding", "allow_unencrypted_for",
        }:
            raise ValueError("database.json 字段不正确，请对照 README")
        if not params.get("password"):
            raise ValueError("请在 .local/database.json 填写留痕库运行账号密码")
        if not params.get("sslrootcert"):
            params.pop("sslrootcert", None)
        exception = params.pop("allow_unencrypted_for", None)
    if not all(isinstance(params.get(k), str) and params[k].strip() for k in ("host", "dbname", "user")):
        raise ValueError("请提供独立留痕库 host、dbname 和 user")
    mode = params.setdefault("sslmode", "verify-full")
    if mode == "disable" and exception is not None:
        # Explicit file-only exception. Never retry a failed TLS connection in plaintext.
        target = {k: params.get(k) for k in ("host", "port", "dbname", "user")}
        if (exception != target or params.get("hostaddr", target["host"]) != target["host"]
                or type(target["port"]) is not int or not 1 <= target["port"] <= 65535):
            raise ValueError("未加密连接授权与留痕目标不匹配")
        try:
            params["hostaddr"] = str(ip_address(target["host"]))
        except ValueError:
            raise ValueError("未加密连接仅接受单个固定 IP") from None
        params.update(require_auth="scram-sha-256", channel_binding="disable")
    elif mode not in ("verify-full", "verify-ca", "require"):
        raise ValueError("线上留痕连接请使用 TLS")
    try:
        return make_conninfo(**params)
    except (psycopg.Error, ValueError, TypeError):
        raise ValueError("留痕库连接参数无效") from None


def configure(environment):
    global _runtime_dsn
    if environment == "business":
        _runtime_dsn = business_dsn()
    elif environment == "synthetic":
        password = ROOT.parent / "decision-db/.local/revmoment_ai_writer"
        _runtime_dsn = make_conninfo(host="127.0.0.1", port=55432, dbname="revmoment_ai",
                                    user="revmoment_ai_writer", password=password.read_text().strip())
    else:
        raise ValueError("未知留痕环境")


def connect():
    # Isolated tests supply their own temporary DSN without starting the CLI.
    dsn = _runtime_dsn or os.getenv("DECISION_DATABASE_URL") or business_dsn()
    return psycopg.connect(dsn, row_factory=dict_row, connect_timeout=4)


def check_database():
    """Read catalog metadata only. Never migrate or insert probe rows."""
    with connect() as db:
        db.execute("SET TRANSACTION READ ONLY")
        for schema in ("decision", "audit"):
            if not db.execute(
                "SELECT has_schema_privilege(current_user, to_regnamespace(%s), 'USAGE') AS ok", (schema,)
            ).fetchone()["ok"]:
                raise ValueError(f"缺少 schema 或 USAGE 权限 {schema}")
        rows = db.execute("""
            SELECT t.name, t.oid IS NOT NULL AS present,
                   has_table_privilege(t.oid, 'SELECT') AND has_table_privilege(t.oid, 'INSERT') AS writable,
                   EXISTS (SELECT 1 FROM pg_trigger g WHERE g.tgrelid=t.oid
                           AND g.tgname='guard_archive' AND g.tgenabled IN ('O','A')) AS guarded
            FROM (SELECT name, to_regclass(name) AS oid FROM unnest(%s::text[]) AS names(name)) t
        """, (list(TABLES),)).fetchall()
        for row in rows:
            if not row["present"]:
                raise ValueError(f"留痕库缺表 {row['name']}，请核对 001 至 003 迁移")
            if not row["writable"]:
                raise ValueError(f"缺少 SELECT 或 INSERT 权限 {row['name']}")
            if row["name"] != "audit.rejected_write" and not row["guarded"]:
                raise ValueError(f"缺少有效的 guard_archive 触发器 {row['name']}")
        for table, columns in UPDATES.items():
            result = db.execute("""
                SELECT bool_and(has_column_privilege(%s, col, 'UPDATE')) AS ok
                FROM unnest(%s::text[]) AS columns(col)
            """, (table, columns.split())).fetchone()
            if not result["ok"]:
                raise ValueError(f"缺少留痕状态列 UPDATE 权限 {table}")
