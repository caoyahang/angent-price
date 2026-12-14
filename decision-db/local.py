"""Provision and verify only the Mac loopback development database."""
import os
import secrets
import sys
from pathlib import Path

import psycopg
from psycopg import sql

root = Path(__file__).resolve().parent / ".local"
roles = ["revmoment_ai_owner", "revmoment_ai_writer", "revmoment_ai_reader"]
schemas = ["semantic", "decision", "audit", "feedback"]


def prepare():
    os.umask(0o077)
    root.mkdir(exist_ok=True)
    for name in ["admin", *roles]:
        if not (root / name).exists():
            with (root / name).open("x") as f:
                f.write(secrets.token_hex(24) + "\n")


def connect(user):
    key = "admin" if user == "postgres" else user
    return psycopg.connect(host="127.0.0.1", port=55432, dbname="revmoment_ai", user=user,
                           password=(root / key).read_text().strip(), sslmode="disable",
                           connect_timeout=5, autocommit=True)


def bootstrap():
    with connect("postgres") as db, db.transaction():
        for user in roles:
            if not db.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (user,)).fetchone():
                db.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(user), sql.Literal((root / user).read_text().strip())))
        db.execute("ALTER DATABASE revmoment_ai OWNER TO revmoment_ai_owner")
        db.execute("REVOKE ALL ON DATABASE revmoment_ai FROM PUBLIC")
        db.execute("GRANT CONNECT ON DATABASE revmoment_ai TO revmoment_ai_writer, revmoment_ai_reader")
        db.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
    with connect(roles[0]) as db, db.transaction():
        for schema in schemas:
            db.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
            db.execute(f"GRANT USAGE ON SCHEMA {schema} TO revmoment_ai_reader, revmoment_ai_writer")
            prefix = f"ALTER DEFAULT PRIVILEGES IN SCHEMA {schema} GRANT "
            db.execute(prefix + "SELECT ON TABLES TO revmoment_ai_reader")
            if schema != "semantic":
                db.execute(prefix + "SELECT, INSERT ON TABLES TO revmoment_ai_writer")
                db.execute(prefix + "USAGE ON SEQUENCES TO revmoment_ai_writer")


def check():
    with connect(roles[0]) as owner, connect(roles[1]) as writer, connect(roles[2]) as reader:
        print(owner.execute("SELECT current_database(), current_setting('server_version'), "
                            "current_setting('TimeZone'), current_setting('server_encoding')").fetchone())
        table = "decision.probe_" + secrets.token_hex(8)
        owner.execute(f"CREATE TABLE {table} (id bigint GENERATED ALWAYS AS IDENTITY, payload jsonb)")
        try:
            writer.execute(f"INSERT INTO {table}(payload) VALUES (%s)", ('{"event":"开发验证"}',))
            assert reader.execute(f"SELECT payload FROM {table}").fetchone()[0] == {"event": "开发验证"}
            for conn, query in [(reader, f"INSERT INTO {table} DEFAULT VALUES"),
                                (writer, f"DELETE FROM {table}"), (writer, f"ALTER TABLE {table} ADD x int")]:
                try:
                    conn.execute(query)
                except psycopg.errors.InsufficientPrivilege:
                    continue
                raise AssertionError("unexpected permission")
            print("JSONB insert/read and permission checks passed")
        finally:
            owner.execute(f"DROP TABLE {table}")


if __name__ == "__main__":
    {"prepare": prepare, "bootstrap": bootstrap, "check": check}[sys.argv[1]]()
