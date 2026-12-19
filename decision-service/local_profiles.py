"""Resolve one hotel's local MCP credentials without changing existing installations."""

import json
from dataclasses import dataclass
from pathlib import Path

LOCAL = Path(__file__).resolve().parent / ".local"
DEFAULT_PORT = 8765
DECISION_PORT = 8768


def hotel_id(value):
    value = int(value)
    if not 1 <= value <= 2_147_483_647:
        raise ValueError("酒店 ID 必须为正整数且在 PostgreSQL integer 范围内")
    return value


@dataclass(frozen=True)
class Hotel:
    id: int
    path: Path
    port: int

    def credentials(self, mode):
        return json.loads((self.path / f"client-business-{mode}.json").read_bytes())


def hotels(root):
    # Old installations have no port metadata. Resolve the hotel from the actual
    # live token, never from the directory name or an operator-supplied default.
    result = {}
    for path in [root, *sorted((root / "hotels").glob("*/"))]:
        if not (path / "profiles.json").is_file():
            continue
        entries = json.loads((path / "profiles.json").read_bytes())
        live = json.loads((path / "client-business-live.json").read_bytes())
        port = live.get("semantic_port", DEFAULT_PORT)
        if type(port) is not int or not 1 <= port <= 65535 or port == DECISION_PORT:
            raise ValueError("经营服务端口无效")
        business = {p["token"]: p for p in entries if p["env"] == "business"}
        owner = business.get(live["decision"])
        if not owner or type(owner["hotel"]) is not int:
            raise ValueError("找不到实盘身份")
        number = hotel_id(owner["hotel"])
        if number in result or (path != root and path.name != str(number)):
            raise ValueError("酒店身份重复或目录与身份不匹配")

        def check(token, mode, role):
            p = business.get(token)
            if not p or (p["actor"], p["hotel"], p["mode"], p["role"]) != (
                owner["actor"], number, mode, role
            ):
                raise ValueError("酒店、主体或模式与授权不匹配")

        hotel = Hotel(number, path, port)
        for mode in ("live", "reevaluate", "trace", "review"):
            check(hotel.credentials(mode)["decision"], mode, "reviewer" if mode == "review" else "agent")
        for mode in ("live", "ordinary"):
            query = json.loads((path / f"query-business-{mode}.json").read_bytes())
            if query["env"] != "business" or query["mode"] != mode or query["port"] != DECISION_PORT:
                raise ValueError("经营服务配置与留痕身份不匹配")
            check(query["service_token"], mode, "producer")
            if mode == "live" and live["query"] != query["client_token"]:
                raise ValueError("经营查询凭据不匹配")
        result[number] = hotel
    return result


def select(available, number):
    if number is None and len(available) == 1:
        return next(iter(available.values()))
    if number not in available:
        raise SystemExit(f"请用 --hotel-id 指定已配置的酒店，可用 ID 为 {sorted(available)}")
    return available[number]
