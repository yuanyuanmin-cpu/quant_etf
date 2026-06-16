# RuleC Entry Boundary Audit V1

**研究名:** `d_rulec_entry_boundary_audit_v1`  
**生成日期:** 2026-06-15  
**基线:** `D100 RuleC_clean @ 2026-06-09`  
**性质判定:** 独立诊断 / 机制研究准入审计，不是生产变更。  

## 结论

本轮不进入 RuleC 迟滞或 entry-state 记忆机制的预注册生产化研究，判定为：

```text
no-go / observe
```

原因是三项 go/no-go 门槛中只有压力窗口覆盖通过，RuleC 25% entry 边界样本密度和 24/26 固定锚点翻转敏感度都不足：

| Gate | 结果 | 门槛 | 是否通过 |
|---|---:|---:|---:|
| `boundary_23_27_entry_count` | 3 | `>= 8` | 否 |
| `stress_expanded_unique_entry_count` | 27 | `>= 3` | 是 |
| `flip_vs_24_plus_26_count` | 1 | `>= 5` | 否 |

三项必须全部满足才继续预注册 RuleC 迟滞或 entry-state 记忆机制；当前不满足。

## 工程边界

本轮只新增独立研究脚本和独立研究 memo：

```text
strategy/d_rulec_entry_boundary_audit_v1.py
docs/research_d_rulec_entry_boundary_audit_v1.md
```

未改动：

- 生产 RuleC 逻辑
- shadow run
- `operator_state.json` / `operator_state_history.jsonl`
- ETF 池
- 20 日动量窗口
- MA200 / -7% 止损 / 10 日 min_hold / T+1

研究输出目录为：

```text
/home/jovyan/data/research_outputs/quant_etf/d_rulec_entry_boundary_audit_v1/
```

数据和研究输出不进 Git。

## 输出文件

主输出：

```text
event_table.csv
summary.csv
decision_memo.md
```

辅助观察输出：

```text
same_target_confirmation_days.csv
min_hold_blocked_wanted_entries.csv
daily_rulec_boundary_days.csv
current_holding_rulec_freshness.csv
```

校验输出：

```text
rulec_alignment_exceptions.csv
stress_windows_expanded.csv
generated_rulec_clean_trades.csv
generated_rulec_clean_nav.csv
generated_rulec_clean_annual_returns.csv
audit_metadata.json
```

## 分母定义

RuleC 主分母是实际执行的牛市 entry 事件：

```text
target != current_code
未被 min_hold 拦截
target in 510300 / 510500 / 159915
```

`518880/511010` 不进入 RuleC 分母。原因是 RuleC 是牛市股票 ETF 过热降仓机制，熊市防守池不适用。

`target == current_code` 的同标的确认日只输出到观察表，不进入 go/no-go。当前生产状态机是 entry-only：同标的持仓期间不主动半仓，也不主动补满。

## 固定压力窗口

本轮按执行前计划固化以下窗口，并在诊断里前后各扩展 20 个交易日：

| Window | Raw Start | Raw End | Expanded Start | Expanded End |
|---|---:|---:|---:|---:|
| `2015_crash` | 2015-06-15 | 2015-08-26 | 2015-05-18 | 2015-09-25 |
| `2018_full` | 2018-01-01 | 2018-12-31 | 2017-12-04 | 2019-01-29 |
| `2021_d100_mdd` | 2021-02-10 | 2021-03-10 | 2021-01-12 | 2021-04-08 |
| `2021_full` | 2021-01-01 | 2021-12-31 | 2020-12-04 | 2022-02-07 |
| `2022_full` | 2022-01-01 | 2022-12-31 | 2021-12-06 | 2023-02-06 |
| `2024_full` | 2024-01-01 | 2024-12-31 | 2023-12-04 | 2025-02-06 |

压力窗口命中按 signal date 标记，因为 RuleC distance 是在信号日收盘计算；`entry_date` 保留在事件表中用于 T+1 审计。

## 测试计划（执行前定版）

> 本节由 `research_d_RuleC_Entry_Boundary_Audit.md`（执行前计划草稿）合并而来，记录跑脚本前约定的核查项。下方「验证结果」是这些核查项的执行结果。

- 事件对齐：entry event 数量能与冻结基线 trades 解释一致。
- RuleC 对齐：`distance_to_own_ma200 > 25%` 应对应 `target_ratio = 0.5`，否则列入异常。
- 数据口径：确认 `510500` 使用正式调整后价格，并检查调整审计文件状态。
- 压力窗口：人工抽查每个窗口扩展前后的 tag 是否按交易日扩展。
- 当前持仓新鲜度：只作为观察输出，不改变当日操作或 shadow 状态。

### 假设与边界（执行前定版）

- 本轮不改生产规则，不写 shadow run，不扩 ETF 池，不调 20 日动量窗口。
- `24/25/26` 是固定诊断锚点，不用于选新阈值。
- 当前持仓 RuleC 新鲜度只回答「若今天重新 entry 是否同仓位」，不构成操作建议。

## 验证结果

已执行：

```bash
PYTHONPYCACHEPREFIX=/tmp/quant_etf_pycache python3 -m py_compile strategy/d_rulec_entry_boundary_audit_v1.py

docker exec quant_jupyter sh -lc '
cd /home/jovyan/work/quant_etf &&
PYTHONPYCACHEPREFIX=/tmp/quant_etf_pycache python3 -m py_compile strategy/d_rulec_entry_boundary_audit_v1.py
'

docker exec quant_jupyter sh -lc '
cd /home/jovyan/work/quant_etf &&
python3 strategy/d_rulec_entry_boundary_audit_v1.py
'
```

关键校验：

| 校验项 | 结果 |
|---|---:|
| RuleC entry events | 103 |
| generated bull trades | 103 |
| generated total trades | 194 |
| frozen reference trades | 194 |
| reference trade row mismatch | 0 |
| RuleC alignment exceptions | 0 |
| 510500 adjustment status | `applied` |

`distance_to_own_ma200 > 25%` 与 `target_ratio = 0.5` 对齐；未发现 RuleC 触发口径异常。

## 解读

本轮结果说明：RuleC 的历史有效性仍主要来自少数高过热 entry，而不是大量 25% 附近边界事件。23%-27% entry 样本只有 3 次，且 24/26 固定锚点合计只会造成 1 次仓位翻转；这不足以支持继续设计更复杂的 RuleC 迟滞或 entry-state 记忆机制。

辅助观察表仍可后续阅读，尤其是：

- `same_target_confirmation_days.csv`：观察持仓期间若重新 entry 是否会改变仓位。
- `min_hold_blocked_wanted_entries.csv`：观察被 min_hold 拦截的想换仓事件。
- `daily_rulec_boundary_days.csv`：观察全日度 23%-27% 边界密度，但不把它误读为实际 entry 分母。
- `current_holding_rulec_freshness.csv`：只回答“若审计截止日重新 entry 是否同仓位”，不构成操作建议。

## 后续建议

当前不建议立刻研究 RuleC 迟滞或 25% 阈值替换。若继续做 RuleC 方向，应保持为解释性诊断，例如复盘已触发的高过热 entry，而不是引入新的生产风控机制。
