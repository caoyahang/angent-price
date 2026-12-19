"""Each run owns an isolated, randomly named loopback database."""

import sys
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "decision-db"))
import local
from decision_service.contracts import (
    Begin,
    Create,
    Finish,
    Judgment,
    Submit,
)
from decision_service.service import execute
from decision_service.store import Principal
from revmoment_ontology.decision_policy import (
    DEMO_PRODUCT,
    POLICY,
    RESPONSE,
    VERSION,
    project,
)


@pytest.fixture(scope="session", autouse=True)
def isolated():
    name = "decision_test_" + uuid4().hex

    def url(user):
        return make_conninfo(
            host="127.0.0.1",
            port=55432,
            user=user,
            dbname=name,
            password=(local.root / user).read_text().strip(),
        )

    with local.connect("postgres") as c:
        c.execute(f"CREATE DATABASE {name} OWNER revmoment_ai_owner").close()
    try:
        with psycopg.connect(url(local.roles[0])) as c:
            for schema in ("audit", "decision"):
                c.execute(f"CREATE SCHEMA {schema}")
                c.execute(f"GRANT USAGE ON SCHEMA {schema} TO revmoment_ai_writer")
                c.execute(
                    f"ALTER DEFAULT PRIVILEGES IN SCHEMA {schema} GRANT SELECT,INSERT ON TABLES TO revmoment_ai_writer"
                )
            for script in (
                "001_decision.sql",
                "local_grants.sql",
                "002_business.sql",
                "003_rejected_write.sql",
            ):
                c.execute((ROOT / "decision-db/migrations" / script).read_text())
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("DECISION_DATABASE_URL", url(local.roles[1]))
            yield url(local.roles[0])
    finally:
        with local.connect("postgres") as c:
            c.execute(f"DROP DATABASE {name}")


def who(mode="reconciliation", role="agent", env="synthetic"):
    return Principal("demo", 35, env, mode, role)


def creation(p, **changes):
    body = {
        "request_id": str(uuid4()),
        "mode": p.mode,
        "trigger_type": "routine",
        "reason": "review",
        "versions": {"skill": "skill-1", "policy": "p1", "config": "c1"},
        "hotel_id": p.hotel,
        "product": DEMO_PRODUCT
        if p.env == "synthetic"
        else DEMO_PRODUCT | {"channel": "test", "product_id": "test"},
        "stay_date": "2026-12-17",
        "decision_as_of": "2026-12-12T19:13:00+08:00",
    }
    return Create(**(body | changes))


def new(p, **changes):
    return execute(p, "create", creation(p, **changes))["decision_id"]


def otb(n):
    return {
        "ontology_version": VERSION,
        "online_rooms": 26,
        "online_evidence": [{"source_id": 1}, {"source_id": 2}],
        "total_rooms": n,
        "total_evidence": {"source_id": 11168781},
        "segment_tree": [],
        "capture_slot": {"capture_date": "2026-12-05", "capture_hour": 21},
    }


def start(p, did, tool="query_otb", args=None):
    producer = who(p.mode, "producer", p.env)
    args = args or {"hotel_id": 35, "observation": {"kind": "latest"}, "stay_date": "2026-12-17"}
    req = Begin(
        decision_id=did,
        tool=tool,
        arguments=args,
        policy=POLICY,
        response_schema=RESPONSE,
        source_env=p.env,
        ontology=VERSION,
        code="test",
    )
    cid = str(uuid4())
    ctx = execute(producer, "begin", req, cid)
    return producer, cid, req, ctx


def finish(started, snapshot):
    producer, cid, req, ctx = started
    view, fields = project(req.tool, req.arguments, snapshot, ctx)
    f = Finish(snapshot=snapshot, visible=view, fields=fields, elapsed_ms=4)
    execute(producer, "finish", f, cid)
    return f


def judge(p, did, cid, mapping=None):
    return execute(
        p,
        "judgment",
        Judgment(
            request_id=str(uuid4()),
            judgment_type="review",
            reason="test",
            conclusion="ok",
            rule_refs=[{"rule_id": "r", "condition": "test", "hit": True, "version": "v1"}],
            evidence_refs=[
                {"call_id": cid, "pointer": key, "purpose": use, "role": "support"}
                for key, use in (mapping or {"/total_rooms": "reconciliation"}).items()
            ],
        ),
        did,
    )


def report(p, did):
    return execute(p, "result", Submit(request_id="report", action="report", reason="checked"), did)
