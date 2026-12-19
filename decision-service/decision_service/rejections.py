"""Record rejected writes after rollback. No raw messages, prompt, snapshots or credentials."""

import re
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb
from revmoment_ontology.decision_policy import clean, digest

from .store import connect, rows


def label(value):
    if (
        isinstance(value, str)
        and re.fullmatch(r"[a-zA-Z0-9_./~-]{1,80}", value)
        and clean(value) == value
        and not re.search(r"(?i)token|secret|bearer|password|[a-z0-9]{24,}", value)
    ):
        return value
    return "[redacted]"


def record(p, op, req, did, code):
    if p.role != "agent" or op not in {
        "create",
        "judgment",
        "candidate",
        "result",
        "replay",
        "failed",
        "cancelled",
    }:
        return
    raw = req.model_dump(mode="json") if hasattr(req, "model_dump") else req if isinstance(req, dict) else {}
    refs = []
    inputs = raw.get("evidence_refs", [])
    for item in inputs[:100] if isinstance(inputs, list) else []:
        if not isinstance(item, dict):
            continue
        try:
            cid = str(UUID(str(item.get("call_id"))))
        except ValueError:
            cid = None
        refs.append(
            {"call_id": cid, "pointer": label(item.get("pointer")), "purpose": label(item.get("purpose"))}
        )
    with connect() as db:
        db.execute(
            """INSERT INTO audit.rejected_write
            (rejection_id,actor,hotel_id,source_env,mode,decision_id,operation,request_hash,error_code,refs)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                uuid4(),
                p.actor,
                p.hotel,
                p.env,
                p.mode,
                did,
                op,
                digest(str(raw.get("request_id", ""))),
                code,
                Jsonb(refs),
            ),
        )


def rejected(db, d):
    events = rows(
        db,
        """SELECT count(*) OVER () AS total, rejection_id,rejected_at,operation,request_hash,error_code,refs
       FROM audit.rejected_write WHERE actor=%s AND hotel_id=%s AND source_env=%s AND mode=%s AND decision_id=%s
       ORDER BY rejected_at DESC LIMIT 100""",
        d["actor"],
        d["hotel_id"],
        d["source_env"],
        d["mode"],
        d["decision_id"],
    )
    total = events[0]["total"] if events else 0
    for event in events:
        del event["total"]
    return total, events
