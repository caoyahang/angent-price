"""Versioned, offline evidence policy shared by the producer and the archive."""

import hashlib
import json
import re
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

from .ontology import load_ontology

VERSION = load_ontology().version
POLICY = "decision-fields-2"
RESPONSE = "1"
# These sources lack verified point-in-time field projections.
ORDINARY_QUERIES = {
    "query_operating_actuals", "query_monthly_overview", "query_last_year_same_period",
    "query_posted_prices", "query_strategy_dashboard", "query_revenue_moments",
    "query_traffic", "query_pricing_decision", "query_team_orders",
}
TOOLS = {
    *ORDINARY_QUERIES,
    "get_entity",
    "list_ontology",
    "describe",
    "query_otb",
    "query_net_pickup",
    "query_stay_evidence",
    "get_metric",
    "query_comparable_quotes",
    "configured_room_count",
    "breakeven_volume_lift",
    "training_inputs",
}
PURPOSES = {
    "effective_price": "baseline",
    "sellable_inventory": "inventory",
    "price_floor": "policy",
    "price_ceiling": "policy",
    "anchor": "comparison",
    "cost": "cost",
    "commission": "cost",
    "base_volume": "volume",
}
DEMO_PRODUCT = {
    "product_id": "DEMO-STD",
    "room_type": "STD",
    "channel": "training",
    "occupancy": 2,
    "nights": 1,
    "meal": "none",
    "tax_included": True,
    "cancel_policy": "flexible",
}


def training_inputs(hotel_id, stay_date, product_id):
    """A single isolated, invented dataset. Never infer eligibility from user-supplied values."""
    if (hotel_id, stay_date, product_id) != (35, "2026-12-17", "DEMO-STD"):
        raise ValueError("no_fixture")
    return {
        "hotel_id": 35,
        "stay_date": "2026-12-17",
        "product": DEMO_PRODUCT,
        "ontology_version": VERSION,
        "source_env": "synthetic",
        "currency": "CNY",
        "source_id": "training-1",
        "observed_at": "2026-12-12T08:00:00+08:00",
        "available_at": "2026-12-12T08:05:00+08:00",
        "valid_until": "2026-12-17T00:00:00+08:00",
        "effective_price": 1099,
        "sellable_inventory": 12,
        "price_floor": 800,
        "price_ceiling": 1400,
        "anchor": 1050,
        "cost": 150,
        "commission": "0.10",
        "base_volume": 8,
    }


def encode(value):
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    if isinstance(value, (UUID, Decimal, date)):
        return str(value)
    raise TypeError(type(value).__name__)


def digest(value):
    raw = json.dumps(
        value, default=encode, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def clean(value):
    if isinstance(value, dict):
        return {
            k: clean(v)
            for k, v in value.items()
            if not re.search(
                r"password|secret|token|authorization|phone|email|guest|contact|credential|reasoning|team_name|sales_person|raw_preview|report_keys",
                k,
                re.IGNORECASE,
            )
        }
    if isinstance(value, list):
        return [clean(v) for v in value]
    # A canonical UUID can contain an 11-digit substring in its last group.
    if isinstance(value, str) and re.fullmatch(
        r"(?i)[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", value
    ):
        return value
    if isinstance(value, str) and re.search(
        r"(?i)bearer\s|(?:token|password|secret)\s*[:=]|\S+@\S+\.\S+|(?<!\d)1[3-9]\d{9}(?!\d)", value
    ):
        return "[redacted]"
    return value


def pointer_value(obj, pointer):
    if not pointer.startswith("/") or re.search("~(?![01])", pointer):
        raise ValueError("invalid_pointer")
    try:
        for raw in pointer[1:].split("/"):
            key = raw.replace("~1", "/").replace("~0", "~")
            if isinstance(obj, list):
                if not re.fullmatch("0|[1-9][0-9]*", key):
                    raise ValueError("invalid_index")
                key = int(key)
            obj = obj[key]
        return obj
    except (KeyError, TypeError, IndexError):
        raise ValueError("unknown_pointer") from None


def project(tool, args, snapshot, context):
    """Deny by default. Retained rows have no verified first visibility."""
    if tool not in TOOLS or snapshot.get("ontology_version") != VERSION:
        raise ValueError("unsupported_schema")
    for key in ("hotel_id", "stay_date", "product_id"):
        if key in args and str(snapshot.get(key, args[key])) != str(args[key]):
            raise ValueError("wrong_scope")
    if snapshot.get("source_env", context["source_env"]) != context["source_env"]:
        raise ValueError("wrong_environment")
    if tool in ORDINARY_QUERIES:
        if context["mode"] != "reconciliation" or context["source_env"] != "business":
            raise ValueError("ordinary_only")
        return snapshot, {}
    synthetic = tool == "training_inputs"
    if synthetic:
        if (
            context["source_env"] != "synthetic"
            or snapshot != training_inputs(**args)
            or context["product"] != DEMO_PRODUCT
        ):
            raise ValueError("invalid_fixture")
        cutoff = datetime.fromisoformat(context["decision_as_of"])
        if not (
            datetime.fromisoformat(snapshot["observed_at"]) <= cutoff
            and datetime.fromisoformat(snapshot["available_at"])
            <= cutoff
            < datetime.fromisoformat(snapshot["valid_until"])
        ):
            return missing()
    if context["mode"] != "reconciliation" and not synthetic:
        return restricted_fields(tool, args, snapshot, context)

    fields = {}

    def register(path, metric, unit, sources, purpose="reconciliation", grain="hotel", currency=None):
        value = pointer_value(snapshot, path)
        fields[path] = {
            "metric": metric,
            "unit": unit,
            "grain": grain,
            "currency": currency,
            "source_type": "synthetic" if synthetic else "retained",
            "source_rows": sources,
            "observed_at": snapshot.get("observed_at"),
            "available_at": snapshot.get("available_at", snapshot.get("first_visible_at")),
            "valid_until": snapshot.get("valid_until"),
            "retrieved_at": snapshot.get("retrieved_at"),
            "capture_slot": snapshot.get("capture_slot", snapshot.get("observation")),
            "product": snapshot.get("product", snapshot.get("subject_terms")),
            "quality_flags": snapshot.get("quality_flags", []),
            "dependencies": [],
            "allowed": ["missing"] if value is None else [purpose],
        }

    if tool == "training_inputs":
        for key, purpose in PURPOSES.items():
            unit = (
                "rooms" if purpose in ("inventory", "volume") else "ratio" if key == "commission" else "CNY"
            )
            register(
                "/" + key, key, unit, ["training-1"], purpose, "product", "CNY" if unit == "CNY" else None
            )
    elif tool == "query_otb":
        register(
            "/online_rooms",
            "online_otb",
            "rooms",
            [r["source_id"] for r in snapshot["online_evidence"]],
            grain="online",
        )
        fields["/online_rooms"]["mapping"] = snapshot["segment_tree"]
        total = snapshot["total_evidence"]
        register("/total_rooms", "hotel_otb", "rooms", [total["source_id"]] if total else [])
    elif tool == "query_net_pickup":
        register(
            "/net_pickup_rooms",
            "net_pickup_rooms",
            "rooms",
            [r["source_id"] for side in ("start", "end") for r in snapshot[side]["evidence"]],
            grain=snapshot["market"],
        )
        fields["/net_pickup_rooms"]["dependencies"] = [snapshot[k]["slot"] for k in ("start", "end")]
    elif tool == "get_metric":
        register("/value", snapshot["metric_id"], snapshot["unit"], source_ids(snapshot["evidence"]))
    elif tool == "query_stay_evidence":
        from .catalog import PROJECTIONS

        for metric, (key, section, *deps) in PROJECTIONS.items():
            path = f"/{section}/values/{key}"
            if key not in snapshot[section]["values"]:
                continue
            register(
                path,
                metric,
                "ratio" if metric == "transient_otb_pace" else "rooms",
                source_ids([snapshot[k] for k in [section, *deps]]),
            )
            fields[path]["quality_flags"] = snapshot[section]["quality_flags"]
        for i, row in enumerate(snapshot["posted_prices"]["rows"]):
            if "price" not in row or "id" not in row:
                continue
            register(f"/posted_prices/rows/{i}/price", "posted_price", "unknown", [row["id"]])
    elif tool == "configured_room_count":
        register("/value", tool, "rooms", source_ids(snapshot))
    elif tool == "breakeven_volume_lift":
        register("/value", tool, "ratio", [], "revenue_only")
        fields["/value"].update(source_type="calculation", dependencies=args, formula="price-ratio-v1")
    elif tool == "query_comparable_quotes" and snapshot["anchor"]:
        register("/anchor/amount", "quote_anchor", "CNY", source_ids(snapshot["included"]), currency="CNY")
    return snapshot, fields


def source_ids(data):
    ids = []
    if isinstance(data, list):
        for entry in data:
            ids.extend(source_ids(entry))
    if isinstance(data, dict):
        for key, value in data.items():
            if key in ("id", "source_id", "config_id", "quote_id") and value is not None:
                ids.append(value)
            elif key == "source_ids":
                ids.extend(value)
            else:
                ids.extend(source_ids(value))
    return ids


def missing():
    return (
        {"value": None, "missing_reason": "time_or_purpose_unverified", "ontology_version": VERSION},
        {"/value": {"metric": "unavailable", "allowed": ["missing"], "source_rows": [], "dependencies": []}},
    )


def readable_version(versions):
    # Legacy evidence is replayed with its original permissions, never reclassified.
    key = tuple(versions.get(k) for k in ("ontology", "policy", "response_schema"))
    return key in {
        (VERSION, POLICY, RESPONSE),
        ("0.9.5", "decision-fields-2", "1"),
        ("0.9.4", "decision-fields-2", "1"),
        ("0.9.0", "decision-fields-2", "1"),
        ("0.8.0", "decision-fields-1", "1"),
    }


def missing_guidance(fields):
    """Explain sealed permissions outside visible, including legacy evidence."""
    if not any("missing" in f["allowed"] for f in (fields or {}).values()):
        return {}
    return {"missing_guidance": {
        "purpose=missing": "合法的缺项用途，已声明该证据仅用于说明缺失。",
        "role=exclude": "排除出数值计算和定价依据，空值不能填零。",
        "reason": "按字段的 reason 或 missing_reason 解释。visibility_unverified 表示无法确认截止点前可见。",
        "time_or_purpose_unverified": "时间或用途未核实的汇总标记，不能推断两者都未核实。以字段原因为准。",
    }}


def references(cid, fields):
    """Ready-to-submit references, relative to the persisted visible response."""
    return [
        {
            "call_id": str(cid),
            "pointer": path,
            "purpose": purpose,
            "role": "exclude" if purpose == "missing" else "support",
            "slot": info["metric"],
        }
        for path, info in sorted(fields.items())
        for purpose in info["allowed"]
        if not info.get("compatibility_alias")
    ]


def _instant(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError("missing_offset")
    return dt


def _qualified(metric, value, proof, cutoff, context, args):
    # The trusted source adapter must attest to this exact revision. An ETL
    # write timestamp, client argument or retrieval timestamp is not proof.
    if not proof:
        return "visibility_unverified"
    if (
        proof.get("hotel_id") != args.get("hotel_id")
        or proof.get("stay_date") != args.get("stay_date")
        or not proof.get("source_rows")
        or proof.get("value_hash") != digest(value)
        or proof.get("arguments_hash") != digest(args)
        or proof.get("quality_flags") != []
        or proof.get("revision_verified") is not True
    ):
        return "source_unverified"
    if (
        metric in {"transient_otb_pace", "historical_transient_mean", "net_pickup_rooms", "room_balance"}
        and proof.get("dependencies_verified") is not True
    ):
        return "dependency_unverified"
    if metric == "online_otb" and proof.get("mapping_verified") is not True:
        return "mapping_unverified"
    if metric in ("effective_price", "sellable_inventory", "anchor"):
        if not context["product"].get("product_id") or proof.get("product") != context["product"]:
            return "product_unconfirmed"
        if proof.get("purpose_verified") is not True or not proof.get("valid_until"):
            return "purpose_unverified"
        if metric != "sellable_inventory" and proof.get("currency") != "CNY":
            return "currency_unverified"
    try:
        observed = _instant(proof["observed_at"])
        available = _instant(proof["available_at"])
        if not observed <= available <= cutoff:
            return "outside_cutoff"
        if proof.get("valid_until") and cutoff >= _instant(proof["valid_until"]):
            return "expired"
    except (TypeError, ValueError, KeyError):
        return "visibility_unverified"
    return None if value is not None else "missing_value"


FOLLOW_UP = {
    "product_unconfirmed": "确认房型、渠道及售卖条款后新建关联任务",
    "outside_cutoff": "核对截止点前可见的版本，晚到记录仅用于后续复核",
    "expired": "补齐截止点有效的来源版本",
    "mapping_unverified": "核验市场映射及其生效时间",
    "dependency_unverified": "核对派生指标的原始输入和版本",
    "target_unverified": "请收益经理确认目标和适用版本",
    "policy_scope_unverified": "核对限价适用客源和有效期",
    "currency_and_terms_unverified": "核验原币、税费和售卖条件",
    "comparison_unverified": "核对竞对分层、可订状态及同条件报价",
}


def restricted_fields(tool, args, snapshot, context):
    """Build a fresh allowlisted projection. Never copy raw rows, notes or derived siblings."""
    from .catalog import PROJECTIONS

    cutoff = _instant(context["decision_as_of"])
    obs = args.get("observation", {})
    if obs.get("kind") == "as_of":
        cutoff = min(cutoff, _instant(obs["as_of"]))
    view = {"ontology_version": VERSION, "field_status": {}}
    fields = {}
    # Only source-side versions can establish historical visibility. Current
    # retained feeds provide no proofs, so their values stay unavailable.
    proofs = snapshot.get("field_versions", {})

    def add(key, metric, value, unit="rooms", deps=(), blocked=None):
        path = "/" + key
        proof = proofs.get(metric, {})
        if (
            proof
            and not blocked
            and (
                snapshot.get("quality_flags")
                or snapshot.get("usage") == "reconciliation_only"
                or snapshot.get("visibility") == "historical_visibility_unverified"
            )
        ):
            blocked = "source_unverified"
        reason = blocked or _qualified(metric, value, proof, cutoff, context, args)
        if not reason and (isinstance(value, bool) or not isinstance(value, (int, float, str))):
            reason = "invalid_value"
        if not reason:
            try:
                if not Decimal(str(value)).is_finite():
                    reason = "invalid_value"
            except ArithmeticError:
                reason = "invalid_value"
        if deps and any(view["field_status"][k]["purpose"] == "missing" for k in deps):
            reason = "dependency_unverified"
        purpose = "missing" if reason else PURPOSES.get(metric, "reference")
        view[key] = None if reason else value
        view["field_status"][key] = {
            "metric": metric,
            "purpose": purpose,
            "reason": reason,
            "retryable": False,
        }
        if reason:
            action = FOLLOW_UP.get(reason, "核对源行、首次可见时间和修订历史")
            if reason == "product_source_unverified":
                action = {"anchor": "核对同条件可订竞对报价",
                          "effective_price": "取得渠道实际生效回执",
                          "sellable_inventory": "核对房型渠道可售及锁房扣减"}[metric]
            view["field_status"][key]["next_action"] = action
        fields[path] = {
            "metric": metric,
            "unit": unit,
            "allowed": [purpose],
            "dependencies": list(deps),
            "source_type": "unavailable" if reason else "verified",
            "source_rows": [] if reason else proof["source_rows"],
            "missing_reason": reason,
        }
        if not reason:
            fields[path].update(
                {
                    k: proof[k]
                    for k in ("observed_at", "available_at", "valid_until", "product", "currency")
                    if k in proof
                }
            )

    if tool == "breakeven_volume_lift":
        # Deterministic user assumptions have no source observation or pricing authority.
        return calculator(snapshot, args)
    if tool == "query_otb":
        add("online_rooms", "online_otb", snapshot.get("online_rooms"))
        add("total_rooms", "hotel_otb", snapshot.get("total_rooms"))
    elif tool == "query_stay_evidence":
        for metric, (key, section, *deps) in PROJECTIONS.items():
            value = snapshot.get(section, {}).get("values", {}).get(key)
            add(
                metric,
                metric,
                value,
                "ratio" if metric == "transient_otb_pace" else "rooms",
                ("historical_transient_mean", "online_otb", "offline_otb")
                if metric == "transient_otb_pace"
                else (),
                blocked="source_unverified"
                if proofs.get(metric) and snapshot.get(section, {}).get("quality_flags")
                else None,
            )
        for metric, section, key in (
            ("effective_price", "execution", "effective_price"),
            ("sellable_inventory", "inventory", "sellable_rooms"),
            ("anchor", "competitor_quotes", "anchor"),
        ):
            part = snapshot.get(section, {})
            blocked = None
            if not context["product"].get("product_id"):
                blocked = "product_unconfirmed"
            elif not proofs.get(metric) or part.get("quality_flags"):
                blocked = "product_source_unverified"
            add(
                metric,
                metric,
                part.get("values", {}).get(key),
                "rooms" if metric == "sellable_inventory" else "CNY",
                blocked=blocked,
            )
        add(
            "online_target_rooms",
            "online_target_rooms",
            snapshot.get("sales_target", {}).get("values", {}).get("online_target_rooms"),
            blocked="target_unverified",
        )
        add("posted_price", "posted_price", None, "unknown", blocked="currency_and_terms_unverified")
        add("price_limits", "price_limits", None, "unknown", blocked="policy_scope_unverified")
    elif tool == "get_metric":
        metric = args.get("metric_id", snapshot["metric_id"])
        if metric not in PROJECTIONS or metric != snapshot["metric_id"]:
            raise ValueError("unknown_metric")
        proof = proofs.get(metric, {})
        add(
            "value",
            metric,
            snapshot.get("value"),
            snapshot["unit"],
            blocked="dependency_unverified"
            if len(PROJECTIONS[metric]) > 2 and not proof.get("dependencies_verified")
            else None,
        )
    elif tool == "query_net_pickup":
        add(
            "value",
            "net_pickup_rooms",
            snapshot.get("net_pickup_rooms"),
            blocked=None
            if proofs.get("net_pickup_rooms", {}).get("dependencies_verified")
            else "dependency_unverified",
        )
    elif tool == "configured_room_count":
        add("value", tool, snapshot.get("value"))
    elif tool == "query_comparable_quotes":
        quote = snapshot.get("anchor") or {}
        terms = context["product"]
        matches = (
            terms.get("product_id") == args.get("product_id")
            and terms.get("nights") == 1
            and all(
                snapshot.get("subject_terms", {}).get(k) == terms.get(k)
                for k in ("room_type", "channel", "meal", "cancel_policy", "tax_included", "occupancy")
            )
        )
        included = snapshot.get("included", [])
        eligible = (
            matches
            and quote.get("currency") == "CNY"
            and included
            and _instant(snapshot["as_of"]) <= cutoff
            and all(
                q["bookable"]
                and q["price"]["currency"] == "CNY"
                and _instant(q["observed_at"]) <= _instant(q["available_at"]) <= _instant(snapshot["as_of"])
                for q in included
            )
        )
        add(
            "value",
            "anchor",
            quote.get("amount"),
            "CNY",
            blocked=None if eligible else "comparison_unverified",
        )
    else:
        raise ValueError("unsupported_projection")
    if all(f["allowed"] == ["missing"] for f in fields.values()):
        if "/value" not in fields:
            view["value"] = None
            fields["/value"] = {
                "metric": tool + "_unavailable",
                "allowed": ["missing"],
                "source_rows": [],
                "dependencies": [],
                "compatibility_alias": True,
                "missing_reason": "time_or_purpose_unverified",
            }
        view["missing_reason"] = "time_or_purpose_unverified"
    return view, fields


def calculator(snapshot, args):
    value = snapshot["value"]
    return {"value": value, "ontology_version": VERSION, "usage": "revenue_only"}, {
        "/value": {
            "metric": "breakeven_volume_lift",
            "allowed": ["revenue_only" if value is not None else "missing"],
            "source_rows": [],
            "source_type": "calculation",
            "formula": "price-ratio-v1",
            "dependencies": args,
        }
    }
