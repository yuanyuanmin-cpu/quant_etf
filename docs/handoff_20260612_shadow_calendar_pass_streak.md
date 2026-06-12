# D Shadow Run 日历与 pass_streak 维护交接 2026-06-12

**Handoff ID:** `HANDOFF_D_SHADOW_CALENDAR_PASS_STREAK_20260612`  
**生成日期:** 2026-06-12  
**当前分支:** `codex/p0-d-strategy-baseline-20260609`  
**当前权威基线:** `D100 RuleC_clean @ 2026-06-09`  
**前置交接:** `docs/handoff_20260611_shadow_operator_state.md`、`docs/handoff_20260610_step2_attribution_robustness.md`  
**当前状态:** D100 RuleC_clean shadow run 可继续每日运行；本轮只完成执行治理维护，不改策略规则。

---

## 新窗口启动顺序

新窗口先阅读：

```text
/home/yuan/quant_projects/quant_etf/docs/handoff_20260612_shadow_calendar_pass_streak.md
/home/yuan/quant_projects/quant_etf/docs/handoff_20260611_shadow_operator_state.md
/home/yuan/quant_projects/quant_etf/docs/handoff_20260610_step2_attribution_robustness.md
/home/yuan/quant_projects/quant_etf/docs/d_shadow_daily_runbook_v1.md
/home/yuan/quant_projects/quant_etf/docs/d_shadow_operator_state_v1.md
/home/yuan/quant_projects/quant_etf/docs/research_d_shadow_run_v1.md
```

本文是当前最新权威上下文。旧 handoff 中关于“还需执行 `--accept-state 2026-06-12`”的提示已过期；以落盘 `operator_state.json` 和 `operator_state_history.jsonl` 为准。

---

## 本轮维护包

本轮目标：

```text
交易日历修复 + pass_streak 加固 + 清理死代码/日期字段文档
```

明确未做：

- 不扩 ETF 池
- 不新增风控机制
- 不调整 20 日动量窗口
- 不改 MA200、RuleC、-7% 止损、10 日 min_hold、T+1 逻辑
- 不改 operator_state 的 accept/init/approval 治理流程

关键改动：

- `strategy/d_shadow_run_v1.py`
  - `next_business_date()` 不再只跳周末。
  - 历史回放优先用 ETF parquet 的共同交易日期。
  - 最新收盘日没有未来 parquet 时，fallback 到本地 A 股交易日历。
  - 本地日历覆盖不足时硬报错，不静默退回“只跳周末”。
  - `pass_streak` 以内嵌、受 hash 保护的 `operator_state.change_log[-1].pass_streak` 为权威；history 顶层 `pass_streak` 只作为一致性校验。
  - 顶层和内嵌 streak 不一致，或内嵌 state hash 失配时，`shadow_status=WARN`、`pass_streak=0`、`production_action_allowed=false`。
  - 已删除旧的 `count_consecutive_pass_days()` / ledger 连续 PASS 死代码。
- `config/a_share_trade_calendar.csv`
  - 本地 A 股开市日历，覆盖 `1990-12-19` 到 `2026-12-31`。
  - 这是可审计配置，进 Git；不是每日行情产物。
- `data_pipeline/update_a_share_trade_calendar.py`
  - 年度日历更新工具。
  - 只有显式运行时才 import AkShare；每日 shadow run 不联网。
- `docs/d_shadow_daily_runbook_v1.md`
  - 增加交易日历年度维护说明。
  - 明确下一年度日历必须在当年最后一个交易日前更新。
- `docs/d_shadow_operator_state_v1.md`
  - 补充日期字段当前语义和 pass_streak 权威来源。

---

## 审计与验证

Codex 已验证：

```text
python3 -m py_compile strategy/d_shadow_run_v1.py data_pipeline/update_a_share_trade_calendar.py
```

日期测试通过：

```text
2026-06-12 -> 2026-06-15
2026-06-18 -> 2026-06-22
2026-06-19 -> 2026-06-22
超出日历覆盖时抛 ValueError，提示更新本地日历
```

pass_streak 测试通过：

```text
正常 2026-06-11 隔离回归：PASS，pass_streak=2，history_valid=true
篡改 history 顶层 pass_streak：WARN，pass_streak=0，production_action_allowed=false
```

Claude 只读审计报告：

```text
/tmp/claude_audit_shadow_calendar_pass_streak_20260612.md
```

Claude 结论：

```text
未发现 P0/P1 阻塞问题。
当前可以继续每日 shadow run。
交易日历 fallback 与 pass_streak 加固实现正确、fail-closed。
未触碰任何策略规则。
```

Claude 建议中已采纳：

```text
在 runbook 中补充“下一年度交易日历必须在当年最后一个交易日前更新”。
```

暂不处理：

- `next date 来源（prices/calendar）` 写入 daily json：可选审计增强，不阻塞。
- pass_streak 单元测试：当前已有临时目录实测，可后续补自动化测试，不阻塞。

---

## 当前落盘 Shadow / Operator State

正式输出目录：

```text
/home/jovyan/data/research_outputs/quant_etf/d_shadow_run_v1/
D:\Quant\data\research_outputs\quant_etf\d_shadow_run_v1\
```

当前 `operator_state.json`：

```text
valid_for_shadow_date = 2026-06-12
valid_for_pre_open_date = 2026-06-12
operator_state_version = 3
state_hash = sha256:3f67c034a1488fe37b3ea1a5a8cc7e0e0f6adb696cd96891873d1310a769f819
```

当前 `operator_state_history.jsonl`：

```text
history_rows = 3
last_event = accept_state
last_valid_for_shadow_date = 2026-06-12
last_pass_streak = 2
accepted_at = 2026-06-11T23:14:02.265400+08:00
```

最新已存在 shadow daily：

```text
shadow_daily_2026-06-11.json
shadow_status = PASS
final_executable_target = 159915
action_required = false
pass_streak = 2
next_shadow_date = 2026-06-12
```

当前行情 parquet 覆盖：

```text
latest_common_date = 2026-06-11
510300 / 510500 / 159915 / 518880 / 511010 均到 2026-06-11
```

因此，新窗口下一步不是 accept 06-12，而是：

1. 先用日常流程更新 parquet 到 `2026-06-12`。
2. 再跑 `2026-06-12` shadow。

---

## 新窗口每日命令

确认行情覆盖：

```bash
docker exec quant_jupyter sh -lc '
cd /home/jovyan/work/quant_etf &&
python3 - <<PY
from strategy.d_shadow_run_v1 import inspect_price_data
from config.paths import TDX_DAILY_DIR
coverage, checks, _ = inspect_price_data(TDX_DAILY_DIR)
print(checks)
print(coverage[["code", "last_date", "rows"]].to_string(index=False))
PY
'
```

如果 parquet 已更新到 `2026-06-12`，跑：

```bash
cd /home/yuan/quant_projects/quant_etf

docker exec quant_jupyter sh -lc '
cd /home/jovyan/work/quant_etf &&
python3 strategy/d_shadow_run_v1.py \
  --run-date 2026-06-12 \
  --market-data-date 2026-06-12
'
```

如果结果是 `PASS + action_required=false`，再执行：

```bash
docker exec quant_jupyter sh -lc '
cd /home/jovyan/work/quant_etf &&
python3 strategy/d_shadow_run_v1.py --accept-state 下一交易日
'
```

注意：下一交易日应由 shadow 输出的 `suggested_operator_state_YYYY-MM-DD.json` 文件名和 `next_shadow_date` 决定，不要手算。

如果 `WARN/FAIL/action_required=true/pending_order_after != null`，停下来复核，不要手工改 `operator_state.json` 或 `operator_state_history.jsonl`。

---

## Git 边界

应进 Git：

```text
strategy/d_shadow_run_v1.py
config/a_share_trade_calendar.csv
data_pipeline/update_a_share_trade_calendar.py
docs/d_shadow_daily_runbook_v1.md
docs/d_shadow_operator_state_v1.md
docs/handoff_20260612_shadow_calendar_pass_streak.md
```

不进 Git：

```text
/home/jovyan/data/research_outputs/quant_etf/
D:\Quant\data\research_outputs\quant_etf\
/home/jovyan/data/processed/
*.parquet
shadow_daily_*.json
shadow_report_*.md
operator_state.json
operator_state_history.jsonl
```

当前工作区还有一些与本轮维护无关的未跟踪本地文件，不要误提交：

```text
claude_session_20260612_092619.log
tools/codex_session_manager.cmd
tools/codex_session_manager.ps1
tools/codex_session_manager_README.md
tools/fix_codex_mirror_session_names.ps1
tools/refresh_codex_mirror_session_index.ps1
tools/restore_codex_custom_to_openai.ps1
tools/sync_codex_provider_sessions.ps1
```

---

## 后续优化讨论边界

影子系统继续按每日流程运行，遇到 WARN/FAIL/action_required 再处理。

后续如果进入优化研究，建议顺序：

1. 执行质量与滑点审计。
2. MA200 边界和牛熊切换审计。
3. min_hold / stop / RuleC 机制审计。
4. 最后才讨论 ETF 池或信号结构。

所有优化研究必须单独预注册、单独输出、单独 memo；不得在 shadow run 日常维护里顺手改策略。
