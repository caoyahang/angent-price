"""Persist selected evidence, compute net contribution, and seal one immutable report."""

from datetime import timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from uuid import uuid4

from revmoment_ontology.decision_policy import (
    PURPOSES,
    digest,
    pointer_value,
    readable_version,
    references,
)

from .contracts import Gap, Submit
from .summary import merge_gaps
from .store import data, expire, insert, lock, one, plain, require, rows, visible


def collect(db, did, kind):
    return rows(db, f"SELECT * FROM decision.decision_{kind} WHERE decision_id=%s ORDER BY {kind}_id", did)


def validate_ids(values, records, key):
    require(set(values) <= {r[key] for r in records}, "foreign_reference")


def judgment(db, d, req):
    did = d["decision_id"]
    body = data(req)
    refs = []
    for index, ref in enumerate(req.evidence_refs):
        call = one(
            db, "SELECT * FROM audit.mcp_call_log WHERE decision_id=%s AND call_id=%s", did, ref.call_id
        )
        require(call and call["status"] == "succeeded", "invalid_call")
        if d["mode"] == "reevaluate":
            selection = call["arguments"]
            require(selection["slot"] == ref.slot and selection["purpose"] == ref.purpose,
                    "selection_mismatch")
        info = call["fields"].get(ref.pointer)
        if not info or ref.purpose not in info["allowed"]:
            require(
                False,
                "purpose_rejected",
                {
                    "index": index,
                    "call_id": str(ref.call_id),
                    "expected": references(ref.call_id, call["fields"]),
                },
            )
        require(readable_version(call["versions"]), "wrong_version")
        value = pointer_value(visible(call), ref.pointer)
        old = one(
            db,
            """SELECT * FROM decision.decision_evidence WHERE decision_id=%s
                  AND call_id=%s AND pointer=%s""",
            did,
            ref.call_id,
            ref.pointer,
        )
        if not old:
            old = insert(
                db,
                "decision.decision_evidence",
                {
                    "decision_id": did,
                    "evidence_id": uuid4(),
                    "call_id": ref.call_id,
                    "pointer": ref.pointer,
                    "metric": info["metric"],
                    "value": value,
                    "metadata": info,
                },
            )
        refs.append(
            {"evidence_id": old["evidence_id"], "purpose": ref.purpose, "role": ref.role, "slot": ref.slot}
        )
    body["evidence_refs"] = refs
    return body


def money(amount):
    return str(amount.quantize(Decimal(".01"), rounding=ROUND_HALF_UP))


def candidate(db, d, req):
    require(not d["report_only"], "report_only")
    did = d["decision_id"]
    judgments = collect(db, did, "judgment")
    validate_ids(req.judgment_ids, judgments, "judgment_id")
    cited = {
        ref["evidence_id"]
        for j in judgments
        if j["judgment_id"] in req.judgment_ids
        for ref in j["body"]["evidence_refs"]
        if ref["role"] == "support"
    }
    require(all(str(e) in cited for e in req.evidence_ids), "unsupported_evidence")
    facts = {}
    for e in collect(db, did, "evidence"):
        if e["evidence_id"] not in req.evidence_ids:
            continue
        key = e["metric"]
        require(
            key in PURPOSES and PURPOSES[key] in e["metadata"]["allowed"] and key not in facts,
            "purpose_rejected",
        )
        facts[key] = Decimal(str(e["value"]))
    require(set(facts) == set(PURPOSES), "insufficient_inputs")
    price = req.price
    baseline = req.kind == "baseline"
    current = facts["effective_price"]
    q0, inventory = facts["base_volume"], facts["sellable_inventory"]
    if baseline:
        require(
            price == current and req.extra_loss == 0 and req.expected_volume in (None, q0), "invalid_baseline"
        )
    else:
        base = one(
            db, "SELECT body FROM decision.decision_candidate WHERE decision_id=%s AND kind='baseline'", did
        )
        require(
            base
            and base["body"]["window"] == req.window
            and price != current
            and set(base["body"]["evidence_ids"]) == set(map(str, req.evidence_ids)),
            "baseline_mismatch",
        )
    share = 1 - facts["commission"]
    margin = price * share - facts["cost"]
    reference = (current * share - facts["cost"]) * q0
    needed = (
        ((reference + req.extra_loss) / margin).to_integral_value(rounding=ROUND_CEILING)
        if margin > 0
        else None
    )
    volume = q0 if baseline else req.expected_volume
    net = volume * margin - req.extra_loss if volume is not None else None
    issues = []
    if not facts["price_floor"] <= price <= facts["price_ceiling"]:
        issues.append("outside_policy")
    if needed is None:
        issues.append("nonpositive_margin")
    elif needed > inventory or (volume is not None and volume > inventory):
        issues.append("inventory_exceeded")
    if not baseline and net is not None and net <= reference:
        issues.append("no_net_gain")
    return dict(
        **data(req),
        formula="margin-v1",
        inputs=plain(facts),
        unit_margin=money(margin),
        baseline_net=money(reference),
        net=money(net) if net is not None else None,
        required_volume=needed,
        required_lift=needed - q0 if needed is not None else None,
        exploratory=volume is None,
        feasible=not issues,
        excluded_by=issues,
    )


def freeze(d, judgments, candidates, calls, evidence):
    by_id = {str(e["evidence_id"]): e for e in evidence}
    indexed = {c["call_id"]: c for c in calls}
    items = []
    for j in judgments:
        for ref in j["body"]["evidence_refs"]:
            e = by_id[ref["evidence_id"]]
            c = indexed[e["call_id"]]
            require(c["status"] == "succeeded" and readable_version(c["versions"]), "invalid_call")
            require(
                c["fields"].get(e["pointer"]) == e["metadata"]
                and e["metric"] == e["metadata"]["metric"]
                and ref["purpose"] in e["metadata"]["allowed"],
                "evidence_mismatch",
            )
            require(digest(pointer_value(visible(c), e["pointer"])) == digest(e["value"]), "snapshot_corrupt")
            items.append(
                dict(
                    **ref,
                    judgment_id=j["judgment_id"],
                    metric=e["metric"],
                    call_id=c["call_id"],
                    pointer=e["pointer"],
                    value_hash=digest(e["value"]),
                    metadata=e["metadata"],
                    versions=c["versions"],
                    visible_hash=c["visible_hash"],
                )
            )
    return plain(
        {
            "format": "manifest-v1",
            "scope": d["scope_key"],
            "decision_as_of": d["decision_as_of"],
            "product": d["product"],
            "versions": d["versions"],
            "items": items,
            "assumptions": [
                {
                    k: c["body"][k]
                    for k in ("assumptions", "window", "extra_loss", "expected_volume", "formula")
                }
                for c in candidates
            ],
            "failures": [
                {"call_id": c["call_id"], "error": c["error_code"]} for c in calls if c["error_code"]
            ],
            "trace_hash": digest(calls),
        }
    )


def render(body):
    lines = [
        (
            f"{body['source_env']} · {body['mode']} · {body['hotel_id']} · {body['stay_date']} · {body['decision_as_of']} · "
            f"{body['product'].get('channel', '渠道待核')}/{body['product'].get('room_type', '房型待核')}"
        ),
        f"{body['status']} · {body['action']} · {body['reason']}",
        "平台未放行，归档不代表执行。",
    ]
    if "trace" in body:
        trace = body["trace"]
        lines.append(f"回放匹配 {trace['matched']}/{trace['expected']} · 漏调序号 {trace['missing_call_seqs']}")
    if body["checks"].get("blocker"):
        lines.append("取证阻塞 · " + body["checks"]["blocker"])
    for j in body["judgments"]:
        lines.append(f"{j['conclusion']}（{j['reason']}）")
        for ref in j["evidence_refs"]:
            e = body["evidence"][ref["evidence_id"]]
            lines.append(
                f"{ref['role']} · {e['metric']} = {e['value']} · {e['call_id']} {e['pointer']} · 源行 {e['metadata']['source_rows']} · {e['metadata'].get('quality_flags', [])}"
            )
        lines.extend(j["limitations"])
    for c in body["candidates"]:
        lines.append(
            f"{c['kind']} {c['price']} {c['currency']} · {c['window']} · 保本间夜 {c['required_volume']} · "
            f"净贡献 {c['net'] or '未知'} · {c['assumptions']} · {c['excluded_by'] or '可行'}"
        )
    for gap in body["gaps"]:
        owners = "、".join([gap["owner"], *gap["collaborators"]])
        lines.append(f"待补 {gap['item']} · {gap['impact']} · {owners}")
    for label, key in [
        ("选定方案", "selected_price"),
        ("风险", "risk"),
        ("适用条件", "conditions"),
        ("有效期", "valid_until"),
        ("复核时间", "review_at"),
        ("退出信号", "review_signal"),
    ]:
        if body.get(key) is not None:
            lines.append(f"{label} · {body[key]}")
    return "\n".join(lines)


def business_submission(db, d, req, evidence, calls):
    # Only verified product fields can clear these gates. The retained feeds
    # currently supply none of them. Never promote an ordinary call.
    if d["mode"] != "live" or d["source_env"] != "business":
        return req
    gates = {
        "effective_price": ("执行价", "无法确认维持基线"),
        "sellable_inventory": ("实际可售", "无法核对销量上限"),
        "anchor": ("可比竞对锚价", "无法验证同条件可订报价"),
        "price_floor": ("价格下限", "无法确认政策范围"),
        "price_ceiling": ("价格上限", "无法确认政策范围"),
        "cost": ("单房成本", "无法复算净贡献"),
        "commission": ("佣金率", "无法复算净贡献"),
        "base_volume": ("基准销量", "无法复算保本销量"),
    }
    valid = {
        e["metric"]
        for e in evidence
        if e["value"] is not None
        and PURPOSES.get(e["metric"]) in e["metadata"]["allowed"]
        and e["metadata"]["source_type"] != "synthetic"
    }
    missing = [v for k, v in gates.items() if k not in valid]
    if not d["product"].get("product_id"):
        missing.append(("产品条件", "需确认房型、渠道和产品条款"))
    if not missing:
        return req
    require(calls or (req.action == "wait" and req.gaps), "query_evidence_first")
    gaps = [Gap(item=item, impact=impact, owner="收益经理") for item, impact in missing]
    now = one(db, "SELECT clock_timestamp() AS t")["t"]
    return Submit(
        request_id=req.request_id,
        action="wait",
        judgment_ids=req.judgment_ids,
        gaps=gaps,
        reason=req.reason if req.action == "wait" else "必要实盘证据未核实，暂缓定价",
        review_at=req.review_at if req.review_at and req.review_at > now else now + timedelta(hours=1),
        review_signal=req.review_signal
        if req.action == "wait" and req.review_signal
        else "补齐同条件产品证据后重新评估",
    )


def seal(db, d, req):
    request_hash = digest(data(req))
    requested = req.action
    did = d["decision_id"]
    calls = rows(db, "SELECT * FROM audit.mcp_call_log WHERE decision_id=%s ORDER BY call_seq", did)
    pending = [str(c["call_id"]) for c in calls if c["status"] == "running"]
    require(not pending, "calls_pending", pending)
    judgments = collect(db, did, "judgment")
    candidates = collect(db, did, "candidate")
    evidence = collect(db, did, "evidence")
    validate_ids(req.judgment_ids, judgments, "judgment_id")
    require(d["decision_as_of"] <= d["created_at"], "future_cutoff")
    original = req
    req = business_submission(db, d, req, evidence, calls)
    picked = None
    if d["report_only"]:
        require(req.action == "report" and not req.candidate_id, "report_only")
        require(judgments or calls or d["mode"] == "trace", "empty_report")
        status = "completed"
    else:
        require(
            req.review_at and req.review_at > d["decision_as_of"] and req.review_signal, "review_required"
        )
        if req.action == "wait":
            require(req.gaps and not req.candidate_id, "missing_followup")
            status = "deferred"
        else:
            require(
                req.action != "report"
                and req.judgment_ids
                and not req.gaps
                and req.risk
                and req.conditions
                and req.valid_until
                and req.valid_until >= req.review_at,
                "incomplete_advice",
            )
            require(
                any(j["judgment_id"] in req.judgment_ids and j["body"]["rule_refs"] for j in judgments),
                "rules_required",
            )
            base = next((c for c in candidates if c["kind"] == "baseline"), None)
            picked = next((c for c in candidates if c["candidate_id"] == req.candidate_id), None)
            require(
                base and len(candidates) >= 2 and picked and picked["body"]["feasible"], "invalid_selection"
            )
            require(
                set(picked["body"]["judgment_ids"]) <= set(map(str, req.judgment_ids)), "uncited_judgment"
            )
            expected = "hold" if picked == base else "raise" if picked["price"] > base["price"] else "lower"
            require(req.action == ("trial" if picked["body"]["exploratory"] else expected), "action_mismatch")
            status = "submitted"
    eligible = status == "submitted" and d["source_env"] == "business" and d["mode"] == "live"
    if eligible:
        validate_replacement(db, d)
    manifest = freeze(d, judgments, candidates, calls, evidence)
    if status == "deferred":
        succeeded = [c for c in calls if c["status"] == "succeeded"]
        if succeeded:
            selected = list(map(str, req.judgment_ids or [j["judgment_id"] for j in judgments]))
            cited = {item["judgment_id"] for item in manifest["items"]}
            require(
                selected and set(selected) <= cited,
                "judgment_required",
                {
                    "next": "record_judgment",
                    "expected": references(succeeded[0]["call_id"], succeeded[0]["fields"]),
                },
            )
            if not req.judgment_ids:
                req = req.model_copy(update={"judgment_ids": [j["judgment_id"] for j in judgments]})
        else:
            manifest["blocker"] = "all_calls_failed" if calls else "no_query_performed"
    body = dict(
        **data(req),
        status=status,
        eligible_for_platform_check=eligible,
        platform_status="unchecked",
        manager_feedback=None,
        execution=None,
        outcome=None,
        display_receipt=None,
        template="v1",
        checks={
            "scope": "passed",
            "pending": 0,
            "requested_action": requested,
            "blocker": manifest.get("blocker"),
            "pricing": "passed"
            if picked
            else "insufficient_evidence"
            if status == "deferred"
            else "not_applicable",
        },
        selected_price=money(picked["price"]) if picked else None,
        judgments=[dict(**r["body"], judgment_id=r["judgment_id"]) for r in judgments],
        candidates=[dict(**r["body"], candidate_id=r["candidate_id"]) for r in candidates],
        evidence={str(r["evidence_id"]): r for r in evidence},
        **{
            k: d[k]
            for k in (
                "decision_id",
                "product",
                "hotel_id",
                "stay_date",
                "decision_as_of",
                "mode",
                "source_env",
            )
        },
    )
    body["submitted_gaps"] = [data(gap) for gap in original.gaps]
    body["gaps"] = merge_gaps(original.gaps, req.gaps if req is not original else [])
    if d["mode"] == "trace":
        from .replay import trace_summary, verified

        parent = one(db, "SELECT * FROM decision.decision_run WHERE decision_id=%s", d["parent_decision_id"])
        _, previous = verified(db, parent)
        body["trace"] = trace_summary(previous, calls)
        body["missing_calls"] = len(body["trace"]["missing_call_seqs"])
    body = plain(body)
    text = render(body)
    result = insert(
        db,
        "decision.decision_result",
        {
            "decision_id": did,
            "result_id": uuid4(),
            "request_id": req.request_id,
            "request_hash": request_hash,
            "candidate_id": req.candidate_id,
            "body": body,
            "rendered": text,
            "content_hash": digest([body, text]),
        },
    )
    from psycopg.types.json import Jsonb

    db.execute(
        """UPDATE decision.decision_run SET status=%s,closed_at=clock_timestamp(),
               manifest=%s,manifest_hash=%s WHERE decision_id=%s""",
        (status, Jsonb(manifest), digest(manifest), did),
    )
    return result


def write(db, d, op, req):
    did = d["decision_id"]
    table = "decision.decision_" + op
    hashed = digest(data(req))
    old = one(db, f"SELECT * FROM {table} WHERE decision_id=%s AND request_id=%s", did, req.request_id)
    if old:
        require(old["request_hash"] == hashed, "key_conflict")
        return old
    require(d["status"] == "open", "sealed")
    if op == "result":
        expire(db, did)
        return seal(db, d, req)
    body = (judgment if op == "judgment" else candidate)(db, d, req)
    extra = {"kind": req.kind, "price": req.price, "currency": req.currency} if op == "candidate" else {}
    return insert(
        db,
        table,
        dict(
            decision_id=did,
            request_id=req.request_id,
            request_hash=hashed,
            body=body,
            **{op + "_id": uuid4()},
            **extra,
        ),
    )


def validate_replacement(db, d):
    lock(db, d["scope_key"])
    latest = one(
        db,
        """SELECT decision_id,decision_as_of FROM decision.decision_run
             WHERE scope_key=%s AND mode='live' AND status='submitted' ORDER BY closed_at DESC LIMIT 1""",
        d["scope_key"],
    )
    require(
        (latest is None and d["supersedes_decision_id"] is None)
        or (
            latest
            and latest["decision_id"] == d["supersedes_decision_id"]
            and latest["decision_as_of"] < d["decision_as_of"]
        ),
        "stale_decision",
    )
