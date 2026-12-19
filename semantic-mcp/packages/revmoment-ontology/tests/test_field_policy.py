import json

import pytest
from revmoment_ontology.decision_policy import VERSION, digest, project, references
from revmoment_ontology.results import FieldVersion

ARGS = {"hotel_id": 35, "stay_date": "2026-12-17", "observation": {"kind": "latest"}}
CUTOFF = "2026-12-16T10:00:00+08:00"
CTX = {
    "mode": "live",
    "decision_as_of": CUTOFF,
    "source_env": "business",
    "product": {"product_id": "example", "channel": "test"},
}


def proof(value, **changes):
    kwargs = {
        "hotel_id": 35,
        "stay_date": ARGS["stay_date"],
        "source_rows": [71],
        "observed_at": "2026-12-16T09:00:00+08:00",
        "available_at": CUTOFF,
        "arguments_hash": digest(ARGS),
        "value_hash": digest(value),
        "quality_flags": [],
        "revision_verified": True,
    }
    return FieldVersion(**(kwargs | changes)).model_dump(mode="json")


@pytest.mark.parametrize("mode", ["live", "blind"])
def test_mixed_versions(mode):
    snapshot = {
        "ontology_version": VERSION,
        "total_rooms": 0,
        "online_rooms": 99123,
        "online_evidence": [{"source_id": 99123}],
        "quality_notes": ["99123"],
        "field_versions": {
            "hotel_otb": proof(0),
            "online_otb": proof(99123, mapping_verified=True, available_at="2026-12-16T10:01:00+08:00"),
        },
    }
    view, fields = project("query_otb", ARGS, snapshot, CTX | {"mode": mode})
    assert view["total_rooms"] == 0 and fields["/total_rooms"]["allowed"] == ["reference"]
    assert view["online_rooms"] is None and "99123" not in json.dumps([view, fields])
    assert references("cid", fields)[0]["purpose"] == "missing"


@pytest.mark.parametrize(
    "changes",
    [
        {"available_at": "2026-12-16T10:01:00+08:00"},
        {"revision_verified": False},
        {"hotel_id": 37},
        {"quality_flags": ["conflict"]},
        {"arguments_hash": "mismatch"},
        {"value_hash": "tampered"},
        {"valid_until": CUTOFF},
    ],
)
def test_denied(changes):
    snapshot = {
        "ontology_version": VERSION,
        "total_rooms": 17,
        "field_versions": {"hotel_otb": proof(17, **changes)},
    }
    view, fields = project("query_otb", ARGS, snapshot, CTX)
    assert view["total_rooms"] is None and fields["/total_rooms"]["source_rows"] == []


def test_product_proofs_and_dependencies():
    terms = CTX["product"]
    confirmed = {
        "product": terms,
        "purpose_verified": True,
        "currency": "CNY",
        "valid_until": "2026-12-17T00:00:00+08:00",
    }
    snapshot = {
        "ontology_version": VERSION,
        "execution": {"values": {"effective_price": 1024}},
        "inventory": {"values": {"sellable_rooms": 4}},
        "transient_pace": {"values": {"pace_ratio": "0.8"}},
        "field_versions": {
            "effective_price": proof(1024, **confirmed),
            "sellable_inventory": proof(4, **(confirmed | {"product": terms | {"channel": "other"}})),
            "transient_otb_pace": proof("0.8", dependencies_verified=True),
        },
    }
    view, fields = project("query_stay_evidence", ARGS, snapshot, CTX)
    assert view["effective_price"] == 1024 and fields["/effective_price"]["allowed"] == ["baseline"]
    assert view["sellable_inventory"] is None and view["transient_otb_pace"] is None
    assert "/value" not in fields
    snapshot["execution"]["quality_flags"] = ["execution_unverified"]
    assert project("query_stay_evidence", ARGS, snapshot, CTX)[0]["effective_price"] is None


def test_revenue_only():
    view, fields = project(
        "breakeven_volume_lift",
        {"current_price": 1099, "candidate_price": 988},
        {"ontology_version": VERSION, "value": 0.1123, "evidence": [{"current_price": 1099}]},
        CTX,
    )
    assert "evidence" not in view and fields["/value"]["allowed"] == ["revenue_only"]


def test_archive_redaction_preserves_identifiers():
    from revmoment_ontology.decision_policy import clean
    identifier = "00000000-0000-4000-a000-a13800000000"
    assert clean({"call_id": identifier, "sales_person": "example", "team_name": "example",
                  "raw_preview": "example", "text": "13800000000"}) == {
        "call_id": identifier, "text": "[redacted]"}
