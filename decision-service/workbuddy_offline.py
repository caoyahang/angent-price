"""Temporarily expose one loopback Decision MCP to WorkBuddy. No tool forwarding."""

import argparse
import asyncio
import json
import os
import signal
import tempfile
from contextlib import contextmanager
from pathlib import Path

from decision_service.client import client
from local_profiles import DECISION_PORT, DEFAULT_PORT, LOCAL, hotel_id, hotels, select
from workbuddy_business import CONFIG

REPLAY = {"create_decision", "record_judgment", "record_candidate", "submit_decision", "replay_input"}
REVIEW = {"compare_decisions", "get_decision", "list_decisions", "list_query_logs"}
TOOLS = {"reevaluate": REPLAY, "trace": REPLAY, "review": REVIEW}
BACKUP = LOCAL / "workbuddy-offline.bak"
URL = f"http://127.0.0.1:{DECISION_PORT}/mcp"


def replace(path, expected, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        out.write(data)
    try:
        if path.is_symlink() or path.read_bytes() != expected:
            raise RuntimeError("WorkBuddy 配置另有修改，停止覆盖，请核对本地备份")
        os.replace(out.name, path)
    finally:
        Path(out.name).unlink(missing_ok=True)


def connection(original, mode, token, hotel=None):
    config = json.loads(original)
    servers = config["mcpServers"]
    port = hotel.port if hotel else DEFAULT_PORT
    if (set(servers) != {"revmoment-decision", "revmoment-semantic"}
            or servers["revmoment-decision"].get("url") != URL
            or servers["revmoment-semantic"].get("url") != f"http://127.0.0.1:{port}/mcp"):
        raise ValueError("仅支持项目的本机双服务配置，未更改其他连接")
    if hotel:
        live = hotel.credentials("live")
        for name, key in (("revmoment-decision", "decision"), ("revmoment-semantic", "query")):
            if servers[name].get("headers", {}).get("Authorization") != "Bearer " + live[key]:
                raise ValueError("当前 WorkBuddy 身份与目标酒店不符，先切换日常连接")
    if mode not in TOOLS or not isinstance(token, str) or len(token) < 32:
        raise ValueError("离线身份无效")
    config["mcpServers"] = {
        "revmoment-" + mode: {
            "type": "streamable-http", "url": URL, "headers": {"Authorization": "Bearer " + token}
        }
    }
    return (json.dumps(config, indent=2) + "\n").encode()


@contextmanager
def activate(mode, token, config=CONFIG, backup=BACKUP, *, hotel=None):
    if config.is_symlink() or not config.is_file():
        raise ValueError("需要已有的 WorkBuddy 本机配置")
    original = config.read_bytes()
    temporary = connection(original, mode, token, hotel)
    with open(backup, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)) as out:
        out.write(original)
    replace(config, original, temporary)
    try:
        yield
    finally:
        replace(config, temporary, original)
        backup.unlink()


async def verify(mode, token):
    async with client(DECISION_PORT, token) as remote:
        names = {tool.name for tool in (await remote.list_tools()).tools}
    if names != TOOLS[mode]:
        raise RuntimeError("当前工具清单与离线身份不符，未切换")


def stop(*_):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=TOOLS)
    parser.add_argument("--hotel-id", type=hotel_id, help="多店部署时指定当前日常连接的酒店")
    args = parser.parse_args()
    mode = args.mode
    hotel = select(hotels(LOCAL), args.hotel_id)
    token = hotel.credentials(mode)["decision"]
    asyncio.run(verify(mode, token))
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGHUP, stop)
    with activate(mode, token, hotel=hotel):
        input(f"已切至 revmoment-{mode}，酒店 {hotel.id}。启动 WorkBuddy，完成后完全退出，再按回车恢复。")
    print("已恢复原 WorkBuddy 配置")


if __name__ == "__main__":
    main()
