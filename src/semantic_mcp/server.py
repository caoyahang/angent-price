"""MCP 服务入口：只读，按业务概念提供本体说明和指标。"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
from importlib.metadata import version
from pathlib import Path
from typing import Literal
from uuid import uuid4

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, StrictInt
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import SQLAlchemyError

import revmoment_ontology as domain
from revmoment_ontology import CaptureSlotObservation, Ontology, OtbObservation, Tier, load_ontology, supports_comparable_quotes

from .audit import CallLog
from .connection import business_engine, local_database_url
from .responses import MetricResponse, CaseMetricsResponse, ComparableQuoteResponse, DescribeResponse, EntityResponse, NetPickupResponse, OtbResponse, ScalarResponse, StayEvidenceResponse
from .samples import SAMPLE_NOTE, load_sample_engine, load_workbook_case_metrics

INSTRUCTIONS = (
    "先用 list_ontology 查当前服务的指标入口，describe 查依赖和来源。留存档仅供对账。只读酒店收益查询。用 query_otb 查询同档线上与全店在手，并核对历史可见性。"
    "有报价数据源时，用 query_comparable_quotes 核对指定产品、时点和币种的可比竞对报价。"
    "用 describe 查定义，get_entity 查酒店或旧决策。"
)


def overview(ontology: Ontology) -> str:
    lines = [f"# 酒店收益本体 v{ontology.version}", ""]
    for title, items in (("实体", ontology.entities), ("关系", ontology.relations),
                         ("概念", ontology.concepts), ("指标", ontology.metrics),
                         ("影响关系", ontology.influences)):
        lines.append(f"## {title}")
        for i in items:
            mark = "" if i.status == "confirmed" else "（草案）"
            lines.append(f"- `{i.id}` {i.name}{mark}：{i.definition}")
        lines.append("")
    return "\n".join(lines)


def build_server(ontology: Ontology, engine: Engine | None, call_log: CallLog | None = None,
                 *, sample_note: str | None = None) -> MCPServer:
    instructions = f"{INSTRUCTIONS} {sample_note}" if sample_note else INSTRUCTIONS
    mcp = MCPServer("revmoment-semantic", instructions=instructions, version=version("revmoment-semantic-mcp"))
    annotations = ToolAnnotations(read_only_hint=True, open_world_hint=False)

    def invoke(tool, model, operation, *args, decision_id=None, **params):
        try:
            result = operation(*args, **params)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        except SQLAlchemyError as exc:
            raise ToolError("业务查询失败，请核对数据源连接、只读权限和源表。") from exc
        payload = result.model_dump(mode="json") if isinstance(result, BaseModel) else result
        if sample_note:
            payload = {**payload, "quality_notes": [sample_note, *payload["quality_notes"]]}
        response = model.model_validate(payload)
        if call_log is not None:
            arguments = {k: v.model_dump(mode="json") if isinstance(v, BaseModel) else v
                         for k, v in params.items()}
            arguments["decision_id"] = decision_id
            saved = call_log.save(tool, arguments, response.model_dump(mode="json"),
                                  ontology.version, decision_id or str(uuid4()))
            return model.model_validate(saved)
        return response

    @mcp.resource("ontology://overview", mime_type="text/markdown")
    def ontology_overview() -> str:
        """本体全貌：实体、关系、概念、指标和影响关系。"""
        return overview(ontology)

    @mcp.tool(annotations=annotations)
    def describe(concept: str, decision_id: str | None = None) -> DescribeResponse:
        """按概念中文名或 ID 查本体定义及关系。查酒店请用 get_entity。"""
        return invoke("describe", DescribeResponse, domain.describe, ontology,
                      concept=concept, decision_id=decision_id)

    @mcp.tool(annotations=annotations)
    def list_ontology(kind: domain.Kind = "metric", decision_id: str | None = None) -> DescribeResponse:
        """列出指标和当前后端查询入口，或按 kind 浏览实体、关系、概念、影响关系和登记数据源。空 routes 表示该连接不能计算。"""
        return invoke("list_ontology", DescribeResponse, domain.list_ontology, ontology, engine,
                      kind=kind, sample=bool(sample_note), decision_id=decision_id)

    @mcp.tool(annotations=annotations)
    def get_entity(entity_type: Literal["hotel", "decision"], query: str | None = None,
                   source_id: int | None = None, task_id: str | None = None, hotel_id: int | None = None,
                   stay_date: str | None = None, before: str | None = None,
                   decision_id: str | None = None) -> EntityResponse:
        """查酒店名称、ID，或按源行、任务、抵达日读取旧建议。"""
        return invoke("get_entity", EntityResponse, domain.get_entity, ontology, engine,
                      entity_type=entity_type, query=query, source_id=source_id, task_id=task_id,
                      hotel_id=hotel_id, stay_date=stay_date, before=before, decision_id=decision_id)

    @mcp.tool(annotations=annotations)
    def query_otb(hotel_id: StrictInt, stay_date: str, observation: OtbObservation,
                  decision_id: str | None = None) -> OtbResponse:
        """查询指定抵达日同档线上与全店在手。按小时档对账或按带时区的决策时点核对历史可见性。"""
        return invoke("query_otb", OtbResponse, domain.query_otb, ontology, engine,
                      hotel_id=hotel_id, stay_date=stay_date, observation=observation, decision_id=decision_id)

    @mcp.tool(annotations=annotations)
    def query_net_pickup(hotel_id: StrictInt, stay_date: str, start_slot: CaptureSlotObservation,
                         end_slot: CaptureSlotObservation, market: str | None = None,
                         decision_id: str | None = None) -> NetPickupResponse:
        """查询两个留存小时档之间的净进单，market 输入单个源市场代码（如 WHO），省略则查全店。"""
        return invoke("query_net_pickup", NetPickupResponse, domain.query_net_pickup, ontology, engine,
                      hotel_id=hotel_id, stay_date=stay_date, start_slot=start_slot, end_slot=end_slot,
                      market=market, decision_id=decision_id)

    if domain.supports_stay_evidence(engine):
        @mcp.tool(annotations=annotations)
        def get_metric(metric_id: str, hotel_id: StrictInt, stay_date: str, observation: CaptureSlotObservation,
                       decision_id: str | None = None) -> MetricResponse:
            """按 list_ontology 中标有 get_metric 的指标 ID 查询留存档值和来源，仅供对账。"""
            return invoke("get_metric", MetricResponse, domain.get_metric, ontology, engine,
                          metric_id=metric_id, hotel_id=hotel_id, stay_date=stay_date,
                          observation=observation, decision_id=decision_id)

        @mcp.tool(annotations=annotations)
        def query_stay_evidence(hotel_id: StrictInt, stay_date: str, observation: CaptureSlotObservation,
                                decision_id: str | None = None) -> StayEvidenceResponse:
            """按店查留存档在手、散客 Pace、预测、挂牌、竞对、限价、指令、库存和预算。仅供对账，币种、可比锚价、实际生效和可售缺项不得推断。"""
            return invoke("query_stay_evidence", StayEvidenceResponse, domain.query_stay_evidence,
                          ontology, engine, hotel_id=hotel_id, stay_date=stay_date,
                          observation=observation, decision_id=decision_id)

    if supports_comparable_quotes(engine):
        @mcp.tool(annotations=annotations)
        def query_comparable_quotes(hotel_id: StrictInt, stay_date: str, product_id: str, as_of: str,
                                    tier: Tier = "high",
                                    decision_id: str | None = None) -> ComparableQuoteResponse:
            """查询当时可见且可订的同条件 CNY 报价，给出高阶最低或低阶最高价及排除依据。as_of 须带时区。"""
            return invoke("query_comparable_quotes", ComparableQuoteResponse, domain.query_comparable_quotes,
                          ontology, engine, hotel_id=hotel_id, stay_date=stay_date, product_id=product_id,
                          as_of=as_of, tier=tier, decision_id=decision_id)

    if sample_note:
        workbook_cases = load_workbook_case_metrics()

        @mcp.tool(annotations=annotations)
        def calculate_case_metric(case_id: str, decision_id: str | None = None) -> CaseMetricsResponse:
            """复算在线工作簿已备输入的案例，传 BC-xx。输出公式、分母、原页和缺项。仅样本服务。"""
            def calculate(case_id):
                rows = workbook_cases.get(case_id)
                if not rows:
                    raise ValueError(f"{case_id} 暂无可复算的已登记输入。")
                return CaseMetricsResponse(
                    ontology_version=ontology.version, quality_notes=[],
                    results=[domain.calculate_case_metric(ontology, evidence) for evidence in rows],
                )

            return invoke("calculate_case_metric", CaseMetricsResponse, calculate,
                          case_id=case_id, decision_id=decision_id)

    @mcp.tool(annotations=annotations)
    def configured_room_count(hotel_id: int, decision_id: str | None = None) -> ScalarResponse:
        """查询酒店当前配置房量。"""
        return invoke("configured_room_count", ScalarResponse, domain.configured_room_count, ontology, engine,
                      hotel_id=hotel_id, decision_id=decision_id)

    @mcp.tool(annotations=annotations)
    def breakeven_volume_lift(current_price: float, candidate_price: float,
                              decision_id: str | None = None) -> ScalarResponse:
        """按同一币种的两个价格计算降价后保持房费收入所需的销量增幅。"""
        return invoke("breakeven_volume_lift", ScalarResponse, domain.breakeven_volume_lift, ontology,
                      current_price=current_price, candidate_price=candidate_price, decision_id=decision_id)
    return mcp


def main() -> None:
    parser = argparse.ArgumentParser(description="RevMoment 本体语义 MCP")
    database = parser.add_mutually_exclusive_group()
    database.add_argument("--local-config", type=Path, help="已有 db-info.txt 和 db-pwd.txt 的目录")
    database.add_argument("--sample", action="store_true", help="启动 SQLite 样本服务")
    parser.add_argument("--quote-counterexample", action="store_true", help="在样本中将 q6 设置为 150 USD")
    parser.add_argument("--check", metavar="STAY_DATE", help="直接读取指定抵达日的最新线上在手")
    parser.add_argument("--hotel", type=int, metavar="HOTEL_ID", help="核对指标所用的酒店 ID")
    parser.add_argument("--slot", metavar="YYYY-MM-DDTHH", help="核对库内指定观测小时档")
    args = parser.parse_args()
    if args.quote_counterexample and not args.sample:
        parser.error("--quote-counterexample 需要 --sample")
    if args.check is not None and args.hotel is None:
        parser.error("--check 需要同时提供 --hotel HOTEL_ID")
    if args.slot is not None and (args.check is None or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}", args.slot)):
        parser.error("--slot 需要 --check，格式为 YYYY-MM-DDTHH，例如 2026-12-03T08")

    host = os.environ.get("SEMANTIC_HOST", "127.0.0.1")
    if args.sample:
        try:
            engine = load_sample_engine(quote_counterexample=args.quote_counterexample)
        except (OSError, ValueError, SQLAlchemyError):
            parser.error("无法加载样本，请检查 tests/fixtures 下的冻结和合成数据")
    else:
        try:
            if args.local_config is not None:
                db_url = local_database_url(args.local_config)
            elif os.environ.get("SEMANTIC_DB_URL"):
                db_url = make_url(os.environ["SEMANTIC_DB_URL"])
            else:
                parser.error("请使用 --sample、--local-config 或设置 SEMANTIC_DB_URL")
        except (OSError, ValueError, KeyError, SQLAlchemyError):
            parser.error("无法读取数据库配置，请检查配置格式和文件权限")
        if db_url.get_backend_name() == "postgresql" and host not in {"127.0.0.1", "::1", "localhost"}:
            parser.error("PostgreSQL 本机服务需监听回环地址")
        engine = business_engine(db_url)

    call_log = CallLog(args.local_config / "semantic-mcp-calls.sqlite3") if args.local_config else None
    sample_note = SAMPLE_NOTE if args.sample else None
    if args.quote_counterexample:
        sample_note += "竞对反例，q6 为 150 USD。"
    server = build_server(load_ontology(), engine, call_log, sample_note=sample_note)
    if args.check is not None:
        arguments = {"hotel_id": args.hotel, "stay_date": args.check}
        if args.slot:
            slot_date, slot_hour = args.slot.split("T")
            arguments["observation"] = {"kind": "capture_slot", "capture_date": slot_date, "capture_hour": int(slot_hour)}
        else:
            arguments["observation"] = {"kind": "latest"}
        try:
            response = asyncio.run(server.call_tool("query_otb", arguments))
        except ToolError as exc:
            parser.exit(1, f"{exc}\n")
        print(json.dumps(response.structured_content, ensure_ascii=False, indent=2))
        return

    server.run(
        transport="streamable-http",
        host=host,
        port=int(os.environ.get("SEMANTIC_PORT", "8765")),
        json_response=True,
        stateless_http=True,
    )


if __name__ == "__main__":
    main()
