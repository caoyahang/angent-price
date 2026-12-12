import pytest
from pydantic import ValidationError

from revmoment_ontology import breakeven_volume_lift, describe, load_ontology
from revmoment_ontology.ontology import Ontology


@pytest.fixture(scope="module")
def ontology():
    return load_ontology()


def test_ontology_loads_and_references_resolve(ontology):
    assert ontology.version
    assert {"hotel", "rate_product", "quote_observation"} <= {e.id for e in ontology.entities}


def test_bad_reference_is_rejected():
    with pytest.raises(ValidationError, match="不存在的实体"):
        Ontology.model_validate({
            "version": "x",
            "relations": [{"id": "r", "name": "r", "definition": "d", "from": "nope", "to": "nope"}],
        })


def test_confirmed_needs_owner():
    with pytest.raises(ValidationError, match="confirmed_by"):
        Ontology.model_validate({
            "version": "x",
            "concepts": [{"id": "c", "name": "c", "definition": "d", "status": "confirmed"}],
        })


def test_find_by_chinese_name(ontology):
    hits = ontology.find("高阶竞对最低可比价")
    assert [h.id for h in hits] == ["high_tier_min_comparable_price"]


def test_describe_includes_definition_and_sources(ontology):
    result = describe(ontology, "online_otb")
    assert result["ontology_version"] == ontology.version
    metric = result["matches"][0]
    assert metric["id"] == "online_otb"
    assert "etl.otb_hourly_snapshots" in {source["table"] for source in metric["source_tables"]}


def test_related_shows_influences(ontology):
    rel = ontology.related("pickup_pace")
    assert {i["id"] for i in rel["influences"]} == {"pace_signals_demand", "pressure_slows_pickup"}


def test_unknown_quality_flag_keeps_known_notes(ontology):
    key = "historical_visibility_unverified"
    flag = next(flag for flag in ontology.quality_flags if flag.id == key)
    assert ontology.flag_notes([key, "unknown_flag"]) == [
        f"{flag.name}。{flag.meaning} {flag.impact}",
        "未登记的质量标志 unknown_flag，含义待补充到 quality_flags.yaml",
    ]


def test_breakeven_1099_to_988(ontology):
    result = breakeven_volume_lift(ontology, 1099, 988)
    assert result.value == pytest.approx(0.1123, abs=1e-4)


def test_breakeven_rejects_price_increase(ontology):
    with pytest.raises(ValueError, match="低于"):
        breakeven_volume_lift(ontology, 988, 1099)
