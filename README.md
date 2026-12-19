# RevMoment 服务仓库

克隆后进入包含本 README 的目录。这里是仓库根目录，下面的命令都从这里开始执行。

**定价 Agent 已在服务器运行**，请看[服务器部署与联调](docs/定价Agent服务器部署.md)。先启动决策留痕 MCP，再给原语义 MCP 增加 `--decision-profile` 和 `--ordinary-profile` 并重启。两端都使用 Streamable HTTP，单店默认端口分别为 8768 和 8765，按部署指南显式配置。

**使用 WorkBuddy 做桌面验收**，请看[桌面部署、多店切换与回放](docs/决策留痕部署与使用.md)。多店可共用留痕服务，各店使用独立的语义进程和凭据。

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
