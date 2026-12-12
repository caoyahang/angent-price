"""本体定义：从 YAML 读取，用 Pydantic 校验结构和引用。"""

from __future__ import annotations

import os
from graphlib import CycleError, TopologicalSorter
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .results import DescribeResult

DEFAULT_DIR = Path(__file__).parent / "definitions"
SECTIONS = ("entities", "relations", "concepts", "metrics", "influences")

Status = Literal["draft", "confirmed"]


class _Item(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    name: str
    definition: str
    status: Status = "draft"
    confirmed_by: str | None = None

    @model_validator(mode="after")
    def _confirmed_needs_owner(self):
        if self.status == "confirmed" and not self.confirmed_by:
            raise ValueError(f"{self.id}: status 为 confirmed 时必须写 confirmed_by")
        return self


class Entity(_Item):
    key: list[str]
    attributes: dict[str, str] = {}


class Relation(_Item):
    from_: str = Field(alias="from")
    to: str
    temporal: bool = False
    attributes: dict[str, str] = {}


class Concept(_Item):
    pass


class Metric(_Item):
    unit: str
    sources: list[str] = []
    grain: list[str]
    inputs: list[str]
    as_of_rule: str
    edge_cases: list[str] = []


class Influence(_Item):
    from_: str = Field(alias="from")
    to: str
    direction: Literal["positive", "negative", "depends"]
    condition: str | None = None


Verification = Literal["verified", "unverified"]


class MarketRoots(BaseModel):
    model_config = ConfigDict(extra="forbid", str_min_length=1)
    online: str
    offline: str
    group: str

    @model_validator(mode="after")
    def distinct(self):
        if len({self.online, self.offline, self.group}) != 3:
            raise ValueError("三市场节点不能重复")
        return self


class PlatformDefaults(BaseModel):
    market_roots: MarketRoots | None = None
    timezone: str | None = None
    status: Verification = "unverified"
    note: str = ""

    @field_validator("timezone")
    @classmethod
    def check_timezone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"未知时区 {value}") from exc
        return value


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    table: str
    columns: list[str]
    timezone: str
    history: Literal["yes", "no", "unknown"]
    visibility: str
    status: Verification
    owner: str
    hotel_total_market: str | None = None


class Reconciliation(BaseModel):
    hotel_id: int
    metric: str
    market_set: list[str]
    sample: str
    conclusion: str
    document: str


class OpenIssue(BaseModel):
    id: str
    hotel_id: int
    metric: str
    node: str
    question: str
    owner: str
    status: Literal["open", "resolved"]
    opened_on: date
    document: str


class Sources(BaseModel):
    defaults: PlatformDefaults = Field(default_factory=PlatformDefaults)
    tables: list[Source] = []
    reconciliations: list[Reconciliation] = []
    open_issues: list[OpenIssue] = []

    hotel_market_roots: dict[int, MarketRoots] = {}

    def roots(self, hotel_id: int) -> MarketRoots:
        value = self.hotel_market_roots.get(hotel_id, self.defaults.market_roots)
        if value is None:
            raise ValueError("请登记平台或酒店市场节点。")
        return value

    def table(self, source_id: str) -> Source:
        return next(source for source in self.tables if source.id == source_id)

    @model_validator(mode="after")
    def check_sources(self):
        for identifiers in ([s.id for s in self.tables], [i.id for i in self.open_issues],
                            [(r.hotel_id, r.metric) for r in self.reconciliations]):
            if len(set(identifiers)) != len(identifiers):
                raise ValueError("源表、争议或对账登记重复")
        for source in self.tables:
            if source.timezone != "default":
                PlatformDefaults.check_timezone(source.timezone)
            elif not self.defaults.timezone:
                raise ValueError(f"源表 {source.id} 需要登记平台默认时区")
            if source.id == "otb_hourly" and not source.hotel_total_market:
                raise ValueError("小时在手源表需要登记全店对照市场代码")
        return self


class QualityFlag(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    name: str
    meaning: str
    impact: str
    owner: str


class Ontology(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str
    sources: Sources = Field(default_factory=Sources)
    quality_flags: list[QualityFlag] = []
    entities: list[Entity] = []
    relations: list[Relation] = []
    concepts: list[Concept] = []
    metrics: list[Metric] = []
    influences: list[Influence] = []

    @model_validator(mode="after")
    def _check_references(self):
        ids = [i.id for i in self.items()]
        dup = sorted({i for i in ids if ids.count(i) > 1})
        if dup:
            raise ValueError(f"id 重复：{dup}")
        entity_ids = {e.id for e in self.entities}
        relation_ids = {r.id for r in self.relations}
        metric_ids = {m.id for m in self.metrics}
        concept_ids = {c.id for c in self.concepts}
        errors = [f"对账或争议登记引用未知指标 {item.metric}"
                  for item in [*self.sources.reconciliations, *self.sources.open_issues]
                  if item.metric not in metric_ids]
        for r in self.relations:
            for end in (r.from_, r.to):
                if end not in entity_ids:
                    errors.append(f"关系 {r.id} 引用了不存在的实体 {end}")
        source_ids = {source.id for source in self.sources.tables}
        if len({flag.id for flag in self.quality_flags}) != len(self.quality_flags):
            errors.append("质量标志 ID 重复")
        for m in self.metrics:
            for source in m.sources:
                if source not in source_ids:
                    errors.append(f"指标 {m.id} 引用了未知源表 {source}")
            for g in m.grain:
                if g not in entity_ids:
                    errors.append(f"指标 {m.id} 的粒度 {g} 不是实体")
            for i in m.inputs:
                if i not in entity_ids | relation_ids | metric_ids:
                    errors.append(f"指标 {m.id} 的输入 {i} 不存在")
        try:
            TopologicalSorter({m.id: m.inputs for m in self.metrics}).prepare()
        except CycleError as exc:
            raise ValueError(f"指标依赖成环 {exc.args[1]}") from exc
        for f in self.influences:
            for end in (f.from_, f.to):
                if end not in metric_ids | concept_ids:
                    errors.append(f"影响关系 {f.id} 的端点 {end} 不是指标或概念")
        if errors:
            raise ValueError("；".join(errors))
        return self

    def flag_notes(self, flags: list[str]) -> list[str]:
        lookup = {flag.id: flag for flag in self.quality_flags}
        notes = []
        for key in flags:
            flag = lookup.get(key)
            if flag is None:
                notes.append(f"未登记的质量标志 {key}，含义待补充到 quality_flags.yaml")
            else:
                notes.append(f"{flag.name}。{flag.meaning} {flag.impact}")
        return notes

    def items(self) -> list[_Item]:
        return [*self.entities, *self.relations, *self.concepts, *self.metrics, *self.influences]

    def kind_of(self, item: _Item) -> str:
        return {Entity: "entity", Relation: "relation", Concept: "concept",
                Metric: "metric", Influence: "influence"}[type(item)]

    def metric(self, metric_id: str) -> Metric:
        for m in self.metrics:
            if m.id == metric_id:
                return m
        known = "、".join(m.id for m in self.metrics)
        raise ValueError(f"没有指标 {metric_id}。已定义：{known}")

    def find(self, query: str) -> list[_Item]:
        """按 id 精确匹配，或按中文名、id 包含查询词匹配。"""
        q = query.strip()
        exact = [i for i in self.items() if i.id == q or i.name == q]
        if exact:
            return exact
        return [i for i in self.items() if q and (q in i.name or q in i.id)]

    def related(self, item_id: str) -> dict[str, list[dict]]:
        """与某个概念直接相连的关系、指标和影响关系。"""
        out: dict[str, list[dict]] = {"relations": [], "used_by_metrics": [], "influences": []}
        for r in self.relations:
            if item_id in (r.from_, r.to):
                out["relations"].append({"id": r.id, "name": r.name, "from": r.from_, "to": r.to})
        for m in self.metrics:
            if item_id in m.inputs or item_id in m.grain:
                out["used_by_metrics"].append({"id": m.id, "name": m.name})
        for f in self.influences:
            if item_id in (f.from_, f.to):
                out["influences"].append({
                    "id": f.id, "name": f.name, "from": f.from_, "to": f.to,
                    "direction": f.direction, "condition": f.condition, "status": f.status,
                })
        return out


def load_ontology(directory: str | Path | None = None) -> Ontology:
    root = Path(directory or os.environ.get("SEMANTIC_ONTOLOGY_DIR") or DEFAULT_DIR)
    data = yaml.safe_load((root / "ontology.yaml").read_text(encoding="utf-8")) or {}
    for section in SECTIONS:
        path = root / f"{section}.yaml"
        if path.exists():
            data[section] = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    sources = root / "sources.yaml"
    if sources.exists():
        data["sources"] = yaml.safe_load(sources.read_text(encoding="utf-8"))
    flags = root / "quality_flags.yaml"
    if flags.exists():
        data["quality_flags"] = yaml.safe_load(flags.read_text(encoding="utf-8"))
    return Ontology.model_validate(data)


def describe_match(ontology, item):
    match = {"kind": ontology.kind_of(item), **item.model_dump(mode="json", by_alias=True, exclude_none=True),
             "related": ontology.related(item.id)}
    if isinstance(item, Metric):
        index = {entry.id: entry for entry in ontology.items()}
        dependencies = {}
        def collect(metric):
            for key in metric.inputs:
                if key in dependencies:
                    continue
                entry = index[key]
                dependencies[key] = dict(name=entry.name, kind=ontology.kind_of(entry), status=entry.status)
                if isinstance(entry, Metric):
                    dependencies[key].update(unit=entry.unit, inputs=entry.inputs, sources=entry.sources)
                    collect(entry)
        collect(item)
        match["dependencies"] = dependencies
        match["source_tables"] = [ontology.sources.table(key).model_dump(mode="json") for key in item.sources]
        match["source_defaults"] = ontology.sources.defaults.model_dump(mode="json")
        match["reconciliations"] = [row.model_dump(mode="json") for row in ontology.sources.reconciliations
                                     if row.metric == item.id]
        match["open_issues"] = [row.model_dump(mode="json") for row in ontology.sources.open_issues
                                if row.metric == item.id and row.status == "open"]
    return match


def describe(ontology: Ontology, concept: str) -> dict:
    """按概念名称或标识查询本体定义及来源。"""
    matches = [describe_match(ontology, item) for item in ontology.find(concept)]
    return DescribeResult(
        query=concept, ontology_version=ontology.version, matches=matches,
        hint=None if matches else "没有匹配的本体概念，请核对名称或标识。",
    ).model_dump()
