# RevMoment 服务仓库

克隆后进入包含本 README 的目录。这里是仓库根目录，下面的命令都从这里开始执行。

**部署决策留痕请先看 [部署与使用指南](docs/决策留痕部署与使用.md)**。各店共用 8768 留痕服务，每店单独生成身份并启动经营查询服务。多店环境中，WorkBuddy 用 `--hotel-id` 选择本次连接的酒店。接入已有线上库无需启动本地 Docker。

| 入口 | 职责 |
|---|---|
| [semantic-mcp](semantic-mcp/README.md) | 向客户端提供只读工具、来源与质量说明，支持 SQLite 样本和 PostgreSQL 业务查询 |
| [本体包](semantic-mcp/packages/revmoment-ontology/) | 定义实体、关系、指标和取数规则 |
| [decision-service](decision-service/README.md) | 六个决策工具和普通查询日志检索、归档 API、离线重评和过程回放 |
| [decision-db](decision-db/README.md) | 留痕库迁移、线上权限检查和本地 PostgreSQL 开发环境 |
| [开发与验收](docs/开发与验收.md) | 本地复验、接入边界、本体定义与版本迁移 |

## 独立运行离线样本

安装 Python 3.12+ 和 uv。离线样本不需要业务库账号。以下命令占用 8765，请与真实服务分时运行。

```sh
cd semantic-mcp
uv sync --locked
uv run pytest -q -m 'not pg'
uv run semantic-mcp --sample
```

客户端通过 Streamable HTTP 连接 `http://127.0.0.1:8765/mcp`。如需开发决策留痕，另开终端，从仓库根目录进入 [decision-db](decision-db/README.md) 完成新机初始化。两个服务共用本机 Python 环境，数据库连接各自独立。

当前 MCP 本地配置模式仍将成功调用写入 SQLite。正式留痕通过 --decision-profile 显式启用，按[演练手册](decision-service/README.md)启动回环双服务。不要将决策库配置成 MCP 的经营数据源。
