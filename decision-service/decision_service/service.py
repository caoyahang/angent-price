from psycopg import IntegrityError
from revmoment_ontology.decision_policy import digest, missing_guidance

from . import rejections
from .archive import collect, write
from .replay import compare, replay, verified
from .summary import business_hash, replay_receipt, summarize
from .store import (
    Conflict,
    begin,
    connect,
    create,
    finish,
    one,
    plain,
    require,
    rows,
    task,
)


def ordinary_calls(db, p, req):
    require(p.role in ("agent", "reviewer") and p.mode in ("live", "review") and p.env == "business")
    require(req.hotel_id in (None, p.hotel))
    where = ["decision_id IS NULL", "actor=%s", "source_env=%s", "versions->>'hotel_id'=%s"]
    values = [p.actor, p.env, str(p.hotel)]
    for field, expr in (
        ("call_id", "call_id=%s"),
        ("stay_date", "arguments->>'stay_date'=%s"),
        ("tool", "tool=%s"),
        ("since", "started_at>=%s"),
        ("until", "started_at<=%s"),
        ("status", "status=%s"),
    ):
        v = getattr(req, field)
        if v is not None:
            where.append(expr)
            values.append(str(v) if field == "stay_date" else v)
    sql = """SELECT call_id,decision_id,tool,status,source_env,started_at,ended_at,elapsed_ms,error_code,
           snapshot,visible,fields,snapshot_hash,visible_hash,versions->>'hotel_id' AS hotel_id,arguments->>'stay_date' AS stay_date,
           arguments->'observation' AS observation FROM audit.mcp_call_log WHERE """
    items = rows(db, sql + " AND ".join(where) + " ORDER BY started_at DESC,call_id LIMIT %s OFFSET %s",
                 *values, req.limit, req.offset)
    for item in items:
        item["business_hash"] = business_hash(item)
        for key in ("snapshot", "visible", "fields", "snapshot_hash"):
            item.pop(key)
    return plain({"items": items})


def execute(p, op, req=None, did=None, *, detail=False):
    try:
        return transaction(p, op, req, did, detail)
    except Conflict as e:
        rejections.record(p, op, req, did, e.code)
        raise
    except IntegrityError:
        rejections.record(p, op, req, did, "constraint_conflict")
        raise


def transaction(p, op, req, did, detail):
    with connect() as db:
        if op == "compare":
            return plain(compare(db, p, req, did))
        if op == "ordinary_calls":
            return ordinary_calls(db, p, req)
        if op == "begin":
            return plain(begin(db, p, did, req))
        if op == "finish":
            return plain(finish(db, p, did, req))
        if op == "create":
            return plain(create(db, p, req))
        if op in ("list", "get"):
            require(
                p.role in ("agent", "reviewer")
                and (p.role == "reviewer" or p.mode in ("live", "reconciliation"))
            )
            if op == "list":
                query = """SELECT decision_id,hotel_id,stay_date,mode,trigger_type,status,created_at
                        FROM decision.decision_run WHERE actor=%s AND hotel_id=%s AND source_env=%s"""
                params = [p.actor, p.hotel, p.env]
                if p.role != "reviewer":
                    query += " AND mode=%s"
                    params.append(p.mode)
                for key, v in req.model_dump(exclude_none=True, exclude={"limit", "offset"}).items():
                    query += " AND " + {"since": "created_at>=%s", "until": "created_at<=%s"}.get(
                        key, key + "=%s"
                    )
                    params.append(v)
                return plain(
                    {
                        "items": rows(
                            db,
                            query + " ORDER BY created_at DESC,decision_id LIMIT %s OFFSET %s",
                            *params,
                            req.limit,
                            req.offset,
                        )
                    }
                )
            d = task(db, p, did, read=True)
            require(not detail or p.role == "reviewer")
            result = one(db, "SELECT * FROM decision.decision_result WHERE decision_id=%s", did)
            if result:
                require(
                    result["content_hash"] == digest([result["body"], result["rendered"]]), "result_corrupt"
                )
                _, calls = verified(db, d)
            else:
                calls = rows(
                    db, "SELECT * FROM audit.mcp_call_log WHERE decision_id=%s ORDER BY call_seq", did
                )
            evidence = collect(db, did, "evidence")
            judgments = collect(db, did, "judgment")
            rejected_count, rejected = rejections.rejected(db, d)
            summary = {
                "judgment_count": len(judgments),
                "rejected_write_count": rejected_count,
                "rejected_writes_truncated": rejected_count > len(rejected),
                **replay_receipt(d, calls),
                **summarize(d, calls, result, evidence),
                **missing_guidance({e["evidence_id"]: e["metadata"] for e in evidence}),
            }
            # Never add derived fields to the rows used to verify trace_hash.
            calls = [dict(c, business_hash=business_hash(c)) for c in calls]
            if not detail:
                calls = [
                    {k: v for k, v in c.items() if k not in ("snapshot", "visible", "fields")} for c in calls
                ]
            return plain(
                {
                    "summary": summary,
                    "task": d,
                    "rejected_writes": rejected,
                    "result": result,
                    "calls": calls,
                    "judgments": judgments,
                    "candidates": collect(db, did, "candidate"),
                    "evidence": evidence,
                }
            )
        require(p.role == "agent")
        d = task(db, p, did)
        if op == "replay":
            return plain(replay(db, p, d, req))
        if op in ("cancelled", "failed"):
            require(d["status"] == "open", "sealed")
            db.execute(
                """UPDATE audit.mcp_call_log SET status='failed',error_code=%s,ended_at=clock_timestamp()
                          WHERE decision_id=%s AND status='running'""",
                (op, did),
            )
            db.execute(
                """UPDATE decision.decision_run SET status=%s,close_reason=%s,closed_at=clock_timestamp()
                          WHERE decision_id=%s""",
                (op, op, did),
            )
            return {"status": op}
        require(op in ("judgment", "candidate", "result"))
        response = write(db, d, op, req)
        if op == "result" and d["mode"] in ("reevaluate", "trace"):
            # Include retries. Keep the presentation outside the hashed result body.
            calls = rows(db, """SELECT call_seq, call_id, original_call_id FROM audit.mcp_call_log
                                WHERE decision_id=%s ORDER BY call_seq""", did)
            response.update(replay_receipt(d, calls))
        return plain(response)
