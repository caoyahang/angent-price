# RevMoment 酒店收益本体与只读 MCP

收益经理可以用在手和竞对查询回答“指定抵达日在某一小时档有多少线上和全店在手房？”和“决策时点有哪些可比竞对报价，锚价是多少？”。同仓的 `revmoment-ontology` 包拥有业务定义、数据读取、计算和证据。独立安装的应用可直接调用 Python 函数。`revmoment-semantic-mcp` 在服务进程内调用这些函数，向 Agent 提供只读工具、样本标识及调用记录。

| 开发任务 | 入口 |
| --- | --- |
| 修改业务概念、指标口径、源表登记与质量标志 | [本体定义](packages/revmoment-ontology/src/revmoment_ontology/definitions/) |
| 修改在手取数与证据 | [在手查询](packages/revmoment-ontology/src/revmoment_ontology/otb.py) · [小时档读取](packages/revmoment-ontology/src/revmoment_ontology/otb_source.py) |
| 修改竞对报价的可比性、币种与历史时点规则 | [报价查询](packages/revmoment-ontology/src/revmoment_ontology/quotes.py) · [报价读取](packages/revmoment-ontology/src/revmoment_ontology/quote_source.py) |
| 修改 MCP 工具、传输或审计 | [MCP 服务](src/semantic_mcp/server.py) · [协议返回](src/semantic_mcp/responses.py) · [调用记录](src/semantic_mcp/audit.py) |

以下命令均在 `semantic-mcp/` 目录下运行。

## 在 Python 应用中调用

在应用自己的 Python 3.12+ 环境执行 `uv pip install ./packages/revmoment-ontology`。包中包含业务定义与查询 SQL。调用方提供连接业务数据源的 SQLAlchemy Engine。

在本仓库运行 `uv sync --locked` 后，可用以下示例核对两个直接查询。示例的 `load_sample_engine` 仅用于从仓库的测试数据创建内存连接。

```python
from revmoment_ontology import (
    CaptureSlotObservation, load_ontology, query_comparable_quotes, query_otb,
)
from semantic_mcp.samples import load_sample_engine

ontology = load_ontology()
engine = load_sample_engine()
stay = {"hotel_id": 35, "stay_date": "2026-12-12"}

otb = query_otb(
    ontology, engine, **stay,
    observation=CaptureSlotObservation(capture_date="2026-12-03", capture_hour=8),
)
print(otb.online_rooms, otb.total_rooms, otb.visibility)

quotes = query_comparable_quotes(
    ontology, engine, **stay, product_id="P35-STD",
    as_of="2026-12-05T11:20:00+08:00", tier="high",
)
print(quotes.anchor.amount, quotes.anchor.currency)
```

在手样本输出 38 间线上、90 间全店，历史可见性为 `historical_visibility_unverified`。报价样本在该时点的高阶最低可比价为 1,150 CNY。两项查询均返回含本体版本的 Pydantic 结果，可用 `model_dump(mode="json")` 导出。

## 通过 MCP 查询

```sh
uv run semantic-mcp --sample
```

使用 Streamable HTTP 连接 `http://127.0.0.1:8765/mcp`。客户端通过 `tools/list` 获取当前连接支持的工具。以下是两次 `tools/call` 的参数。

```json
{"name":"query_otb","arguments":{"hotel_id":35,"stay_date":"2026-12-12","observation":{"kind":"capture_slot","capture_date":"2026-12-03","capture_hour":8}}}
```

```json
{"name":"query_comparable_quotes","arguments":{"hotel_id":35,"stay_date":"2026-12-12","product_id":"P35-STD","as_of":"2026-12-05T11:20:00+08:00","tier":"high"}}
```

- **在手**。指定 `capture_slot` 读取库内留存的对应档，`{"kind":"latest"}` 读取最近留存档。线上房量来自当前门店树映射的市场明细，全店房量来自同档全店汇总行，两项各自返回源行和缺项原因。用 `{"kind":"as_of","as_of":"2026-12-03T12:00:00+08:00"}` 查询决策时可见值时，当前数据源缺少整批首次可见时间和修订历史，两项房量均为空。源行创建、更新时间仅作追溯。
- **竞对报价**。指定本店产品、抵达日、带时区的决策截止点和竞对层级。每个竞对产品选当时已经抓取且已经可见的最后一条报价，再核对产品条件、可订状态与币种。高阶取最低、低阶取最高。目标币种为 CNY。异币报价在 `excluded` 中保留原币金额和源行，缺少合格报价时 `anchor` 为空。SQLite 样本具备报价映射，PostgreSQL 的报价及可见时间映射仍待核对，实库 MCP 工具清单据此省略该查询。
- **其他入口**。`describe` 查定义，资源 `ontology://overview` 给出本体概览。`get_entity` 查酒店或旧决策，`configured_room_count` 查当前配置房量。PostgreSQL 还可查定价决策与定价经营结果（`query_pricing_decision`，OTA 价格+线上散客进单数）、团队订单（`query_team_orders`）、BAR 价与竞对价格变化，收益时刻低价多收口径（`describe` 查 低价多收 / `low_price_gain`）。

实库联调使用 `uv run semantic-mcp --local-config .screct`，其中 `.screct` 为本地已有只读连接配置所在目录。PostgreSQL 连接默认使用 TLS、只读事务与查询超时。此模式将成功调用存入该目录的 `semantic-mcp-calls.sqlite3`。运行条件集成测试时使用 `SEMANTIC_TEST_LOCAL_CONFIG=.screct uv run pytest tests/test_postgresql.py`。

## 样本验收

```sh
uv run semantic-mcp --sample --check 2026-12-12 --hotel 35 --slot 2026-12-03T08
uv run pytest tests/test_pricing_evidence_acceptance.py
uv run pytest
```

第一条命令打印指定小时档的 MCP 结构化结果。第二条命令让本体直查和 Streamable HTTP MCP 分别对照同一组预期，覆盖以下两类证据。[双入口验收用例](tests/test_pricing_evidence_acceptance.py)

| 核对项 | 样本预期 |
| --- | --- |
| 北京泛太平洋酒店，12 月 12 日抵达的冻结在手 | 12 月 3 日 08 时、12 月 5 日 20 时、21 时三个留存档依次为线上/全店 38/90、38/99、38/97。核对每档的三个源行 ID。按历史截止点查询时两项均为空，并说明首次可见时间待核。 |
| 竞对报价，12 月 12 日抵达的合成反例 | q6 于 10:50 抓取、11:20 首次可见。截止 11:19:59，锚价为 1,260 CNY，11:20 为 1,150 CNY。将 q6 改为 150 USD 后，11:30 的比较排除该原币报价。另一产品已不可订，锚价为空。 |

## 净进单与 WorkBuddy 试问

Python 可直接调用 `revmoment_ontology.query_net_pickup`，MCP 使用同名工具。传入酒店、抵达日和两个 `capture_slot`，省略 `market` 取全店汇总，传 `WHO` 取该源市场。两档须按时间递增。结果返回两端证据及净差，单位为间。

可用 `uv run semantic-mcp --sample --quote-counterexample` 启动 150 USD 报价反例。默认样本仍使用人民币 q6。[经理试问](../docs/WorkBuddy经理试问.md)


`calculate_case_metric` 仅由样本服务公布，参数如 `{"case_id":"BC-21"}`。冻结输入位于 [案例输入](tests/fixtures/workbook/case_metrics.json)。[双入口用例](tests/test_pricing_evidence_acceptance.py)按独立预期验证两个入口的数值、源行、公式及缺项。生产接入待补的数据字段见[生产定价证据验收](../docs/生产定价证据验收.md)。

PostgreSQL 按请求酒店调用 `query_stay_evidence`，返回指定留存档的三市场在手，以及同日预测、散客 Pace、房型账面、挂牌和当前限价。[生产验收](../docs/生产定价证据验收.md)

## 经营、挂牌价、策略、收益时刻与流量

PostgreSQL 业务库按指标 `routes` 另行公布以下只读工具，样本服务不公布：

- `query_operating_actuals` / `query_monthly_overview` / `query_last_year_same_period`：静态经营实际取 `public.static_data` 全店汇总，返回售出房量、入住率、ADR、RevPAR 以及客房/餐饮/总收入（空字段保留缺项）；月度概览按页面口径汇总当月实际、预算、预测、混合在手、上月与去年同月；去年同期按 `historical_date_matching` 对齐（缺失时回退 ISO 同周同星期）。
- `query_posted_prices`：本店挂牌价按 `hotel_basic_config.execution_price_source`（缺省 ctrip）选择来源，携程走 `etl.pricing` 最新采集、其他平台走 `platform_price` 最新批次；竞对挂牌价按页面口径关联有效竞对关系、取最近采集日并按竞对求平均，返回高阶/低阶分层及来源说明；同时返回竞对价格变化（无阈值原始两批变化）与竞对价格变动告警（按 HRMS 阈值口径实时计算，涨价 high / 降价 lower）。
- `query_strategy_dashboard`：返回细分市场组（线上散客/线下散客/团队/其他）在手、满房容量、相似日样本统计、模型与实证预测（全店总量与细分市场之和分别返回，并给出 `segment_sum_rooms`、`total_minus_segment_sum` 与一致性标记）、满房任务和满房概率完整推导（模型/实证/旧版参考及选中原因）。v1 未含节假日常温分层与日型加权，已在 `assumptions` 中注明。
- `query_revenue_moments`：返回收益时刻全链路（信号→打标→日归因台账→结算）数据、按抵达日汇总、竞对价格变动告警和生命周期说明；结算价值按满房溢价 `full_house_value` 与低价多收 `low_price_gain_value` 分列。低价多收公式为（当日线上散客进单量−基准散客售房数）×线上散客平均房价。
- `query_traffic`：返回 `platform_traffic` 文本原值解析（数值/百分比/排名文本）与维度清单，缺采集返回 `no_traffic_data`。

指标 ID 与概念（细分市场组、线下散客、收益时刻、满房概率等）见 `list_ontology` 与 `describe`。新增质量标志与来源已登记在 `definitions/sources.yaml`、`quality_flags.yaml`。

## 本体 0.9.6 与服务 0.5.0

服务器接入集中留痕时，按[服务器部署与联调](../docs/定价Agent服务器部署.md)先启留痕服务，再用同店的 `--local-config`、`--decision-profile`、`--ordinary-profile` 和显式 `SEMANTIC_PORT` 重启语义服务。

源代码运行的 query_stay_evidence 在普通对账中增加 source_checks。新增全店 RPA 批次、分平台本店与竞对行数、当前下发配置、同抵达日跨日回执来源。可追溯 OTA 快照、候选建议、审核与发布审计、观测前最近挂牌、库存来源和同批携程 ETL 核对。详见[来源核对](../docs/开发与验收.md)。实盘和盲测不返回这些对账值。pricing_refs 是 evidence_refs 的三项子集，字段用途与可见性检查不变。

WorkBuddy 请使用 --decision-profile 和 --ordinary-profile 两套真实授权，8765 统一接收普通问数和携带 ID 的决策取证。8768 提供决策与日志检索。以下为可选的 [集中留痕模式](../decision-service/README.md)。业务库仍只读。专用连接使用 --decision-profile，查询前登记并验证授权，完成后按摘要核实模型可见响应。独立本体包 decision_policy.py 管理字段用途、可见性、依赖、源行与合成输入。未配置该参数时沿用原有工具和日志。

[首版验收、实库限制及复验参数](../docs/本体语义MCP首版验收.md) · [指标查询与路由](packages/revmoment-ontology/src/revmoment_ontology/catalog.py)

1. 先用 tools/list 核对可用工具。调用 list_ontology，kind 可选 metric、entity、relation、concept、influence、source。指标 routes 指明当前后端提供的查询或样本入口，空列表表示当前不可直接计算。
2. 用 describe 查看直接输入、递归 dependencies、来源和关系。查询实库留存档时，按目录指引调用 get_metric。该工具按需读取相关证据，不获取无关的挂牌或价格指令。
3. 用 query_stay_evidence 查综合证据，包含当前配置、日级留存和小时快照。各节 usage 为 reconciliation_only，不能推断当时可见。原币、锚价、执行价、实际可售和目标缺失时保留空值。
4. sources.yaml 的 defaults.market_roots 设置平台节点。若门店节点不同，在顶层 hotel_market_roots 按酒店 ID 登记完整的 online、offline、group 三项。末级市场代码从该店启用树读取。分组重叠时散客 Pace 留空。

在服务目录运行 `uv build --wheel --all-packages`。部署时安装 dist 下的两个同版本 wheel，使用 `semantic-mcp --local-config .screct` 启动。样本依赖仓库 tests/fixtures，使用源码目录运行。客户端连接本机默认地址 http://127.0.0.1:8765/mcp。

携带 decision_id 查询时，decision-fields-2 逐字段核验来源、首见、版本、依赖和产品。直接复用查询返回的 evidence_refs，缺项用 purpose=missing、role=exclude，不填零。 /value 仅供旧客户端在全部缺项时兼容使用。
