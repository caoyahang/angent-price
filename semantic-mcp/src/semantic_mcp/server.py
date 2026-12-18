"""MCP 服务入口：只读，按业务概念提供本体说明和指标。"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
from importlib.metadata import version
from pathlib import Path
from typing import Literal, Any
from uuid import uuid4

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, StrictInt
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import SQLAlchemyError

import revmoment_ontology as domain
from revmoment_ontology import CaptureSlotObservation, Ontology, OtbObservation, Tier, load_ontology, supports_comparable_quotes

from .decision import Connection, ClientAuth
from .audit import CallLog
from .connection import business_engine, local_database_url
from .pg_audit import PgCallLog, audit_engine
from .responses import (CaseMetricsResponse, ComparableQuoteResponse, DescribeResponse, EntityResponse,
                        LastYearResponse, MetricResponse, MonthlyOverviewResponse, NetPickupResponse,
                        OperatingActualsResponse, OtbResponse, PostedPricesResponse,
                        PricingDecisionResponse, RevenueMomentsResponse, ScalarResponse,
                        StayEvidenceResponse, StrategyDashboardResponse, TeamOrdersResponse,
                        TrafficResponse)
from .samples import SAMPLE_NOTE, load_sample_engine, load_workbook_case_metrics

INSTRUCTIONS = (
    "先用 list_ontology 查当前服务的指标入口，describe 查依赖和来源。留存档仅供对账。只读酒店收益查询。用 query_otb 查询同档线上与全店在手，并核对历史可见性。"
    "有报价数据源时，用 query_comparable_quotes 核对指定产品、时点和币种的可比竞对报价。"
    "用 describe 查定义，get_entity 查酒店或旧决策。"
    "PostgreSQL 业务库还可查静态经营实际、月度概览、去年同期、本店/竞对挂牌价与 BAR 价及竞对价格变化与阈值告警、"
    "AI 策略仪表盘与满房概率推导（预测总量与细分市场之和分别建模并标注差值）、定价决策输入与定价经营结果（OTA 价格+线上散客进单数）、"
    "团队订单（询价数据+预订数量+预订房型关联+状态）、收益时刻全链路（含低价多收口径与竞对价格变动告警），以及 OTA 平台流量。"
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
                 *, sample_note: str | None = None, archive: Connection | None = None) -> MCPServer:
    instructions = f"{INSTRUCTIONS} {sample_note}" if sample_note else INSTRUCTIONS
    if archive:
        instructions = "决策专用连接。使用服务签发的 decision_id。证据路径相对于 visible。"
        if archive.public:
            instructions=("真实业务。普通问数省略 decision_id，结果仅供对账，按 call_id 查日志。"
            "定价先在 revmoment-decision 建立 live 任务，重新查询并全程传入同一 decision_id。"
            "引用相对 visible 的路径。取证后将对应 evidence_refs 原样传给 record_judgment，缺项用途为 missing，提交 wait，禁止改用合成样本。")
        if archive.ordinary:
            instructions = "普通查询，不关联决策。"
    mcp = MCPServer("revmoment-semantic", instructions=instructions, version=version("revmoment-semantic-mcp"))
    annotations = ToolAnnotations(read_only_hint=True, open_world_hint=False)

    def register(fn):
        if archive:
            from revmoment_ontology.decision_policy import ORDINARY_QUERIES, TOOLS
            ordinary_only = fn.__name__ in ORDINARY_QUERIES or fn.__name__ in ("get_entity", "describe", "list_ontology")
            if ordinary_only and not (archive.public or archive.ordinary):
                return fn
            if fn.__name__ not in TOOLS:
                return fn
            if archive.public:
                if ordinary_only:
                    fn.__doc__=("普通问数专用，不传 decision_id。"+
                                ("仅查询授权酒店，entity_type=hotel，query 填名称或 ID。" if fn.__name__=="get_entity" else fn.__doc__))
                else:
                    fn.__doc__+=" 普通问数省略 decision_id。实盘定价必须先建档并携带 decision_id，缺项只能暂缓。"
            # A filtered response need not conform to the unfiltered business schema.
            fn.__annotations__["return"] = dict[str, Any]
        return mcp.tool(annotations=annotations)(fn)

    def invoke(tool, model, operation, *args, decision_id=None, **params):
        if archive:
            return archive.invoke(tool, model, operation, args, params, decision_id)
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

    if not archive:
        @mcp.resource("ontology://overview", mime_type="text/markdown")
        def ontology_overview() -> str:
            """本体全貌：实体、关系、概念、指标和影响关系。"""
            return overview(ontology)
    elif archive.env == "synthetic" and not archive.ordinary:
        from revmoment_ontology.decision_policy import training_inputs as fixture

        @register
        def training_inputs(hotel_id: StrictInt, stay_date: str, product_id: str, decision_id: str) -> dict:
            """仅合成演练，读取固定的产品价格、库存、政策和成本。"""
            return invoke("training_inputs", None, fixture, hotel_id=hotel_id, stay_date=stay_date,
                          product_id=product_id, decision_id=decision_id)

    @register
    def describe(concept: str, decision_id: str | None = None) -> DescribeResponse:
        """按概念中文名或 ID 查本体定义及关系。查酒店请用 get_entity。"""
        return invoke("describe", DescribeResponse, domain.describe, ontology,
                      concept=concept, decision_id=decision_id)

    @register
    def list_ontology(kind: domain.Kind = "metric", decision_id: str | None = None) -> DescribeResponse:
        """列出指标和当前后端查询入口，或按 kind 浏览实体、关系、概念、影响关系和登记数据源。空 routes 表示该连接不能计算。"""
        return invoke("list_ontology", DescribeResponse, domain.list_ontology, ontology, engine,
                      kind=kind, sample=bool(sample_note), decision_id=decision_id)

    @register
    def get_entity(entity_type: Literal["hotel", "decision"], query: str | None = None,
                   source_id: int | None = None, task_id: str | None = None, hotel_id: int | None = None,
                   stay_date: str | None = None, before: str | None = None,
                   decision_id: str | None = None) -> EntityResponse:
        """查酒店名称、ID，或按源行、任务、抵达日读取旧建议。"""
        if archive:
            if entity_type!="hotel" or decision_id is not None:
                raise ToolError("ordinary_hotel_only")
            # Scope filtering is done before persistence and checked by the archive.
            return invoke("get_entity", EntityResponse, domain.get_entity, ontology, engine,
                          entity_type=entity_type,query=query)
        return invoke("get_entity", EntityResponse, domain.get_entity, ontology, engine,
                      entity_type=entity_type, query=query, source_id=source_id, task_id=task_id,
                      hotel_id=hotel_id, stay_date=stay_date, before=before, decision_id=decision_id)

    @register
    def query_otb(hotel_id: StrictInt, stay_date: str, observation: OtbObservation,
                  decision_id: str | None = None) -> OtbResponse:
        """查询指定抵达日同档线上与全店在手。按小时档对账或按带时区的决策时点核对历史可见性。"""
        return invoke("query_otb", OtbResponse, domain.query_otb, ontology, engine,
                      hotel_id=hotel_id, stay_date=stay_date, observation=observation, decision_id=decision_id)

    @register
    def query_net_pickup(hotel_id: StrictInt, stay_date: str, start_slot: CaptureSlotObservation,
                         end_slot: CaptureSlotObservation, market: str | None = None,
                         decision_id: str | None = None) -> NetPickupResponse:
        """查询两个留存小时档之间的净进单，market 输入单个源市场代码（如 WHO），省略则查全店。"""
        return invoke("query_net_pickup", NetPickupResponse, domain.query_net_pickup, ontology, engine,
                      hotel_id=hotel_id, stay_date=stay_date, start_slot=start_slot, end_slot=end_slot,
                      market=market, decision_id=decision_id)

    if domain.supports_stay_evidence(engine):
        @register
        def get_metric(metric_id: str, hotel_id: StrictInt, stay_date: str, observation: CaptureSlotObservation,
                       decision_id: str | None = None) -> MetricResponse:
            """按 list_ontology 中标有 get_metric 的指标 ID 查询留存档值和来源，仅供对账。"""
            return invoke("get_metric", MetricResponse, domain.get_metric, ontology, engine,
                          metric_id=metric_id, hotel_id=hotel_id, stay_date=stay_date,
                          observation=observation, decision_id=decision_id)

        @register
        def query_stay_evidence(hotel_id: StrictInt, stay_date: str, observation: CaptureSlotObservation,
                                decision_id: str | None = None) -> StayEvidenceResponse:
            """按店查留存档在手、散客 Pace、预测、挂牌、竞对、限价、指令、库存和预算。普通对账看 source_checks，含全店 RPA 接收批次、分平台本店与竞对行、跨日回执来源、OTA 快照、审核、库存与竞对 ETL 核对。接收成功不证明字段齐全，快照和发布不证明生效，禁止推断币种、锚价、可售。"""
            return invoke("query_stay_evidence", StayEvidenceResponse, domain.query_stay_evidence,
                          ontology, engine, hotel_id=hotel_id, stay_date=stay_date,
                          observation=observation, decision_id=decision_id)

    if supports_comparable_quotes(engine):
        @register
        def query_comparable_quotes(hotel_id: StrictInt, stay_date: str, product_id: str, as_of: str,
                                    tier: Tier = "high",
                                    decision_id: str | None = None) -> ComparableQuoteResponse:
            """查询当时可见且可订的同条件 CNY 报价，给出高阶最低或低阶最高价及排除依据。as_of 须带时区。"""
            return invoke("query_comparable_quotes", ComparableQuoteResponse, domain.query_comparable_quotes,
                          ontology, engine, hotel_id=hotel_id, stay_date=stay_date, product_id=product_id,
                          as_of=as_of, tier=tier, decision_id=decision_id)

    if domain.supports_operating(engine):
        @register
        def query_operating_actuals(hotel_id: StrictInt, start_date: str, end_date: str,
                                    decision_id: str | None = None) -> OperatingActualsResponse:
            """查询日期区间静态经营实际（static_data 全店汇总）：售出房量、入住率、ADR、RevPAR、客房/餐饮/总收入等，空字段保留缺项。"""
            return invoke("query_operating_actuals", OperatingActualsResponse, domain.query_operating_actuals,
                          ontology, engine, hotel_id=hotel_id, start_date=start_date, end_date=end_date,
                          decision_id=decision_id)

        @register
        def query_monthly_overview(hotel_id: StrictInt, month: str,
                                   decision_id: str | None = None) -> MonthlyOverviewResponse:
            """按页面口径查询月度概览（month 为 YYYY-MM）：当月实际/预算/预测/混合在手、上月与去年同月，含收入、OCC、ADR、RevPAR。"""
            return invoke("query_monthly_overview", MonthlyOverviewResponse, domain.query_monthly_overview,
                          ontology, engine, hotel_id=hotel_id, month=month, decision_id=decision_id)

        @register
        def query_last_year_same_period(hotel_id: StrictInt, target_date: str | None = None,
                                        start_date: str | None = None, end_date: str | None = None,
                                        decision_id: str | None = None) -> LastYearResponse:
            """查询去年同期对齐日期的静态经营实际（入住率、ADR、RevPAR、收入等）；传 target_date 或 start_date/end_date。"""
            return invoke("query_last_year_same_period", LastYearResponse, domain.query_last_year_same_period,
                          ontology, engine, hotel_id=hotel_id, target_date=target_date,
                          start_date=start_date, end_date=end_date, decision_id=decision_id)

        @register
        def query_posted_prices(hotel_id: StrictInt, stay_date: str, platform: str | None = None,
                                as_of: str | None = None,
                                decision_id: str | None = None) -> PostedPricesResponse:
            """查询指定入住日本店 OTA 挂牌价与竞对挂牌价（页面口径、高阶/低阶分层），含竞对价格变化（无阈值原始变化）与竞对价格变动告警（按门店阈值判定 high/lower）；platform 为提示，as_of 为可选截止时点。"""
            return invoke("query_posted_prices", PostedPricesResponse, domain.query_posted_prices,
                          ontology, engine, hotel_id=hotel_id, stay_date=stay_date, platform=platform,
                          as_of=as_of, decision_id=decision_id)

        @register
        def query_strategy_dashboard(hotel_id: StrictInt, stay_date: str, anchor_date: str | None = None,
                                     decision_id: str | None = None) -> StrategyDashboardResponse:
            """查询 AI 策略仪表盘：细分市场组在手、容量、相似日样本、模型/实证预测（全店总量与细分市场之和分别返回并标注差值）、满房目标与满房概率完整推导。"""
            return invoke("query_strategy_dashboard", StrategyDashboardResponse, domain.query_strategy_dashboard,
                          ontology, engine, hotel_id=hotel_id, stay_date=stay_date, anchor_date=anchor_date,
                          decision_id=decision_id)

        @register
        def query_revenue_moments(hotel_id: StrictInt, arrival_date: str | None = None,
                                  start_date: str | None = None, end_date: str | None = None,
                                  compact: bool = True,
                                  decision_id: str | None = None) -> RevenueMomentsResponse:
            """查询收益时刻数据与运行机制（信号→打标→日归因→结算）：支持单日或区间，含标记、台账、价值汇总、竞对价格变动告警与生命周期说明。compact 默认 true：仅保留 signal_type 非空信号并截断长文本，避免超长响应被截断；需要完整台账/原文时传 compact=false。"""
            return invoke("query_revenue_moments", RevenueMomentsResponse, domain.query_revenue_moments,
                          ontology, engine, hotel_id=hotel_id, arrival_date=arrival_date,
                          start_date=start_date, end_date=end_date, compact=compact,
                          decision_id=decision_id)

        @register
        def query_traffic(hotel_id: StrictInt, target_date: str | None = None, platform: str | None = None,
                          scope: str | None = None, period: str | None = None, metric: str | None = None,
                          latest_only: bool = True,
                          decision_id: str | None = None) -> TrafficResponse:
            """查询 OTA 平台流量观测：数值/百分比/排名文本原值，按维度过滤，缺采集返回 no_traffic_data。"""
            return invoke("query_traffic", TrafficResponse, domain.query_traffic, ontology, engine,
                          hotel_id=hotel_id, target_date=target_date, platform=platform, scope=scope,
                          period=period, metric=metric, latest_only=latest_only, decision_id=decision_id)

    if domain.supports_pricing_decision(engine):
        @register
        def query_pricing_decision(hotel_id: StrictInt, stay_date: str, anchor_date: str | None = None,
                                   decision_id: str | None = None) -> PricingDecisionResponse:
            """查询定价决策输入与定价经营结果：触发条件、预测入住率（分子取全店总量并附细分市场之和口径）、全店/细分市场组在手、竞对价差、满房线上散客进单目标，以及观测日 OTA 价格+线上散客进单数。"""
            return invoke("query_pricing_decision", PricingDecisionResponse, domain.query_pricing_decision,
                          ontology, engine, hotel_id=hotel_id, stay_date=stay_date,
                          anchor_date=anchor_date, decision_id=decision_id)

    if domain.supports_team_orders(engine):
        @register
        def query_team_orders(hotel_id: StrictInt, start_date: str | None = None,
                              end_date: str | None = None, status: str | None = None,
                              inquiry_id: StrictInt | None = None, limit: StrictInt = 100,
                              decision_id: str | None = None) -> TeamOrdersResponse:
            """查询团队订单：团队询价数据、预订房间数量、预订房型关联与状态；源表无房型字段时留空标注，置换房量/替换成本是派生计算。"""
            return invoke("query_team_orders", TeamOrdersResponse, domain.query_team_orders,
                          ontology, engine, hotel_id=hotel_id, start_date=start_date,
                          end_date=end_date, status=status, inquiry_id=inquiry_id, limit=limit,
                          decision_id=decision_id)

    if sample_note:
        workbook_cases = load_workbook_case_metrics()

        @register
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

    @register
    def configured_room_count(hotel_id: int, decision_id: str | None = None) -> ScalarResponse:
        """查询酒店当前配置房量。"""
        return invoke("configured_room_count", ScalarResponse, domain.configured_room_count, ontology, engine,
                      hotel_id=hotel_id, decision_id=decision_id)

    if archive:
        from revmoment_ontology.metrics import breakeven_volume_lift as calculate_lift

        @register
        def breakeven_volume_lift(current_price: float, candidate_price: float,
                                  decision_id: str | None = None) -> ScalarResponse:
            """按同一币种的两个价格计算降价后保持房费收入所需的销量增幅。"""
            return invoke("breakeven_volume_lift", ScalarResponse, calculate_lift, ontology,
                          current_price=current_price, candidate_price=candidate_price, decision_id=decision_id)
    return mcp


def main() -> None:
    parser = argparse.ArgumentParser(description="RevMoment 本体语义 MCP")
    parser.add_argument("--ordinary-profile",type=Path,help="仅真实 live 实例，可附加独立普通问数授权")
    parser.add_argument("--decision-profile",type=Path,help="启用经认证的集中留痕连接")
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

    try:
        if args.decision_profile:
            call_log = None
        elif args.local_config:
            call_log = CallLog(args.local_config / "semantic-mcp-calls.sqlite3")
        elif os.environ.get("SEMANTIC_AUDIT_DB_URL"):
            call_log = PgCallLog(
                audit_engine(make_url(os.environ["SEMANTIC_AUDIT_DB_URL"])),
                schema=os.environ.get("SEMANTIC_AUDIT_SCHEMA", "audit"),
            )
        else:
            call_log = None
    except (OSError, ValueError, SQLAlchemyError):
        parser.error("无法初始化工具调用留痕（--local-config 或 SEMANTIC_AUDIT_DB_URL）")
    sample_note = SAMPLE_NOTE if args.sample else None
    if args.quote_counterexample:
        sample_note += "竞对反例，q6 为 150 USD。"
    archive = Connection(args.decision_profile,args.sample) if args.decision_profile else None
    if args.ordinary_profile:
        if not archive or not args.local_config:
            parser.error("普通问数路由需要真实库和决策连接")
        archive.enable_ordinary(args.ordinary_profile)
    if archive and (args.check or host != "127.0.0.1"):
        parser.error("集中留痕仅支持本机 HTTP 服务")
    server = build_server(load_ontology(), engine, call_log, sample_note=sample_note,archive=archive)
    if archive:
        import uvicorn
        app=server.streamable_http_app(json_response=True,stateless_http=True)
        app.add_middleware(ClientAuth,token=archive.client)
        uvicorn.run(app,host=host,port=int(os.environ.get("SEMANTIC_PORT",8769)),access_log=False)
        return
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
