# P0代码对齐交接 2026-06-09

**Handoff ID：** `HANDOFF_P0_STOP_RULE_ALIGNMENT_20260609`  
**前置里程碑：** `D_RULEC_CLEAN_BASELINE_20260609`  
**当前状态：** P0规则一致性审计和代码对齐已完成  
**下一步建议：** Step 2 归因分析  

## 新窗口启动口径

新对话开始后，先阅读：

```text
/home/yuan/quant_projects/quant_etf/docs/handoff_20260609_p0_code_alignment.md
/home/yuan/quant_projects/quant_etf/docs/d_strategy_current_v1.md
/home/yuan/quant_projects/quant_etf/docs/data_contract.md
```

不要从旧实验继续发散。当前任务主线是：在P0代码对齐已经完成的前提下，进入Step 2归因分析，回答“D策略到底靠什么赚钱”。

## 当前D策略基线

当前基线仍是：

```text
D策略 = MA200牛熊判断 + 20日动量轮动 + RuleC_clean过热降仓
牛市池 = 510300 / 510500 / 159915
熊市池 = 518880 / 511010
RuleC_clean = 所有牛市ETF距离自身MA200 > 25%时半仓目标ETF、半仓511010
```

当前讨论中的“纯D”指：

```text
100%资金运行 D + RuleC_clean
不叠加SB1
```

正式数据口径：TDX parquet，`510500`已使用官方2015-04-15份额折算修正。

## P0规则一致性审计结论

P0重点审计了三个边界：

| 审计项 | 结论 |
|---|---|
| 止损后若`510300`仍在MA200上方，如何回归 | 买入防守资产后重新受10日最小持仓约束，不提前回牛市池 |
| 10日最小持仓和趋势切换 | 趋势切换可打破10日限制，但不打破T+1成交约束 |
| RuleC_clean过热检查频率 | 只在建仓/换仓时检查，不做持仓中动态调仓 |

补充发现：

```text
2015-07-27 曾出现建仓日止损信号幻觉：
当天开盘新建仓159915，收盘相对前收盘跌幅触发旧逻辑，
但这不是完整持有日，不应形成止损信号。
```

正式决策采用 Option C：

```text
止损仍使用 close-to-close 单日极端波动口径；
当日新建仓ETF不参与当日止损判断；
从建仓后的第一个完整交易日开始检查；
daily_stop_count 改为实际止损退出次数。
```

## P0代码对齐结果

已修改：

```text
/home/yuan/quant_projects/quant_etf/strategy/etf_momentum_rule_c.py
/home/yuan/quant_projects/quant_etf/strategy/etf_momentum_rotation_compare.py
/home/yuan/quant_projects/quant_etf/strategy/etf_momentum_rule_c_clean.py
```

核心实现：

- `run_variant_c` 和 `run_variant_d` 均实现建仓日止损豁免。
- 判断条件：`idx == open_trade.entry_idx` 时跳过当日止损。
- `daily_stop_count` 保留兼容，但现在等于实际止损退出次数。
- 新增统计字段：

```text
daily_stop_signal_count
daily_stop_exit_count
daily_stop_entry_day_exempt_count
```

统计语义：

| 字段 | 语义 |
|---|---|
| `daily_stop_signal_count` | 按新规则产生的有效止损信号次数，不含建仓日豁免 |
| `daily_stop_exit_count` | 实际形成`exit_reason=daily_stop`的交易次数 |
| `daily_stop_entry_day_exempt_count` | 建仓日被豁免的潜在止损次数 |
| `daily_stop_count` | 兼容旧字段，等于`daily_stop_exit_count` |

## P0验收结果

验证输出目录：

```text
/home/yuan/quant_projects/quant_etf/exports/research/p0_stop_rule_alignment_v1/
```

验收结果：

| 检查项 | 状态 | 证据 |
|---|---|---|
| NAV完全一致 | pass | `max_abs_nav_diff = 0.0` |
| Drawdown完全一致 | pass | `max_abs_drawdown_diff = 0.0` |
| 交易笔数不变 | pass | `trades = 194` |
| 止损计数守恒 | pass | 旧口径6次 = 实际退出5次 + 建仓日豁免1次 |
| 2015-07-27不再形成止损退出 | pass | `2015-07-27_daily_stop_exit_rows = 0` |
| RuleC_clean实际止损退出 | pass | `daily_stop_exit_count = 5` |
| RuleC_clean有效止损信号 | pass | `daily_stop_signal_count = 5` |
| RuleC_clean建仓日豁免 | pass | `daily_stop_entry_day_exempt_count = 1` |

验证后的核心绩效仍为：

| 版本 | 年化 | MDD | Sharpe | Calmar |
|---|---:|---:|---:|---:|
| D100 RuleC_clean | 23.06% | -16.58% | 1.11 | 1.39 |
| D70/SB30 RuleC_clean | 20.01% | -15.26% | 1.09 | 1.31 |

结论：

```text
P0代码对齐修复了止损语义和统计口径；
没有改变历史净值、回撤和交易路径；
当前绩效数字仍可继续作为Step 2归因基线。
```

## 下一步：Step 2归因分析

目标问题：

```text
D策略到底靠什么赚钱？
```

建议新建立项或脚本：

```text
/home/yuan/quant_projects/quant_etf/strategy/d_baseline_attribution_v1.py
/home/yuan/quant_projects/quant_etf/exports/research/d_baseline_attribution_v1/
```

递进变体：

| 变体 | 规则 | 目的 |
|---|---|---|
| `V0_buyhold_510300` | 买入持有510300 | 被动基准 |
| `V1_ma200_switch` | 牛市510300，熊市511010；无动量、无止损、无RuleC | 剥离MA200趋势切换贡献 |
| `V2_ma200_plus_stop` | V1 + 当前单日止损/10日最小持仓/T+1执行壳 | 剥离止损和执行壳贡献 |
| `V3_bull_momentum` | V2 + 牛市池20日动量轮动 | 剥离牛市轮动贡献 |
| `V4_bear_momentum` | V3 + 熊市池518880/511010轮动，双负选511010 | 剥离熊市防守轮动贡献 |
| `V5_full_D_rulec_clean` | V4 + RuleC_clean | 剥离RuleC_clean贡献 |

硬要求：

- `V5_full_D_rulec_clean` 必须与当前D100 RuleC_clean净值一致，允许极小浮点误差。
- 所有变体使用同一数据口径、同一成本、同一T+1执行规则。
- 不在归因阶段引入新策略机制。

建议输出：

```text
attribution_summary.csv
attribution_annual_returns.csv
attribution_stress_windows.csv
bootstrap_ci_d100.csv
decision_memo.md
```

压力窗口：

```text
2015, 2018, 2021, 2022, 2024
```

bootstrap建议：

```text
对象：D100 RuleC_clean日收益序列
方法：moving block bootstrap
block length = 20个交易日
次数 = 1000
随机种子 = 20260609
置信区间 = 90%
指标 = CAGR / MDD / Sharpe / Calmar
```

## 不要做的事

- 不要直接扩ETF池。
- 不要立刻做状态机、过热分层、波动率动量或cash fallback。
- 不要重启`D_risk_throttle_v1`或`defense_fallback_v1`。
- 不要修改归档实验脚本来追平新口径，除非明确要重跑旧实验。
- 不要把SB1逻辑混入D策略本体归因。

## 新窗口推荐第一句

可以直接复制下面这段作为新窗口启动提示词：

```text
请先阅读 /home/yuan/quant_projects/quant_etf/docs/handoff_20260609_p0_code_alignment.md，
并以它作为当前权威上下文。

当前状态：
P0规则一致性审计和代码对齐已经完成。
Option C 已实现：建仓执行日不参与当日止损判断；
daily_stop_count 已改为实际止损退出次数；
新增 daily_stop_signal_count / daily_stop_exit_count / daily_stop_entry_day_exempt_count；
新旧 RuleC_clean NAV 完全一致，max_abs_nav_diff = 0.0。

下一步请不要扩ETF池，不要加新风控机制。
请先做 Step 2 归因分析：
用 V0-V5 递进变体回答 D策略到底靠什么赚钱，
并输出 summary、annual returns、stress windows、D100 bootstrap CI 和 decision_memo。
```
