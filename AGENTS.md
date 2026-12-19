# RevMoment 服务开发入口

本文件覆盖当前仓库。先在仓库根目录检查 `git status`，保留其他任务的改动。文档中的路径以本仓库为准，命令需注明运行目录。

- MCP 协议、注册和审计在 `semantic-mcp/src/semantic_mcp/`。经营数据只读，查询以当前连接 tools/list 为准。
- 本体定义、来源映射、SQL 和计算在 `semantic-mcp/packages/revmoment-ontology/`。口径变动时同步版本、测试和开发手册。原始样本与专家结论分开维护。
- 决策留痕入口见 [decision-service](decision-service/README.md)。修改后在该目录执行 `../semantic-mcp/.venv/bin/python -m pytest -q`，只使用临时本机决策库。
- 本地留痕数据库在 `decision-db/`，按该目录 README 操作。保留数据卷和本地凭据，迁移使用 owner，应用按职责使用读写角色。
- 禁止提交连接配置、密码、调用日志和数据库文件。新增测试数据使用脱敏或合成样本。
- 从 `semantic-mcp/` 运行 `uv run pytest -q -m 'not pg'`。具备业务只读配置时再按 [开发与验收](docs/开发与验收.md) 复验实库。决策库调整后运行其权限检查。
