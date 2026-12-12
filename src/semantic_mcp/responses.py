"""业务查询结果加上 MCP 调用记录标识。"""

from pydantic import BaseModel, ConfigDict

from revmoment_ontology import MetricEvidence, CaseMetricResult, ComparableQuoteResult, DescribeResult, EntityResult, NetPickupResult, OtbResult, ScalarResult, StayEvidenceResult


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
