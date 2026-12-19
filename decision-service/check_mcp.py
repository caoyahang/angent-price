"""Check a server Agent's two loopback connections using only its live client file."""

import argparse
import asyncio
import json
from pathlib import Path

from decision_service.client import call, client
from local_profiles import DECISION_PORT, DEFAULT_PORT, hotel_id

DECISIONS = {"create_decision", "record_judgment", "record_candidate", "submit_decision",
             "get_decision", "list_decisions", "list_query_logs"}
QUERIES = {"query_otb", "query_stay_evidence", "list_ontology", "get_metric", "configured_room_count"}


async def verify(number, port, credentials, *, decision_port, probe=False):
    async with client(decision_port, credentials["decision"]) as session:
        decisions = {t.name for t in (await session.list_tools()).tools}
    if not DECISIONS <= decisions or decisions & {"replay_input", "compare_decisions"}:
        raise SystemExit("留痕工具清单不匹配，请核对实盘身份")
    async with client(port, credentials["query"]) as session:
        queries = {t.name for t in (await session.list_tools()).tools}
        response = None
        if probe and QUERIES <= queries and "training_inputs" not in queries:
            response = await call(session, "configured_room_count", hotel_id=number)
    if not QUERIES <= queries or "training_inputs" in queries:
        raise SystemExit("真实语义工具清单不匹配，请核对双授权配置")
    if not probe:
        return
    if (not response or response.get("source_env") != "business"
            or response.get("archive_status") != "confirmed" or response.get("decision_id") is not None
            or response.get("visible", {}).get("hotel_id") != number):
        raise SystemExit("普通问数未确认入库或酒店不匹配")
    cid = response["call_id"]
    async with client(decision_port, credentials["decision"]) as session:
        logs = await call(session, "list_query_logs", filters={"call_id": cid, "hotel_id": number})
    if len(logs["items"]) != 1:
        raise SystemExit("同主体普通问数未匹配")
    item = logs["items"][0]
    if (item["status"] != "succeeded" or str(item["hotel_id"]) != str(number)
            or item["call_id"] != cid or item["tool"] != "configured_room_count"
            or item["decision_id"] is not None):
        raise SystemExit("普通问数日志与目标酒店或调用不匹配")
    return cid


async def check(path, number, probe):
    credentials = json.loads(path.read_bytes())
    port = credentials.get("semantic_port", DEFAULT_PORT)
    if type(port) is not int or not 1 <= port <= 65535 or port == DECISION_PORT:
        raise SystemExit("客户端经营服务端口无效")
    async with asyncio.timeout(30):
        return await verify(number, port, credentials, decision_port=DECISION_PORT, probe=probe)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client", type=Path, required=True, help="目标店 client-business-live.json 路径")
    parser.add_argument("--hotel-id", type=hotel_id, required=True)
    parser.add_argument("--probe", action="store_true", help="查询配置房量并核对一条新增普通日志")
    args = parser.parse_args()
    try:
        cid = asyncio.run(check(args.client, args.hotel_id, args.probe))
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RuntimeError, ExceptionGroup):
        parser.exit(1, "自检失败，请核对客户端文件、端口、授权、数据库和服务状态。\n")
    if cid:
        print(f"酒店 {args.hotel_id} 查询及日志回读通过，call_id={cid}")
    else:
        print("双 MCP 工具清单通过。未查询经营数据，未验证酒店归属或归档写入。")
