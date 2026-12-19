"""Derive review information without changing sealed calls or historical manifests."""

from collections import Counter

from revmoment_ontology.decision_policy import digest

from .store import visible


def replay_receipt(task, calls):
    """Label archive IDs once and keep the source of each call, including repeated reads."""
    if task["mode"] not in ("reevaluate", "trace"):
        return {}
    lines = [
        f"父档号（parent_decision_id） {task['parent_decision_id']}",
        f"子档号（decision_id） {task['decision_id']}",
    ]
    for call in calls:
        lines.append(
            f"第 {call['call_seq']} 次 · 本次调用号（call_id） {call['call_id']} "
            f"→ 原调用号（original_call_id） {call['original_call_id']}"
        )
    return {"replay_receipt": "\n".join(lines)}


def business_content(value):
    # Only retrieval time is transport metadata. Preserve effective times,
    # source versions, quality flags and ordering of evidence rows.
    if isinstance(value, dict):
        return {k: business_content(v) for k, v in value.items() if k != "retrieved_at"}
    if isinstance(value, list):
        return [business_content(v) for v in value]
    return value


def business_hash(call):
    if call["status"] != "succeeded":
        return None
    return digest(business_content({"visible": visible(call), "fields": call["fields"]}))


def summarize(task, calls, result, evidence):
    tools = {}
    field_counts = Counter()
    ordered = []
    cited = Counter(e["call_id"] for e in evidence)
    for c in calls:
        stats = tools.setdefault(c["tool"], {"count": 0, "statuses": Counter(), "elapsed_ms": []})
        stats["count"] += 1
        stats["statuses"][c["status"]] += 1
        if c["elapsed_ms"] is not None:
            stats["elapsed_ms"].append(c["elapsed_ms"])
        fields = [f for f in (c["fields"] or {}).values() if not f.get("compatibility_alias")]
        missing = [f for f in fields if f["allowed"] == ["missing"]]
        for f in fields:
            field_counts.update(f["allowed"])
        ordered.append({
            "call_seq": c["call_seq"], "call_id": c["call_id"], "original_call_id": c["original_call_id"],
            "tool": c["tool"], "status": c["status"], "error": c["error_code"],
            "elapsed_ms": c["elapsed_ms"], "cited_fields": cited[c["call_id"]],
            "non_missing_fields": len(fields) - len(missing),
            "missing_fields": [{"metric": f["metric"], "reason": f.get("missing_reason")} for f in missing],
        })
    for stats in tools.values():
        timings = stats.pop("elapsed_ms")
        stats["timed_calls"] = len(timings)
        stats["measured_ms"] = sum(timings) if timings else None
    elapsed = task["closed_at"] - task["created_at"] if task["closed_at"] else None
    body = result["body"] if result else {}
    return {
        "call_count": len(calls), "by_tool": tools, "timeline": ordered,
        "field_purposes": field_counts, "evidence_count": len(evidence),
        "task_elapsed_ms": int(elapsed.total_seconds() * 1000) if elapsed is not None else None,
        "client_receive_order": None,
        "requested_action": body.get("checks", {}).get("requested_action"),
        "action": body.get("action"), "selected_price": body.get("selected_price"),
        "review_at": body.get("review_at"), "review_signal": body.get("review_signal"),
        "gap_count": len(body.get("gaps", [])),
    }


# Match known labels only, within one task (same scope and cutoff).
LABELS = {
    "effective_price": ("执行价", "实际执行价", "渠道实际生效价", "实际生效价"),
    "sellable_inventory": ("实际可售", "实际可售库存", "可售库存"),
    "anchor": ("可比竞对锚价", "同条件竞对锚价"),
    "price_floor": ("价格下限",), "price_ceiling": ("价格上限",),
    "cost": ("单房成本",), "commission": ("佣金率",),
    "base_volume": ("基准销量",), "product": ("产品条件", "产品条款"),
}


def merge_gaps(submitted, required):
    aliases = {alias: key for key, labels in LABELS.items() for alias in (*labels, key)}
    merged = {}
    for source, gaps in (("agent", submitted), ("service", required)):
        for gap in gaps:
            metric = aliases.get(gap.item)
            entry = merged.setdefault(metric or gap.item, {
                "metric_id": metric, "item": LABELS[metric][0] if metric else gap.item,
                "owner": gap.owner, "collaborators": [], "sources": [], "impacts": [],
            })
            if source == "agent" and gap.owner != entry["owner"]:
                if entry["owner"] == "收益经理":
                    entry["owner"] = gap.owner
                elif gap.owner not in entry["collaborators"]:
                    entry["collaborators"].append(gap.owner)
            if source not in entry["sources"]:
                entry["sources"].append(source)
            if gap.impact not in entry["impacts"]:
                entry["impacts"].append(gap.impact)
    for entry in merged.values():
        entry["impact"] = "。".join(entry.pop("impacts"))
    return list(merged.values())
