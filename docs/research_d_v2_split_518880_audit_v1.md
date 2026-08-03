# D策略 V2拆分与518880过滤审计预注册 V1

> **Errata-1（2026-08-03，执行语义更正）**：本文原始定义、复现锚点和审计结果使用了
> `hold_days >= 2` 的旧卖出限制。该限制已由
> `docs/d_baseline_correction_t1_execution_v1.md` 更正为 `hold_days >= 1`。为保留历史证据，
> 下文原始定义与数值不回写；这些结果标记为 legacy evidence，在按更正后引擎重跑前不得
> 作为当前生产或后续研究依据。

**创建日期：** 2026-06-10  
**研究类型：** 机制审计，不是策略优化  
**基准版本：** `D100 RuleC_clean @ 2026-06-09`  
**冻结数据截止：** 2026-06-09  

## 研究目的

本研究只回答两个问题：

1. `V2 stop/min-hold shell` 的贡献到底来自止损本身，还是来自止损后的最小持仓/冷却执行壳。
2. 518880 熊市信号大量被执行规则过滤，主要是合理降噪，还是存在执行壳过度压制的立项信号。

本研究不调整生产规则，不扩 ETF 池，不改变 20 日动量窗口，不新增风控机制。

所有判定采用“立项触发”口径：结果只决定是否需要后续预注册研究，不直接改变当前生产基线。

## V2拆分定义

审计变体：

```text
V1_ma200_switch
V2a_stop_only
V2b_stop_plus_minhold_current
```

### V2a_stop_only

`V2a_stop_only` 的定义：

- 牛市目标固定 `510300`，熊市目标固定 `511010`。
- 不启用牛市动量轮动。
- 不启用 `518880/511010` 熊市动量轮动。
- 启用当前 `-7% close-to-close` 单日止损。
- 保留建仓日止损豁免 Option C。
- 止损信号在 T 日收盘生成，T+1 开盘买入 `511010`。
- 止损后不受 10 日最小持仓冷却约束。
- 若 T+1 收盘 `510300 > MA200`，生成回归 `510300` 信号；在现有保守 T+1 卖出约束（`hold_days >= 2`）下，最快 T+3 开盘执行。
- 若 T+1 收盘 `510300 <= MA200`，不生成回归信号，继续持有 `511010`，按正常 V1 熊市逻辑运行。
- 不允许同一开盘先买入防守资产又卖出；现有 `hold_days >= 2` 的保守 T+1 卖出约束保持不变。

### V2b_stop_plus_minhold_current

`V2b_stop_plus_minhold_current` 等于当前 `V2_ma200_plus_stop_minhold`：

- 止损后买入 `511010`，重新受 10 日 min_hold 约束。
- 止损后若 `510300` 仍在 MA200 上方，趋势恢复不能打破 min_hold。
- 真实牛熊趋势切换可以打破 min_hold，但不能打破 T+1。

V2b 复现锚点：

```text
CAGR = 5.9865%
MDD = -24.8086%
Sharpe = 0.459242
Calmar = 0.241309
trades = 71
daily_stop_exit_count = 5
min_hold_skip_count = 45
```

复现容差：

```text
max_abs_nav_diff <= 1e-10
CAGR/MDD/Sharpe/Calmar 数值四舍五入后与锚点一致
trades、daily_stop_exit_count、min_hold_skip_count 必须完全一致
```

## V2立项触发标准

所有 MDD 改善使用百分点，即：

```text
MDD improvement = 新变体 MDD - 旧变体 MDD
```

当前 `V2b - V1` 的已知 MDD 改善约为 `+16.78pp`。

触发标准：

| 触发项 | 标准 | 含义 |
|---|---|---|
| 止损独立贡献触发 | `V2a - V1` MDD 改善 `>= +5.00pp`，且 `daily_stop_exit_count >= 3` | 止损本身有足够独立贡献，可考虑后续止损机制研究 |
| 止损贡献弱触发 | `V2a - V1` MDD 改善 `< +2.00pp`，或 `daily_stop_exit_count <= 2` | 不单独立项止损优化，止损更多是尾部装饰或样本很少 |
| min_hold/cooling 主力触发 | `V2b - V2a` MDD 改善 `>= +8.00pp`，且 `min_hold_skip_count >= 30` | 后续执行壳研究应重点关注最小持仓/冷却机制 |
| V2 层异常触发 | `V2b - V1` MDD 改善 `< +10.00pp` | 标记为归因异常，需要重新审查 V2 层 |

触发项可以并存。它们只决定后续研究方向，不改变当前生产规则。

## 518880过滤审计定义

主审计对象为 `V5_full_D_rulec_clean`。V4 可作为辅助对照，但不参与主判定。

`raw_518880_signal_day` 定义：

```text
V5 处于熊市可选场景，518880 的20日动量 > 511010，且不是双负 fallback。
```

过滤原因互斥优先级：

```text
already_holding_518880
executed_to_518880
min_hold_skip
pending_order_t1
trend_switch_overrode
stop_or_reentry_state
target_changed_before_execution
data_not_ready
other
```

同时输出 day-level 和 episode-level。预注册判定使用 episode-level，避免连续同信号被重复计权。

episode 从第一个被过滤的 518880 原始信号日开始，到 raw signal 消失、实际买入 518880、或过滤主因变化时结束。

## 518880机会质量口径

`excess_20d` 主口径：

```text
excess_20d = 518880 close-to-close forward 20d return - V5 actual NAV curve forward 20d return
```

具体计量：

- 起点为 episode start 日收盘。
- 终点为之后第 20 个交易日收盘。
- V5 actual NAV 使用实际 V5 净值曲线累计回报，包含实际持仓变化和交易成本。
- 若距离冻结结束日不足 20 个交易日，该 episode 不进入阈值判定样本，单独计入 `insufficient_forward_window`。

交易压力估计：

```text
estimated_trade_increase = additional_518880_entry_episodes / V5_actual_trade_count
```

该指标只估算交易压力，不构成替代策略回测。

## 518880立项触发标准

| 触发项 | 标准 | 含义 |
|---|---|---|
| 合理降噪 | `positive_rate_20d < 50%`，或 `mean_excess_20d <= 0` | 不立项过滤优化 |
| 机会型损失但成本压力大 | `positive_rate_20d >= 50%` 且 `mean_excess_20d > 0`，但 `estimated_trade_increase > 50%` | 只观察 |
| 执行壳过度压制触发 | filtered episode 数 `>= 20`，`positive_rate_20d >= 60%`，`mean_excess_20d >= +0.50pp`，且 `estimated_trade_increase < 30%` | 触发后续“过滤条件优化”预注册研究 |
| 数据问题触发 | `data_not_ready + other` 占 filtered episodes `>= 10%`，或 `other >= 5` 个 episode | 先修数据/分类，再重跑审计 |

`14:1` 信号/成交比本身不作为触发标准，只作为背景事实。

## 验收要求

- V2b 必须复现当前 V2 锚点和 NAV，所有 hard counts 完全一致。
- V5 必须继续与冻结 D100 RuleC_clean 对齐。
- 518880 day-level 原始信号数必须能被 `already_holding_518880 + executed_to_518880 + filtered reasons` 完整解释。
- episode-level 每个 episode 必须只有一个主过滤原因，并可回链到 daily 明细。
- 输出 memo 必须明确写入：本分析是机制审计，不是参数优化；结果只触发后续研究，不改变生产规则。

## 禁止事项

- 不扩 ETF 池。
- 不调整 20 日动量窗口。
- 不调整 -7% 止损阈值。
- 不调整 10 日 min_hold。
- 不新增风控机制。
- 不因本次审计点估计结果直接切换生产规则。
