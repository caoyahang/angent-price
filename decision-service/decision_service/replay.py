"""Offline reconstruction. This module has no business database or MCP client."""

from collections import Counter
from uuid import uuid4

from revmoment_ontology.decision_policy import (
    digest,
    missing_guidance,
    pointer_value,
    readable_version,
    references,
)

from .store import data, insert, one, plain, require, rows, task, visible
from .summary import replay_receipt


def verified(db, d):
    m = d["manifest"]
    require(m and digest(m) == d["manifest_hash"] and m["format"] == "manifest-v1", "manifest_corrupt")
    require(m["scope"] == d["scope_key"] and m["product"] == d["product"]
            and m["decision_as_of"] == plain(d["decision_as_of"]) and m["versions"] == d["versions"],
            "manifest_corrupt")
    calls = rows(
        db, "SELECT * FROM audit.mcp_call_log WHERE decision_id=%s ORDER BY call_seq", d["decision_id"]
    )
    require(digest(calls) == m["trace_hash"], "trace_corrupt")
    for seq, c in enumerate(calls, 1):
        require(c["call_seq"] == seq, "trace_corrupt")
        visible(c)
    return m, calls


def replay(db, p, d, req):
    require(d["mode"] in ("trace", "reevaluate") and p.role == "agent")
    parent = task(db, p, d["parent_decision_id"], parent=True)
    m, calls = verified(db, parent)
    did = d["decision_id"]
    prior = rows(db, "SELECT * FROM audit.mcp_call_log WHERE decision_id=%s ORDER BY call_seq", did)
    hashed = digest(data(req))
    for prev in prior:
        if prev["arguments"]["request_id"] == req.request_id:
            require(prev["begin_hash"] == hashed, "key_conflict")
            return output(prev, d)
    require(d["status"] == "open", "sealed")
    if d["mode"] == "trace":
        require(req.tool and req.metric is None and req.purpose is None
                and req.capture_slot is None and req.slot == "primary", "invalid_trace_request")
        require(len(prior) < len(calls), "extra_call", {"call_seq": len(prior) + 1})
        source = calls[len(prior)]
        require(source["tool"] == req.tool, "order_mismatch", {"call_seq": source["call_seq"]})
        args = {
            k: v
            for k, v in (req.arguments or {}).items()
            if k not in ("decision_id", "call_id", "request_id")
        }
        require(digest(source["arguments"]) == digest(args), "arguments_mismatch",
                {"call_seq": source["call_seq"]})
        view, fields = visible(source), source["fields"]
    else:
        require(req.metric and req.purpose and not req.tool and req.arguments is None, "invalid_selection")
        hits = {
            (i["call_id"], i["pointer"]): i
            for i in m["items"]
            if i["metric"] == req.metric
            and i["purpose"] == req.purpose
            and i["slot"] == req.slot
            and (req.capture_slot is None or req.capture_slot == i["metadata"].get("capture_slot"))
        }
        require(hits, "incomparable_missing")
        require(len(hits) == 1, "incomparable_ambiguous")
        item = next(iter(hits.values()))
        source = next((c for c in calls if str(c["call_id"]) == item["call_id"]), None)
        require(source and source["visible_hash"] == item["visible_hash"], "snapshot_corrupt")
        info = source["fields"].get(item["pointer"])
        require(info and source["versions"] == item["versions"] and info["metric"] == item["metric"]
                and digest(pointer_value(visible(source), item["pointer"])) == item["value_hash"],
                "snapshot_corrupt")
        require(info == item["metadata"] and req.purpose in info["allowed"], "purpose_rejected")
        view = {
            "value": pointer_value(visible(source), item["pointer"]),
            "metric": item["metric"],
            "limitations": info,
            "original_pointer": item["pointer"],
        }
        fields = {"/value": info}
    require(readable_version(source["versions"]), "incomparable_version")
    cid = uuid4()
    insert(
        db,
        "audit.mcp_call_log",
        {
            "call_id": cid,
            "decision_id": did,
            "actor": p.actor,
            "call_seq": len(prior) + 1,
            "original_call_id": source["call_id"],
            "tool": source["tool"],
            "arguments": data(req),
            "source_env": p.env,
            "versions": source["versions"],
            "begin_hash": hashed,
            "deadline": one(db, "SELECT clock_timestamp()+interval '60 seconds' AS t")["t"],
        },
    )
    from psycopg.types.json import Jsonb

    result = one(
        db,
        """UPDATE audit.mcp_call_log SET status=%s,ended_at=clock_timestamp(),
        error_code=%s,snapshot=%s,snapshot_hash=%s,visible_hash=%s,fields=%s,finish_hash=%s
        WHERE call_id=%s RETURNING *""",
        source["status"],
        source["error_code"],
        Jsonb(view),
        digest(view),
        digest(view),
        Jsonb(fields),
        hashed,
        cid,
    )
    return output(result, d)


def output(call, task):
    refs = references(call["call_id"], call["fields"] or {})
    selection = call["arguments"]
    if selection.get("metric"):
        refs = [dict(r, slot=selection["slot"]) for r in refs if r["purpose"] == selection["purpose"]]
    return {
        "mode": task["mode"],
        "report_only": task["report_only"],
        **({"submission": "过程回放只核对调用，完成后直接 submit_decision(action=report)，无需新增判断、候选或定价缺口。"}
           if task["mode"] == "trace" else {}),
        "call_seq": call["call_seq"],
        "call_id": call["call_id"],
        "original_call_id": call["original_call_id"],
        **replay_receipt(task, [call]),
        "status": call["status"],
        "error": call["error_code"],
        "visible": visible(call),
        "evidence_refs": refs,
        **missing_guidance(call["fields"]),
    }


def trace_summary(original, replayed):
    for old, new in zip(original, replayed):
        require(new["original_call_id"] == old["call_id"] and old["tool"] == new["tool"]
                and old["status"] == new["status"] and old["error_code"] == new["error_code"]
                and digest(visible(old)) == digest(visible(new)), "trace_corrupt")
    require(len(replayed) <= len(original), "trace_corrupt")
    return {
        "expected": len(original), "matched": len(replayed),
        "missing_call_seqs": [c["call_seq"] for c in original[len(replayed):]],
        "complete": len(replayed) == len(original),
        "client_receive_order": None,
    }


def compare(db, p, left, right):
    require(p.role == "reviewer")
    a, b = [task(db, p, k, read=True) for k in (left, right)]
    require(b["parent_decision_id"] == a["decision_id"], "not_related")
    require(a["manifest_hash"] and b["manifest_hash"], "not_sealed")
    (original, before), (new, after) = [verified(db, d) for d in (a, b)]

    def inputs(m):
        return sorted(
            (i["metric"], i["slot"], i["purpose"], i["value_hash"], digest(i["metadata"])) for i in m["items"]
        )

    results = []
    for d in (a, b):
        row = one(db, "SELECT * FROM decision.decision_result WHERE decision_id=%s", d["decision_id"])
        require(row and row["content_hash"] == digest([row["body"], row["rendered"]]), "result_corrupt")
        results.append(row["body"])
    versions = sorted(a["versions"].keys() | b["versions"].keys())
    unknown = [k for k in versions if any(d["versions"].get(k) in (None, "unknown") for d in (a, b))]
    changed = [k for k in versions if k not in unknown and a["versions"][k] != b["versions"][k]]
    errors = rows(db, """SELECT error_code, count(*) AS n FROM audit.rejected_write
                  WHERE decision_id=%s AND actor=%s AND hotel_id=%s AND source_env=%s AND mode=%s
                  AND operation='replay' GROUP BY error_code""",
                  right, p.actor, p.hotel, p.env, b["mode"])
    # Distinguish a different selection from missing or unverifiable inputs.
    def selected(m):
        return Counter((i["metric"], i["slot"], i["purpose"], i["value_hash"], digest(i["metadata"]),
                        digest(i["versions"])) for i in m["items"])

    old, current = selected(original), selected(new)
    trace = trace_summary(before, after) if b["mode"] == "trace" else None
    return {
        "scope": {
            "modes": [a["mode"], b["mode"]],
            "reported_gap_counts": [len(r["gaps"]) for r in results],
            "cited_input_counts": [len(original["items"]), len(new["items"])],
            "input_sets_columns": ["metric", "slot", "purpose", "value_hash", "metadata_hash"],
            "difference_extra_column": "versions_hash",
            "guidance": (
                "按父档、子档顺序列出各自报告的缺口数。重评只检查所选冻结项，"
                "过程报告核对调用序列。缺口减少不能证明其他缺口已解决或仅剩这些阻碍。"
                "same_inputs 只比较判断引用，空集时为 null。inputs_removed 是引用差集，"
                "只列父档引用，inputs_added 只列子档引用。若一侧为空，无对应哈希可比较，"
                "不得推断哈希变化、原证据被删除或漏调。过程匹配看 trace。未知版本不能判定相同。"
            ),
        },
        "same_inputs": old == current if old and current else None,
        "inputs_removed": list((old - current).elements()),
        "inputs_added": list((current - old).elements()),
        "changed_versions": changed,
        "trace": trace,
        "replay_rejections": {r["error_code"]: r["n"] for r in errors},
        "rules": [[rule for j in r["judgments"] for rule in j["rule_refs"]] for r in results],
        "input_sets": [inputs(original), inputs(new)],
        "versions": [a["versions"], b["versions"]],
        "unknown": unknown,
        "comparison": {
            k: [r[k] for r in results]
            for k in (
                "judgments",
                "candidates",
                "checks",
                "selected_price",
                "action",
                "review_signal",
                "review_at",
                "risk",
                "conditions",
                "gaps",
            )
        },
    }
