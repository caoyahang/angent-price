"""Transactions are short. Every mutation locks the task before any dependent row."""

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from psycopg.types.json import Jsonb
from revmoment_ontology.decision_policy import (
    ORDINARY_QUERIES,
    POLICY,
    RESPONSE,
    TOOLS,
    VERSION,
    clean,
    digest,
    encode,
    project,
)

from .database import connect

LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class Principal:
    actor: str
    hotel: int
    env: str
    mode: str
    role: str = "agent"


class Conflict(ValueError):
    def __init__(self, code, detail=None):
        super().__init__(code)
        self.code, self.detail = code, detail


def require(ok, code="forbidden", detail=None):
    if not ok:
        raise Conflict(code, detail)


def plain(obj):
    return json.loads(json.dumps(obj, default=encode, allow_nan=False))


def data(model):
    raw = model.model_dump(mode="json")
    require(clean(raw) == raw, "sensitive_payload")
    return raw


def one(db, sql, *params):
    return db.execute(sql, params).fetchone()


def rows(db, sql, *params):
    return db.execute(sql, params).fetchall()


def insert(db, table, values):
    # Table and column names are defined by the server, never raw request keys.
    cols = ", ".join(values)
    marks = ", ".join(["%s"] * len(values))
    args = [Jsonb(plain(v)) if isinstance(v, (list, dict)) or k == "value" else v for k, v in values.items()]
    return one(db, f"INSERT INTO {table} ({cols}) VALUES ({marks}) RETURNING *", *args)


def lock(db, key):
    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (key,))


def task(db, p, did, *, parent=False, read=False):
    suffix = "" if parent or read else " FOR UPDATE"
    d = one(db, "SELECT * FROM decision.decision_run WHERE decision_id=%s" + suffix, did)
    require(d and d["actor"] == p.actor and d["hotel_id"] == p.hotel and d["source_env"] == p.env)
    if not parent and p.role != "reviewer":
        require(d["mode"] == p.mode)
    return d


def receipt(row):
    return {k: row[k] for k in ("decision_id", "status", "decision_as_of", "source_env", "mode", "product")}


def create(db, p, req):
    body = data(req)
    require(req.mode == p.mode and req.hotel_id == p.hotel and p.role == "agent")
    key = req.request_id
    lock(db, digest([p.actor, key]))
    old = one(db, "SELECT * FROM decision.decision_run WHERE actor=%s AND request_id=%s", p.actor, key)
    hashed = digest([p.env, body])
    if old:
        require(old["request_hash"] == hashed, "key_conflict")
        return receipt(old)
    # Hash the original request for retries, then freeze database time and scope.
    now = one(db, "SELECT clock_timestamp() AS t")["t"]
    if req.decision_as_of is None:
        require(req.mode == "live" and p.env == "business", "cutoff_required")
        body["decision_as_of"] = now
    else:
        require(req.decision_as_of <= now, "future_cutoff")
    if not req.product:
        require(p.env == "business" and req.mode in ("live", "trace", "reevaluate"), "product_required")
        body["product"] = {"product_id": None, "status": "unconfirmed"}
    elif p.env == "business":
        require(
            req.product.product_id.upper() != "DEMO-STD" and req.product.channel.lower() != "training",
            "synthetic_product",
        )
    scope = digest([p.env, p.hotel, req.stay_date, body["product"]])
    if p.env == "business" and req.mode == "live":
        lock(db, digest([p.actor, p.hotel, p.env]))
    report = req.mode in ("trace", "reconciliation")
    replay = req.mode in ("trace", "reevaluate")
    require(replay == bool(req.parent_decision_id), "parent_required")
    require(not replay or not (req.prior_decision_id or req.supersedes_decision_id), "invalid_lineage")
    require(
        not req.supersedes_decision_id or (req.mode == "live" and p.env == "business"), "invalid_replacement"
    )
    require(bool(req.event_id) == bool(req.event_source), "event_incomplete")
    for ref in [req.parent_decision_id, req.prior_decision_id, req.supersedes_decision_id]:
        if ref:
            parent = task(db, p, ref, parent=True)
            # Follow-up can resolve an unknown product. Replay and replacement
            # always require exact identity; no evidence crosses this link.
            resolves_product = (
                ref == req.prior_decision_id
                and not replay
                and req.supersedes_decision_id != ref
                and p.env == "business"
                and req.mode == "live"
                and parent["stay_date"] == req.stay_date
                and parent["status"] == "deferred"
                and parent["product"].get("status") == "unconfirmed"
                and req.product is not None
            )
            require(
                (parent["scope_key"] == scope or resolves_product) and parent["manifest_hash"], "parent_scope"
            )
            if replay:
                require(parent["decision_as_of"] == req.decision_as_of, "parent_time")
                require(parent["mode"] not in ("reevaluate", "trace"), "original_required")
                report = report or parent["report_only"]
            else:
                require(
                    parent["mode"] == req.mode and parent["decision_as_of"] <= (req.decision_as_of or now),
                    "prior_scope",
                )
    if req.mode == "live" and req.event_id:
        lock(db, scope)
        old = one(
            db,
            """SELECT * FROM decision.decision_run WHERE scope_key=%s AND mode='live'
                  AND event_source=%s AND event_id=%s AND trigger_type=%s""",
            scope,
            req.event_source,
            req.event_id,
            req.trigger_type,
        )
        if old:
            require(old["actor"] == p.actor)
            return receipt(old)
    did = uuid4()
    created = insert(
        db,
        "decision.decision_run",
        dict(
            **body,
            decision_id=did,
            actor=p.actor,
            source_env=p.env,
            scope_key=scope,
            request_hash=hashed,
            report_only=report,
        ),
    )
    return receipt(created)


def context(d):
    return {
        "mode": d["mode"],
        "product": d["product"],
        "source_env": d["source_env"],
        "decision_as_of": d["decision_as_of"].isoformat(),
    }


def expire(db, did):
    db.execute(
        """UPDATE audit.mcp_call_log SET status='timeout',ended_at=clock_timestamp(),
               error_code='timeout' WHERE decision_id IS NOT DISTINCT FROM %s AND status='running'
               AND deadline<=clock_timestamp()""",
        (did,),
    )


def sweep():
    with connect() as db:
        expired = rows(
            db,
            """SELECT DISTINCT decision_id FROM audit.mcp_call_log
                       WHERE status='running' AND deadline<=clock_timestamp() ORDER BY decision_id LIMIT 100""",
        )
    for item in expired:
        did = item["decision_id"]
        with connect() as db:
            if did:
                one(db, "SELECT status FROM decision.decision_run WHERE decision_id=%s FOR UPDATE", did)
            expire(db, did)


def begin(db, p, cid, req):
    require(p.role == "producer" and p.env == req.source_env)
    require((req.ontology, req.policy, req.response_schema) == (VERSION, POLICY, RESPONSE), "wrong_version")
    require(req.tool in TOOLS and p.mode not in ("trace", "reevaluate"))
    if req.tool in ("get_entity", "list_ontology", "describe"):
        require(p.mode == "ordinary" and p.env == "business")
        if req.tool == "get_entity":
            require(req.arguments.get("entity_type") == "hotel")
    if req.tool in ORDINARY_QUERIES:
        require(p.mode == "ordinary" and p.env == "business" and req.decision_id is None, "ordinary_only")
        require(req.arguments.get("hotel_id") == p.hotel)
    args = req.arguments
    require(args.get("hotel_id", p.hotel) == p.hotel)
    require(req.tool != "training_inputs" or p.env == "synthetic")
    did = req.decision_id
    if did:
        d = task(db, p, did)
        require(
            args.get("stay_date", str(d["stay_date"])) == str(d["stay_date"])
            and args.get("product_id", d["product"]["product_id"]) == d["product"]["product_id"],
            "scope_mismatch",
        )
    else:
        require(p.mode == "ordinary")
        d = {
            "mode": "reconciliation",
            "product": {},
            "source_env": p.env,
            "decision_as_of": datetime.now(UTC),
        }
    hashed = digest(data(req))
    lock(db, str(cid))
    call = one(db, "SELECT * FROM audit.mcp_call_log WHERE call_id=%s", cid)
    if call:
        require(call["actor"] == p.actor and call["begin_hash"] == hashed, "key_conflict")
    else:
        require(not did or d["status"] == "open", "sealed")
        if not did and p.env == "business" and (args.get("stay_date") or req.tool in ORDINARY_QUERIES):
            lock(db, digest([p.actor, p.hotel, p.env]))
            day = args.get("stay_date") or args.get("arrival_date") or args.get("target_date")
            start, end = day or args.get("start_date"), day or args.get("end_date")
            month = args.get("month")
            active = one(
                db,
                """SELECT 1 FROM decision.decision_run
               WHERE actor=%s AND hotel_id=%s AND source_env=%s AND (%s::date IS NULL OR stay_date >= %s::date)
               AND (%s::date IS NULL OR stay_date <= %s::date)
               AND (%s::text IS NULL OR to_char(stay_date,'YYYY-MM')=%s)
               AND mode='live' AND status='open' LIMIT 1""",
                p.actor,
                p.hotel,
                p.env,
                start, start, end, end, month, month,
            )
            require(not active, "decision_id_required")
        versions = {"ontology": VERSION, "policy": POLICY, "response_schema": RESPONSE, "code": req.code}
        versions["hotel_id"] = p.hotel
        call = one(
            db,
            """INSERT INTO audit.mcp_call_log
            (call_id,decision_id,actor,tool,arguments,source_env,begin_hash,versions,call_seq,deadline)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,
            (SELECT CASE WHEN %s::uuid IS NULL THEN NULL ELSE coalesce(max(call_seq),0)+1 END
             FROM audit.mcp_call_log WHERE decision_id=%s),
            clock_timestamp()+interval '60 seconds') RETURNING *""",
            cid,
            did,
            p.actor,
            req.tool,
            Jsonb(args),
            p.env,
            hashed,
            Jsonb(versions),
            did,
            did,
        )
    return dict(
        call_id=cid,
        call_seq=call["call_seq"],
        status=call["status"],
        deadline=call["deadline"],
        hotel_id=p.hotel,
        **context(d),
    )


def finish(db, p, cid, req):
    require(p.role == "producer")
    row = one(
        db,
        "SELECT decision_id FROM audit.mcp_call_log WHERE call_id=%s AND actor=%s AND source_env=%s",
        cid,
        p.actor,
        p.env,
    )
    require(row)
    did = row["decision_id"]
    d = task(db, p, did) if did else None
    require(d or p.mode == "ordinary")
    call = one(db, "SELECT * FROM audit.mcp_call_log WHERE call_id=%s FOR UPDATE", cid)
    require(call["versions"].get("hotel_id", call["arguments"].get("hotel_id")) == p.hotel)
    hashed = digest(data(req))
    if call["status"] == "running":
        expire(db, did)
        call = one(db, "SELECT * FROM audit.mcp_call_log WHERE call_id=%s", cid)
    if call["status"] == "timeout":
        LOG.warning("late completion %s", cid)
        return {"status": "timeout"}
    if call["status"] != "running":
        require(call["finish_hash"] == hashed, "terminal_conflict")
    else:
        snap, visible, fields = req.snapshot, req.visible, req.fields
        if req.error:
            require(snap is None and visible is None and fields is None, "error_payload")
        else:
            require(snap is not None, "missing_snapshot")
            ctx = context(d) if d else {"mode": "reconciliation", "source_env": p.env, "product": {}}
            if call["tool"] == "get_entity":
                require(all(row.get("hotel_id") == p.hotel for row in snap["matches"]))
            expected = project(call["tool"], call["arguments"], snap, ctx)
            require(digest(expected) == digest([visible, fields]), "projection_mismatch")
        call = one(
            db,
            """UPDATE audit.mcp_call_log SET status=%s, ended_at=clock_timestamp(),elapsed_ms=%s,
            error_code=%s,snapshot=%s,visible=%s,snapshot_hash=%s,visible_hash=%s,fields=%s,finish_hash=%s,
            versions=versions || %s WHERE call_id=%s RETURNING *""",
            "failed" if req.error else "succeeded",
            req.elapsed_ms,
            req.error,
            Jsonb(snap),
            None if visible == snap else Jsonb(visible),
            digest(snap),
            digest(visible),
            Jsonb(fields),
            hashed,
            Jsonb({"sql": req.sql}),
            cid,
        )
    return {"call_id": cid, "status": call["status"], "visible_hash": call["visible_hash"]}


def visible(call):
    result = call["visible"] if call["visible"] is not None else call["snapshot"]
    if call["status"] == "succeeded":
        require(
            digest(result) == call["visible_hash"] and digest(call["snapshot"]) == call["snapshot_hash"],
            "snapshot_corrupt",
        )
    return result
