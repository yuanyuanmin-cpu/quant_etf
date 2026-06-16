# D Shadow Run 操作员状态闭环 V1

创建日期：2026-06-10

本文定义 `D100 RuleC_clean` shadow run 的操作员状态治理流程。它只负责实盘执行审计和操作流程，不扩 ETF 池、不新增风控机制、不调整 20 日动量窗口。

## 权威边界

`operator_state.json` 是正式账户状态输入。常规 shadow run 只读取它，不会自动覆盖它。

无交易日时，脚本可以生成：

```text
suggested_operator_state_YYYY-MM-DD.json
```

操作员必须显式执行确认命令，才能把建议状态提升为正式状态：

```bash
python3 strategy/d_shadow_run_v1.py --accept-state YYYY-MM-DD
```

首次建立正式状态链时，可以从 genesis 建议状态初始化：

```bash
python3 strategy/d_shadow_run_v1.py --init-state YYYY-MM-DD
```

`--accept-state` 只有在全部自动继承条件满足时才会成功。`--init-state` 只有在不存在 `operator_state.json` 和 `operator_state_history.jsonl`，且建议状态的 `previous_state_hash = "genesis"` 时才会成功。

## 日期语义

输入的 `operator_state.json` 使用精确日期匹配：

```text
operator_state.valid_for_shadow_date == market_data_date
```

如果不匹配，当日 shadow run 标记为 `WARN`，`pass_streak = 0`，并禁止生产动作。

对输入状态来说，`valid_for_pre_open_date` 也精确匹配同一个 `market_data_date`。它表示该状态曾适用于当日开盘前，并被当日收盘后的 shadow 审计读取。

对本次新生成的 `pre_open_plan_YYYY-MM-DD.json` 和 `suggested_operator_state_YYYY-MM-DD.json` 来说，`valid_for_pre_open_date` 会指向下一计划交易日。也就是说：

```text
输入 state：用于审计今天
输出 plan/suggestion：用于准备明天
```

当前实现里，正式输入 state 的 `valid_for_shadow_date` 和 `valid_for_pre_open_date` 保持相同，均等于本次 `market_data_date`。新生成的 plan/suggestion 也保持两者相同，均等于下一交易日。`valid_for_pre_open_date` 是审计元数据，不作为独立生产门禁。

下一交易日由本地 A 股交易日历决定，不按简单周末规则推断。历史回放如果 parquet 里已经有后续交易日，会优先使用 parquet 的共同交易日期；最新收盘日没有未来 parquet 数据时，会使用 `config/a_share_trade_calendar.csv`。

如果本地日历覆盖不足，脚本会明确报错，不能静默退回“只跳周末”。每年交易所公布下一年度休市安排后，应运行：

```bash
python3 data_pipeline/update_a_share_trade_calendar.py --min-end-date YYYY-12-31
```

更新并人工复核 `config/a_share_trade_calendar.csv` 后再提交 Git。

## Hash 与历史链

状态 hash 使用 canonical JSON SHA256：

```python
json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
```

计算 hash 前，会递归排除所有层级中键名为 `state_hash` 的字段。这样 `change_log` 可以保留所属版本的 state hash，而不会形成循环 hash。

`change_log` 每条记录里的 `state_hash` 表示“这条记录所属的最终 `operator_state` 版本 hash”，不是“这条记录最初写入瞬间的状态 hash”。当 `--accept-state` 提升建议状态并重新计算正式状态 hash 时，该值会更新为最终版本 hash。

第一个正式状态使用：

```json
"previous_state_hash": "genesis"
```

每次正式状态提升都会追加 `operator_state_history.jsonl`。`operator_state.json` 只保留最近 5 条 `change_log`，完整历史以 JSONL 为准。

`--accept-state` 或 `--init-state` 成功后，源 `suggested_operator_state_YYYY-MM-DD.json` 会追加 `_accepted_as`，包含：

```text
accepted_at
operator_state_version
operator_state_hash
operator_state_path
history_event
```

建议状态里的原始 hash 可以和最终 `operator_state.json` 的 hash 不同，因为提升时会更新正式状态元数据后再写入正式文件。

## pass_streak

`pass_streak` 是从 `operator_state_history.jsonl` 和当日 shadow run 派生出来的值，不作为正式字段存进 `operator_state.json`。

历史 streak 的权威来源是 history 里内嵌的 `operator_state.change_log[-1].pass_streak`，因为它受 operator state hash 保护。history 顶层 `pass_streak` 只作为冗余快照，必须与内嵌值一致。

如果顶层和内嵌 streak 不一致，或内嵌 operator state hash 校验失败，当日 shadow run 会标记 `WARN`，`pass_streak = 0`，并禁止生产动作。

任一 reset event 都会让 `pass_streak = 0`：

- bootstrap
- `shadow_status` 不是 `PASS`
- `action_required = true`
- `pending_order_after != null`
- 人工 override
- 状态不匹配
- hash/history 校验失败

这里的 `pending_order_after != null` 表示任何 pending 存在都会归零，不只是未执行或 defer 的 pending。

## 人工授权

人工授权使用 `valid_until_date`。有效条件是：

```text
market_data_date <= manual_approval.valid_until_date
```

任何 reset event 都会立即使授权失效。即使授权仍在有效期内，也必须同时满足 `pass_streak >= 3` 才允许生产动作。

## pending 与开盘计划

`pre_open_plan_YYYY-MM-DD.json` 是次日开盘前操作清单。

如果 pending order 未执行：

- `resolution = defer_to_next_day`：pending 延续，`pending_deferred_count += 1`
- `resolution = override_hold` 或 `manual_decision`：pending 结束，streak 归零
- `pending_deferred_count >= 2`：触发 `pending_max_defer_alert = true`

如果 pending order 已按计划执行：

- `pending_status = executed` 且 `resolution = executed`：使用 `actual_execution_YYYY-MM-DD.json` 推进正式 operator_state，streak 归零

## 滑点

当前滑点审计口径：

```text
planned_price_basis = signal_trigger_close
slippage_vs_plan_bps = (actual_filled_price / planned_price - 1) * 10000
```

滑点告警阈值固定为 `5bps`。滑点只进入执行审计，不反向修改策略参数或交易成本假设。
