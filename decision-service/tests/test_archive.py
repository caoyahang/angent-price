import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC
from uuid import uuid4

import psycopg
import pytest
from conftest import (
    creation,
    execute,
    finish,
    judge,
    new,
    otb,
    report,
    start,
    who,
)
from decision_service.contracts import Candidate, Replay, Submit
from decision_service.store import Conflict, connect
from revmoment_ontology.decision_policy import (
    PURPOSES,
    VERSION,
    training_inputs,
)


def replay(p, did, **args):
    return execute(p, "replay", Replay(request_id=str(uuid4()), **args), did)


def test_a01_two_versions():
    p = who()
    from decision_service.replay import compare
    from revmoment_ontology import load_ontology, query_otb
    from semantic_mcp.samples import load_sample_engine

    scope = {"stay_date": "2026-12-12", "decision_as_of": "2026-12-05T22:00:00+08:00"}
    did = new(p, **scope)
    engine = load_sample_engine()
    try:
        for n in (97, 98):
            if n == 98:
                with engine.begin() as db:
                    db.exec_driver_sql("UPDATE etl.otb_hourly_snapshots SET otb_rooms=98 WHERE id=11168781")
            args = {"hotel_id": 35, "stay_date": "2026-12-12", "observation": {"kind": "latest"}}
            s = start(p, did, args=args)
            result = query_otb(load_ontology(), engine, **args).model_dump(mode="json")
            assert result["total_rooms"] == n
            finish(s, result)
    finally:
        engine.dispose()
    judge(p, did, s[1])
    original = report(p, did)
    rp = who("reevaluate")
    child = new(rp, parent_decision_id=did, **scope)
    r = replay(rp, child, metric="hotel_otb", purpose="reconciliation")
    assert r["visible"]["value"] == 98 and r["original_call_id"] == s[1]
    judge(rp, child, r["call_id"], {"/value": "reconciliation"})
    report(rp, child)
    with connect() as db:
        assert compare(db, who(role="reviewer"), did, child)["same_inputs"]
    tp = who("trace")
    for count in [1, 2]:
        tid = new(tp, parent_decision_id=did, **scope)
        for n in range(count):
            assert (
                replay(tp, tid, tool="query_otb", arguments=s[2].arguments)["visible"]["total_rooms"]
                == 97 + n
            )
        assert report(tp, tid)["body"]["missing_calls"] == 2 - count
    assert execute(p, "get", did=did)["result"] == original


def test_a02_ambiguous_and_integrity(isolated):
    p = who()
    did = new(p)
    for n in (97, 98):
        s = start(p, did)
        finish(s, otb(n))
        judge(p, did, s[1])
    report(p, did)
    rp = who("reevaluate")
    child = new(rp, parent_decision_id=did)
    for metric, code in [("online_otb", "missing"), ("hotel_otb", "ambiguous")]:
        with pytest.raises(Conflict, match=code):
            replay(rp, child, metric=metric, purpose="reconciliation")
    # Simulate out-of-band corruption only in the disposable test database.
    with psycopg.connect(isolated) as db:
        db.execute("ALTER TABLE audit.mcp_call_log DISABLE TRIGGER guard_archive")
        db.execute("UPDATE audit.mcp_call_log SET snapshot='{}' WHERE call_id=%s", (s[1],))
        db.execute("ALTER TABLE audit.mcp_call_log ENABLE TRIGGER guard_archive")
    with pytest.raises(Conflict, match="corrupt"):
        replay(rp, child, metric="hotel_otb", purpose="reconciliation")


def test_a03_visibility():
    snap = {
        "ontology_version": VERSION,
        "metric_id": "model_forecast_rooms",
        "unit": "rooms",
        "value": 142,
        "quality_flags": ["prediction_after_slot"],
        "evidence": {"row": 212200, "summary": "142 rooms"},
    }
    for mode in ["reconciliation", "blind", "live"]:
        p = who(mode)
        did = new(p)
        s = start(p, did, "get_metric")
        f = finish(s, snap)
        assert ("142" in json.dumps(f.visible)) == (mode == "reconciliation")
        if mode == "blind":
            with pytest.raises(Conflict):
                execute(p, "get", did=did)
            with pytest.raises(Conflict):
                start(p, None)
            with pytest.raises(Conflict):
                start(p, did, "get_entity")


@pytest.mark.parametrize(
    "tool,snap,path,use",
    [
        (
            "get_metric",
            {"unit": "rooms", "metric_id": "room_balance", "value": 99, "evidence": {}},
            "/value",
            "inventory",
        ),
        (
            "breakeven_volume_lift",
            {"value": 0.1123, "evidence": [{"current_price": 1099}]},
            "/evidence/0/current_price",
            "baseline",
        ),
        ("breakeven_volume_lift", {"value": 0.1123}, "/value", "net"),
        (
            "query_comparable_quotes",
            {"anchor": None, "excluded": [{"amount": 150}]},
            "/excluded/0/amount",
            "comparison",
        ),
        (
            "get_metric",
            {"unit": "unknown", "metric_id": "posted_price", "value": 1051, "evidence": {}},
            "/value",
            "baseline",
        ),
    ],
)
def test_a04_invalid_purpose(tool, snap, path, use):
    p = who()
    did = new(p)
    s = start(p, did, tool)
    finish(s, dict(**snap, ontology_version=VERSION))
    with pytest.raises(Conflict, match="purpose_rejected"):
        judge(p, did, s[1], {path: use})


def test_a05_calculation():
    p = who("live")
    did = new(p)
    args = {"hotel_id": 35, "stay_date": "2026-12-17", "product_id": "DEMO-STD"}
    s = start(p, did, "training_inputs", args)
    finish(s, training_inputs(**args))
    j = judge(p, did, s[1], {"/" + k: v for k, v in PURPOSES.items()})

    def add(price, volume, extra=0):
        return execute(
            p,
            "candidate",
            Candidate(
                request_id=str(price),
                price=price,
                currency="CNY",
                judgment_ids=[j["judgment_id"]],
                kind="baseline" if price == 1099 else "alternative",
                evidence_ids=[x["evidence_id"] for x in j["body"]["evidence_refs"]],
                window="2h",
                expected_volume=volume,
                extra_loss=extra,
                assumptions="synthetic",
            ),
            did,
        )

    assert add(1099, 8)["body"]["feasible"]
    assert "nonpositive_margin" in add(100, 10)["body"]["excluded_by"]
    assert "inventory_exceeded" in add(801, 12, 1000)["body"]["excluded_by"]
    chosen = add(999, 10)
    assert chosen["body"]["required_volume"] == "9"
    r = execute(
        p,
        "result",
        Submit(
            action="lower",
            candidate_id=chosen["candidate_id"],
            request_id="r",
            judgment_ids=[j["judgment_id"]],
            reason="trial",
            conditions="valid",
            risk="risk",
            review_at="2026-12-12T20:00:00+08:00",
            valid_until="2026-12-12T21:00:00+08:00",
            review_signal="check",
        ),
        did,
    )
    assert not r["body"]["eligible_for_platform_check"] and "999" in r["rendered"]


def test_a06_pending():
    p = who()
    did = new(p)
    s = start(p, did)
    with pytest.raises(Conflict, match="calls_pending"):
        report(p, did)
    finish(s, otb(97))
    report(p, did)
    with pytest.raises(Conflict, match="sealed"):
        start(p, did)


def test_a07_timeout_retry(isolated):
    p = who()
    did = new(p)
    s = start(p, did)
    f = finish(s, otb(97))
    late = start(p, did)
    with psycopg.connect(isolated) as db:
        db.execute("ALTER TABLE audit.mcp_call_log DISABLE TRIGGER guard_archive")
        db.execute("UPDATE audit.mcp_call_log SET deadline=now() WHERE call_id=%s", (late[1],))
        db.execute("ALTER TABLE audit.mcp_call_log ENABLE TRIGGER guard_archive")
    report(p, did)
    assert execute(s[0], "finish", f, s[1])["status"] == "succeeded"
    assert execute(s[0], "finish", f, late[1])["status"] == "timeout"
    assert len(execute(p, "get", did=did)["calls"]) == 2


def test_a08_conflicts():
    p = who("live")
    req = creation(p, event_source="test", event_id=str(uuid4()))
    did = execute(p, "create", req)["decision_id"]
    assert execute(p, "create", req.model_copy(update={"request_id": "other"}))["decision_id"] == did
    with pytest.raises(Conflict, match="key_conflict"):
        execute(p, "create", req.model_copy(update={"reason": "changed"}))
    p = who()
    did = new(p)
    finish(start(p, did), otb(98))

    def run(i):
        try:
            return execute(p, "result", Submit(request_id=str(i), action="report", reason="test"), did)[
                "result_id"
            ]
        except Conflict:
            return None

    with ThreadPoolExecutor(2) as pool:
        assert sum(bool(v) for v in pool.map(run, [1, 2])) == 1


def test_a09_scope():
    p = who()
    did = new(p)
    s = start(p, did)
    finish(s, otb(98))
    with pytest.raises(Conflict):
        judge(p, new(p), s[1])
    with pytest.raises(Conflict):
        start(p, did, args={"hotel_id": 38})
    with pytest.raises(Conflict):
        execute(p, "begin", s[2], str(uuid4()))
    with pytest.raises(Conflict):
        start(who(env="business"), did)


def test_a10_deferred_and_permissions(monkeypatch):
    p = who("live", env="business")
    did = new(p)
    req = Submit(
        request_id="r",
        action="wait",
        reason="unknown",
        gaps=[{"item": "price", "impact": "baseline", "owner": "manager"}],
        review_signal="receipt",
        review_at="2026-12-12T21:00:00+08:00",
    )
    result = execute(p, "result", req, did)
    monkeypatch.setattr("decision_service.archive.render", lambda body: "v2")
    child = new(p, prior_decision_id=did)
    assert child != did
    assert execute(p, "result", req, child)["rendered"] == "v2"
    assert execute(p, "get", did=did)["result"]["rendered"] == result["rendered"] != "v2"
    assert execute(p, "result", req, did) == result
    assert execute(p, "get", did=did)["result"]["body"]["execution"] is None
    for sql in [
        "DELETE FROM decision.decision_run WHERE decision_id=%s",
        "UPDATE decision.decision_run SET status='open',closed_at=NULL WHERE decision_id=%s",
        "UPDATE decision.decision_result SET rendered='overwrite' WHERE decision_id=%s",
    ]:
        with pytest.raises(psycopg.Error), connect() as db:
            db.execute(sql, (did,))


def test_a08_previous_version():
    from datetime import datetime, timedelta
    from unittest.mock import patch

    from decision_service.archive import validate_replacement

    now = datetime.now(UTC)
    current = {"decision_id": uuid4(), "decision_as_of": now}
    with patch("decision_service.archive.one", return_value=current), connect() as db:
        d = {"scope_key": "test", "supersedes_decision_id": current["decision_id"], "decision_as_of": now}
        with pytest.raises(Conflict, match="stale_decision"):
            validate_replacement(db, d)
        d["decision_as_of"] += timedelta(hours=1)
        validate_replacement(db, d)
        with pytest.raises(Conflict, match="stale_decision"):
            validate_replacement(db, d | {"supersedes_decision_id": uuid4()})


def test_ordinary_is_not_a_decision():
    p = who("ordinary")
    s = start(p, None)
    assert s[-1]["call_seq"] is None
    finish(s, otb(97))
    with pytest.raises(Conflict):
        judge(who(), new(who()), s[1])


def test_new_evidence_after_wait(monkeypatch):
    p = who("live")
    scope = {"decision_as_of": "2026-12-12T08:02:00+08:00"}
    did = new(p, **scope)
    args = {"hotel_id": 35, "stay_date": "2026-12-17", "product_id": "DEMO-STD"}
    s = start(p, did, "training_inputs", args)
    assert finish(s, training_inputs(**args)).visible["value"] is None
    judge(p, did, s[1], {"/value": "missing"})
    original = execute(
        p,
        "result",
        Submit(
            request_id="wait",
            action="wait",
            reason="未到可见时间",
            gaps=[{"item": "执行价和实际可售", "impact": "不能比较", "owner": "收益经理"}],
            review_at="2026-12-12T08:10:00+08:00",
            review_signal="收到回执",
        ),
        did,
    )
    child = new(p, prior_decision_id=did)
    s = start(p, child, "training_inputs", args)
    assert finish(s, training_inputs(**args)).visible["sellable_inventory"] == 12
    judge(p, child, s[1], {"/" + k: v for k, v in PURPOSES.items()})
    assert execute(p, "get", did=did)["result"] == original


def test_business_guard_and_server_clock():
    from datetime import datetime, timedelta

    from revmoment_ontology.decision_policy import DEMO_PRODUCT

    p = who("live", env="business")
    with pytest.raises(Conflict, match="future_cutoff"):
        new(p, decision_as_of=datetime.now(UTC) + timedelta(hours=1))
    with pytest.raises(Conflict, match="synthetic_product"):
        new(p, product=DEMO_PRODUCT)
    req = creation(p, product=None, decision_as_of=None)
    original = execute(p, "create", req)
    assert original == execute(p, "create", req)
    did = original["decision_id"]
    with pytest.raises(Conflict):
        start(p, did, "training_inputs")
    with pytest.raises(Conflict, match="decision_id_required"):
        start(who("ordinary", env="business"), None)
    s = start(p, did)
    assert finish(s, otb(193)).visible["value"] is None
    judge(p, did, s[1], {"/value": "missing"})
    unsafe = Submit(request_id="unsafe", action="lower", reason="invented price")
    result = execute(p, "result", unsafe, did)
    body = result["body"]
    assert body["status"] == "deferred" and body["action"] == "wait"
    assert body["checks"]["requested_action"] == "lower"
    assert (
        not result["candidate_id"] and not body["selected_price"] and not body["eligible_for_platform_check"]
    )
    assert body["review_at"] and body["review_signal"]
    assert {"执行价", "实际可售", "可比竞对锚价", "产品条件"} <= {g["item"] for g in body["gaps"]}
    assert result == execute(p, "result", unsafe, did)


def test_ordinary_log_scope():
    from dataclasses import replace

    from decision_service.contracts import CallFilters

    p = who("live", env="business")
    call = start(who("ordinary", env="business"), None)
    finish(call, otb(193))
    f = CallFilters(call_id=call[1], stay_date="2026-12-17", hotel_id=35)
    (item,) = execute(p, "ordinary_calls", f)["items"]
    assert item["call_id"] == call[1] and item["decision_id"] is None
    assert item["business_hash"] and item["visible_hash"]
    assert not {"snapshot", "visible", "fields"} & set(item)
    assert not execute(replace(p, actor="other"), "ordinary_calls", f)["items"]
    for other in (replace(p, mode="blind"), replace(p, hotel=37), replace(p, env="synthetic")):
        with pytest.raises(Conflict):
            execute(other, "ordinary_calls", f)


def test_unconfirmed_product_replay_and_followup():
    p = who("live", env="business")
    did = new(p, product=None)
    s = start(p, did)
    finish(s, otb(193))
    judge(p, did, s[1], {"/value": "missing"})
    result = execute(p, "result", Submit(request_id="waiting", action="wait", reason="product missing"), did)
    tp = who("trace", env="business")
    tid = new(tp, product=None, parent_decision_id=did)
    response = replay(tp, tid, tool="query_otb", arguments=s[2].arguments)
    assert response["visible"]["value"] is None
    assert "missing_guidance" not in response["visible"]
    assert "合法" in response["missing_guidance"]["purpose=missing"]
    assert "不能推断两者" in response["missing_guidance"]["time_or_purpose_unverified"]
    report(tp, tid)
    with pytest.raises(Conflict, match="parent_scope"):
        new(tp, parent_decision_id=did)
    with pytest.raises(Conflict, match="parent_scope"):
        new(p, prior_decision_id=did, stay_date="2026-12-18")
    child = new(p, prior_decision_id=did)
    assert not execute(p, "get", did=child)["calls"]
    assert execute(p, "get", did=did)["result"] == result
    execute(p, "cancelled", did=child)


def test_failed_only_and_no_fabricated_judgment():
    from decision_service.contracts import Finish

    p = who("live", env="business")
    did = new(p, product=None)
    producer, cid, _, _ = start(p, did)
    execute(producer, "finish", Finish(error="query_failed", elapsed_ms=2), cid)
    result = execute(p, "result", Submit(action="wait", request_id="wait", reason="failed"), did)
    assert result["body"]["checks"]["blocker"] == "all_calls_failed"
    d = execute(p, "get", did=did)
    assert not d["evidence"] and not d["judgments"]
    assert d["task"]["manifest"]["failures"][0]["call_id"] == cid
    assert d["calls"][0]["business_hash"] is None
    tp = who("trace", env="business")
    tid = new(tp, product=None, parent_decision_id=did)
    r = replay(tp, tid, tool="query_otb", arguments=d["calls"][0]["arguments"])
    assert r["error"] == "query_failed" and r["original_call_id"] == cid and not r["evidence_refs"]
    assert report(tp, tid)["body"]["trace"]["complete"]
    rp = who("reevaluate", env="business")
    child = new(rp, product=None, parent_decision_id=did)
    with pytest.raises(Conflict, match="incomparable_missing"):
        replay(rp, child, metric="hotel_otb", purpose="missing")


def test_rejection_survives_rollback():
    from decision_service.contracts import Judgment
    from revmoment_ontology.decision_policy import references

    p = who("live", env="business")
    did = new(p, product=None)
    s = start(p, did)
    f = finish(s, otb(194))
    refs = references(s[1], f.fields)
    base = {
        "request_id": "try-01",
        "judgment_type": "gap",
        "reason": "test",
        "conclusion": "defer",
        "rule_refs": [],
    }
    req = Submit(action="wait", request_id="seal", reason="unknown")
    with pytest.raises(Conflict, match="judgment_required"):
        execute(p, "result", req, did)
    with pytest.raises(Conflict, match="purpose_rejected") as ex:
        execute(
            p, "judgment", Judgment(**base, evidence_refs=[refs[0], refs[1] | {"purpose": "inventory"}]), did
        )
    assert ex.value.detail["index"] == 1 and ex.value.detail["expected"] == refs
    d = execute(p, "get", did=did)
    assert not d["evidence"] and not d["judgments"] and not d["result"]
    assert [event["error_code"] for event in d["rejected_writes"]] == [
        "purpose_rejected",
        "judgment_required",
    ]
    assert d["rejected_writes"][0]["refs"][1]["purpose"] == "inventory"
    good = Judgment(**base, evidence_refs=refs)
    j = execute(p, "judgment", good, did)
    assert j == execute(p, "judgment", good, did)
    result = execute(p, "result", req, did)
    assert result["body"]["judgment_ids"] == [j["judgment_id"]]
    d = execute(p, "get", did=did)
    assert len(d["task"]["manifest"]["items"]) == 2
    assert {i["judgment_id"] for i in d["task"]["manifest"]["items"]} == {j["judgment_id"]}
    assert len(d["rejected_writes"]) == 2
    assert d["summary"]["judgment_count"] == 1
    assert d["summary"]["rejected_write_count"] == 2
    assert not d["summary"]["rejected_writes_truncated"]
    assert "合法" in d["summary"]["missing_guidance"]["purpose=missing"]


def test_previous_ontology_replay_permissions():
    from revmoment_ontology.decision_policy import readable_version

    legacy = {"ontology": "0.9.0", "policy": "decision-fields-2", "response_schema": "1"}
    assert readable_version(legacy)
    assert not readable_version(legacy | {"response_schema": "2"})
    assert not readable_version(legacy | {"policy": "unknown"})


def test_business_hash_and_timeline():
    p = who()
    did = new(p)
    for n, time in [(97, "13:44"), (97, "13:52"), (98, "13:53")]:
        s = start(p, did)
        finish(s, otb(n) | {"retrieved_at": time})
    judge(p, did, s[1])
    report(p, did)
    record = execute(p, "get", did=did)
    a, b, c = record["calls"]
    assert a["visible_hash"] != b["visible_hash"]
    assert a["business_hash"] == b["business_hash"] != c["business_hash"]
    summary = record["summary"]
    assert summary["call_count"] == 3 and summary["evidence_count"] == 1
    assert summary["by_tool"]["query_otb"]["measured_ms"] == 12
    assert [step["cited_fields"] for step in summary["timeline"]] == [0, 0, 1]
    assert summary["task_elapsed_ms"] >= 0 and summary["client_receive_order"] is None


def test_merge_gaps_preserves_assignments():
    from decision_service.summary import merge_gaps
    from decision_service.contracts import Gap

    gaps = merge_gaps([
        Gap(item="实际生效价", impact="核实下发", owner="渠道经理"),
        Gap(item="effective_price", impact="核实回执", owner="运营"),
    ], [Gap(item="执行价", impact="对照基线", owner="收益经理")])
    assert len(gaps) == 1
    assert gaps[0]["owner"] == "渠道经理" and gaps[0]["collaborators"] == ["运营"]
    assert gaps[0]["sources"] == ["agent", "service"]
    assert gaps[0]["impact"] == "核实下发。核实回执。对照基线"


def test_trace_rejections_and_version_differences():
    p, tp, rp = who(), who("trace"), who("reevaluate")
    reviewer = who("review", "reviewer")
    did = new(p)
    calls = []
    for n in (97, 98):
        s = start(p, did)
        finish(s, otb(n))
        calls.append(s)
    judge(p, did, calls[1][1])
    report(p, did)
    saved = execute(p, "get", did=did)
    args = s[2].arguments
    tid = new(tp, parent_decision_id=did)
    with pytest.raises(Conflict, match="not_sealed"):
        execute(reviewer, "compare", did, tid)
    with pytest.raises(Conflict, match="order_mismatch"):
        replay(tp, tid, tool="get_metric", arguments=args)
    with pytest.raises(Conflict, match="arguments_mismatch"):
        replay(tp, tid, tool="query_otb", arguments=args | {"hotel_id": 36})
    for i, source in enumerate(calls):
        req = Replay(request_id=str(uuid4()), tool="query_otb", arguments=args | {"decision_id": tid})
        r = execute(tp, "replay", req, tid)
        assert r == execute(tp, "replay", req, tid)
        assert r["original_call_id"] == source[1] and r["call_seq"] == i + 1
        assert r["visible"]["total_rooms"] == 97 + i
    with pytest.raises(Conflict, match="extra_call"):
        replay(tp, tid, tool="query_otb", arguments=args)
    report(tp, tid)
    diff = execute(reviewer, "compare", did, tid)
    assert diff["trace"]["complete"] and diff["same_inputs"] is None
    assert diff["scope"]["modes"][1] == "trace"
    assert diff["scope"]["cited_input_counts"] == [len(items) for items in diff["input_sets"]]
    assert diff["scope"]["cited_input_counts"][1] == 0
    assert diff["scope"]["reported_gap_counts"] == [len(g) for g in diff["comparison"]["gaps"]]
    assert diff["replay_rejections"] == {"order_mismatch": 1, "arguments_mismatch": 1, "extra_call": 1}
    child = new(rp, parent_decision_id=did, versions=saved["task"]["versions"] | {"skill": "skill-2"})
    r = replay(rp, child, metric="hotel_otb", purpose="reconciliation")
    assert r["evidence_refs"][0]["slot"] == "primary"
    judge(rp, child, r["call_id"], {"/value": "reconciliation"})
    report(rp, child)
    diff = execute(reviewer, "compare", did, child)
    assert diff["same_inputs"] and diff["changed_versions"] == ["skill"]
    assert diff["scope"]["modes"][1] == "reevaluate"
    assert "model" in diff["unknown"]
    assert saved == execute(p, "get", did=did)


def test_legacy_manifest_across_upgrade(monkeypatch):
    from revmoment_ontology import decision_policy
    from decision_service import store
    import conftest

    p = who()
    with monkeypatch.context() as legacy:
        for module in (decision_policy, store, conftest):
            legacy.setattr(module, "VERSION", "0.9.0")
        did = new(p)
        s = start(p, did)
        finish(s, otb(97))
        judge(p, did, s[1])
        report(p, did)
    rp = who("reevaluate")
    child = new(rp, parent_decision_id=did)
    r = replay(rp, child, metric="hotel_otb", purpose="reconciliation")
    assert r["original_call_id"] == s[1] and r["visible"]["value"] == 97
    judge(rp, child, r["call_id"], {"/value": "reconciliation"})
    report(rp, child)
    assert execute(who("review", "reviewer"), "compare", did, child)["same_inputs"]


def test_standalone_pg_audit_and_central_route_are_exclusive(isolated):
    import asyncio
    from sqlalchemy import create_engine, text
    from semantic_mcp.pg_audit import PgCallLog
    from semantic_mcp.samples import load_sample_engine
    from semantic_mcp.server import build_server, load_ontology

    engine = create_engine("postgresql+psycopg://", creator=lambda: psycopg.connect(isolated))
    sample = load_sample_engine()
    try:
        log = PgCallLog(engine)
        args = {"hotel_id": 35}
        server = build_server(load_ontology(), sample, call_log=log)
        r = asyncio.run(server.call_tool("configured_room_count", args))
        assert r.structured_content["call_id"]

        class Central:
            public = None
            ordinary = False
            env = "business"

            def invoke(self, *args):
                return {"archive_status": "confirmed"}

        central = build_server(load_ontology(), sample, call_log=log, archive=Central())
        r = asyncio.run(central.call_tool("configured_room_count", args))
        assert r.structured_content["archive_status"] == "confirmed"
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM audit.tool_call_log")) == 1
    finally:
        sample.dispose()
        engine.dispose()


def test_ten_calls_and_fifteen_gap_labels():
    p = who("live", env="business")
    did = new(p, product=None)
    for _ in range(3):
        s = start(p, did)
        finish(s, otb(193))
    for metric in ("online_otb", "offline_otb", "group_otb", "hotel_otb"):
        finish(start(p, did, "get_metric", s[2].arguments | {"metric_id": metric}),
               {"ontology_version": VERSION, "metric_id": metric, "unit": "rooms", "value": 10})
    for tool in ("query_stay_evidence", "configured_room_count", "query_net_pickup"):
        finish(start(p, did, tool), {"ontology_version": VERSION})
    judge(p, did, s[1], {"/total_rooms": "missing"})
    labels = ["实际执行价", "渠道实际生效价", "实际可售库存", "价格下限", "价格上限", "单房成本",
              "佣金率", "产品条款", "基准销量", "同条件竞对锚价", "预算", "目标", "限价范围", "币种", "团队预留"]
    gaps = [dict(item=item, impact="待补", owner="渠道经理") for item in labels]
    execute(p, "result", Submit(request_id="wait", action="wait", gaps=gaps, reason="缺项"), did)
    record = execute(p, "get", did=did)
    summary = record["summary"]
    assert record["result"]["body"]["submitted_gaps"] == gaps
    assert summary["call_count"] == 10 and summary["gap_count"] == 14
    assert summary["by_tool"]["get_metric"]["count"] == 4
    assert summary["by_tool"]["query_otb"]["count"] == 3
    assert summary["field_purposes"]["missing"] > 10
    assert record["result"]["body"]["gaps"][0]["owner"] == "渠道经理"


def test_rejection_total_ignores_detail_limit():
    from decision_service.rejections import record

    p = who()
    did = new(p)
    for _ in range(101):
        record(p, "judgment", {}, did, "purpose_rejected")
    doc = execute(p, "get", did=did)
    assert len(doc["rejected_writes"]) == 100
    assert doc["summary"]["rejected_write_count"] == 101
    assert doc["summary"]["judgment_count"] == 0
    assert doc["summary"]["rejected_writes_truncated"]
