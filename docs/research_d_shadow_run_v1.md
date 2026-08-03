# D策略 Shadow Run 执行审计计划 V1

**创建日期：** 2026-06-10  
**适用基线：** `D100 RuleC_clean @ 2026-06-09`  
**研究类型：** 实盘执行审计 / shadow run，不是策略优化  
**当前状态：** 计划文档；后续脚本和日报必须按本文口径实现  

## 目标

Shadow run 只回答一个问题：

```text
每日助手/执行日志给出的目标，是否与冻结回测引擎规则完全一致。
```

本阶段不调整策略参数，不扩 ETF 池，不新增风控机制，不根据当天行情主观 override。

## 权威来源

权威记录必须由 Python 脚本生成并落盘：

```text
shadow_daily_YYYY-MM-DD.json
shadow_ledger.jsonl
shadow_ledger.csv
shadow_report_YYYY-MM-DD.md
```

`tools/etf_daily_assistant.html` 可以作为展示器、复核页或复制操作清单工具，但不能把浏览器 `localStorage` 当作审计源。

建议输出目录：

```text
/home/jovyan/data/research_outputs/quant_etf/d_shadow_run_v1/
```

## 每日输入

每日收盘后，shadow run 必须读取或记录：

```text
run_date
market_data_date
strategy_id
git_commit
data_price_dir
current_holding
current_weights
last_trade_date
days_since_last_trade
pending_order_before
manual_state_source
operator_note
```

`current_holding`、`current_weights`、`last_trade_date` 和 `pending_order_before` 是实盘状态，不能只从历史回测推断。若状态缺失，当日只能输出审计报告，不能输出可执行建议。

## 每日规则日志字段

每日必须输出以下规则路径字段：

```text
ma200_close
ma200_value
ma200_status
bull_pool_mom20_rank
bear_pool_mom20_rank
raw_momentum_target
raw_target_mode
rulec_triggered
rulec_distance_to_ma200
rulec_target_weights
daily_stop_signal
daily_stop_entry_day_exempt
daily_stop_exit_candidate
min_hold_blocked
min_hold_remaining_days
filter_reason
pending_order_after
final_executable_target
final_executable_weights
action_required
```

## 重点审计字段

### min_hold_skip

每次被最小持仓拦截时必须记录：

```text
wanted_target
current_holding
days_since_last_trade
min_hold_required_days
min_hold_remaining_days
break_exception_available
block_reason
```

### 518880过滤

若当日 raw 熊市信号指向 `518880`，必须记录互斥原因：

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

这些原因必须与 `d_v2_split_518880_audit_v1.py` 的历史审计分类保持一致，便于后续对表。

## T+1与最小持仓口径

当前引擎使用交易所 T+1 卖出约束：

```text
hold_days >= 1
```

因此，若 T 日收盘触发止损：

```text
T+1 开盘买入防守资产
T+1 收盘可以生成新的回归信号
最快 T+2 开盘可以卖出防守资产并回归
```

shadow 必须复用生产回放的同一卖出资格判断，不得维护第二套 T+1 口径。

## 每日验收

每日 shadow run 判定为 PASS 需同时满足：

- 数据日期与所有 ETF 最新日期一致。
- `510300/510500/159915/518880/511010` 数据完整。
- `tdx_price_adjustments.csv` 存在且 `510500` 官方折算治理状态可核对。
- 规则路径可解释，无空白 `filter_reason`。
- `final_executable_target` 与回测引擎同日重放结果一致。
- 若存在 `pending_order_after`，次日日志必须能承接该 pending 状态。

若任一项不满足，当日标记为 `shadow_status = FAIL/WARN`，不得输出生产切换建议。

## 周度复盘字段

每周复盘只做执行质量审计，不评价策略收益优劣：

```text
weekly_trade_count
weekly_pending_count
weekly_min_hold_skip_total
weekly_518880_filtered_total
weekly_data_warn_count
weekly_rule_mismatch_count
weekly_operator_override_count
weekly_slippage_bps_mean
notes
```

## 禁止事项

- 不因 shadow 结果调整 20 日动量窗口。
- 不因 shadow 结果调整 `-7%` 止损或 10 日 min_hold。
- 不扩 ETF 池。
- 不新增 cash fallback、波动率缩仓或宏观过滤。
- 不把浏览器手工记录作为唯一审计依据。

## 后续实现建议

建议新增脚本：

```text
/home/yuan/quant_projects/quant_etf/strategy/d_shadow_run_v1.py
```

脚本第一版只做：

1. 读取正式 TDX parquet。
2. 读取实盘状态 JSON。
3. 按冻结规则生成当日 shadow 日志。
4. 写出 JSON/JSONL/CSV/Markdown。
5. 与回测引擎同日重放结果做一致性检查。

HTML 工具可在第二阶段改为读取 `shadow_daily_YYYY-MM-DD.json` 并展示，不在第一阶段承担权威计算。
