"""酒店收益本体与可独立调用的业务查询。"""

from .catalog import Kind, MetricEvidence, get_metric, list_ontology
from .case_metrics import CaseMetricEvidence, CaseMetricResult, calculate_case_metric
from .entities import get_entity
from .metrics import breakeven_volume_lift, configured_room_count
from .ontology import Ontology, describe, load_ontology
from .otb import AsOfObservation, CaptureSlotObservation, LatestObservation, OtbObservation, OtbResult, query_otb
from .pickup import NetPickupResult, query_net_pickup
from .quote_source import supports_comparable_quotes
from .quote_types import ComparableQuoteResult, Tier
from .quotes import query_comparable_quotes
from .stay_evidence import StayEvidenceResult, query_stay_evidence, supports_stay_evidence
from .results import DescribeResult, EntityResult, ScalarResult

__all__ = [
    "Kind", "MetricEvidence", "get_metric", "list_ontology",
    "Ontology", "describe", "load_ontology", "get_entity", "DescribeResult", "EntityResult",
    "query_otb", "OtbObservation", "OtbResult", "AsOfObservation", "CaptureSlotObservation", "LatestObservation",
    "CaseMetricEvidence", "CaseMetricResult", "calculate_case_metric",
    "query_stay_evidence", "StayEvidenceResult", "supports_stay_evidence",
    "query_net_pickup", "NetPickupResult",
    "query_comparable_quotes", "supports_comparable_quotes", "ComparableQuoteResult", "Tier",
    "breakeven_volume_lift", "configured_room_count", "ScalarResult",
]
