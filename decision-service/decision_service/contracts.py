from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Mode = Literal["reconciliation", "live", "blind", "reevaluate", "trace"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Product(Model):
    product_id: Text
    room_type: Text
    channel: Text
    occupancy: int = Field(gt=0)
    nights: int = Field(gt=0)
    meal: Text
    tax_included: bool
    cancel_policy: Text


class Versions(Model):
    skill: Text
    policy: Text
    config: Text
    model: Text = "unknown"
    orchestration: Text = "unknown"


class Write(Model):
    request_id: Text


class Create(Write):
    mode: Mode
    trigger_type: Text
    reason: Text
    versions: Versions
    hotel_id: int
    stay_date: date
    product: Product | None = None
    decision_as_of: AwareDatetime | None = None
    event_id: Text | None = None
    event_source: Text | None = None
    parent_decision_id: UUID | None = None
    prior_decision_id: UUID | None = None
    supersedes_decision_id: UUID | None = None


class Ref(Model):
    call_id: UUID
    pointer: Text
    purpose: Text
    role: Literal["support", "oppose", "exclude"]
    slot: Text = "primary"


class Rule(Model):
    rule_id: Text
    version: Text
    condition: Text
    hit: bool


class Judgment(Write):
    judgment_type: Text
    conclusion: Text
    reason: Text
    rule_refs: list[Rule]
    evidence_refs: list[Ref] = Field(min_length=1)
    limitations: list[Text] = []


class Candidate(Write):
    kind: Literal["baseline", "alternative"]
    price: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    currency: Literal["CNY"]
    window: Text
    judgment_ids: list[UUID] = Field(min_length=1)
    evidence_ids: list[UUID] = Field(min_length=1)
    assumptions: Text
    expected_volume: int | None = Field(default=None, ge=0)
    extra_loss: Decimal = Field(default=Decimal(0), ge=0, max_digits=14, decimal_places=2)


class Gap(Model):
    item: Text
    impact: Text
    owner: Text


class Submit(Write):
    action: Literal["report", "wait", "hold", "raise", "lower", "trial"]
    candidate_id: UUID | None = None
    judgment_ids: list[UUID] = []
    reason: Text
    conditions: Text | None = None
    risk: Text | None = None
    valid_until: AwareDatetime | None = None
    review_at: AwareDatetime | None = None
    review_signal: Text | None = None
    gaps: list[Gap] = []


class Filters(Model):
    hotel_id: int | None = None
    stay_date: date | None = None
    mode: Mode | None = None
    status: Text | None = None
    event_id: Text | None = None
    event_source: Text | None = None
    trigger_type: Text | None = None
    since: AwareDatetime | None = None
    until: AwareDatetime | None = None
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


class CallFilters(Model):
    call_id: UUID | None = None
    hotel_id: int | None = None
    stay_date: date | None = None
    tool: Text | None = None
    since: AwareDatetime | None = None
    until: AwareDatetime | None = None
    status: Literal["running", "failed", "timeout", "succeeded"] | None = None
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


class Begin(Model):
    decision_id: UUID | None
    tool: Text
    arguments: dict
    ontology: Text
    policy: Text
    response_schema: Text
    code: Text
    source_env: Literal["business", "synthetic"]


class Finish(Model):
    snapshot: dict | None = None
    visible: dict | None = None
    fields: dict | None = None
    elapsed_ms: int = Field(ge=0, le=2147483647)
    sql: dict[str, Annotated[str, StringConstraints(pattern="^[a-f0-9]{64}$")]] = {}
    error: Literal["query_failed", "invalid_parameters", "cancelled"] | None = None


class Replay(Write):
    tool: Text | None = None
    arguments: dict | None = None
    metric: Text | None = None
    purpose: Text | None = None
    slot: Text = "primary"
    capture_slot: dict | None = None
