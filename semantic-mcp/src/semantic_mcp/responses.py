"""业务查询结果加上 MCP 调用记录标识。"""

from pydantic import BaseModel, ConfigDict

from revmoment_ontology import (CaseMetricResult, ComparableQuoteResult, DescribeResult, EntityResult,
                               LastYearResult, MetricEvidence, MonthlyOverviewResult,
                               NetPickupResult, OperatingActualsResult, OtbResult, PostedPricesResult,
                               PricingDecisionResult, RevenueMomentsResult, ScalarResult,
                               StayEvidenceResult, StrategyDashboardResult, TeamOrdersResult,
                               TrafficResult)


class CallIdentifiers(BaseModel):
    call_id: str | None = None
    decision_id: str | None = None


class MetricResponse(MetricEvidence, CallIdentifiers):
    pass


class StayEvidenceResponse(StayEvidenceResult, CallIdentifiers):
    pass


class OtbResponse(OtbResult, CallIdentifiers):
    pass


class NetPickupResponse(NetPickupResult, CallIdentifiers):
    pass


class ComparableQuoteResponse(ComparableQuoteResult, CallIdentifiers):
    pass


class ScalarResponse(ScalarResult, CallIdentifiers):
    pass


class EntityResponse(EntityResult, CallIdentifiers):
    pass


class DescribeResponse(DescribeResult, CallIdentifiers):
    pass


class CaseMetricsResponse(CallIdentifiers):
    model_config = ConfigDict(extra="forbid")

    ontology_version: str
    quality_notes: list[str]
    results: list[CaseMetricResult]


class OperatingActualsResponse(OperatingActualsResult, CallIdentifiers):
    pass


class MonthlyOverviewResponse(MonthlyOverviewResult, CallIdentifiers):
    pass


class LastYearResponse(LastYearResult, CallIdentifiers):
    pass


class PostedPricesResponse(PostedPricesResult, CallIdentifiers):
    pass


class StrategyDashboardResponse(StrategyDashboardResult, CallIdentifiers):
    pass


class RevenueMomentsResponse(RevenueMomentsResult, CallIdentifiers):
    pass


class TrafficResponse(TrafficResult, CallIdentifiers):
    pass


class PricingDecisionResponse(PricingDecisionResult, CallIdentifiers):
    pass


class TeamOrdersResponse(TeamOrdersResult, CallIdentifiers):
    pass
