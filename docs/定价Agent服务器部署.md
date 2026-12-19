# 定价 Agent 服务器部署与联调

单店部署两个 MCP。**先启动决策留痕 MCP，再更新并重启本体语义 MCP，最后在 Agent 里接入两条连接。** 原有产品 AI 助手的 MCP 保持不变。回放复用留痕服务。服务器无需安装 WorkBuddy。

| 服务 | Agent 连接地址（单店示例） | 本次变更 |
|---|---|---|
| 决策留痕 | `http://127.0.0.1:8768/mcp` | 新增进程，指定 `--environment business` 和 `--profiles`，连接独立留痕库 |
| 本体语义 | `http://127.0.0.1:8765/mcp` | 保留 `--local-config`，同时加 `--decision-profile` 和 `--ordinary-profile`，显式设置 `SEMANTIC_PORT=8765` |

只带 `--local-config` 会沿用独立日志。加了决策参数却未设端口时，语义服务默认用 8769。双授权下，带 `decision_id` 才是决策取证，省略时只记录普通问数。

## 1. 先确认 Agent 进程在哪里

两个 MCP 都只监听回环地址，语义服务还要通过 `127.0.0.1:8768` 向留痕服务登记调用。**三个进程需要能访问同一个回环地址。** 以实际发出 MCP 请求的 Agent 进程为准，模型推理服务可以在别处。

| 运行方式 | 选择 |
|---|---|
| Linux 宿主机进程 | 第 2 节准备后按第 3 节启动，适用于直接运行或 systemd 管理的 Agent |
| 已有 Docker / Compose 容器 | 第 2 节准备后按第 4 节启动。两个 MCP 加入该 Agent 容器的网络命名空间。仅加入相同的桥接网络无法共享回环地址 |
| Kubernetes | 参照第 4 节镜像和挂载，在同一 Pod 中并列运行 Agent、decision、semantic。按容器分别挂载密钥，不发布 MCP 端口。先用单副本验证，扩容前核对任务去重和回放身份 |
| 分属不同机器、Pod 或必须隔离网络 | 现有模板无法直接连通。优先将两个 MCP 随 Agent 部署。若必须跨主机，先设计受控的远程接入、TLS、身份授权和内部归档路径，再联调。不要直接开放 8765、8768 或转发内部写入接口 |

## 2. 准备身份和数据库

以下命令在仓库根目录执行，以首店 35 和一套独立的服务账号为例。先保存原版本、启动参数和私密配置。暂停新的定价任务，等在途任务结束，再替换原进程。两个 MCP 使用同一次提交。已有线上留痕库无需重建或启动本地 PostgreSQL。

用运行 MCP 的非 root 用户执行。宿主机方式使用 Python 3.12+ 和 uv。容器方式只需在配置机上用 Python 3.12+ 运行初始化脚本，镜像内含其余依赖。

```sh
git rev-parse HEAD
umask 077
python3 decision-service/prepare_local.py --list
# 仅新店执行下一条。已配置的酒店保留原身份和端口。
python3 decision-service/prepare_local.py --hotel-id 35 --semantic-port 8765 --actor pricing-server
```

`pricing-server` 为示例，按部署环境约定稳定的业务主体。历史档案按主体、酒店和环境隔离。新主体看不到旧 `local-demo` 的档案。请先确认历史访问范围，保管原身份文件，升级时不要重新生成。新增门店使用各自的授权和端口，详见[多店目录与启动参数](决策留痕部署与使用.md#1-新机准备)。下方模板只覆盖首店 8765。

按[两套连接配置说明](决策留痕部署与使用.md#2-填写两套连接并预检)准备以下文件。数据库凭据只交给对应的服务。新环境优先使用证书校验，先确认服务器到两个数据库的网络和授权。旧试点的未加密例外不能直接沿用到新环境。

| 使用方 | 文件（相对于仓库根目录） |
|---|---|
| 留痕服务 | `decision-service/.local/database.json` 和 `profiles.json`（同目录）。若使用私有 CA，挂载 CA 文件并将 `sslrootcert` 指向进程可见路径 |
| 语义服务 | `semantic-mcp/.screct/db-info.txt`、`db-pwd.txt` 和 `decision-service/.local/query-business-{live,ordinary}.json` |
| Agent | 只分发本店 `decision-service/.local/client-business-live.json` 中的客户端配置，使用独立的私密文件或密钥管理服务 |

确认实际运行账号可读，私密目录 700、文件 600。不要把整个配置目录挂给 Agent。留痕进程的 `DECISION_DATABASE_URL` 优先于文件，使用文件时排除旧环境变量。

## 3. Linux 宿主机

按模板将仓库放在 `/opt/angent-price`，服务账号为 `revmoment`。其他路径或账号请同步修改两个单元文件。以服务账号准备环境并预检。

```sh
(cd semantic-mcp && uv sync --locked)
(cd decision-service && ../semantic-mcp/.venv/bin/python -m decision_service --environment business --check-db)
```

预检通过后，停止旧的同端口语义进程，避免重复启动。由管理员安装[留痕单元](../deploy/revmoment-decision.service)和[语义单元](../deploy/revmoment-semantic.service)。已使用其他进程管理器时，沿用原管理器并按单元文件同步工作目录、环境和启动参数即可。

```sh
sudo install -m 0644 deploy/revmoment-*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable revmoment-decision revmoment-semantic
sudo systemctl restart revmoment-decision
sudo systemctl restart revmoment-semantic
systemctl status revmoment-decision revmoment-semantic --no-pager
```

以服务账号执行以下检查。第一条只核对两端工具，第二条会查配置房量并追加一条普通日志，适合首次联调，勿作为定时健康检查。

```sh
semantic-mcp/.venv/bin/python decision-service/check_mcp.py --client decision-service/.local/client-business-live.json --hotel-id 35
semantic-mcp/.venv/bin/python decision-service/check_mcp.py --client decision-service/.local/client-business-live.json --hotel-id 35 --probe
```

## 4. 已有 Docker 容器

[Compose 模板](../deploy/compose.yaml)使用已运行的单个 Agent 容器。保留 Agent 原来的网络。先暂停它的定价任务，确认它的网络内未占用 8765、8768。模板只创建两个 MCP 和按需运行的检查容器，不创建 Agent 或数据库。以下变量在同一终端设置，替换容器名，UID/GID 使用私密文件的所有者。

```sh
export AGENT_CONTAINER=pricing-agent
export REVMOMENT_IMAGE="revmoment-mcp:$(git rev-parse --short HEAD)"
export MCP_UID="$(id -u)" MCP_GID="$(id -g)"
export COMPOSE_PROJECT_NAME=revmoment-pricing
docker build -f deploy/Dockerfile -t "$REVMOMENT_IMAGE" .
docker compose -f deploy/compose.yaml --profile verify config -q
docker compose -f deploy/compose.yaml run --rm --no-deps decision python -m decision_service --environment business --check-db
docker compose -f deploy/compose.yaml up -d decision semantic
docker compose -f deploy/compose.yaml ps
docker compose -f deploy/compose.yaml run --rm --no-deps check --hotel-id 35
# 首次验收，新增一条普通问数日志
docker compose -f deploy/compose.yaml run --rm --no-deps check --hotel-id 35 --probe
```

启动顺序不保证服务已就绪。若启动中连接被拒，查看 `docker compose -f deploy/compose.yaml logs --tail 50 decision semantic`，确认进程稳定后重试。Agent 容器重建、替换配置文件或切换版本时，核对容器名和镜像标签，使用 `docker compose -f deploy/compose.yaml up -d --force-recreate decision semantic` 重新挂载并复验。多套实例使用不同 Compose 项目名。

## 5. Agent 接入与验收

两条连接都使用 Streamable HTTP。由 Agent 宿主程序读取客户端文件，为每条连接分别设置 `Authorization: Bearer <对应字段的值>`。语义端用 `query`，留痕端用 `decision`。不要把凭据写进提示词、Skill 或日志。客户端若走代理，确保本机回环地址直连。

服务自检通过后，仍需在 **Agent 实际运行环境** 调用两端的 `tools/list`。确认没有合成工具 `training_inputs`。用一次停用渠道推送的任务完成下表。仓库中的[定价 Skill](../skills/hotel-pricing-skill-deepseek/README.md)规定输入、输出和校验。若当前程序直接拼装 JSON 调用模型，需要在程序中显式接入下列步骤。仅启动 MCP 不会自动记录模型判断。

| 环节 | 调用与验收 |
|---|---|
| 建档 | `create_decision` 传 `mode=live`、酒店、抵达日、触发原因和实际版本。保存 `decision_id`。一次任务固定产品、截止点和 Skill 版本。写请求使用稳定的 `request_id`，超时重试沿用原键和参数 |
| 取证 | `query_stay_evidence` 等查询带同一 `decision_id`。确认返回同一 ID、`call_id` 和 `archive_status=confirmed`。按 `visible` 与原样返回的 `evidence_refs` 判断。普通查询和外部数据包不能冒充已冻结的证据 |
| 判断与封存 | `record_judgment` 登记依据。具备条件再用 `record_candidate` 记录现价和备选价。缺关键证据时 `submit_decision` 提交 `wait`、缺项、复核时间和信号。归档失败时停止本次自动流程，保持人工处理 |
| 回读 | 新会话 `get_decision` 核对酒店、任务、证据调用、判断、结果 ID 和实际状态。联调只记录建议，经理决定是否执行 |
| 回放 | 在单独会话只接 8768，使用同主体、同店的 `client-business-trace.json` 中的 `decision` 凭据。用原档创建 `mode=trace` 的子档，按原顺序和参数 `replay_input`，提交 `report`。换 `review` 身份用 `compare_decisions` 核对原调用与回放匹配情况。保留原档 |

Python 接入可参考[客户端](../decision-service/decision_service/client.py)和[双服务测试](../decision-service/tests/test_transport.py)。首次联调反馈请附 Git 提交号、部署方式、酒店 ID、`decision_id`、`call_id` 和 `result_id`，不附密钥。证据不足时，正确封存暂缓单可以验证留痕流程，不能据此确认已能自动出价。

**回退**　暂停新任务，保留未完成任务 ID 和原档。停止语义服务后再停留痕服务。恢复上次验证过的同版代码或镜像、依赖与匹配的身份配置，先预检留痕库，再顺序启动并复验。不删除数据卷、不重复建表。若旧版本不支持集中留痕，保持自动出价暂停。
