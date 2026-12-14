# RevMoment 服务仓库

从本仓库根目录执行下列命令。在完整项目工作区中，根目录为 `rev-moment/services/`。独立克隆时直接进入克隆目录。

| 入口 | 职责 |
|---|---|
| [semantic-mcp](semantic-mcp/README.md) | 向客户端提供只读工具、来源与质量说明，支持 SQLite 样本和 PostgreSQL 业务查询 |
| [本体包](semantic-mcp/packages/revmoment-ontology/) | 定义实体、关系、指标和取数规则 |
| [decision-db](decision-db/README.md) | 本地 PostgreSQL 决策库、权限初始化和读写验证 |
| [开发与验收](docs/开发与验收.md) | 本地复验、接入边界、项目资料与版本迁移 |

## 首次运行

安装 Python 3.12+ 和 uv。离线样本不需要业务库账号。

```sh
cd semantic-mcp
uv sync --locked
uv run pytest -q -m 'not pg'
uv run semantic-mcp --sample
```

客户端通过 Streamable HTTP 连接 `http://127.0.0.1:8765/mcp`。如需开发决策留痕，另开终端，从仓库根目录进入 [decision-db](decision-db/README.md) 完成新机初始化。两个服务共用本机 Python 环境，数据库连接各自独立。

当前 MCP 本地配置模式仍将成功调用写入 SQLite。决策库已提供四个 schema 和分权账号，后续通过版本化迁移接入决策记录。不要将决策库配置成 MCP 的经营数据源。
