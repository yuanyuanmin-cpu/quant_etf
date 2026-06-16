# MA200 Downcross Audit V1a

**研究名:** `d_ma200_break_audit_v1a`
**生成日期:** 2026-06-16
**基线:** `D100 RuleC_clean @ 2026-06-09`
**性质判定:** 独立机制诊断，不是生产变更。MA200 buffer / 连续确认机制的准入审计。

---

## 【执行前锁定 — 预注册】

> ⚠️ 以下内容在脚本运行前写定，运行后不得修改。

### 研究问题

510300 close 跌破 MA200 的历史事件中，假跌破（false break）比率是否足够高、且对策略动作影响足够大，值得进一步研究 MA200 buffer / 连续确认机制？

### 背景与动机

RuleC Entry Boundary Audit（`research_d_RuleC_Entry_Boundary_Audit.md`）已判定 **no-go / observe**：`boundary_23_27_entry_count = 3`（远低于门槛 8），`flip_vs_24 + flip_vs_26 = 1`（远低于门槛 5）。RuleC 迟滞机制暂停。

当前策略的 regime 切换以 510300 close 与 MA200 的位置关系为唯一信号。若该信号存在频繁假跌破，则牛转熊切换会产生不必要的换仓成本，且无法通过 RuleC 机制挽回（RuleC 是 entry-only，不主动半仓回填）。

本研究只审计假跌破比率和策略影响量，不做 buffer 参数的回测优化。

### 核心假设

510300 close 跌破 MA200 的事件中，**false_break_rate >= 30%**，且这些事件中有 **action_impact_count >= 5** 次直接触发了策略的牛转熊换仓。

### 方法

**数据源：** 正式 TDX parquet（`config.paths.TDX_DAILY_DIR`），510300 日收盘价，沿用 `etf_momentum_rotation.load_price_panel` 的加载口径，与生产 `close_panel` 完全一致。

**MA200 计算口径（与生产对齐，不独立选复权）：**

```
MA200_t = 过去 200 个交易日 close 的简单移动平均（SMA），口径与 downcross 判断所用 close 完全一致
```

- close 口径锁定为生产 `close_panel[510300]`，即 `load_price_panel` 加载的 TDX parquet close 列，与生产 regime 信号（`etf_momentum_rotation.build_market_mode`，buffer=0 时 `close <= ma → bear`）使用同一数据，确保本研究的 downcross 事件集合与生产真实经历的 regime 翻转一致。
- 510500 沿用 `price_adjustments.py` 官方份额折算（本研究不涉及 510500，仅记录原则）；510300 **不另做分红前复权**，与生产保持一致。
- **不引入"理论纯净复权价"重算 MA200。** 理由：若生产 close 为不复权口径，分红跳空可能产生伪 downcross，但这些伪信号在生产中是**真实触发过换仓的事件**，正是本研究要捕获的信号脆弱性证据——它们应自然落入 `false_break` 分类，而不是通过改口径在事前抹除。改口径会让 G2（action_impact）与生产 replay 对不上，破坏研究目的。
- **执行前置确认项（交工程/数据窗口）：** 跑脚本前确认 TDX 510300 close 的复权状态（不复权 / 前复权 / 后复权），并将该事实记录进 `decision_memo.md`。无论是哪种，研究口径都跟随生产，不改；记录是为了解读 false_break 中分红跳空成分的占比。

**时间区间：** 2015-01-01 至 2026-06-09（冻结基线截止日）。MA200 从第 200 个有效交易日后才参与 downcross 判断。

**关键变量定义：**

- **downcross（跌破事件）**：前一交易日 `close_t-1 > MA200_t-1`，当日 `close_t <= MA200_t`，两日 MA200 均为有限值。
- **distance_to_ma200**：
  ```
  distance_to_ma200 = (close_event / MA200_event) - 1
  ```
  正值 = 高于 MA200，负值 = 低于 MA200。口径与生产 RuleC 的 `distance_to_ma200`（`etf_momentum_rule_c.py:563`，`close / ma200 - 1.0`）一致，便于本 audit 与 RuleC audit 结果将来并排比较。
- **ret_20d（第 20 日累计收益）**：
  ```
  ret_20d = (close_t20 / close_event) - 1
  ```
  `close_event` = signal_date（downcross 发生日）收盘价；`close_t20` = signal_date 后第 20 个交易日（不含 signal_date）收盘价。基准点锁定在事件日，不是第 19 日或前一日。
- **recovery_date / days_to_recover（首次语义）**：20 日窗口内价格可能多次穿越 MA200。
  ```
  recovery_date    = 20 日窗口内首个 close > MA200 的交易日（首次站回，取最早）
  days_to_recover  = 从 signal_date 到 recovery_date 的交易日数（不含 signal_date）
  recovered_within_20d = (20 日窗口内存在 close > MA200 的交易日)
  ```
  "首次站回"语义直接决定 `false_break` / `ambiguous` 分类里"20 日内重新站上"的判断：只要窗口内任一日 `close > MA200` 即视为 recovered，与 ret_20d 末点状态独立。即"中途站回、末点又回落"的事件 recovered_within_20d=true，由 ret_20d 进一步区分 false_break / ambiguous。
- **insufficient_forward_window**：signal_date 后不足 20 个交易日（接近基线截止日），标记为 true，不进入 gate 分母，单独报告。

**分类 / 分层逻辑（互斥，按优先级顺序）：**

| 类型 | 条件 |
|------|------|
| `false_break` | 20 日内 close 重新 > MA200，**且** ret_20d >= -2% |
| `ambiguous` | 20 日内 close 重新 > MA200，**但** ret_20d < -2% |
| `true_down` | 20 日内 close 未重新 > MA200 |

- `classifiable_downcross_count = false_break + ambiguous + true_down`
- `false_break_rate = false_break / classifiable_downcross_count`（ambiguous 进分母，不进分子）

**action_impact_count 定义及计数条件（两条件需同时满足）：**

① signal_date 当日，D100 RuleC_clean replay 的持仓状态为牛市池（`current_holding ∈ {510300, 510500, 159915}`）。

② replay 在 signal_date 或 signal_date+1（T+1）产生 trend_change pending，目标切向熊市池（`{518880, 511010}`）。

> 条件 ① 确保"不重复计数"：策略在 downcross 发生时已处于熊市池的，本次 downcross 不视为直接驱动换仓，不计入。replay 使用 `strategy.d_shadow_run_v1.run_shadow_replay` 纯 replay 结果，不调用 shadow main，不写 shadow / operator_state 输出。

**脚本路径：** `strategy/d_ma200_break_audit_v1a.py`

**输出目录：** `/home/jovyan/data/research_outputs/quant_etf/d_ma200_break_audit_v1a/`

**输出文件：**

| 文件 | 内容 |
|------|------|
| `ma200_downcross_events.csv` | 完整事件表，含分类和所有衍生字段 |
| `ma200_downcross_summary.csv` | gate 核心指标汇总 |
| `ma200_downcross_action_events.csv` | 仅 action_impact 事件（两条件均满足的子集） |
| `checks.json` | 机器可读 gate 结果 |
| `decision_memo.md` | 人工可读结论，含 gate pass/fail、TDX 510300 复权状态记录、action_impact × classification 交叉表、后续建议 |

`decision_memo.md` 必须包含 **action_impact × classification 交叉表**（action_impact 事件按 false_break / ambiguous / true_down 分布）：

| classification | action_impact 事件数 |
|----------------|---------------------|
| false_break | — |
| ambiguous | — |
| true_down | — |

> 解读约束：交叉表的 `false_break + ambiguous` 行计数即 **G3**。若 G1/G2 均通过、但 G3 未通过（action_impact 几乎全部为 true_down），说明这些换仓是正确的制度性退出，buffer / 连续确认机制只会延迟正确退出，结论为 observe 而非 go。memo 须就 G3 明确表态，不能仅凭 G1/G2 pass 就建议 go v1b。`checks.json` 中须输出 G3 的实际值与 pass/fail。

**事件表字段（至少包含）：**

`signal_date, close_event, ma200, distance_to_ma200, day20_date, close_t20, ret_20d, recovered_within_20d, recovery_date, days_to_recover, classification, insufficient_forward_window, pending_or_trade_impacted, impact_reason, stress_window_tags, stress_expanded_hit`

**压力窗口：** 复用 `d_baseline_attribution_v1.STRESS_WINDOWS`，每个窗口前后各扩展 20 个交易日。

| 窗口名 | 区间 |
|--------|------|
| 2015_crash | 2015-06-15 至 2015-08-26 |
| 2018_full | 2018-01-01 至 2018-12-31 |
| 2021_d100_mdd | 2021-02-10 至 2021-03-10 |
| 2021_full | 2021-01-01 至 2021-12-31 |
| 2022_full | 2022-01-01 至 2022-12-31 |
| 2024_full | 2024-01-01 至 2024-12-31 |

gate pass/fail 只数 unique entry events，避免单事件命中多窗口被重复计数。

### 结论三态定义（全文统一）

本研究结论有三个出口，下文一律使用以下定义，不混用：

```
go      = G1、G2、G3 全部通过，建议立项 v1b
observe = G1 与 G2 均通过，但 G3 不满足（action_impact 几乎全为 true_down），
          或 classifiable_count < 8 导致可靠性不足；停止本方向但记录数据供未来参考
no-go   = G1 或 G2 未通过；停止本方向研究
```

### Gate 定义（go / observe / no-go 门槛）

| Gate | 指标 | 门槛 | 通过条件 | 数据来源 |
|------|------|------|----------|----------|
| G1 | `false_break_rate` | 30% | >= 30% | 脚本机器可读 |
| G2 | `action_impact_count` | 5 | >= 5 | 脚本机器可读 |
| G3 | action_impact 中 `false_break + ambiguous` 事件数 | 2 | >= 2 | 交叉表机器可读 |

> G1、G2、G3 全部通过才判 go。G1 或 G2 未通过 → no-go。G1、G2 通过但 G3 未通过 → observe。三个 gate 的值全部由脚本算出并写入 `checks.json`，工程师执行后机器判定，不依赖人工记忆。

### 成功标准（go）

G1、G2、G3 全部通过：建议立项 `d_ma200_break_audit_v1b`，做 buffer / 连续确认机制的反事实回测。不在本轮实现 v1b，只写立项建议。

### observe 标准

G1、G2 通过但 G3 未通过（action_impact 几乎全为 true_down，buffer 只会延迟正确退出），或 classifiable_count < 8 导致样本可靠性不足：标记为 **observe**，停止本方向研究，记录 false_break_rate、action_impact_count、交叉表数据供未来参考。

### 失败标准（no-go）

G1 或 G2 未通过：停止 MA200 buffer / 连续确认机制研究，标记为 **no-go**。记录实际 false_break_rate 和 action_impact_count 供未来参考，但不启动下一步研究。

### 样本量预估

510300 从 2015 年起覆盖多轮牛熊周期，预计 classifiable downcross 事件 **10–20 次**（2015 年崩盘、2018 年熊市、2020 年 COVID、2021–2022 年调整、2024 年调整均可能产生 1–3 次各自独立事件）。

样本量在统计上偏少，故 gate 门槛（30% / 5 次）设计上已保守：不要求统计显著性，只要求事件数足够支撑机制判断。若 classifiable_count < 8，结论可靠性需在 decision_memo 中单独说明。

### 本轮不覆盖的内容

- upcross（止跌反弹穿越 MA200）事件——不在本轮范围
- 1% buffer 或 3 日连续确认的参数回测——不在本轮，仅在 v1b 中做
- Regime anchor 替代（中证全指 MA200 vs 510300 MA200）——另立项，不并入本轮
- RuleC 迟滞机制——已 no-go，本轮不重开
- 任何生产规则修改——本轮只做诊断

### 冻结规则对照

以下参数在本研究中**不作为变量，不修改**：

| 冻结规则 | 本研究处理 |
|----------|-----------|
| 20 日动量窗口 | 不涉及 |
| 25% RuleC 阈值 | 不涉及 |
| 10 日最小持仓 | 不修改；replay 中仍遵守 |
| 成本假设（万 0.6 单边） | 不涉及 |
| ETF 池（牛市 510300/510500/159915，熊市 518880/511010） | 不修改；仅作为分类依据 |
| -7% 单日止损 | 不涉及 |
| T+1 / hold_days 约束 | 不修改；replay 中仍遵守 |

---

## 【执行后填写 — 研究结果】

> 以下内容由开发工程师运行脚本后填写。

**执行环境：** `quant_jupyter` 容器（pandas 2.1.4 / numpy 1.26.4），代码 `/home/jovyan/work/quant_etf`，数据 `/home/jovyan/data`。
**运行命令：** `python3 strategy/d_ma200_break_audit_v1a.py`（运行日期 2026-06-16）。

### 验证结果

- 数据口径：`load_price_panel` 共同 ETF 交易日历 3124 天（2013-07-29 ~ 2026-06-09）。MA200 用全历史 rolling(200)，downcross 事件锁定在预注册区间 `[2015-01-01, 2026-06-09]`，与生产 `close_panel[510300]` 完全一致。
- **完整性校验通过**：脚本检测的 36 个 downcross 事件集合与 `run_shadow_replay` 的 36 个 `mode_changed & market_mode==bear`（bull→bear 翻转）日期集合**逐日一致**（`integrity_downcross_vs_replay_flip_match=true`），证明 downcross 事件集合 = 生产真实经历的 regime 翻转。
- 无异常值：classifiable 事件 `ret_20d` 无 NaN；`insufficient_forward_window_count=0`（最后一个事件 2026-04-02，距基线截止日 > 20 个交易日）；事件集合非空。
- replay 为纯 replay（`run_shadow_replay`），未调用 shadow main，未写 shadow / operator_state 产物。

### Gate 结果汇总

| Gate | 指标 | 实际值 | 门槛 | 是否通过 |
|------|------|--------|------|----------|
| G1 | false_break_rate | 58.33%（21/36） | >= 30% | ✅ PASS |
| G2 | action_impact_count | 32 | >= 5 | ✅ PASS |
| G3 | action_impact 中 false_break + ambiguous 事件数 | 24 | >= 2 | ✅ PASS |

`checks.json` 中 `overall_result`（短路求值，单一来源）= **`"go"`**。

辅助数据（不进 gate，仅供解读）：

| 指标 | 实际值 |
|------|--------|
| classifiable_downcross_count | 36（>= 可靠性下限 8） |
| false_break_count | 21 |
| ambiguous_count | 6 |
| true_down_count | 9 |
| insufficient_forward_window_count | 0 |
| total_downcross_events | 36 |

TDX 510300 close 复权状态（执行前置确认项）：

| 项 | 记录 |
|----|------|
| 复权状态（不复权 / 前复权 / 后复权） | **不复权**（raw / unadjusted） |
| 依据 | `tdx_price_adjustments.csv` 中无 510300 记录（仅含 `510500`）；510300 不在份额折算/复权清单内，TDX close 为原始不复权价。研究口径跟随生产不变。 |

action_impact × classification 交叉表（v1b 立项价值判据）：

| classification | action_impact 事件数 |
|----------------|---------------------|
| false_break | 19 |
| ambiguous | 5 |
| true_down | 8 |
| insufficient_forward_window | 0 |
| **合计** | **32** |

> G3 = false_break + ambiguous 行 = 19 + 5 = **24**（门槛 2，PASS）。

### 结论

**go** — G1、G2、G3 全部通过。

510300 close 跌破 MA200 的 36 次事件中，58.33% 为假跌破（20 日内重新站回且 ret_20d >= -2%），其中 32 次直接驱动了 D100 RuleC_clean 的牛转熊换仓（trend_change pending 切向熊市池）。这 32 次换仓里有 **24 次落在 false_break/ambiguous 分类**（19 假跌破 + 5 模糊），即近 3/4 的牛转熊换仓由事后被证伪或模糊的跌破信号驱动，构成可量化的信号脆弱性和不必要换仓成本。三态 gate 全过，按预注册定义建议立项 v1b 做 buffer / 连续确认机制的反事实回测。

### 解读

- **G3 是 go 的关键，已明确表态**：action_impact 的 32 次换仓并非"几乎全为 true_down"（true_down 仅 8 次，占 25%）。false_break+ambiguous 占 75%，说明 buffer / 连续确认机制有实质改进空间，而非只会延迟正确退出。这与 observe 出口（action_impact 几乎全为 true_down）的情形相反，故判 go 而非 observe。
- **2 个 daily_stop 边界例（不计入 action_impact，符合定义）**：2015-08-18、2020-02-03 两次 downcross 当日持仓在牛市池（满足条件 ①），但当日 `primary_ret <= -7%` 触发 daily_stop，pending 的 `exit_reason="daily_stop"` 而非 `"trend_change"`，故条件 ② 不满足，正确排除。这两次退出由 -7% 止损机制驱动，与 MA200 信号脆弱性无关，buffer 不会改变其行为。
- **2 个已在熊市池例（不计入，符合定义）**：另 2 次 downcross 当日已持有 511010 / 518880，条件 ① 不满足，不重复计数（避免把"已经在熊市池里又一次 downcross"算作新的驱动换仓）。
- **复权口径对解读的影响**：510300 为不复权价，ex-dividend 跳空会产生伪 downcross。这些伪信号在生产中是真实触发过换仓的事件，已自然落入 false_break / ambiguous 分类，正是本研究要捕获的信号脆弱性证据；未通过改复权口径在事前抹除（若抹除会破坏 G2 与生产 replay 的一致性）。v1b 若做反事实回测，应同样保持不复权口径，并可额外标注哪些 false_break 由分红跳空导致。

### 后续建议

1. **立项 `d_ma200_break_audit_v1b`**（P3 解锁）：做 1% buffer / 3 日连续确认机制的反事实回测，量化对 CAGR / MDD / 换仓次数 / 成本的影响，与冻结基线 D100 RuleC_clean 对比。本轮不实现 v1b。
2. v1b 反事实回测须沿用同一不复权口径与同一 replay 引擎；buffer / 连续确认为唯一变量，其余冻结规则（20 日动量、RuleC、-7% 止损、10 日 min_hold、T+1）不变。
3. 结论交审计员（`CLAUDE_AUDIT.md`）复核；本窗口为开发窗口，不回研究窗口，除非审计员对 go 判定提出异议。

### 输出文件

输出目录：`/home/jovyan/data/research_outputs/quant_etf/d_ma200_break_audit_v1a/`（Windows: `D:\Quant\data\research_outputs\quant_etf\d_ma200_break_audit_v1a\`）

| 文件 | 说明 |
|------|------|
| `ma200_downcross_events.csv` | 36 个事件完整表（含分类、衍生字段、impact_reason、压力窗口标签） |
| `ma200_downcross_summary.csv` | gate 核心指标汇总 |
| `ma200_downcross_action_events.csv` | 32 个 action_impact 事件子集 |
| `checks.json` | 机器可读 gate 结果，`overall_result="go"`（短路求值单一来源） |
| `decision_memo.md` | 人工可读结论 + 复权状态记录 + 交叉表 + G3 表态 |

---

## 【审计定论 — 2026-06-16】

**confirm go（确认）** — 审计员独立复算（容器 quant_jupyter，pandas 2.1.4）确认：36 个 downcross 与 run_shadow_replay 的 36 个 bull→bear 翻转逐日一致、全集 36/子集 32 三分类口径无混淆、4 个排除案例（2 daily_stop + 2 已在熊市池）均基于 replay 状态正确排除、ret_20d/recovery/复权前置项核实无误、无越权污染；G1（58.33% 假跌破）与 G3（75% 换仓由假/模糊信号驱动）实质支持 v1b 立项，go 范围界定正确（仅论证值得做反事实回测，未预判 buffer 有效）。唯一缺口为 HARKing 的 git 锁定证据链不可独立验证（本文档与脚本运行前均未 commit），列 P2：**须将本预注册文档（含本定论）与脚本一并 commit 以建立防 HARKing 证据链**。审计草稿见 research_outputs/`audit_review_20260616_183455.md`（不进 git）。
