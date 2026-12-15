"""酒店收益本体与可独立调用的业务查询。"""

from .catalog import Kind, MetricEvidence, get_metric, list_ontology
from .case_metrics import CaseMetricEvidence, CaseMetricResult, calculate_case_metric
from .entities import get_entity
from .metrics import configured_room_count
from .ontology import Ontology, describe, load_ontology
from .otb import AsOfObservation, CaptureSlotObservation, LatestObservation, OtbObservation, OtbResult, query_otb
from .pickup import NetPickupResult, query_net_pickup
from .quote_source import supports_comparable_quotes
from .quote_types import ComparableQuoteResult, Tier
from .quotes import query_comparable_quotes
from .stay_evidence import StayEvidenceResult, query_stay_evidence, supports_stay_evidence
from .operating import (OperatingActualsResult, MonthlyOverviewResult, LastYearResult,
                        query_operating_actuals, query_monthly_overview, query_last_year_same_period,
                        supports_operating)
from .posted_prices import PostedPricesResult, query_posted_prices, supports_posted_prices
from .pricing_decision import PricingDecisionResult, query_pricing_decision, supports_pricing_decision
from .strategy import StrategyDashboardResult, query_strategy_dashboard, supports_strategy
from .moments import RevenueMomentsResult, query_revenue_moments, supports_revenue_moments
from .team_orders import TeamOrdersResult, query_team_orders, supports_team_orders
from .traffic import TrafficResult, query_traffic, supports_traffic
from .results import DescribeResult, EntityResult, ScalarResult

__all__ = [
    "Kind", "MetricEvidence", "get_metric", "list_ontology",
    "Ontology", "describe", "load_ontology", "get_entity", "DescribeResult", "EntityResult",
    "query_otb", "OtbObservation", "OtbResult", "AsOfObservation", "CaptureSlotObservation", "LatestObservation",
    "CaseMetricEvidence", "CaseMetricResult", "calculate_case_metric",
    "query_stay_evidence", "StayEvidenceResult", "supports_stay_evidence",
    "query_net_pickup", "NetPickupResult",
    "query_comparable_quotes", "supports_comparable_quotes", "ComparableQuoteResult", "Tier",
    "configured_room_count", "ScalarResult",
    "OperatingActualsResult", "MonthlyOverviewResult", "LastYearResult",
    "query_operating_actuals", "query_monthly_overview", "query_last_year_same_period", "supports_operating",
    "PostedPricesResult", "query_posted_prices", "supports_posted_prices",
    "PricingDecisionResult", "query_pricing_decision", "supports_pricing_decision",
    "StrategyDashboardResult", "query_strategy_dashboard", "supports_strategy",
    "RevenueMomentsResult", "query_revenue_moments", "supports_revenue_moments",
    "TeamOrdersResult", "query_team_orders", "supports_team_orders",
    "TrafficResult", "query_traffic", "supports_traffic",
]
