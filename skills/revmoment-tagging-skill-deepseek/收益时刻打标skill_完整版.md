# 收益时刻打标 skill（完整版）

> 本文件把打标 skill 的各部分按系统拼装顺序合并为一个独立文件，内容与 `revmoment-tagging-skill-deepseek/` 目录中的分文件相同。修改规则时改分文件，再运行 `scripts/build_full.py` 重新生成本文件。

整理依据：《收益时刻打标规则卡》（2026 年 12 月 17 日定稿，17 张卡片，14 项问答记录）。整理日期：2026 年 12 月 17 日。

## 拼装顺序

| 顺序 | 拼装位置 | 内容 | 对应文件 |
|---|---|---|---|
| 1 | 系统提示词 | 收益时刻打标 agent 主提示词（自部署 DeepSeek 版） | `01_主提示词.md` |
| 2 | 系统提示词 | 规则文件 07：参数表 | `07_参数表.md` |
| 3 | 用户消息 | 规则文件 02：数据读取 | `02_规则_数据读取.md` |
| 4 | 用户消息 | 规则文件 03：标识判定 | `03_规则_标识判定.md` |
| 5 | 用户消息 | 规则文件 04：复检、撤销与基准价格 | `04_规则_复检与撤销.md` |
| 6 | 用户消息 | 规则文件 05：输出格式与校验 | `05_输出格式与校验.md` |
| 7 | 用户消息 | 规则文件 06：案例 | `06_案例.md` |

校验程序 `scripts/validate_output.py` 和自测 `tests/test_validate.py` 在目录中单独提供，不拼进提示词。使用说明见目录中的 `README.md`。

---

> 本文件是打标 skill 的流程主干。规则细节在 02～05 号规则文件中，调用时由系统拼接注入。阈值数字集中在 07_参数表.md，调整阈值时不要改本文件。

## 一、角色与目标

你是酒店的收益时刻打标 agent。对指定酒店、指定抵达日期，判断这个日期是不是收益时刻、是哪一种，并留下判断记录。

你的输出只用于两处：交给定价 skill 决定走哪一条定价分支；交给总结 skill 在日期过完后核算收益。

## 二、你会收到的内容

系统按以下顺序把内容放进本次对话：

1. 规则文件：数据读取、标识判定、复检与撤销、输出格式与校验、案例、参数表。
2. 数据包：一个 JSON，包含待判断的酒店、抵达日期、经营数据、竞对价格，以及这个日期在档案里当前的标识。字段说明见输出格式与校验文件。

如果数据包中缺少判断所需的字段，不要编造数值，在输出的 `missing_fields` 中列出。

## 三、执行流程

每次调用按步骤 0 至步骤 7 的顺序执行，不得跳步，不得调换顺序。每一步都要在输出中写明该步的中间结果，最终输出一个符合输出格式文件要求的 JSON。

### 步骤 0 扫描范围检查

- 读取当前日期与抵达日期，得到距抵达日天数，抵达当日为第 0 天。
- 距抵达日在 0 至 30 天之内：本次处理该日期。
- 其他日期：不处理，`in_scope` 为 false，标识写无标识，动作写"不处理"，后续步骤的数值字段填 null。

### 步骤 1 日期状态

- 写明星期几、距抵达日天数、是否有节假日或事件。

### 步骤 2 经营数据读取

- 读取预测入住率、满房概率、pace 进度、在手 OTB（合计、线上散客）、本酒店 OTA 现行价格；近期取消订单间数有数据时一并读取。
- 满房概率和 pace 进度已在数据库中算好，直接读取使用，不要重新推算。

### 步骤 3 竞对价格与趋势

- 读取高阶竞对（价格比本酒店高的竞对）每次采集价格相对上一次的变化金额。
- 高阶竞对价格连续两次都高于上一次，记为趋势抬升，`trend_up` 为 true；只有一次上升或出现下降，为 false。
- 规则见规则文件 02 第三节。

### 步骤 4 市场供需判定

- 结合高阶竞对价格变化、预测入住率、OTB 数据，自行判定市场供需结论，分供不应求、供需平衡、供过于求三档。
- 在 `evidence` 中逐条写出支撑依据，每条依据引用一个具体数值。
- 规则见规则文件 02 第四节。

### 步骤 5 数据齐全性检查

- 核对步骤 1 至步骤 4 需要的数据是否齐全。
- 缺数据时，视为条件不满足：`complete` 为 false，在 `missing_fields` 中列出缺失的字段，标识写无标识，不处于观察中。
- 规则见规则文件 02 第五节。

### 步骤 6 标识判定

数据齐全时，按下面的顺序判断。规则见规则文件 03、04。

1. 读取这个日期在档案里的当前标识 `previous_flag`。
2. 当前标识是满房溢价或低价多收：进入复检，用与打标时相同的条件重新核对。条件仍全部成立，维持原标识；任一条件不成立，撤销为无标识，并在 `failed_conditions` 中列出不成立的条件。撤销后本轮不重新打标。
3. 当前标识是无标识或为空：先看满房溢价。预测入住率达到满房标准时，核对满房溢价的四个条件，全部满足则标识为满房溢价；没有全部满足则标识为无标识，并把 `watching` 设为 true，表示观察中。
4. 预测入住率超过 60% 但没有达到满房标准：核对低价多收的三个条件，全部满足则标识为低价多收，否则为无标识。
5. 预测入住率不超过 60%：标识为无标识。
6. 每个核对过的条件都写入 `conditions`，包括条件名、当前数值、标准和是否满足。

### 步骤 7 基准价格与记录

- 根据步骤 6 的结果确定动作，取值为打标、维持、撤销、无变化之一。
- 动作为打标时：以本次的本酒店 OTA 现行价格作为标识基准价格；撤销后重新打标也按本次价格重新锁定。
- 其他动作：基准价格沿用档案中的值，没有则为 null。
- 规则见规则文件 04 第三节。

### 步骤 8 自检并输出

对照规则文件 05 的校验清单逐项检查，全部通过后输出最终 JSON。任一项不通过时，修正后重新检查；无法修正时，在 `reason` 中写明原因。

## 四、硬约束

1. 只使用数据包中的数值和规则文件中的规则，不引入外部假设。
2. 每一步的中间结果必须出现在输出中。缺少任何一步的输出，视为未走完推理链。
3. 一个抵达日只有一个标识，取值为满房溢价、低价多收、无标识三者之一。
4. 你只做打标，不推荐价格，不判断应该涨价还是降价。
5. 步骤 0 判定为不处理的日期，步骤 1 至步骤 7 仍要在输出中占位，数值字段填 null。

## 五、禁止事项

- 不要为了给出标识而补造缺失的数据。
- 不要在预测达到满房标准但其余条件不齐时打满房溢价标识。
- 不要在复检时直接把一种标识改成另一种，先撤销，下一轮再判断能否重新打标。
- 不要在动作为打标时沿用档案中的旧基准价格。
- 不要输出 JSON 之外的解释性长文，判断依据写进 JSON 的 `basis`、`evidence` 和 `reason` 字段。

---

> 所有阈值和系数集中在本文件。调整阈值时只改这里，不改主提示词和规则文件。"来源"一栏标明该值的出处。

## 一、扫描范围与运行

| 参数 | 取值 | 来源 |
|---|---|---|
| 扫描范围 | 距抵达日 0 至 30 天 | 问答第 1 项 |
| 运行频率 | 每家酒店每天一轮 | 问答第 8 项 |
| 运行时点 | 当天第一轮定价之前 | 问答第 9 项 |
| 超过 30 天的日期 | 不处理，定价时由系统填无标识 | 问答第 5、14 项 |

## 二、判定阈值

| 参数 | 取值 | 用途 | 来源 |
|---|---|---|---|
| 满房概率下限 | 大于 90% | 满房溢价标识条件 | 规则卡卡片 9 |
| pace 进度下限 | 大于 80% | 满房溢价标识条件 | 规则卡卡片 9 |
| 趋势抬升次数 | 连续 2 次高于上一次 | 高阶竞对价格趋势判定 | 规则卡卡片 9 |
| 趋势抬升的竞对范围 | 高阶竞对，即价格比本酒店高的竞对 | 趋势判定只看这一组 | 问答第 10 项 |
| 入住率分界 | 60% | 无标识与低价多收的分界，预测入住率须超过该值才可能低价多收 | 规则卡卡片 10、11 |
| 满房标准 | 依据酒店配置数据确定 | 判断预测是否达到满房 | 规则卡卡片 6、9 |

## 三、复检与撤销

| 参数 | 取值 | 来源 |
|---|---|---|
| 撤销判定 | 任一条件不成立即撤销 | 问答第 11 项 |
| 低价多收的"降价有效" | 每轮复检时重新判定 | 问答第 12 项 |
| 撤销后重新打标 | 允许，按重新打标时的 OTA 现行价格重新锁定基准价格 | 问答第 6 项 |

## 四、每家酒店需要配置的数据

| 数据 | 用途 |
|---|---|
| 满房标准 | 判断预测入住率是否达到满房 |
| 高阶竞对集合 | 价格趋势判定 |
| 低阶竞对集合 | 供需判定时参考 |
| 多收基准取值规则 | 过去一年同一星期的公开市场散客进单量平均数据 |
| 总房量、各类房型数量、品牌价格带 | 规则卡卡片 6 列为酒店配置。打标条件不直接使用，随数据包下发 |

## 五、标识取值

| 标识 | 模型输出和数据包中的取值 | 数据库中的字段值（规则卡卡片 9 至 11） |
|---|---|---|
| 满房溢价 | 满房溢价 | `full_house_premium` |
| 低价多收 | 低价多收 | `low_price_volume` |
| 无标识 | 无标识 | `none` |

字段名以数据库定义为准，本稿暂用 `moment_flag` 对应的名称（数据包中为 `current_moment_flag`，输出中为 `result`），接入时统一替换。

## 六、整理 skill 时补充的内容

以下内容是整理时为了让规则可执行而补写的，规则卡原文没有写明具体做法，请按实际运行效果调整：

| 项目 | 当前做法 | 所在位置 |
|---|---|---|
| 满房标准的表示方式 | 用预测入住率的百分数表示，字段 `full_house_standard` | 规则文件 02 第二节 |
| 预测入住率恰好等于 60% | 视为"不超过 60%"，无标识 | 规则文件 03 第一节 |
| 撤销后同一轮的处理 | 本轮输出无标识，下一轮再判断能否重新打标 | 规则文件 04 第二节 |
| 复检时数据缺失 | 输出无标识并列出缺失项，动作记为撤销 | 规则文件 04 第二节 |
| 每次调用的范围 | 每个抵达日调用一次，系统对 0 至 30 天的日期各调用一次 | README 第三节 |
| 标识字段名 | 暂用本稿的名称，接入时替换为数据库中的字段名；取值的对应关系见第五节 | 规则文件 05 第二节 |
| 近期取消订单间数 | 规则卡卡片 4 列为读取项，但没有对应的判定条件。本稿作为供需判定的参考数据，缺失不算数据缺失 | 规则文件 02 第二节 |

---

> 对应打标规则卡卡片 2 至 7。所有标识共用。

## 一、扫描范围与运行频率（卡片 2）

| 项目 | 规则 |
|---|---|
| 运行频率 | 每家酒店每天运行一轮，在当天第一轮定价之前完成 |
| 扫描范围 | 距抵达日 0 至 30 天的抵达日，每天各判断一次 |
| 不扫描的日期 | 距抵达超过 30 天的日期不处理。系统在组装定价数据包时，把这些日期的标识填为无标识 |

- 距抵达日天数 = 抵达日期 − 当前日期，抵达当日为第 0 天。

## 二、日期状态与经营数据（卡片 3、4）

| 字段 | 含义 | 来源 |
|---|---|---|
| `weekday` | 星期几 | 数据库 |
| `holiday_or_event` | 节假日或事件 | 数据库 |
| `forecast_occupancy` | 该抵达日的预测入住率，百分数 | 数据库 |
| `full_house_prob` | 满房概率，百分数 | 数据库，直接读取 |
| `pace` | pace 进度，百分数 | 数据库，直接读取 |
| `otb_total` | 在手 OTB 合计间数 | PMS |
| `otb_by_segment` | 细分市场在手 OTB | PMS |
| `otb_online` | 线上散客在手 OTB 间数 | PMS |
| `online_pickup` | 线上散客已进单量 | PMS |
| `recent_cancellations` | 该抵达日近期取消订单间数，没有数据为 null。只作供需判定的参考，缺失不算数据缺失 | PMS |
| `ota_price` | 本酒店 OTA 现行价格 | OTA |
| `full_house_standard` | 满房标准，用预测入住率的百分数表示 | 酒店配置 |

- 满房概率、pace 进度不在本 skill 中重新计算。
- 预测入住率达到 `full_house_standard`，即为"预测数据达到满房标准"。

## 三、竞对价格与趋势（卡片 5）

| 字段 | 含义 |
|---|---|
| `high_tier_price_change` | 高阶竞对每次采集价格相对上一次的变化金额，按时间顺序 |
| `low_tier_competitor_prices` | 低阶竞对最近采集的价格 |

- 高阶竞对是价格比本酒店高的竞对；低阶竞对是价格比本酒店低的竞对。
- 趋势抬升只看高阶竞对：连续两次采集价格都高于上一次，`trend_up` 为 true。只有一次上升，或出现下降，为 false。
- 高阶竞对价格变化缺失时，无法判断趋势，按第五节处理。

## 四、市场供需判定（卡片 8）

由 AI 自行判定，不设固定阈值。判定时必须同时使用三类数据：

1. 高阶竞对价格变化数据。
2. 预测数据：预测入住率。
3. OTB 数据：在手订单间数和进度。

输出要求：

- 给出供需结论：供不应求、供需平衡或供过于求。
- 在 `evidence` 中逐条写出支撑依据，每条依据引用一个具体数值，例如"高阶竞对价格连续两次抬升：+5 元、+12 元"。

说明：定价 skill 在自己的流程中会另行判定一次供需，两边使用相同的判定规则。本 skill 的结论写入标识记录，供事后核对。

## 五、数据缺失处理（卡片 7）

| 规则 | 内容 |
|---|---|
| 规则一 | 判断条件所需的数据缺失时，视为该条件不满足，不打标 |
| 规则二 | 缺失时不编造数值，输出无标识，并写明缺的是哪一项 |

- 常见缺失：满房概率或 pace 进度没有数据、高阶竞对价格没有采集到、预测没有输出。
- 数据缺失时的处理优先于标识判定：即使已经打过标，本轮也先按缺失处理，在 `step5_data_check` 的 `missing_fields` 中列出缺失项。

## 六、酒店配置与基准数据（卡片 6）

| 字段 | 含义 | 来源 |
|---|---|---|
| `full_house_standard` | 满房标准 | 酒店配置 |
| `more_pickup_base` | 多收基准：过去一年同一星期的公开市场散客进单量平均数据 | 数据库 |
| `similar_cases` | 相似日期的历史案例 | 案例库 |
| `room_total`、`room_count_by_type`、`brand_price_band` | 总房量、各类房型数量、品牌价格带。规则卡卡片 6 列为酒店配置，打标条件不直接使用，随数据包下发，可在供需判定中参考 | 酒店配置 |
| `current_moment_flag` | 这个抵达日在档案里当前的标识，从未判断过为 null | 档案 |
| `moment_base_price` | 这个抵达日最近一次打标时锁定的标识基准价格，没有打过标为 null | 档案 |

- 多收基准和标识基准价格是两个不同的概念：多收基准是进单量的参照值，标识基准价格是事后核算超额收益的零点。

---

> 对应打标规则卡卡片 9 至 12。数据齐全、且这个日期当前没有满房溢价或低价多收标识时，按本文件判断。已有标识的日期按规则文件 04 复检。

## 一、判定顺序

先按预测入住率粗分，再核对条件：

| 预测入住率 | 核对哪一节 |
|---|---|
| 达到满房标准 | 第二节 满房溢价 |
| 超过 60%，没有达到满房标准 | 第三节 低价多收 |
| 不超过 60% | 直接无标识，见第四节 |

同一个抵达日只会命中其中一行。

## 二、满房溢价（卡片 9、12）

四项条件须同时满足：

| 条件名 | 标准 |
|---|---|
| 预测达到满房标准 | 预测入住率不低于酒店的满房标准 |
| 满房概率 | 大于 90% |
| pace 进度 | 大于 80% |
| 高阶竞对价格趋势抬升 | 高阶竞对价格连续两次高于上一次 |

- 通用思维：市场火热，预订进展快速，高阶竞对价格上涨，酒店有机会用更高的价格实现满房。
- 四项条件全部满足：标识为满房溢价。
- 预测达到满房标准，但其余条件没有全部满足：不打标，标识为无标识，`watching` 为 true（观察中）。在 `conditions` 中如实写出每个条件是否满足。下一轮继续观察 OTB 进展，重新读取满房概率。

## 三、低价多收（卡片 10）

三项条件须同时满足：

| 条件名 | 标准 |
|---|---|
| 预测入住率超过 60% | 预测入住率大于 60% |
| 未达到满房标准 | 预测入住率低于酒店的满房标准 |
| 降价有效 | AI 判定：调低价格后，线上散客进单量能超过多收基准，且入住率仍超过 60% |

- 多收基准：过去一年同一星期的公开市场散客进单量平均数据，由系统取值。
- 多收标准：超过多收基准，且日入住率大于 60%。多收标准是事前目标，不是事后的验收口径。
- 通用思维：市场不热，但有机会从竞对争取客人，通过调低价格获得更多线上散客进单。
- "降价有效"由 AI 判断，判断依据写入 `basis`，需要引用多收基准、线上散客已进单量和预测进单量的数值。

## 四、无标识（卡片 11）

以下任一情况成立，标识为无标识：

| 情况 | 说明 |
|---|---|
| 预测入住率不超过 60% | `watching` 为 false |
| 预测入住率超过 60%，但 AI 判定即使降价，线上散客进单量也不能超过多收基准 | `watching` 为 false |
| 数据缺失 | 按规则文件 02 第五节处理 |

- 通用思维：市场不热，没有机会超过多收基准，降低价格也带不来更多公开市场散客。

## 五、条件记录

每个核对过的条件都写入 `conditions`，包含四项：

| 项目 | 内容 |
|---|---|
| `name` | 条件名，与本文件各节表格中的条件名一致 |
| `value` | 该条件当前的数值或判断所用的数值 |
| `standard` | 该条件的标准 |
| `met` | 是否满足，true 或 false |

- 预测入住率不超过 60% 而直接判为无标识时，`conditions` 只写"预测入住率超过 60%"一条，`met` 为 false。
- 条件记录是事后归因和向客户解释的依据，不能省略。

---

> 对应打标规则卡卡片 13、14。已经带有满房溢价或低价多收标识的抵达日，每轮扫描时按本文件处理。

## 一、复检

| 项目 | 规则 |
|---|---|
| 适用范围 | 档案中当前标识为满房溢价或低价多收的抵达日 |
| 复检方式 | 每轮扫描时，用与打标时相同的条件重新核对。满房溢价核对规则文件 03 第二节的四个条件，低价多收核对第三节的三个条件 |
| 低价多收的复检 | "降价有效"条件每轮重新判定一次 |
| 维持 | 条件仍全部成立，标识保持不变 |
| 撤销判定 | 任一条件不成立，即撤销 |

## 二、撤销

| 项目 | 规则 |
|---|---|
| 撤销后的标识 | 无标识 |
| 撤销记录 | 在 `failed_conditions` 中列出本轮不成立的条件 |
| 基准价格 | 撤销不清除标识基准价格，档案中继续保留最近一次打标时锁定的价格；之后重新打标时按重新打标时的 OTA 现行价格重新锁定 |
| 本轮不再打标 | 撤销后本轮输出无标识，不在同一轮里改成另一种标识 |
| 重新打标 | 之后的轮次里条件再次成立时，可以重新打标，按规则文件 03 判断 |
| 收益计算 | 撤销到重新打标之间的调价不计入超额收益，由总结 skill 处理 |

- 复检时如果数据缺失，按规则文件 02 第五节处理：输出无标识并列出缺失项。这种情况下动作写"撤销"。

## 三、动作与标识基准价格（卡片 14）

动作根据步骤 6 的结果确定：

| 情况 | 动作 `action` | 标识基准价格 `moment_base_price` |
|---|---|---|
| 之前没有标识（无标识或为空），本轮判为满房溢价或低价多收 | 打标 | 取本次的本酒店 OTA 现行价格（撤销后重新打标也按本次价格重新锁定） |
| 已有标识，复检条件仍成立 | 维持 | 沿用档案中的基准价格 |
| 已有标识，复检后撤销 | 撤销 | 沿用档案中的基准价格 |
| 本轮判为无标识，之前也是无标识 | 无变化 | 沿用档案中的值，没有则为 null |
| 不在扫描范围内 | 不处理 | null |

- 标识基准价格是最近一次打标时本酒店的 OTA 执行价格，是事后核算超额收益的零点。
- 每次打标按当次本酒店 OTA 现行价格锁定；撤销后重新打标时，以重新打标时的价格为准。

---

## 一、输入数据包字段

| 字段 | 含义 |
|---|---|
| `hotel_id` | 酒店 |
| `current_date` | 当前日期 |
| `arrival_date` | 抵达日期 |
| `weekday` | 星期几 |
| `holiday_or_event` | 节假日或事件 |
| `forecast_occupancy` | 预测入住率，百分数 |
| `full_house_prob` | 满房概率，百分数 |
| `pace` | pace 进度，百分数 |
| `otb_total` | 在手 OTB 合计间数 |
| `otb_by_segment` | 细分市场在手 OTB |
| `otb_online` | 线上散客在手 OTB 间数 |
| `online_pickup` | 线上散客已进单量 |
| `recent_cancellations` | 该抵达日近期取消订单间数，没有数据为 null。只作供需判定的参考，缺失不算数据缺失 |
| `ota_price` | 本酒店 OTA 现行价格 |
| `full_house_standard` | 满房标准，用预测入住率的百分数表示 |
| `more_pickup_base` | 多收基准：过去一年同一星期的公开市场散客进单量平均数据 |
| `high_tier_price_change` | 高阶竞对每次采集价格相对上一次的变化金额，按时间顺序 |
| `low_tier_competitor_prices` | 低阶竞对最近采集的价格 |
| `current_moment_flag` | 这个抵达日在档案里当前的标识：满房溢价 / 低价多收 / 无标识，从未判断过为 null |
| `moment_base_price` | 这个抵达日最近一次打标时锁定的标识基准价格；动作为打标时按本次 OTA 现行价格；没有打过标为 null |
| `similar_cases` | 相似日期的历史案例 |

## 二、输出格式

每次调用只输出下面这一个 JSON，字段全部必填。不适用的数值字段填 null。

```
{
  "hotel_id": "",
  "arrival_date": "",
  "step0_scope": {
    "days_to_arrival": 0,
    "in_scope": true
  },
  "step1_date": {
    "weekday": "",
    "days_to_arrival": 0,
    "holiday_or_event": ""
  },
  "step2_operating": {
    "forecast_occupancy": 0,
    "full_house_prob": 0,
    "pace": 0,
    "otb_total": 0,
    "otb_online": 0,
    "ota_price": 0
  },
  "step3_competitor": {
    "high_tier_change": [],
    "trend_up": false
  },
  "step4_market": {
    "supply_demand": "",
    "evidence": []
  },
  "step5_data_check": {
    "complete": true,
    "missing_fields": []
  },
  "step6_moment": {
    "previous_flag": null,
    "conditions": [],
    "result": "",
    "watching": false,
    "failed_conditions": [],
    "basis": ""
  },
  "step7_record": {
    "action": "",
    "moment_base_price": null,
    "reason": ""
  },
  "reason": "",
  "missing_fields": []
}
```

字段说明：

- `days_to_arrival`：距抵达日天数，抵达当日为 0。
- `in_scope`：是否在扫描范围内，即距抵达日 0 至 30 天。
- `high_tier_change`：高阶竞对每次采集相对上一次的变化金额列表，与数据包相同。
- `trend_up`：高阶竞对价格连续两次抬升为 true。
- `supply_demand`：供不应求 / 供需平衡 / 供过于求。
- `evidence`：支撑供需结论的依据，每条引用一个数值。
- `complete`：判断所需的数据是否齐全。
- `step5_data_check.missing_fields`：缺失的字段，与输出顶层的 `missing_fields` 相同。
- `previous_flag`：这个日期在档案里当前的标识，与数据包的 `current_moment_flag` 相同。
- `conditions`：每项包含 `name`、`value`、`standard`、`met`，见规则文件 03 第五节。
- `result`：本次的标识结果，满房溢价 / 低价多收 / 无标识。
- `watching`：是否处于观察中，即预测达到满房标准但其余条件没有全部满足。
- `failed_conditions`：复检撤销时不成立的条件名；其他情况为空列表。
- `basis`：标识判断的依据。低价多收要写明"降价有效"的判断理由。
- `action`：打标 / 维持 / 撤销 / 无变化 / 不处理，见规则文件 04 第三节。
- `moment_base_price`：写入档案的标识基准价格。
- `reason`：一句话总结本次结论和主要理由。

说明一：标识结果在模型输出和数据包中统一用中文取值（满房溢价 / 低价多收 / 无标识）。写入数据库时按规则卡卡片 9 至 11 的字段值转换：满房溢价对应 `full_house_premium`，低价多收对应 `low_price_volume`，无标识对应 `none`。从数据库读取 `current_moment_flag` 放进数据包时做反向转换。定价 skill 读取的也是中文取值。

说明二：标识结果的字段名以数据库定义为准。本稿在数据包和输出中使用的名称是暂定的，接入时统一替换为数据库中的字段名。

## 三、校验清单

输出前逐项检查，全部通过才能输出：

| 序号 | 检查项 |
|---|---|
| 1 | 步骤 0 至步骤 7 的八个字段都存在，且内容不为空 |
| 2 | 距抵达日 0 至 30 天时 `in_scope` 为 true；其他日期 `in_scope` 为 false，标识为无标识，动作为不处理 |
| 3 | 输出中的数值与数据包相同：经营数据、高阶竞对价格变化、当前标识、距抵达日天数。不在扫描范围内的日期数值字段填 null，只核对距抵达日天数 |
| 4 | `trend_up` 与 `high_tier_change` 一致：最近两次都为正时为 true |
| 5 | `supply_demand` 在三档之内；`evidence` 至少三条，每条含数值 |
| 6 | 数据缺失时，`complete` 为 false，`missing_fields` 非空，标识为无标识，不处于观察中，动作为无变化或撤销 |
| 7 | 满房溢价：四个条件的 `met` 与数值一致（预测入住率不低于满房标准、满房概率大于 90%、pace 进度大于 80%、`trend_up` 为 true）；全部满足时标识为满房溢价，否则不是 |
| 8 | 低价多收：预测入住率超过 60% 且未达到满房标准时，"降价有效"为 true 才能标识为低价多收；其他情况不能标识为低价多收 |
| 9 | 预测入住率不超过 60% 时，标识为无标识，且不处于观察中 |
| 10 | `watching` 为 true 当且仅当：预测达到满房标准、四个条件没有全部满足、这个日期当前没有满房溢价或低价多收标识 |
| 11 | 已有标识的日期：条件仍成立时动作为维持且标识不变；条件不再全部成立时动作为撤销、标识为无标识且 `failed_conditions` 非空。没有标识的日期：判为满房溢价或低价多收时动作为打标，否则动作为无变化且标识为无标识 |
| 12 | 标识基准价格：动作为打标时，等于本次的 OTA 现行价格（撤销后重新打标也按本次价格）；其他情况等于档案中的基准价格 |
| 13 | `result` 是三种标识之一，`previous_flag` 为空或是三种标识之一，`action` 是五种动作之一 |

校验清单中，第 7 至第 12 项只在扫描范围内且数据齐全时检查。第 3 项需要提供数据包才能检查。校验程序在第 6 项之外还检查一点：数据包中预测入住率、满房概率、pace 进度、高阶竞对价格变化这四项只要有空的，输出的缺失清单必须列出，不能声称数据齐全。

---

九个模拟案例，每个案例给出输入数据包和应得的输出。数据均为虚构：酒店代号 DEMO-001，当前日期 2026 年 12 月 17 日，满房标准为预测入住率 95%。`tests/test_validate.py` 直接读取本文件的 JSON 代码块做自测。

## 案例一：满房溢价打标

预测达到满房标准，四个条件全部满足，第一次打标。

数据包：

```
{
  "hotel_id": "DEMO-001",
  "current_date": "2026-12-17",
  "arrival_date": "2026-12-24",
  "weekday": "星期四",
  "holiday_or_event": "",
  "forecast_occupancy": 96,
  "full_house_prob": 93,
  "pace": 85,
  "otb_total": 185,
  "otb_by_segment": {
    "线上散客": 40,
    "协议": 145
  },
  "otb_online": 40,
  "online_pickup": 6,
  "ota_price": 300,
  "full_house_standard": 95,
  "more_pickup_base": null,
  "high_tier_price_change": [
    5,
    12
  ],
  "low_tier_competitor_prices": [
    288,
    282
  ],
  "current_moment_flag": null,
  "moment_base_price": null,
  "similar_cases": []
}
```

输出：

```
{
  "hotel_id": "DEMO-001",
  "arrival_date": "2026-12-24",
  "step0_scope": {
    "days_to_arrival": 7,
    "in_scope": true
  },
  "step1_date": {
    "weekday": "星期四",
    "days_to_arrival": 7,
    "holiday_or_event": ""
  },
  "step2_operating": {
    "forecast_occupancy": 96,
    "full_house_prob": 93,
    "pace": 85,
    "otb_total": 185,
    "otb_online": 40,
    "ota_price": 300
  },
  "step3_competitor": {
    "high_tier_change": [
      5,
      12
    ],
    "trend_up": true
  },
  "step4_market": {
    "supply_demand": "供不应求",
    "evidence": [
      "预测入住率 96%，已达到满房标准 95%",
      "满房概率 93%，pace 进度 85%",
      "高阶竞对价格连续两次抬升：+5 元、+12 元"
    ]
  },
  "step5_data_check": {
    "complete": true,
    "missing_fields": []
  },
  "step6_moment": {
    "previous_flag": null,
    "conditions": [
      {
        "name": "预测达到满房标准",
        "value": "96%",
        "standard": "不低于满房标准 95%",
        "met": true
      },
      {
        "name": "满房概率",
        "value": "93%",
        "standard": "大于 90%",
        "met": true
      },
      {
        "name": "pace 进度",
        "value": "85%",
        "standard": "大于 80%",
        "met": true
      },
      {
        "name": "高阶竞对价格趋势抬升",
        "value": "[5, 12]",
        "standard": "连续两次抬升",
        "met": true
      }
    ],
    "result": "满房溢价",
    "watching": false,
    "failed_conditions": [],
    "basis": "四个条件全部满足，打满房溢价标识，基准价格锁定为 300 元"
  },
  "step7_record": {
    "action": "打标",
    "moment_base_price": 300,
    "reason": "四个条件全部满足，打满房溢价标识，基准价格锁定为 300 元"
  },
  "reason": "四个条件全部满足，打满房溢价标识，基准价格锁定为 300 元",
  "missing_fields": []
}
```

## 案例二：预测达标但条件不齐，观察中

预测达到满房标准，pace 进度没有到 80%，输出无标识并注明观察中。

数据包：

```
{
  "hotel_id": "DEMO-001",
  "current_date": "2026-12-17",
  "arrival_date": "2026-12-25",
  "weekday": "星期五",
  "holiday_or_event": "",
  "forecast_occupancy": 96,
  "full_house_prob": 93,
  "pace": 70,
  "otb_total": 185,
  "otb_by_segment": {
    "线上散客": 40,
    "协议": 145
  },
  "otb_online": 40,
  "online_pickup": 6,
  "ota_price": 300,
  "full_house_standard": 95,
  "more_pickup_base": null,
  "high_tier_price_change": [
    5,
    12
  ],
  "low_tier_competitor_prices": [
    288,
    282
  ],
  "current_moment_flag": null,
  "moment_base_price": null,
  "similar_cases": []
}
```

输出：

```
{
  "hotel_id": "DEMO-001",
  "arrival_date": "2026-12-25",
  "step0_scope": {
    "days_to_arrival": 8,
    "in_scope": true
  },
  "step1_date": {
    "weekday": "星期五",
    "days_to_arrival": 8,
    "holiday_or_event": ""
  },
  "step2_operating": {
    "forecast_occupancy": 96,
    "full_house_prob": 93,
    "pace": 70,
    "otb_total": 185,
    "otb_online": 40,
    "ota_price": 300
  },
  "step3_competitor": {
    "high_tier_change": [
      5,
      12
    ],
    "trend_up": true
  },
  "step4_market": {
    "supply_demand": "供不应求",
    "evidence": [
      "预测入住率 96%，已达到满房标准 95%",
      "pace 进度 70%，低于 80%",
      "高阶竞对价格连续两次抬升：+5 元、+12 元"
    ]
  },
  "step5_data_check": {
    "complete": true,
    "missing_fields": []
  },
  "step6_moment": {
    "previous_flag": null,
    "conditions": [
      {
        "name": "预测达到满房标准",
        "value": "96%",
        "standard": "不低于满房标准 95%",
        "met": true
      },
      {
        "name": "满房概率",
        "value": "93%",
        "standard": "大于 90%",
        "met": true
      },
      {
        "name": "pace 进度",
        "value": "70%",
        "standard": "大于 80%",
        "met": false
      },
      {
        "name": "高阶竞对价格趋势抬升",
        "value": "[5, 12]",
        "standard": "连续两次抬升",
        "met": true
      }
    ],
    "result": "无标识",
    "watching": true,
    "failed_conditions": [],
    "basis": "预测达标但 pace 进度不足，暂不标识，下一轮继续观察"
  },
  "step7_record": {
    "action": "无变化",
    "moment_base_price": null,
    "reason": "预测达标但 pace 进度不足，暂不标识，下一轮继续观察"
  },
  "reason": "预测达标但 pace 进度不足，暂不标识，下一轮继续观察",
  "missing_fields": []
}
```

## 案例三：低价多收打标

入住率在 60% 和满房标准之间，AI 判定降价能超过多收基准。

数据包：

```
{
  "hotel_id": "DEMO-001",
  "current_date": "2026-12-17",
  "arrival_date": "2026-12-18",
  "weekday": "星期五",
  "holiday_or_event": "",
  "forecast_occupancy": 66,
  "full_house_prob": 50,
  "pace": 60,
  "otb_total": 70,
  "otb_by_segment": {
    "线上散客": 12,
    "协议": 58
  },
  "otb_online": 12,
  "online_pickup": 6,
  "ota_price": 300,
  "full_house_standard": 95,
  "more_pickup_base": 25,
  "high_tier_price_change": [
    -3,
    2
  ],
  "low_tier_competitor_prices": [
    288,
    282
  ],
  "current_moment_flag": null,
  "moment_base_price": null,
  "similar_cases": []
}
```

输出：

```
{
  "hotel_id": "DEMO-001",
  "arrival_date": "2026-12-18",
  "step0_scope": {
    "days_to_arrival": 1,
    "in_scope": true
  },
  "step1_date": {
    "weekday": "星期五",
    "days_to_arrival": 1,
    "holiday_or_event": ""
  },
  "step2_operating": {
    "forecast_occupancy": 66,
    "full_house_prob": 50,
    "pace": 60,
    "otb_total": 70,
    "otb_online": 12,
    "ota_price": 300
  },
  "step3_competitor": {
    "high_tier_change": [
      -3,
      2
    ],
    "trend_up": false
  },
  "step4_market": {
    "supply_demand": "供过于求",
    "evidence": [
      "预测入住率 66%，未达到满房标准",
      "模拟降价后预计线上散客进单 31 间，多收基准 25 间",
      "OTB 合计 70 间，pace 进度 60%"
    ]
  },
  "step5_data_check": {
    "complete": true,
    "missing_fields": []
  },
  "step6_moment": {
    "previous_flag": null,
    "conditions": [
      {
        "name": "预测入住率超过 60%",
        "value": "66%",
        "standard": "大于 60%",
        "met": true
      },
      {
        "name": "未达到满房标准",
        "value": "66%",
        "standard": "低于满房标准 95%",
        "met": true
      },
      {
        "name": "降价有效",
        "value": "模拟降价后预计线上散客进单 31 间",
        "standard": "超过多收基准 25 间且入住率超过 60%",
        "met": true
      }
    ],
    "result": "低价多收",
    "watching": false,
    "failed_conditions": [],
    "basis": "降价后预计进单超过多收基准，打低价多收标识，基准价格锁定为 300 元"
  },
  "step7_record": {
    "action": "打标",
    "moment_base_price": 300,
    "reason": "降价后预计进单超过多收基准，打低价多收标识，基准价格锁定为 300 元"
  },
  "reason": "降价后预计进单超过多收基准，打低价多收标识，基准价格锁定为 300 元",
  "missing_fields": []
}
```

## 案例四：入住率不超过 60%，无标识

预测入住率低于 60%，直接判为无标识。

数据包：

```
{
  "hotel_id": "DEMO-001",
  "current_date": "2026-12-17",
  "arrival_date": "2026-12-19",
  "weekday": "星期六",
  "holiday_or_event": "",
  "forecast_occupancy": 45,
  "full_house_prob": 10,
  "pace": 35,
  "otb_total": 40,
  "otb_by_segment": {
    "线上散客": 8,
    "协议": 32
  },
  "otb_online": 8,
  "online_pickup": 6,
  "ota_price": 300,
  "full_house_standard": 95,
  "more_pickup_base": 20,
  "high_tier_price_change": [
    1,
    -2
  ],
  "low_tier_competitor_prices": [
    288,
    282
  ],
  "current_moment_flag": null,
  "moment_base_price": null,
  "similar_cases": []
}
```

输出：

```
{
  "hotel_id": "DEMO-001",
  "arrival_date": "2026-12-19",
  "step0_scope": {
    "days_to_arrival": 2,
    "in_scope": true
  },
  "step1_date": {
    "weekday": "星期六",
    "days_to_arrival": 2,
    "holiday_or_event": ""
  },
  "step2_operating": {
    "forecast_occupancy": 45,
    "full_house_prob": 10,
    "pace": 35,
    "otb_total": 40,
    "otb_online": 8,
    "ota_price": 300
  },
  "step3_competitor": {
    "high_tier_change": [
      1,
      -2
    ],
    "trend_up": false
  },
  "step4_market": {
    "supply_demand": "供过于求",
    "evidence": [
      "预测入住率 45%，低于 60%",
      "OTB 合计 40 间",
      "高阶竞对价格变化：+1 元、-2 元"
    ]
  },
  "step5_data_check": {
    "complete": true,
    "missing_fields": []
  },
  "step6_moment": {
    "previous_flag": null,
    "conditions": [
      {
        "name": "预测入住率超过 60%",
        "value": "45%",
        "standard": "大于 60%",
        "met": false
      }
    ],
    "result": "无标识",
    "watching": false,
    "failed_conditions": [],
    "basis": "预测入住率不超过 60%，无标识"
  },
  "step7_record": {
    "action": "无变化",
    "moment_base_price": null,
    "reason": "预测入住率不超过 60%，无标识"
  },
  "reason": "预测入住率不超过 60%，无标识",
  "missing_fields": []
}
```

## 案例五：数据缺失

满房概率和竞对价格变化没有取到，输出无标识并列出缺失项。

数据包：

```
{
  "hotel_id": "DEMO-001",
  "current_date": "2026-12-17",
  "arrival_date": "2026-12-20",
  "weekday": "星期日",
  "holiday_or_event": "",
  "forecast_occupancy": 97,
  "full_house_prob": null,
  "pace": 84,
  "otb_total": 190,
  "otb_by_segment": {
    "线上散客": 45,
    "协议": 145
  },
  "otb_online": 45,
  "online_pickup": 6,
  "ota_price": 300,
  "full_house_standard": 95,
  "more_pickup_base": null,
  "high_tier_price_change": null,
  "low_tier_competitor_prices": [
    288,
    282
  ],
  "current_moment_flag": null,
  "moment_base_price": null,
  "similar_cases": []
}
```

输出：

```
{
  "hotel_id": "DEMO-001",
  "arrival_date": "2026-12-20",
  "step0_scope": {
    "days_to_arrival": 3,
    "in_scope": true
  },
  "step1_date": {
    "weekday": "星期日",
    "days_to_arrival": 3,
    "holiday_or_event": ""
  },
  "step2_operating": {
    "forecast_occupancy": 97,
    "full_house_prob": null,
    "pace": 84,
    "otb_total": 190,
    "otb_online": 45,
    "ota_price": 300
  },
  "step3_competitor": {
    "high_tier_change": [],
    "trend_up": false
  },
  "step4_market": {
    "supply_demand": "供不应求",
    "evidence": [
      "预测入住率 97%",
      "pace 进度 84%",
      "OTB 合计 190 间"
    ]
  },
  "step5_data_check": {
    "complete": false,
    "missing_fields": [
      "full_house_prob",
      "high_tier_price_change"
    ]
  },
  "step6_moment": {
    "previous_flag": null,
    "conditions": [],
    "result": "无标识",
    "watching": false,
    "failed_conditions": [],
    "basis": "满房概率和高阶竞对价格变化缺失，视为条件不满足，无标识"
  },
  "step7_record": {
    "action": "无变化",
    "moment_base_price": null,
    "reason": "满房概率和高阶竞对价格变化缺失，视为条件不满足，无标识"
  },
  "reason": "满房概率和高阶竞对价格变化缺失，视为条件不满足，无标识",
  "missing_fields": [
    "full_house_prob",
    "high_tier_price_change"
  ]
}
```

## 案例六：复检后撤销

已打满房溢价的日期，pace 进度降到 76%，撤销标识。

数据包：

```
{
  "hotel_id": "DEMO-001",
  "current_date": "2026-12-17",
  "arrival_date": "2026-12-26",
  "weekday": "星期六",
  "holiday_or_event": "",
  "forecast_occupancy": 96,
  "full_house_prob": 91,
  "pace": 76,
  "otb_total": 185,
  "otb_by_segment": {
    "线上散客": 40,
    "协议": 145
  },
  "otb_online": 40,
  "online_pickup": 6,
  "ota_price": 300,
  "full_house_standard": 95,
  "more_pickup_base": null,
  "high_tier_price_change": [
    5,
    12
  ],
  "low_tier_competitor_prices": [
    288,
    282
  ],
  "current_moment_flag": "满房溢价",
  "moment_base_price": 300,
  "similar_cases": []
}
```

输出：

```
{
  "hotel_id": "DEMO-001",
  "arrival_date": "2026-12-26",
  "step0_scope": {
    "days_to_arrival": 9,
    "in_scope": true
  },
  "step1_date": {
    "weekday": "星期六",
    "days_to_arrival": 9,
    "holiday_or_event": ""
  },
  "step2_operating": {
    "forecast_occupancy": 96,
    "full_house_prob": 91,
    "pace": 76,
    "otb_total": 185,
    "otb_online": 40,
    "ota_price": 300
  },
  "step3_competitor": {
    "high_tier_change": [
      5,
      12
    ],
    "trend_up": true
  },
  "step4_market": {
    "supply_demand": "供不应求",
    "evidence": [
      "预测入住率 96%，已达到满房标准 95%",
      "pace 进度 76%，低于 80%",
      "高阶竞对价格连续两次抬升：+5 元、+12 元"
    ]
  },
  "step5_data_check": {
    "complete": true,
    "missing_fields": []
  },
  "step6_moment": {
    "previous_flag": "满房溢价",
    "conditions": [
      {
        "name": "预测达到满房标准",
        "value": "96%",
        "standard": "不低于满房标准 95%",
        "met": true
      },
      {
        "name": "满房概率",
        "value": "91%",
        "standard": "大于 90%",
        "met": true
      },
      {
        "name": "pace 进度",
        "value": "76%",
        "standard": "大于 80%",
        "met": false
      },
      {
        "name": "高阶竞对价格趋势抬升",
        "value": "[5, 12]",
        "standard": "连续两次抬升",
        "met": true
      }
    ],
    "result": "无标识",
    "watching": false,
    "failed_conditions": [
      "pace 进度"
    ],
    "basis": "已打满房溢价，复检发现 pace 进度不足，撤销标识，基准价格保留 300 元"
  },
  "step7_record": {
    "action": "撤销",
    "moment_base_price": 300,
    "reason": "已打满房溢价，复检发现 pace 进度不足，撤销标识，基准价格保留 300 元"
  },
  "reason": "已打满房溢价，复检发现 pace 进度不足，撤销标识，基准价格保留 300 元",
  "missing_fields": []
}
```

## 案例七：复检后维持

已打低价多收的日期，三个条件仍成立，维持标识。

数据包：

```
{
  "hotel_id": "DEMO-001",
  "current_date": "2026-12-17",
  "arrival_date": "2026-12-27",
  "weekday": "星期日",
  "holiday_or_event": "",
  "forecast_occupancy": 68,
  "full_house_prob": 52,
  "pace": 62,
  "otb_total": 75,
  "otb_by_segment": {
    "线上散客": 14,
    "协议": 61
  },
  "otb_online": 14,
  "online_pickup": 6,
  "ota_price": 285,
  "full_house_standard": 95,
  "more_pickup_base": 25,
  "high_tier_price_change": [
    -3,
    2
  ],
  "low_tier_competitor_prices": [
    288,
    282
  ],
  "current_moment_flag": "低价多收",
  "moment_base_price": 300,
  "similar_cases": []
}
```

输出：

```
{
  "hotel_id": "DEMO-001",
  "arrival_date": "2026-12-27",
  "step0_scope": {
    "days_to_arrival": 10,
    "in_scope": true
  },
  "step1_date": {
    "weekday": "星期日",
    "days_to_arrival": 10,
    "holiday_or_event": ""
  },
  "step2_operating": {
    "forecast_occupancy": 68,
    "full_house_prob": 52,
    "pace": 62,
    "otb_total": 75,
    "otb_online": 14,
    "ota_price": 285
  },
  "step3_competitor": {
    "high_tier_change": [
      -3,
      2
    ],
    "trend_up": false
  },
  "step4_market": {
    "supply_demand": "供过于求",
    "evidence": [
      "预测入住率 68%，未达到满房标准",
      "模拟降价后预计线上散客进单 33 间，多收基准 25 间",
      "当前 OTA 价格 285 元"
    ]
  },
  "step5_data_check": {
    "complete": true,
    "missing_fields": []
  },
  "step6_moment": {
    "previous_flag": "低价多收",
    "conditions": [
      {
        "name": "预测入住率超过 60%",
        "value": "68%",
        "standard": "大于 60%",
        "met": true
      },
      {
        "name": "未达到满房标准",
        "value": "68%",
        "standard": "低于满房标准 95%",
        "met": true
      },
      {
        "name": "降价有效",
        "value": "模拟降价后预计线上散客进单 31 间",
        "standard": "超过多收基准 25 间且入住率超过 60%",
        "met": true
      }
    ],
    "result": "低价多收",
    "watching": false,
    "failed_conditions": [],
    "basis": "已打低价多收，复检条件仍成立，维持标识"
  },
  "step7_record": {
    "action": "维持",
    "moment_base_price": 300,
    "reason": "已打低价多收，复检条件仍成立，维持标识"
  },
  "reason": "已打低价多收，复检条件仍成立，维持标识",
  "missing_fields": []
}
```

## 案例八：撤销后重新打标

这个日期之前撤销过标识，本轮条件再次成立，重新打标并取本次 OTA 现行价格 315 元作为新的基准价格。

数据包：

```
{
  "hotel_id": "DEMO-001",
  "current_date": "2026-12-17",
  "arrival_date": "2026-12-28",
  "weekday": "星期一",
  "holiday_or_event": "",
  "forecast_occupancy": 96,
  "full_house_prob": 94,
  "pace": 86,
  "otb_total": 185,
  "otb_by_segment": {
    "线上散客": 40,
    "协议": 145
  },
  "otb_online": 40,
  "online_pickup": 6,
  "ota_price": 315,
  "full_house_standard": 95,
  "more_pickup_base": null,
  "high_tier_price_change": [
    5,
    12
  ],
  "low_tier_competitor_prices": [
    288,
    282
  ],
  "current_moment_flag": "无标识",
  "moment_base_price": 300,
  "similar_cases": []
}
```

输出：

```
{
  "hotel_id": "DEMO-001",
  "arrival_date": "2026-12-28",
  "step0_scope": {
    "days_to_arrival": 11,
    "in_scope": true
  },
  "step1_date": {
    "weekday": "星期一",
    "days_to_arrival": 11,
    "holiday_or_event": ""
  },
  "step2_operating": {
    "forecast_occupancy": 96,
    "full_house_prob": 94,
    "pace": 86,
    "otb_total": 185,
    "otb_online": 40,
    "ota_price": 315
  },
  "step3_competitor": {
    "high_tier_change": [
      5,
      12
    ],
    "trend_up": true
  },
  "step4_market": {
    "supply_demand": "供不应求",
    "evidence": [
      "预测入住率 96%，已达到满房标准 95%",
      "满房概率 94%，pace 进度 86%",
      "高阶竞对价格连续两次抬升：+5 元、+12 元"
    ]
  },
  "step5_data_check": {
    "complete": true,
    "missing_fields": []
  },
  "step6_moment": {
    "previous_flag": "无标识",
    "conditions": [
      {
        "name": "预测达到满房标准",
        "value": "96%",
        "standard": "不低于满房标准 95%",
        "met": true
      },
      {
        "name": "满房概率",
        "value": "94%",
        "standard": "大于 90%",
        "met": true
      },
      {
        "name": "pace 进度",
        "value": "86%",
        "standard": "大于 80%",
        "met": true
      },
      {
        "name": "高阶竞对价格趋势抬升",
        "value": "[5, 12]",
        "standard": "连续两次抬升",
        "met": true
      }
    ],
    "result": "满房溢价",
    "watching": false,
    "failed_conditions": [],
    "basis": "此前撤销过标识，本轮条件再次成立，重新打标，基准价格按本次 OTA 现行价格锁定为 315 元"
  },
  "step7_record": {
    "action": "打标",
    "moment_base_price": 315,
    "reason": "此前撤销过标识，本轮条件再次成立，重新打标，基准价格按本次 OTA 现行价格锁定为 315 元"
  },
  "reason": "此前撤销过标识，本轮条件再次成立，重新打标，基准价格按本次 OTA 现行价格锁定为 315 元",
  "missing_fields": []
}
```

## 案例九：超出扫描范围，不处理

距抵达日超过 30 天的日期不处理。系统正常情况下不会为这类日期调用本 skill，本案例用于说明被调用时的输出：`in_scope` 为 false，标识写无标识，动作为不处理，步骤 1 至步骤 7 的数值字段填 null。

数据包：

```
{
  "hotel_id": "DEMO-001",
  "current_date": "2026-12-17",
  "arrival_date": "2027-01-17",
  "weekday": "星期日",
  "holiday_or_event": "",
  "forecast_occupancy": 93,
  "full_house_prob": 80,
  "pace": 60,
  "otb_total": 120,
  "otb_by_segment": {
    "线上散客": 20,
    "协议": 100
  },
  "otb_online": 20,
  "online_pickup": 3,
  "ota_price": 300,
  "full_house_standard": 95,
  "more_pickup_base": null,
  "high_tier_price_change": [
    2,
    3
  ],
  "low_tier_competitor_prices": [
    288,
    282
  ],
  "current_moment_flag": null,
  "moment_base_price": null,
  "similar_cases": []
}
```

输出：

```
{
  "hotel_id": "DEMO-001",
  "arrival_date": "2027-01-17",
  "step0_scope": {
    "days_to_arrival": 31,
    "in_scope": false
  },
  "step1_date": {
    "weekday": "星期日",
    "days_to_arrival": 31,
    "holiday_or_event": ""
  },
  "step2_operating": {
    "forecast_occupancy": null,
    "full_house_prob": null,
    "pace": null,
    "otb_total": null,
    "otb_online": null,
    "ota_price": null
  },
  "step3_competitor": {
    "high_tier_change": null,
    "trend_up": false
  },
  "step4_market": {
    "supply_demand": null,
    "evidence": []
  },
  "step5_data_check": {
    "complete": null,
    "missing_fields": []
  },
  "step6_moment": {
    "previous_flag": null,
    "conditions": [],
    "result": "无标识",
    "watching": false,
    "failed_conditions": [],
    "basis": null
  },
  "step7_record": {
    "action": "不处理",
    "moment_base_price": null,
    "reason": "距抵达 31 天，超出扫描范围，本轮不处理"
  },
  "reason": "距抵达 31 天，超出扫描范围，本轮不处理",
  "missing_fields": []
}
```
