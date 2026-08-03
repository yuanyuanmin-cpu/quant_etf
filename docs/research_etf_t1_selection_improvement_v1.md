# ETF T+1 更正后 selection 改善预注册 v1

**预注册日期：** 2026-08-03
**研究通道：** A 通道、单候选反事实
**上游结论：** `docs/research_retrospective_t1_execution_semantics_v1.md`
**比较基线：** 待生成的 `D100 RuleC_clean / T1-corrected-v1` immutable reference
**状态：** 执行前锁定；基线实现/reference 未闭环前禁止运行绩效回测
**授权边界：** 只授权独立研究实现与回测，不授权生产、shadow 或 operator state 变更

---

## 【执行前锁定 - 预注册】

本区在任何候选实现、回测或结果查看前锁定。运行后不得修改候选规则、样本、门槛或判定
口径；若发现定义矛盾，只能追加 Errata，并在继续运行前独立提交。

### Errata-1：Gate 计算口径澄清（2026-08-03，候选实现与运行前）

本 Errata 不改变候选规则、样本、窗口或 G0-G6 门槛，只锁定原文未明确的计算细节：

- 所有 `delta_*_pp` 均为 `(candidate - T1-corrected baseline) * 100`；
- G1 的同池切换尝试按 decision-date 事件计数：当前实际持仓与 `raw_target_20` 均属于当前
  mode 的同一冻结池，且二者不同；“改变 target”指 candidate target 不等于 `raw_target_20`；
- G4 的实际同池换仓按 open-date execution 事件计数，要求换仓前后资产属于同一冻结池且
  不同；总交易成本按每个 entry leg 的实际 entry cost 加每个 exit leg 的
  `gross_value * cost_one_way` 求和；
- 非 2015 样本使用现有完整路径在 `2016-01-01` 后的 NAV 切片并从切片首日归一化，不重置
  持仓或重新启动策略；
- 单年贡献集中度定义为各年度正 `candidate - baseline` 收益差中，最大正贡献除以正贡献总和；
  若不存在正年度贡献，集中度 gate 直接失败；
- G5 单独失败、且 G0-G4/G6 均通过时，结论固定为 `observe only`；若 G2、G3 或 G4 同时
  失败，按其更高优先级直接 `no-go`；
- 固定压力窗口回撤护栏使用窗口内 NAV 归一化后的 MDD，要求每个窗口
  `candidate_mdd - baseline_mdd >= -1.00pp`。

## 1. 研究问题

在 T+1 卖出资格更正为 `hold_days >= 1` 后，冻结策略仍以单一 20 日动量赢家决定当前市场
状态内的 ETF 选择。研究问题是：

```text
只在同一牛/熊池内部切换时，要求 20 日与 60 日动量赢家一致，
能否减少短周期 leader 抖动，并改善扣成本后的风险收益？
```

该问题只触及 selection layer。它不尝试追回旧错误基线的绩效，也不重新研究 T+1、止损、
`min_hold`、MA200、RuleC 或交易成本。

## 2. 机制假设

20 日动量对短期 leader 变化敏感，而 60 日动量代表更慢的相对趋势。若两者对“应该换到
哪只 ETF”没有共识，继续持有当前池内资产可能比立即互切更稳健；若两者一致，则执行壳
仍按现有规则决定何时交易。

可证伪点：若共识门只减少换仓却不改善 Calmar，或改善来自牺牲 CAGR、放大回撤、单一
年份或单一压力窗口，则候选 no-go。

## 3. 冻结项

以下内容全部沿用 `T1-corrected-v1` 基线，不得在本研究中修改：

- 样本区间：`2015-01-01` 至 `2026-06-09`；
- 行情文件、复权口径、交易日历和缺失值处理；
- 牛熊判断：`510300 close` 与 MA200；
- 牛市池、熊市池及其成员；
- 20 日动量公式、双负 fallback 和 RuleC_clean；
- `-7%` daily stop、10 日 `min_hold` 和所有优先级；
- T 日收盘生成信号、T+1 日开盘执行；
- 卖出资格：`hold_days = 0` 不可卖，`hold_days >= 1` 可卖；
- 手续费、滑点、资金初始化和绩效统计公式。

## 4. 唯一候选规则

候选名：`dual_horizon_consensus_20_60_v1`。

### 4.1 信号定义

在决策日 `t`，对当前市场状态对应的冻结 ETF 池计算：

```text
ret_20(code, t) = close(code, t) / close(code, t-20) - 1
ret_60(code, t) = close(code, t) / close(code, t-60) - 1
winner_60(t) = 同池 ret_60 最大的 ETF
```

`raw_target_20(t)` 必须直接复用冻结基线的 20 日 selection 结果，包含既有双负 fallback；
不得在候选脚本中复制或改写其定义。

### 4.2 状态机

候选 target 按以下固定顺序产生：

1. 若发生牛熊状态切换，或当前持仓不属于新状态的 ETF 池，使用 `raw_target_20`；共识门
   不得拦截首次进入新池。
2. 若 `raw_target_20 == current_asset`，继续持有。
3. 若 `raw_target_20 != current_asset` 且 `raw_target_20 == winner_60`，candidate target 取
   `raw_target_20`。
4. 若 `raw_target_20 != current_asset` 且 `raw_target_20 != winner_60`，candidate target 取
   `current_asset`。
5. target 产生后，统一交给冻结的 stop、`min_hold`、T+1 与成本执行壳；selection 层不得
   绕过或重排执行约束。

当 60 日历史不足或当日任一候选资产缺失 60 日动量时，candidate target 等于
`raw_target_20`，并记录 `consensus_status=insufficient_history`。禁止前填未来值。

### 4.3 禁止变体

本轮只运行 `20/60` 一组。禁止尝试 40、90、120 日窗口，禁止加权打分、波动率归一、
阈值带、连续确认天数、宏观变量、扩大 ETF 池或根据结果修改首次入池逻辑。

## 5. 基线前置门槛

绩效运行前必须完成：

1. T+1 更正实现位于可引用的干净 commit；
2. `D100 RuleC_clean / T1-corrected-v1` immutable reference 已生成；
3. reference provenance 记录 commit、clean tree、命令、数据截止日和文件哈希；
4. CAGR、MDD、Sharpe、Calmar 与交易数齐全；
5. 候选脚本对 baseline 分支的 NAV 与 trade ledger 逐行一致。

任一项失败，判定 `invalid / baseline not ready`，不得解释候选绩效。

## 6. 输出要求

独立研究脚本只能写入新的 research output 目录，至少生成：

| 文件 | 最低内容 |
|---|---|
| `provenance.json` | 代码 commit、clean tree、命令、数据哈希、参数与时间戳 |
| `baseline_integrity.json` | reference 与 replay 的 NAV/交易逐行对账 |
| `daily_selection_trace.csv` | mode、current asset、`raw_target_20`、`winner_60`、candidate target、原因 |
| `selection_events.csv` | 所有同池切换尝试、共识结果、最终执行状态 |
| `performance_summary.csv` | baseline/candidate 的 CAGR、MDD、Sharpe、Calmar、交易数和成本 |
| `year_summary.csv` | 每年收益、MDD、换仓与候选相对差 |
| `stress_window_summary.csv` | 固定压力窗口的收益与 MDD 差异 |
| `gate_results.json` | G0-G6 的门槛、观察值和机器判定 |
| `decision_memo.md` | 结果、失败项、集中度与审计边界 |

固定压力窗口沿用项目既有定义：`2015_crash`、`2018_full`、`2021_full`、`2022_full`、
`2024_full`。不得用运行后发现的新窗口替代主判定。

## 7. Gate

所有百分点差均为 `candidate - corrected baseline`。

| Gate | 通过条件 | 失败处置 |
|---|---|---|
| G0 基线完整性 | NAV 与 trade ledger 逐行一致，所有 provenance 完整 | `invalid` |
| G1 有效作用样本 | 同池切换尝试 `>= 20`，共识不一致且改变 target 的事件 `>= 15` | `observe only` |
| G2 风险收益 | `delta_calmar >= +0.05` 且 `delta_cagr_pp >= -0.50pp` | `no-go` |
| G3 回撤护栏 | 全样本 `delta_mdd_pp >= -0.50pp`，任一固定压力窗口 MDD 恶化不超过 `1.00pp` | `no-go` |
| G4 机制兑现 | 实际同池换仓次数下降 `>= 15%`，扣成本后总交易成本下降 | `no-go` |
| G5 时间稳健性 | 非 2015 样本 `delta_calmar >= 0`，且候选总收益改善不由单一年份贡献超过 70% | `observe/no-go` |
| G6 角色边界 | 输出不建议生产化，不改 execution，不新增事后变体 | `invalid / role violation` |

只有 G0-G6 全部通过，结论才可写为：

```text
go for independent audit review
```

这只代表候选值得独立复核，不代表可进入生产。G1 样本不足时，即使表面指标较好也只能
`observe only`。G2、G3 或 G4 失败直接 `no-go`，不得以其他指标补偿。

## 8. 防 HARKing 与审计

- 本预注册 commit 必须早于候选脚本 commit 和任何候选回测输出；
- 开发者只实现本文件的唯一状态机，不解释 gate；
- 研究判读必须同时披露所有 gate，包括失败项；
- 审计者复核 baseline 对账、事件计数、窗口边界和 target 到 execution 的分层；
- 已见的旧 T+1 错误结果与既有 bear-pool 探索不得用于修改本轮窗口或门槛；
- 如结果失败，后续想法进入独立候选清单，不能回写本预注册。

---

## 【执行后填写 - 研究结果】

### 基线完整性

`G0 = pass`。候选运行基于干净实现提交
`cbb5ea42cc87f02607cff42acfbbcf9b11585bba`，对照的 immutable reference 来自干净提交
`1bba6d51cc449ff1c6d209ae3a30c0abecfac5dd`。

- baseline NAV：2774 行逐行一致，最大数值差 `1.7763568394002505e-15`；
- baseline trade ledger：202 行逐行一致，最大数值差 `9.999054535747565e-17`；
- 分类字段差异：0；
- 行情文件哈希：全部一致；
- reference provenance：`git_tree_clean=true`。

正式运行只执行预注册候选 `dual_horizon_consensus_20_60_v1`，窗口固定为 `20/60`。输出目录：

```text
/home/jovyan/data/research_outputs/quant_etf/d_etf_t1_selection_improvement_v1/
```

### Gate 结果

| Gate | 结果 | 观察值 |
|---|---|---|
| G0 基线完整性 | pass | NAV/trades 逐行一致，reference clean，数据哈希一致 |
| G1 有效作用样本 | pass | 同池尝试 859，改变 target 707 |
| G2 风险收益 | **fail** | `delta_calmar=-0.338601`，`delta_cagr_pp=+0.222070pp` |
| G3 回撤护栏 | **fail** | `delta_mdd_pp=-8.783886pp`，最差压力窗口 `-6.076890pp` |
| G4 机制兑现 | pass | 同池换仓 125 -> 57，下降 54.4%；总成本 6844.77 -> 5241.34 |
| G5 时间稳健性 | **fail** | 非 2015 `delta_calmar=-0.536129`；最大正年度贡献占比 58.83% |
| G6 角色边界 | pass | 只运行一个 20/60 候选；未改 production/execution/pool/cost |

核心绩效：

| 版本 | CAGR | MDD | Sharpe | Calmar | trades |
|---|---:|---:|---:|---:|---:|
| T1-corrected baseline | 21.5993% | -19.4172% | 1.0549 | 1.1124 | 202 |
| 20/60 candidate | 21.8214% | -28.2011% | 0.9956 | 0.7738 | 136 |

### 结论

`no-go`。

候选显著减少了同池换仓和总交易成本，且 CAGR 没有受损，但 G2 与 G3 失败：Calmar 明显
下降，全样本 MDD 恶化 `8.78pp`，2021 固定压力窗口 MDD 恶化 `6.08pp`。G5 的非 2015
Calmar 也失败。按预注册优先级，G2/G3 失败直接 `no-go`，不得由 G4 的机制改善补偿。

本轮未调参，未运行 40/90/120 或其他变体，不授权生产、shadow、operator state、execution、
ETF pool 或成本变更。结果待独立审计复核后归档。
