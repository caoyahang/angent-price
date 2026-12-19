import argparse

import psycopg
import uvicorn

from . import database
from .api import application, load_profiles

parser = argparse.ArgumentParser()
parser.add_argument("--profiles", action="append", help="身份文件，多店部署时每家酒店指定一次")
parser.add_argument("--check-db", action="store_true", help="只读检查线上留痕库，不启动服务")
parser.add_argument(
    "--environment",
    choices=("business", "synthetic"),
    default="synthetic",
    help="一次仅加载一种环境，默认只允许合成演练",
)
parser.add_argument("--port", type=int, default=8768)
args = parser.parse_args()
if args.check_db and args.environment != "business":
    parser.error("--check-db 请指定 --environment business")
if not args.check_db and not args.profiles:
    parser.error("启动服务需要 --profiles")
try:
    database.configure(args.environment)
    if args.environment == "business":
        database.check_database()
except ValueError as exc:
    parser.error(str(exc))
except psycopg.Error as exc:
    parser.error(f"留痕库检查失败（{exc.sqlstate or '连接或 TLS 错误'}），请核对连接、证书和授权")
if args.check_db:
    print("留痕库只读预检通过，已核对七张表、归档触发器及所需读写权限。未写入数据。")
    raise SystemExit(0)

profiles = {token: p for token, p in load_profiles(*args.profiles).items() if p.env == args.environment}
if not profiles:
    parser.error("所选环境没有可用身份")
uvicorn.run(application(profiles), host="127.0.0.1", port=args.port, access_log=False)
