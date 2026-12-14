# RevMoment 本地决策库

开发库为 `127.0.0.1:55432/revmoment_ai`，PostgreSQL 16.15，UTF8，Asia/Shanghai。采用本机 Docker Desktop 的命名卷 `revmoment-ai_pgdata`，仅绑定回环地址。连接与现有业务只读库分开。尚未接入 MCP，现有调用日志继续保存在 SQLite。

## 日常使用

从服务仓库根目录进入服务目录，使用相邻 MCP 的 Python 环境（含 psycopg 3）。

```sh
cd decision-db
docker compose ps
docker compose up -d --wait
../semantic-mcp/.venv/bin/python local.py check
docker compose exec postgres psql -U postgres -d revmoment_ai
```

检查脚本会创建随机命名的测试表，验证权限后清理。可用 `docker compose stop` 停库。请保留数据卷和 .local 目录，删除卷会丢失数据，重建密码文件不会修改已有库的口令。

## 账号

用户名对应本地 `.local/<用户名>` 密码文件，管理账号 postgres 的密码在 .local/admin。不要提交或复制到正式环境。

- revmoment_ai_owner 负责迁移，持有数据库和 semantic、decision、audit、feedback 四个 schema。
- revmoment_ai_writer 对 owner 在 decision、audit、feedback 新建的表默认可读、可追加，可使用序列。暂未授权更新和删除。
- revmoment_ai_reader 对 owner 在四个 schema 新建的表默认可读。

上述默认授权只作用于 owner 创建的对象。正式迁移应按具体表和使用方核对权限。业务角色使用独立 TCP 连接，容器内的管理员终端仅用于维护。

## 在新 Mac 上初始化

先从仓库根目录进入 `semantic-mcp` 执行 `uv sync --locked`。随后在 `decision-db` 目录执行，确保本地 55432 端口未占用。

```sh
../semantic-mcp/.venv/bin/python local.py prepare
docker compose up -d --wait
../semantic-mcp/.venv/bin/python local.py bootstrap
../semantic-mcp/.venv/bin/python local.py check
```

local.py 仅供本地使用。服务器由 DBA 建库、授权，使用同一套版本化业务表迁移脚本。上线前复核版本、时区、排序规则、TLS、权限、连接池、并发重试和备份恢复。正式库使用独立凭据，不复制本地开发数据。
