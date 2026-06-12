# D Shadow 2026-06-12 Pending 执行交接

**Handoff ID:** `HANDOFF_D_SHADOW_PENDING_20260615_20260612`  
**生成日期:** 2026-06-12  
**当前分支:** `codex/p0-d-strategy-baseline-20260609`  
**当前权威基线:** `D100 RuleC_clean @ 2026-06-09`

## 当前结论

2026-06-12 的 shadow run 已完成，结果为：

- `shadow_status = PASS`
- `action_required = true`
- `final_executable_target = 510300`
- `pending_order_after` 已生成
- `next_shadow_date = 2026-06-15`

因此：

- 不要执行 `--accept-state 2026-06-15`
- 不要手工编辑 `operator_state.json` 或 `operator_state_history.jsonl`
- 这不是策略优化，只是冻结规则下的正常 pending 执行

## 已核实状态

数据覆盖已更新到 2026-06-12：

- `510300`
- `510500`
- `159915`
- `518880`
- `511010`

当前 `operator_state.json` 仍为：

- `valid_for_shadow_date = 2026-06-12`
- `valid_for_pre_open_date = 2026-06-12`
- `current_holding = 159915`
- `operator_state_version = 3`

## 周一开盘计划

`pre_open_plan_2026-06-15.json` 显示：

- 卖出 `159915`
- 买入 `510300`
- 目标权重 `{"510300": 1.0}`
- `pending_order.status = open`

## 周一收盘后的动作

如果 2026-06-15 实际执行了这笔换仓，收盘后补齐：

```text
actual_execution_2026-06-15.json
```

模拟盘也按模拟盘真实成交价和费用填写；模拟盘手续费偏高也要如实记录，这只进入执行审计，不反向修改策略成本假设。

然后先推进已执行后的正式状态：

```bash
docker exec quant_jupyter sh -lc '
cd /home/jovyan/work/quant_etf &&
python3 strategy/d_shadow_run_v1.py --record-execution-state 2026-06-15
'
```

确认 `operator_state.json` 已变为：

```text
valid_for_shadow_date = 2026-06-15
current_holding = 510300
last_trade_date = 2026-06-15
```

最后按当天行情再跑 2026-06-15 shadow，让系统根据实际成交和券商持仓继续审计。

## 不变边界

本交接不改变：

- ETF 池
- 风控机制
- 20 日动量窗口
- MA200 / RuleC / -7% 止损 / 10 日 min_hold / T+1 逻辑
- `operator_state` 的手工编辑流程
