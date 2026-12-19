"""Stateless MCP and HTTP share the same authenticated execution boundary."""

import asyncio
import json
import logging
import secrets
from contextlib import asynccontextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse
from starlette.routing import Route

from . import rejections
from .contracts import (
    Begin,
    CallFilters,
    Candidate,
    Create,
    Filters,
    Finish,
    Judgment,
    Replay,
    Submit,
)
from .service import execute
from .store import Conflict, Principal, require, sweep

identity = ContextVar("identity")
LOG = logging.getLogger(__name__)
OPS = {
    "judgments": ("judgment", Judgment),
    "candidates": ("candidate", Candidate),
    "result": ("result", Submit),
    "replay": ("replay", Replay),
}


def load_profiles(path, *additional):
    profiles = {}
    for source in (path, *additional):
        for entry in json.loads(Path(source).read_text()):
            token = entry.pop("token")
            if len(token) < 32 or token in profiles:
                raise ValueError("invalid service profile")
            profiles[token] = Principal(**entry)
    return profiles


def dispatch(*args, **kwargs):
    try:
        return execute(identity.get(), *args, **kwargs)
    except Conflict as e:
        raise ToolError(json.dumps({"error": e.code, "detail": e.detail})) from None
    except (ValueError, KeyError, TypeError, psycopg.Error):
        raise ToolError("invalid_request_or_storage_error") from None


def tools(restricted=False, *, offline=False, review=False):
    server = MCPServer("revmoment-decisions", instructions="提交仅归档，不能执行价格。重试复用 request_id。")

    if not review:
        @server.tool()
        def create_decision(payload: Create) -> dict[str, Any]:
            """真实定价先建档 mode=live，再携 decision_id 重新取证。省略截止点使用数据库当前时间，禁止未来时间。产品未确认时省略 product，只能暂缓。禁止使用演练产品。"""
            return dispatch("create", payload)

        @server.tool()
        def record_judgment(decision_id: UUID, payload: Judgment) -> dict[str, Any]:
            """直接复制本任务查询返回的 evidence_refs 中相关条目。缺项引用 purpose=missing、role=exclude，路径相对 visible。失败按 detail.expected 修正后用同一 request_id 重试。"""
            return dispatch("judgment", payload, decision_id)

        @server.tool()
        def record_candidate(decision_id: UUID, payload: Candidate) -> dict[str, Any]:
            """先登记 baseline，再登记 alternative，引用判断返回的证据 ID。"""
            return dispatch("candidate", payload, decision_id)

        @server.tool()
        def submit_decision(decision_id: UUID, payload: Submit) -> dict[str, Any]:
            """trace 只提交 action=report，核对调用无需新增判断或候选。其他 report_only 任务也只能 report。定价任务成功取证后须先 record_judgment，证据不足提交 wait 和 gaps、review_at、review_signal。检查实际状态。重评和回放回答直接引用返回的 replay_receipt，按原标签逐行列出档案号和调用号。"""
            return dispatch("result", payload, decision_id)

    if offline:
        @server.tool()
        def replay_input(decision_id: UUID, payload: Replay) -> dict[str, Any]:
            """离线重评填写 metric、purpose 和原引用 slot。过程回放填写 tool、arguments。只读冻结证据，重试复用 request_id。missing 是合法的缺项用途，exclude 表示不参与计算，缺项原因按字段解释。parent_decision_id 仅为父档号。每次取证按 replay_receipt 中的 original_call_id 回指原调用，判断引用用本次 call_id。"""
            return dispatch("replay", payload, decision_id)

    if restricted:
        return server

    if review:
        @server.tool()
        def compare_decisions(parent_decision_id: UUID, decision_id: UUID) -> dict[str, Any]:
            """评审已封存的父子任务。按 scope 区分报告缺口与实际解决情况、判断引用与过程调用。版本只比较已知项。"""
            return dispatch("compare", parent_decision_id, decision_id)

    @server.tool()
    def get_decision(decision_id: UUID, detail: bool = False) -> dict[str, Any]:
        """读取档案。回答时分别列出 summary.judgment_count 有效判断数、rejected_write_count 拒绝写入总数，勿以最近100条明细推算。重评与回放的档案号和调用号按 summary.replay_receipt 原标签引用。仅评审账号可展开脱敏快照。"""
        return dispatch("get", did=decision_id, detail=detail)

    @server.tool()
    def list_decisions(filters: Filters) -> dict[str, Any]:
        """按酒店、日期、状态和事件过滤档案摘要。"""
        return dispatch("list", filters)

    @server.tool()
    def list_query_logs(filters: CallFilters) -> dict[str, Any]:
        """真实普通问数日志。按 call_id、酒店、抵达日、工具或时间查摘要。决策取证请用 get_decision。"""
        return dispatch("ordinary_calls", filters)

    return server


async def http(request):
    p = identity.get()
    path = request.path_params
    did = path.get("did")
    op = path.get("op")
    body = None
    try:
        params = dict(request.query_params)
        detail = False
        if request.method == "GET":
            if request.url.path == "/v1/query-logs":
                return JSONResponse(
                    await run_in_threadpool(execute, p, "ordinary_calls", CallFilters(**params))
                )
            if "parent" in path:
                return JSONResponse(await run_in_threadpool(execute, p, "compare", path["parent"], did))
            op = "get" if did else "list"
            payload = None if did else Filters(**params)
            detail = params.get("detail") == "true"
        else:
            body = await request.json()
            require(isinstance(body, dict), "invalid_body")
            if "internal" in path:
                op = path["internal"]
                require(op in ("begin", "finish") and p.role == "producer")
                payload = (Begin if op == "begin" else Finish)(**body)
            elif op in ("cancelled", "failed"):
                payload = None
            else:
                op, cls = OPS[op] if op else ("create", Create)
                key = request.headers.get("idempotency-key")
                if key:
                    require(body.setdefault("request_id", key) == key, "key_conflict")
                payload = cls(**body)
        result = await run_in_threadpool(execute, p, op, payload, did, detail=detail)
        return JSONResponse(result)
    except Conflict as e:
        return JSONResponse(
            {"error": e.code, "detail": e.detail}, status_code=403 if e.code == "forbidden" else 409
        )
    except (ValueError, TypeError, KeyError):
        if request.method == "POST" and isinstance(body, dict):
            await run_in_threadpool(rejections.record, p, op, body, did, "invalid_request")
        return JSONResponse({"error": "invalid_request"}, status_code=422)
    except psycopg.IntegrityError:
        return JSONResponse({"error": "constraint_conflict"}, status_code=409)
    except psycopg.Error:
        return JSONResponse({"error": "storage_unavailable"}, status_code=503)


class Authentication:
    def __init__(self, app, profiles, routes):
        self.routes = routes
        self.app, self.profiles = app, profiles

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        token = dict(scope["headers"]).get(b"authorization", b"")
        p = next(
            (
                profile
                for key, profile in self.profiles.items()
                if secrets.compare_digest(token, ("Bearer " + key).encode())
            ),
            None,
        )
        if p is None or (p.role == "producer") != scope["path"].startswith("/v1/internal/"):
            return await JSONResponse({"error": "unauthorized"}, 401)(scope, receive, send)
        guard = identity.set(p)
        try:
            if scope["path"].startswith("/mcp") and p.mode in self.routes:
                return await self.routes[p.mode](scope, receive, send)
            await self.app(scope, receive, send)
        finally:
            identity.reset(guard)


async def reaper():
    while True:
        await asyncio.sleep(10)
        try:
            await run_in_threadpool(sweep)
        except psycopg.Error:
            LOG.warning("deadline recovery unavailable")


def application(profiles):
    app = tools().streamable_http_app(json_response=True, stateless_http=True)
    restricted = tools(True).streamable_http_app(json_response=True, stateless_http=True)
    offline = tools(True, offline=True).streamable_http_app(json_response=True, stateless_http=True)
    review = tools(review=True).streamable_http_app(json_response=True, stateless_http=True)
    routes = {"blind": restricted, "trace": offline, "reevaluate": offline, "review": review}
    app.add_middleware(Authentication, profiles=profiles, routes=routes)
    for path, methods in [
        ("/query-logs", ["GET"]),
        ("/decisions", ["GET", "POST"]),
        ("/decisions/{did:uuid}", ["GET"]),
        ("/decisions/{did:uuid}/{op}", ["POST"]),
        ("/compare/{parent:uuid}/{did:uuid}", ["GET"]),
        ("/internal/calls/{did:uuid}/{internal}", ["PUT"]),
    ]:
        app.router.routes.append(Route("/v1" + path, http, methods=methods))
    original = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app):
        async with (original(app), restricted.router.lifespan_context(restricted),
                    offline.router.lifespan_context(offline), review.router.lifespan_context(review)):
            worker = asyncio.create_task(reaper())
            try:
                yield
            finally:
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)

    app.router.lifespan_context = lifespan
    return app
