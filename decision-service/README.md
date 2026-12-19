# 定价决策留痕与离线回放

**服务器定价 Agent** 请看[双 MCP 部署与自检](../docs/定价Agent服务器部署.md)。支持直接使用实盘客户端文件检查连接，无需 WorkBuddy。

**桌面部署、多店扩展及 WorkBuddy 验收**请按[决策留痕部署与使用指南](../docs/决策留痕部署与使用.md)操作。在 `decision-service/` 下用 `../semantic-mcp/.venv/bin/python prepare_local.py --list` 查看本机酒店、目录和端口。每家新店执行一次 `prepare_local.py --hotel-id 酒店编号 --semantic-port 端口`。已有身份直接复用。

Agent 在留痕 MCP 建档，语义 MCP 用同一个 decision_id 登记每次取证。服务在 PostgreSQL 确认写入后才向 Agent 返回可引用的 visible 和 call_id。Agent 单独提交业务判断、候选与结论。数据库只保存简明业务理由，不收集模型内部推理。经理仍负责决策。

## 线上留痕库

WorkBuddy 的真实业务验收使用线上独立 PostgreSQL。仅在 `decision-service/.local/database.json` 填写留痕库运行账号，文件权限设为 600，目录已由 Git 忽略。下方库名、端口和用户名仅为示例，以 DBA 交付为准。经营库仍由 `semantic-mcp/.screct` 只读连接。WorkBuddy 的 MCP 地址和身份配置保持不变。

```json
{
  "host": "",
  "port": 5432,
  "dbname": "revmoment_ai",
  "user": "revmoment_ai_rw",
  "password": "",
  "sslmode": "verify-full",
  "sslrootcert": ""
}
```

使用服务器证书匹配的主机名。私有 CA 请将 `sslrootcert` 填为 CA 文件绝对路径，留空则使用 libpq 默认信任文件。已有密钥管理可直接注入 `DECISION_DATABASE_URL`，它优先于 JSON 文件。真实服务启动时读取一次，配置缺失或检查失败会退出，不自动回退本机。修改后需重启决策服务。

固定 IP 且证书登记主机名时，可另填 `hostaddr` 指定连接 IP，`host` 填经核验的证书主机名，保留 `verify-full`。支持 SCRAM 通道绑定时可设 `channel_binding` 为 `require`。独立信任文件仅供该服务使用，证书轮换时需重新核验后更新。

当前留痕库经授权使用非 TLS 连接。仅私有 JSON 文件支持此例外，`allow_unencrypted_for` 必须与固定 IP、端口、库名和账号四个字段完全一致，且需显式配置 `sslmode=disable`。此时强制 SCRAM-SHA-256 认证，查询和档案内容在传输中仍是明文。其他目标默认保持证书校验，不自动降级。服务端启用 TLS 后删除该例外，设置 `verify-full` 及正确的证书信息，重新预检并重启 8768。

从仓库根目录运行只读预检。此命令不建表、不迁移、不写入样本，也不启动后台任务。

```sh
cd decision-service
../semantic-mcp/.venv/bin/python -m decision_service --environment business --check-db
```

预检核对 decision 和 audit 两个 schema、七张表的 SELECT 与 INSERT、状态列 UPDATE 和六张归档表的触发器。若只有空库，请由 DBA 核对[迁移目录](../decision-db/migrations/)中的 001、002、003 和运行账号授权。不要在正式库使用本机初始化脚本或原样套用 local_grants.sql 的本地角色名。权限预检不替代真实写入验收。切换后历史本机档案仍保留在本机，不自动复制。

## 真实业务双服务

下方为首店使用默认端口的单店示例。多店时同一个留痕进程重复传入各店的 `--profiles`，每店独立运行一个语义进程。日常连接和离线切换命令都要追加 `--hotel-id 酒店编号`，先完成目标店日常连接自检再做离线验收。

线上预检通过后，打开两个终端，各自从仓库根目录执行一组命令。密钥不得放进提示词、仓库或命令行。

```sh
cd decision-service
../semantic-mcp/.venv/bin/python -m decision_service --environment business --profiles .local/profiles.json
```

```sh
cd semantic-mcp
SEMANTIC_PORT=8765 .venv/bin/semantic-mcp --local-config .screct --decision-profile ../decision-service/.local/query-business-live.json --ordinary-profile ../decision-service/.local/query-business-ordinary.json
```

在第三个终端从仓库根目录运行 `semantic-mcp/.venv/bin/python decision-service/workbuddy_business.py`。它先检查两个工具清单和真实普通问数入库，再备份旧 RevMoment 条目并原子更新现有 WorkBuddy 配置。连接都只绑定回环地址，需保持两个进程运行。脚本不重启桌面应用。

| 连接 | 使用方式 |
|---|---|
| revmoment-semantic · 8765 | 普通问数省略 decision_id，携带 ID 时使用独立的决策取证权限。确认成功返回 archive_status=confirmed。登记或确认失败不能降级。get_entity 仅支持授权酒店 |
| revmoment-decision · 8768 | 六个任务工具和 list_query_logs。后者传 filters 对象，支持 call_id、hotel_id、stay_date、tool、status、since、until、limit、offset。HTTP 对应 GET /v1/query-logs。只返回本主体本酒店普通日志摘要，不返回快照 |

1. 普通问数入 audit.mcp_call_log，decision_id 为空。同主体、酒店、抵达日已有 open 实盘任务时，漏传 ID 会报 decision_id_required。用 list_decisions 找到对应任务，继续取证或按实际情况结束该任务。
2. 实盘使用 live。省略 decision_as_of 时由 PostgreSQL 固定当前时刻，指定未来时间拒绝。产品未确认可省略 product，任务仅可暂缓。建档重试保留原截止点。封存后用 prior_decision_id 新建任务补齐产品。回放仍须匹配原始范围。
3. 实盘重新用同一 ID 查证。直接复用查询返回的 evidence_refs，缺项用 purpose=missing、role=exclude，不填零。提交时缺少产品级经营证据，服务按 wait 封存并记录 checks.requested_action。缺省跟进人为收益经理，未提供有效复核时间时按封存时起一小时安排。当前留存来源均不能证明首次可见，不会形成可执行价格。仅查数不会自动建档。
4. 真实服务只加载 business 身份。演练请单独启动 synthetic 服务和独立客户端，禁止同时给同一会话分发两套凭据。旧档案只在对应环境可见。单独使用 --local-config 的旧入口仍写 SQLite，不能代替上述启动命令。

## 隔离的合成演练与自动化测试

各段命令从仓库根目录开始。首次先按 [决策库说明](../decision-db/README.md) 准备 Docker 和角色。使用语义服务的 uv.lock 固定共同环境。语义服务启动时计算代码摘要，调用时记录实际使用的命名 SQL 摘要。

```sh
cd semantic-mcp
uv sync --locked
cd ../decision-db
docker compose up -d --wait
../semantic-mcp/.venv/bin/python migrate.py
../semantic-mcp/.venv/bin/python local.py check
cd ../decision-service
../semantic-mcp/.venv/bin/python prepare_local.py
```

prepare_local.py 仅首次生成 .local 下的本机密钥，已有配置会保留。synthetic 服务使用本机 writer，不读取线上连接。测试自动创建及清理随机命名的本机测试库。不要将测试夹具指向线上。

以下为独立合成演练，使用同一留痕端口时请与真实服务分时运行。终端一启动归档服务。

```sh
cd decision-service
../semantic-mcp/.venv/bin/python -m decision_service --environment synthetic --profiles .local/profiles.json
```

终端二启动合成查询服务。

```sh
cd semantic-mcp
.venv/bin/semantic-mcp --sample --decision-profile ../decision-service/.local/query-synthetic-live.json
```

终端三跑一次完整演练，每次新建一份合成档案。

```sh
cd decision-service
../semantic-mcp/.venv/bin/python -m decision_service.client
```

酒店 35、12 月 17 日抵达、DEMO-STD 产品。维持 1,099 元预计 8 间，假设改到 999 元可售出 10 间。佣金 10%，单间成本 150 元，基线净贡献 6,712.80 元，替代方案保本需 9 间，情景净贡献 7,491 元。所有输入均为合成，平台放行资格始终为假。

## 单独模式客户端接入

两个 Streamable HTTP 连接分别为 `http://127.0.0.1:8768/mcp` 和 `http://127.0.0.1:8769/mcp`。从同一 `.local/client-环境-模式.json` 将 decision、query 分别填入对应客户端的 Authorization Bearer 请求头。profiles.json 和 query-*.json 仅服务进程读取。每个工作会话只分发对应模式的凭据。禁止给模型文件读取权限、其他模式密钥或普通 MCP 旁路。单机密钥只模拟同一授权主体，不能替代正式身份系统。

| 模式 | 连接及行为 |
|---|---|
| synthetic-live | 上述演练。只有合成连接可用 training_inputs |
| business-reconciliation | 终端二将 --sample 换为 --local-config .screct，并改用 query-business-reconciliation.json。对账允许查看留存值，只能提交 report |
| business-live、business-blind | 对应 query 文件和只读经营库。当前留存来源无法证明首见与产品条件，整组返回缺项。用 wait 明确责任人和复核时间 |
| reevaluate、trace | 仅留痕服务和离线适配器，按父任务环境选 client 文件。回放公开四个写工具和 replay_input，盲测只公开四个写工具 |
| ordinary、review | 普通问数只连语义服务，decision_id 为空。评审只连留痕服务，可读同主体同酒店同环境快照 |

WorkBuddy 可先在单独会话按下列步骤演练。桌面端已验证原生 HTTP 请求头和分身份调用。客户端接收顺序及 dsh 真实框架接入待验。dsh 可复用 [Decision](decision_service/client.py) 自动注入 ID。

1. 用 create_decision 固定范围、事件、模式、截止点与版本。未取得有效 ID 就停止。工具参数及示例见 [类型](decision_service/contracts.py) 和 [演练](decision_service/client.py)。
2. 每次业务查询带同一 decision_id。只引用已确认的 call_id，JSON Pointer 相对 visible，例如 /total_rooms。record_judgment 声明用途、支持或反对关系及规则。留存对账用 reconciliation，空值用 missing。
3. 依次 record_candidate 登记 baseline 和 alternative，使用判断返回的 evidence_id。检查净贡献、保本间夜、库存与政策。submit_decision 封存后用 get_decision 查 result.rendered 原文，list_decisions 分页检索。无证据时不填选定价。
4. MCP 写入用 payload 包装，除创建外另传 decision_id。HTTP 使用平铺 JSON，支持 Idempotency-Key。重试同键同内容。原任务关闭后补数用 prior_decision_id 新建，重评用 parent_decision_id。

## HTTP 与回放

重评和过程回放使用服务生成的 `replay_receipt` 核对编号。`replay_input` 返回本次映射，`submit_decision` 按调用顺序返回全部映射，评审回读见 `get_decision` 的 `summary.replay_receipt`。该字段由已有记录生成，旧档案也可直接查看，不写入封存正文或冻结清单。

| 编号 | 含义 |
|---|---|
| `parent_decision_id` | 父档号，指向原决策 |
| `decision_id` | 子档号，标识这次重评或回放 |
| `call_id` | 子档内本次读取的调用号，判断引用使用该号 |
| `original_call_id` | 对应的原取证调用号。多条读取可以回指同一次原取证，回答时逐条保留 |

所有路径以 /v1 开头，均需鉴权。POST /decisions 建档，GET /decisions 和 GET /decisions/{id} 检索。评审可加 ?detail=true。POST /decisions/{id}/{judgments|candidates|result|failed|cancelled} 记录过程或结束任务，中止传空对象。PUT /internal/calls/{call_id}/{begin|finish} 仅供查询服务。调用超时 60 秒，后台每 10 秒回收，封存会主动检查。

POST /decisions/{id}/replay 传 request_id，重评另传 metric、purpose、slot（默认 primary）及可选 capture_slot。过程回放另传 tool、arguments，按原登记顺序匹配。缺失、歧义或摘要损坏均停止对应读取。封存后由评审 GET /compare/{parent}/{id} 比较输入、版本和结果。未记录客户端接收顺序时保持未知。

## 验收

```sh
cd decision-service
../semantic-mcp/.venv/bin/python -m pytest -q
DECISION_TEST_BUSINESS=1 ../semantic-mcp/.venv/bin/python -m pytest -q
```

第二条需要本机只读经营库配置。默认测试不访问经营库。[归档反例](tests/test_archive.py) 覆盖 A01–A10，含内存副本 97→98、快照损坏、用途与时点、净贡献、并发封存、超时、越权和换版。旧建议版本冲突用模拟当前版本验证，补齐执行价与实际可售仅用合成数据。[双 MCP 测试](tests/test_transport.py) 覆盖鉴权、在线取证、离线重评、实库暂缓及确认失败。实盘执行价、实际可售、可比竞对和首次可见版本仍需数据方补齐。经理反馈、渠道执行、经营结果只预留关联位置，均不推断。

## decision-fields-2 的暂缓与拒绝审计

升级前在 decision-db 目录运行 `../semantic-mcp/.venv/bin/python migrate.py`。有成功取证时，先 record_judgment 后 submit_decision。遇 judgment_required 补判断。遇 purpose_rejected 按 detail.index（从 0 开始）和 detail.expected 修正引用，原请求键可重试。全部调用失败时由 checks.blocker 说明阻塞原因。

get_decision 的 rejected_writes 单列最近 100 次同范围拒绝，不进入冻结摘要。服务在业务回滚后用独立事务记录操作、请求键摘要、引用路径、请求用途、时间与错误码，不保存请求正文。协议层拦截且未进入服务的请求不在此范围。旧档案只读回放，不追补历史拒绝。

## 合并后核对档案与离线回放（2026-12-18）

本体 0.9.4 的 PostgreSQL 双授权连接实测公布 18 个工具。经营实际、月度概览、去年同期、挂牌价、策略仪表盘、收益时刻、流量、定价经营结果、团队订单这九项只允许普通对账。请求带决策 ID 返回 `ordinary_only`。日期或范围覆盖同主体、同店未关闭的实盘任务时，普通问数被拦截，不能通过省略 ID 取证。查历史策略和定价结果时明确传入 `anchor_date`。保本计算只说明房费收入增幅，不能据此认定净贡献。

集中模式走调用登记和确认，独立 PostgreSQL 审计与本地 SQLite 不重复写。普通问数通过 `list_query_logs` 查摘要，决策通过 `get_decision` 查档。

- `summary.timeline` 按登记序号排列，列出调用号、原调用号、失败原因、耗时、可用范围及引用数量。字段用途见 `field_purposes`。对账字段和缺项均不能充当可执行定价证据。
- `by_tool` 的 `measured_ms` 只合计有测量值的工具执行时间。任务从创建到关闭的时长见 `task_elapsed_ms`，未关闭为 null。客户端接收顺序未经记录，保持未知。
- `visible_hash` 校验完整可见响应。读取时计算的 `business_hash` 保留可见值、字段元数据、源行、版本、档位和质量标记，仅剔除各层 retrieved_at。只比较同范围、同口径的成功调用，不据此推断被屏蔽字段是否修订。原始摘要和历史表结构不变。
- 同一个决策内，Python 客户端可用 `decision.frozen_metric("hotel_otb", call_id=bundle["call_id"], hotel_id=35, stay_date="2026-12-12", observation=slot)` 引用刚取得的 `query_stay_evidence` 小时档。保留原路径、用途及调用号。更换日期、版本、观测类型或发起下一次查询后不能复用。要刷新时明确调用 query。缺项按 field_status 的 reason、retryable、next_action 跟进。
- 新档案的 `result.body.submitted_gaps` 保存提交的缺口。`gaps` 在当前产品和截止点内按已知别名合并，保留主责、协作人、来源和影响。未知名称按原文区分。wait 表示暂缓，hold 需要真实的候选比较和维持依据。

### 用独立 MCP 会话复验

1. 从同一环境的原档记录范围、截止点、版本和父 ID。仅给离线会话配置 8768 的对应身份，禁用经营查询。create_decision 使用新请求键、原范围、原截止点与 parent_decision_id。
2. 模式 reevaluate 下调用 replay_input，传子任务 decision_id 和 payload，例如 `{"request_id":"read-1","metric":"hotel_otb","purpose":"reconciliation","slot":"primary"}`。slot 使用原判断的引用槽位，自动引用往往使用指标 ID。只引用返回的 evidence_refs。缺失、歧义、版本不支持或损坏时停止。对账样本用 report 封存。
3. 另开 trace 会话建子任务。对每次原调用顺序提交 replay_input，payload 含独立 request_id、tool、arguments。响应给出 call_seq 和 original_call_id。错误请求不会推进序号。提交 report 后查看 trace.missing_call_seqs。complete 只表示原调用序列已匹配，另查拒绝记录。
4. 用 review 身份执行 compare_decisions，传 parent_decision_id 和已封存子任务的 decision_id。核对 changed_versions、unknown、rules、inputs_removed、inputs_added、replay_rejections 和 comparison。输入为空时 same_inputs 为 null。评审连接只公布比较、档案读取和两项列表。禁止将评审凭据提供给重评会话。
5. 可读版本组合包括 0.9.6、0.9.5、0.9.4 和 0.9.0 的 decision-fields-2，以及 0.8.0 的 decision-fields-1，响应版本均为 1。沿用原证据用途。服务端只接受当前版本的新取证。

本机复验用 `../semantic-mcp/.venv/bin/python -m pytest -q tests/test_transport.py::test_mcp_offline_only tests/test_archive.py tests/test_workbuddy.py`。只启动临时决策库及回放所需的本机服务，97→98 是模拟修订。

### WorkBuddy 5.13.2 原生 HTTP 离线验收

日常验收使用线上留痕库的封存档案，禁用经营查询。下方工具只切换客户端连接，不负责复制数据、启动服务或切库。重评和过程回放会在 8768 当前连接的留痕库分别写入子档。只读核查请用查看或评审身份。

1. 用已有 revmoment-decision 在新任务调用 get_decision 普通视图。记录父 ID、范围、截止、版本与冻结项。分别读取 summary.judgment_count 和 rejected_write_count。rejected_writes 只列最近 100 条，截断见 summary.rejected_writes_truncated。
2. 完全退出 WorkBuddy。在 decision-service 目录运行 `../semantic-mcp/.venv/bin/python workbuddy_offline.py reevaluate --hotel-id 35`，将 35 换为当前酒店。工具核对本店日常双连接的地址与身份，预检 tools/list，临时仅登记 revmoment-reevaluate。原配置备份在 .local/workbuddy-offline.bak。由操作员保管凭据，勿将配置传给模型。
3. 启动 WorkBuddy。首次使用时在「专家·技能·连接器 → 连接器 → 自定义连接器」核对服务并确认信任，完全退出后重新启动。新建任务，只使用指定原生连接器。必须看到实际 tools/call 及服务回执，仅探测成功或 tools/list 不算通过。若提示 tool catalog unavailable，核对所选身份、信任状态和服务，完全退出重开后新建任务。
4. 封存并记下子 ID。完全退出 WorkBuddy，在切换终端按回车恢复。依次换用 `trace`、`review` 重复步骤 2–4。若进程异常中止或配置被并发改写，保留备份，先对照并恢复原有条目后再运行，禁止覆盖其他修改。
5. 比较时按 scope.modes 和 reported_gap_counts 核对报告范围。same_inputs 只比较被判断引用的证据，trace.complete 单独表示调用匹配情况。缺口减少不代表数据已经补齐。结束后确认原配置恢复并重新启动日常客户端。
