"""Generate private loopback credentials for one hotel at a time."""

import argparse
import json
import os
import secrets
import tempfile
from pathlib import Path

from local_profiles import DECISION_PORT, DEFAULT_PORT, LOCAL, hotel_id, hotels

DEMO_HOTEL = 35  # Frozen synthetic fixture and backwards-compatible first install.


def generate(number=None, port=None, *, actor="local-demo"):
    if not actor.strip() or actor != actor.strip() or len(actor) > 100 or not actor.isprintable():
        raise ValueError("主体名必须为 1 至 100 个可打印字符，首尾不能有空格")
    available = hotels(LOCAL)
    if number is None:
        if available:
            raise SystemExit("已有本地配置，保留原文件。新增酒店请指定 --hotel-id。")
        number = DEMO_HOTEL
    number = hotel_id(number)
    if number in available:
        raise SystemExit(f"酒店 {number} 已配置，保留原文件。")
    used = {h.port for h in available.values()} | {DECISION_PORT}
    if port is None:
        port = next((n for n in range(DEFAULT_PORT, 65536) if n not in used and n != 8769), None)
    if port is None or not 1 <= port <= 65535 or port in used:
        raise SystemExit("经营服务端口无效或已分配，请指定其他 --semantic-port。")
    folder = LOCAL / "hotels" / str(number) if available else LOCAL
    if folder.exists() and any(f.name != "database.json" for f in folder.glob("*.json")):
        raise SystemExit("已有本地配置，保留原文件。")
    profiles = []
    files = {}
    for env in (("business",) if available else ("synthetic", "business")):
        for mode in ("live", "reconciliation", "blind", "trace", "reevaluate", "ordinary", "review"):
            key = f"{env}-{mode}"

            def issue(role, env=env, mode=mode):
                token = secrets.token_hex(32)
                profiles.append({
                    "actor": actor if env == "business" else "local-demo",
                    "hotel": number if env == "business" else DEMO_HOTEL,
                    "role": role, "env": env, "mode": mode, "token": token,
                })
                return token

            client = {}
            if mode != "ordinary":
                client["decision"] = issue("reviewer" if mode == "review" else "agent")
            if mode not in ("trace", "reevaluate", "review"):
                client["query"] = secrets.token_hex(32)
                files[f"query-{key}.json"] = {
                    "env": env, "mode": mode, "port": DECISION_PORT,
                    "service_token": issue("producer"), "client_token": client["query"],
                }
            if key == "business-live":
                client["semantic_port"] = port
            files[f"client-{key}.json"] = client
    files["profiles.json"] = profiles
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Publish profiles.json last. Exclusive links never overwrite existing secrets.
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        for name, data in files.items():
            output = Path(tmp) / name
            output.write_text(json.dumps(data, indent=2))
            output.chmod(0o600)
        for name in files:
            os.link(Path(tmp) / name, folder / name)
    print(f"已生成酒店 {number} 的配置，目录 {folder.relative_to(LOCAL.parent)}，经营服务端口 {port}。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hotel-id", type=hotel_id, help="本次新增的酒店 ID")
    parser.add_argument("--semantic-port", type=int, help="本店经营服务的回环端口")
    parser.add_argument("--actor", help="新建业务身份的稳定主体名，默认 local-demo")
    parser.add_argument("--list", action="store_true", help="只显示已配置的酒店、目录和端口")
    args = parser.parse_args()
    if args.list:
        if args.hotel_id is not None or args.semantic_port is not None or args.actor is not None:
            parser.error("--list 不能与新增参数一起使用")
        for h in hotels(LOCAL).values():
            print(f"酒店 {h.id}  目录 {h.path.relative_to(LOCAL.parent)}  经营服务端口 {h.port}")
    else:
        os.umask(0o077)
        if args.actor is not None and args.hotel_id is None:
            parser.error("--actor 需要指定 --hotel-id")
        try:
            generate(args.hotel_id, args.semantic_port, actor=args.actor if args.actor is not None else "local-demo")
        except ValueError as exc:
            parser.error(str(exc))
