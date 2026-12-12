"""Structured business query results."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Result(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ontology_version: str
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
