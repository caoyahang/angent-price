"""Structured business query results."""

from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class FieldVersion(BaseModel):
    """Attestation from a trusted source adapter only. Never an MCP argument."""
    model_config = ConfigDict(extra="forbid")
    hotel_id: int
    stay_date: str | None = None
    observed_at: AwareDatetime
    available_at: AwareDatetime
    valid_until: AwareDatetime | None = None
    source_rows: list[int|str] = Field(min_length=1)
    value_hash: str
    arguments_hash: str
    quality_flags: list[str]
    revision_verified: bool = False
    mapping_verified: bool = False
    dependencies_verified: bool = False
    purpose_verified: bool = False
    product: dict | None = None
    currency: str | None = None


class Result(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ontology_version: str
    field_versions: dict[str,FieldVersion] = Field(default_factory=dict,exclude_if=lambda v: not v)
    quality_flags: list[str] = Field(default_factory=list)
    quality_notes: list[str] = Field(default_factory=list)


class CaptureSlot(BaseModel):
    capture_date: str
    capture_hour: int = Field(ge=0, le=23)


class ScalarResult(Result):
    metric: str
    unit: str
    hotel_id: int | None = None
    value: int | float | None
    missing_reason: str | None = None
    evidence: list[dict[str, Any]]


class EntityResult(Result):
    entity_type: Literal["hotel", "decision"]
    query: str | None
    matches: list[dict[str, Any]]
    ambiguous: bool
    hint: str | None


class DescribeResult(Result):
    query: str
    matches: list[dict[str, Any]]
    hint: str | None = None
