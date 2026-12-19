"""Switch only RevMoment's known local connections. Run after starting both business servers."""

import argparse
import asyncio
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

from check_mcp import verify
from local_profiles import DECISION_PORT, DEFAULT_PORT, LOCAL, hotel_id, hotels, select

CONFIG = Path.home() / ".workbuddy/mcp.json"
OLD = {"rmarchive": 8768, "rmquery": 8769, "revmoment-semantic": DEFAULT_PORT, "revmoment-decision": DECISION_PORT}


async def main(number=None):
    available = hotels(LOCAL)
    hotel = select(available, number)
    if CONFIG.is_symlink() or not CONFIG.is_file():
        raise SystemExit("需要已有的 WorkBuddy 本机配置")
    original = CONFIG.read_bytes()
    config = json.loads(original)
    servers = config["mcpServers"]
    if (LOCAL / "workbuddy-offline.bak").exists() or any(
        f"revmoment-{mode}" in servers for mode in ("review", "reevaluate", "trace")
    ):
        raise SystemExit("请先恢复日常 WorkBuddy 配置，再切换酒店。")
    previous = {}
    for name, port in OLD.items():
        if name in servers:
            ports = {h.port for h in available.values()} if name == "revmoment-semantic" else {port}
            if servers[name].get("url") not in {f"http://127.0.0.1:{p}/mcp" for p in ports}:
                raise SystemExit(f"已存在其他地址的 {name}，停止覆盖")
            previous[name] = servers.pop(name)
    credentials = hotel.credentials("live")
    await verify(hotel.id, hotel.port, credentials, decision_port=DECISION_PORT, probe=True)
    for name, key in (("revmoment-decision", "decision"), ("revmoment-semantic", "query")):
        token = credentials[key]
        port = hotel.port if key == "query" else DECISION_PORT
        servers[name] = {
            "type": "streamable-http",
            "url": f"http://127.0.0.1:{port}/mcp",
            "headers": {"Authorization": "Bearer " + token},
        }
    if config == json.loads(original):
        print(f"酒店 {hotel.id} 已验证，无需修改")
        return
    path = LOCAL / ("workbuddy-before-business-" + datetime.now().strftime("%Y%m%d%H%M%S%f") + ".bak")
    with open(path, "x", opener=lambda p, flags: os.open(p, flags, 0o600)) as out:
        json.dump({"mcpServers": previous}, out)
    with tempfile.NamedTemporaryFile("w", dir=CONFIG.parent, delete=False) as out:
        json.dump(config, out, ensure_ascii=False, indent=2)
        out.write("\n")
    if CONFIG.read_bytes() != original:
        Path(out.name).unlink()
        raise SystemExit("配置已变化，请重新加载")
    os.replace(out.name, CONFIG)
    print(f"酒店 {hotel.id} 已验证并切换两个服务，原有 RevMoment 配置备份", path.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hotel-id", type=hotel_id, help="多店部署时必须指定目标酒店")
    try:
        asyncio.run(main(parser.parse_args().hotel_id))
    except ExceptionGroup:
        parser.error("MCP 自检失败，请核对两端的酒店身份、端口和数据库连接。未切换 WorkBuddy。")
