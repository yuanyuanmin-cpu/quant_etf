# D Shadow Run 每日操作手册 V1

适用对象：每天收盘后跑 D100 RuleC_clean shadow run 的操作员。  
目标：用最少判断，把“今天要不要交易、状态账本要不要推进”跑清楚。

本文只讲日常操作，不讲策略优化。

## 一句话流程

```text
先更新行情数据 → 跑当天 shadow → 看 PASS/WARN/FAIL 和 action_required → 无交易就 accept 下一天状态 → 有交易/异常就停下来复核
```

不要手工改 `operator_state.json` 或 `operator_state_history.jsonl`。

## 路径

代码目录：

```bash
/home/yuan/quant_projects/quant_etf
```

容器内代码目录：

```bash
/home/jovyan/work/quant_etf
```

shadow 输出目录：

```bash
/home/jovyan/data/research_outputs/quant_etf/d_shadow_run_v1/
```

Windows 查看路径：

```text
D:\Quant\data\research_outputs\quant_etf\d_shadow_run_v1\
```

## 每天收盘后怎么跑

### 1. 先更新行情数据

先用你当前的数据更新流程，把 TDX parquet 更新到当天收盘。

关键要求：

```text
510300 / 510500 / 159915 / 518880 / 511010 都要更新到同一天
```

如果数据没更新齐，shadow run 可能 WARN 或 FAIL，不要硬解释成策略信号。

### 1.5 交易日历不用每天更新

下一交易日不是按“跳过周末”推断，而是读本地 A 股交易日历：

```text
config/a_share_trade_calendar.csv
```

这个文件进 Git，是可审计配置，不是每日行情产物。每日 shadow run 不联网查日历。

每年交易所公布下一年度休市安排后，才需要更新一次：

```bash
cd /home/yuan/quant_projects/quant_etf

docker exec quant_jupyter sh -lc '
cd /home/jovyan/work/quant_etf &&
python3 data_pipeline/update_a_share_trade_calendar.py --min-end-date 2026-12-31
'
```

把 `--min-end-date` 改成你要覆盖的年底日期；例如维护 2027 年日历时，用 `2027-12-31`。这件事必须在当年最后一个交易日前完成，否则最后一个交易日收盘后要生成下一年首个交易日时会被 fail-closed 硬报错卡住。更新后人工看一眼春节、国庆、端午这些关键休市日，再提交 Git。

如果日历覆盖不足，脚本会直接报错。不要手工改 `operator_state.json` 绕过去，先更新交易日历。

### 2. 跑当天 shadow

把日期改成当天交易日。比如跑 2026-06-11：

```bash
cd /home/yuan/quant_projects/quant_etf

docker exec quant_jupyter sh -lc '
cd /home/jovyan/work/quant_etf &&
python3 strategy/d_shadow_run_v1.py \
  --run-date 2026-06-11 \
  --market-data-date 2026-06-11
'
```

正常会看到类似：

```text
shadow_status=PASS
final_executable_target=159915
action_required=False
production_action_allowed=False
```

## 怎么看结果

每天优先看这几个字段：

```text
shadow_status
final_executable_target
action_required
pending_order_after
pass_streak
production_action_allowed
```

报告文件在：

```text
shadow_report_YYYY-MM-DD.md
```

开盘计划在：

```text
pre_open_plan_下一交易日.json
```

建议状态在：

```text
suggested_operator_state_下一交易日.json
```

## 三种常见情况

### 情况 A：PASS 且 action_required=false

意思：

```text
今天不用交易，当前持仓和策略目标一致。
```

这时要把状态推进到下一交易日。

比如 2026-06-11 跑完后，生成了 `suggested_operator_state_2026-06-12.json`，就执行：

```bash
cd /home/yuan/quant_projects/quant_etf

docker exec quant_jupyter sh -lc '
cd /home/jovyan/work/quant_etf &&
python3 strategy/d_shadow_run_v1.py --accept-state 2026-06-12
'
```

然后确认：

```bash
docker exec quant_jupyter sh -lc '
python3 - <<PY
import json
from pathlib import Path
p = Path("/home/jovyan/data/research_outputs/quant_etf/d_shadow_run_v1/operator_state.json")
s = json.loads(p.read_text())
print("valid_for_shadow_date =", s["valid_for_shadow_date"])
print("valid_for_pre_open_date =", s["valid_for_pre_open_date"])
print("current_holding =", s["current_holding"])
print("operator_state_version =", s["operator_state_version"])
PY
'
```

你应该看到：

```text
valid_for_shadow_date = 下一交易日
valid_for_pre_open_date = 下一交易日
```

### 情况 B：PASS 且 action_required=true

意思：

```text
今天收盘后产生了换仓计划，明天开盘前需要看 pre_open_plan。
```

这时不要直接 `--accept-state`。

你要看：

```text
pre_open_plan_YYYY-MM-DD.json
```

重点看：

```text
sell
buy
target_weights
operator_checklist
```

如果第二天实际交易了，收盘后要回填 `actual_execution_YYYY-MM-DD.json`，再让系统根据实际成交和券商持仓推进状态。

### 情况 C：WARN 或 FAIL

意思：

```text
今天不能当成正常可执行结果。
```

先不要交易，也不要 `--accept-state`。

先看：

```text
shadow_daily_YYYY-MM-DD.json
```

重点看：

```text
acceptance.warnings
acceptance.hard_failures
state_check
production_governance
```

常见原因：

- 数据没更新到同一天
- 忘了执行上一日 `--accept-state`
- `operator_state.json` 日期不匹配
- hash/history 链不匹配
- `pass_streak` 历史快照和 hash 保护的内嵌值不一致
- 本地 A 股交易日历覆盖不足
- 使用了 bootstrap 状态
- replay 对齐失败

遇到 WARN/FAIL，先停下来复核，不要手动改 JSON。

## 每天最容易忘的事

最容易忘的是：

```text
PASS 且 action_required=false 后，要执行 --accept-state 下一交易日
```

如果忘了，第二天会出现：

```text
valid_for_shadow_date 不匹配
```

这不是策略问题，是状态账本没有推进。

## 什么时候绝对不要 accept

这些情况不要执行 `--accept-state`：

- `shadow_status` 不是 `PASS`
- `action_required=true`
- 有 `pending_order_after`
- 你实际手动交易过，但系统不知道
- 券商真实持仓和 shadow 不一致
- 报告里提示 hash/history 链无效
- 有 WARN/FAIL 还没查清楚

## 怎么理解 production_action_allowed

`production_action_allowed=false` 不一定是坏事。

它通常表示：

```text
连续 PASS 还没满 3 天，或者还没有人工 approval。
```

当前阶段主要看：

```text
shadow_status 是否 PASS
action_required 是否 false
state_match 是否 true
hash_chain 是否 true
```

## 当前规则护栏

日常 shadow run 不允许顺手做这些事：

- 不扩 ETF 池
- 不新增风控机制
- 不调整 20 日动量窗口
- 不因为 MA200 接近就提前切仓
- 不因为当天亏损就手动改策略
- 不手工编辑 `operator_state.json`
- 不手工编辑 `operator_state_history.jsonl`

## 最短操作清单

每天只记这版：

```text
1. 更新 parquet 到当天
2. 跑 python3 strategy/d_shadow_run_v1.py --run-date 今天 --market-data-date 今天
3. 看 shadow_status 和 action_required
4. 如果 PASS + 无交易：--accept-state 下一交易日
5. 如果有交易或 WARN/FAIL：停下来复核，不手改 JSON
```
