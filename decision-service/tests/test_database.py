"""Configuration checks only. Can run with pytest --noconftest tests/test_database.py."""

import json
from unittest.mock import MagicMock

import pytest
from psycopg.conninfo import conninfo_to_dict

from decision_service import database


@pytest.fixture
def config(tmp_path, monkeypatch):
    path = tmp_path / "database.json"
    monkeypatch.setattr(database, "CONFIG", path)
    monkeypatch.setattr(database, "_runtime_dsn", None)
    monkeypatch.delenv("DECISION_DATABASE_URL", raising=False)
    monkeypatch.setattr(database.psycopg, "connect", MagicMock())
    return path


def test_no_local_fallback(config):
    with pytest.raises(ValueError):
        database.configure("business")
    config.write_text('{"host":"","password":"example"}')
    with pytest.raises(ValueError):
        database.configure("business")
    database.psycopg.connect.assert_not_called()


def test_file_and_override(config, monkeypatch):
    params = dict(host="archive.invalid", port=5432, dbname="archive", user="writer",
                  password="quote' @:/%", sslrootcert="")
    config.write_text(json.dumps(params))
    database.configure("business")
    database.connect()
    actual = conninfo_to_dict(database.psycopg.connect.call_args.args[0])
    assert actual["password"] == params["password"]
    assert actual["sslmode"] == "verify-full" and "sslrootcert" not in actual
    monkeypatch.setenv("DECISION_DATABASE_URL", "postgresql://writer@new.invalid/archive")
    assert conninfo_to_dict(database.business_dsn())["host"] == "new.invalid"
    monkeypatch.setenv("DECISION_DATABASE_URL", "")
    with pytest.raises(ValueError):
        database.configure("business")


def test_check_reads_catalog_only(config):
    config.write_text('{"host":"archive.invalid","dbname":"archive","user":"writer","password":"example"}')
    database.configure("business")
    db = database.psycopg.connect.return_value.__enter__.return_value
    db.execute.return_value.fetchone.return_value = {"ok": True}
    tables = [dict(name=name, present=True, writable=True, guarded=True) for name in database.TABLES]
    db.execute.return_value.fetchall.return_value = tables
    database.check_database()
    queries = [call.args[0].strip() for call in db.execute.call_args_list]
    assert queries[0] == "SET TRANSACTION READ ONLY"
    assert all(q.startswith("SELECT") for q in queries[1:])
    tables[0]["guarded"] = False
    with pytest.raises(ValueError, match="guard_archive"):
        database.check_database()


def test_fixed_address_keeps_tls_identity(config):
    params = dict(host="archive.invalid", hostaddr="192.0.2.5", dbname="archive", user="writer",
                  password="example", sslmode="verify-full", sslrootcert="/example/archive.crt",
                  channel_binding="require")
    config.write_text(json.dumps(params))
    assert conninfo_to_dict(database.business_dsn()) == params


def test_unencrypted_requires_explicit_target_and_scram(config, monkeypatch):
    target = dict(host="192.0.2.5", port=10084, dbname="archive", user="writer")
    settings = dict(target, password="example", sslmode="disable")
    config.write_text(json.dumps(settings))
    with pytest.raises(ValueError):
        database.business_dsn()
    settings["allow_unencrypted_for"] = target
    config.write_text(json.dumps(settings))
    params = conninfo_to_dict(database.business_dsn())
    assert params["require_auth"] == "scram-sha-256" and params["hostaddr"] == target["host"]
    for k, v in dict(host="192.0.2.7", hostaddr="192.0.2.8", port=5432, dbname="other", user="other").items():
        config.write_text(json.dumps(settings | {k: v}))
        with pytest.raises(ValueError):
            database.business_dsn()
    monkeypatch.setenv("DECISION_DATABASE_URL", "postgresql://writer@192.0.2.5:10084/archive?sslmode=disable")
    with pytest.raises(ValueError):
        database.business_dsn()
