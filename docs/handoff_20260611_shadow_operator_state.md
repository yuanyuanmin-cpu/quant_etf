# D Shadow Run 与 Operator State 交接 2026-06-11

**Handoff ID:** `HANDOFF_D_SHADOW_OPERATOR_STATE_20260611`  
**生成日期:** 2026-06-11  
**当前分支:** `codex/p0-d-strategy-baseline-20260609`  
**写入本文件前最新代码提交:** `da06762 Localize D shadow run operator reports`  
**前置交接:** `HANDOFF_D_STEP2_ATTRIBUTION_ROBUSTNESS_20260610`  
**当前权威基线:** `D100 RuleC_clean @ 2026-06-09`  
**当前状态:** D100 RuleC_clean shadow run 与 operator_state 闭环已建立；2026-06-11 shadow run 为 PASS，无交易动作，下一步是继续每日 shadow，并在优化研究前保持策略规则冻结。

---

## 新窗口启动顺序

新窗口开始后先阅读：

```text
/home/yuan/quant_projects/quant_etf/docs/handoff_20260611_shadow_operator_state.md
/home/yuan/quant_projects/quant_etf/docs/handoff_20260610_step2_attribution_robustness.md
/home/yuan/quant_projects/quant_etf/docs/d_strategy_current_v1.md
/home/yuan/quant_projects/quant_etf/docs/d_shadow_operator_state_v1.md
/home/yuan/quant_projects/quant_etf/docs/research_d_shadow_run_v1.md
/home/yuan/quant_projects/quant_etf/docs/research_d_v2_split_518880_audit_v1.md
/home/yuan/quant_projects/quant_etf/docs/data_contract.md
```

本文是当前权威上下文。不要从旧实验继续发散；后续研究必须以冻结基线 `D100 RuleC_clean @ 2026-06-09` 为比较基线，单独立项、单独输出、单独写 memo。

---

## Git / 工作区状态

远端仓库：

```text
git@github.com:yuanyuanmin-cpu/quant_etf.git
```

当前分支：

```text
codex/p0-d-strategy-baseline-20260609
```

远端同步状态：

```text
已推送并同步
```

最新提交：

```text
da06762 Localize D shadow run operator reports
d46304d Add D audit preregistration and handoff docs
2243fc6 Add D shadow run operator state workflow
eb18c00 Add Step 2 attribution handoff
6c286c1 Tighten D memo governance notes
```

本轮规则：代码、研究预注册文档、交接文档进 Git；`/home/jovyan/data/research_outputs/quant_etf/` 和 `D:\Quant\data\research_outputs\quant_etf\` 下的生成产物不进 Git。

---

## 冻结基线

当前冻结基线：

```text
D100 RuleC_clean @ 2026-06-09
```

参考文件：

```text
/home/jovyan/data/research_outputs/quant_etf/d100_rulec_clean_baseline_20260609/d100_rulec_clean_reference_nav_20260609.csv
/home/jovyan/data/research_outputs/quant_etf/d100_rulec_clean_baseline_20260609/d100_rulec_clean_reference_trades_20260609.csv
```

基线结果：

```text
CAGR = 22.75%
MDD = -16.58%
Sharpe = 1.10
Calmar = 1.37
trades = 194
```

对齐状态：

```text
max_abs_nav_diff = 1.7763568394002505e-15
trade_exact_signature_match = true
max_abs_target_ratio_diff = 0.0
```

---

## 已完成工作

### Shadow Run / Operator State

新增并已提交：

```text
/home/yuan/quant_projects/quant_etf/strategy/d_shadow_run_v1.py
/home/yuan/quant_projects/quant_etf/docs/d_shadow_operator_state_v1.md
```

关键能力：

- 每日生成 `shadow_daily_YYYY-MM-DD.json`、`shadow_ledger.jsonl/csv`、`shadow_report_YYYY-MM-DD.md`。
- 生成 `pre_open_plan_YYYY-MM-DD.json` 和 `suggested_operator_state_YYYY-MM-DD.json`。
- 正式 `operator_state.json` 只能通过显式命令提升：

```bash
python3 strategy/d_shadow_run_v1.py --init-state YYYY-MM-DD
python3 strategy/d_shadow_run_v1.py --accept-state YYYY-MM-DD
```

- `operator_state` hash 使用 canonical JSON SHA256，递归排除所有层级的 `state_hash` 字段。
- `pass_streak` 从 history 与当日 shadow 派生，不作为正式字段写入 operator state。
- 报告与操作员文档已中文化；机器字段名保持英文稳定。

### V2拆分与518880过滤审计

新增并已提交：

```text
/home/yuan/quant_projects/quant_etf/strategy/d_v2_split_518880_audit_v1.py
/home/yuan/quant_projects/quant_etf/docs/research_d_v2_split_518880_audit_v1.md
```

结论：

- V2拆分支持“执行纪律壳是 V2 贡献主因”，不支持单独优化止损。
- 518880 过滤审计支持“当前过滤更像合理降噪”，不支持立项优化 518880 过滤条件。
- 现有引擎保守 T+1 卖出约束为 `hold_days >= 2`。

---

## 当前 Shadow 状态

输出目录：

```text
/home/jovyan/data/research_outputs/quant_etf/d_shadow_run_v1/
D:\Quant\data\research_outputs\quant_etf\d_shadow_run_v1\
```

最新 shadow run：

```text
market_data_date = 2026-06-11
shadow_status = PASS
final_executable_target = 159915
action_required = false
pending_order_after = null
state_match = true
operator_state_hash_chain_valid = true
pass_streak = 2
production_action_allowed = false
blocking_reasons = ["pass_streak_met", "manual_approval_valid"]
```

规则路径摘要：

```text
当前持仓 = 159915 创业板ETF
510300 close = 4.751
510300 MA200 = 4.698215
MA200 状态 = bull
RuleC 距离 = 17.03%，未触发
单日止损 = false
min_hold 阻断 = false
```

开盘计划：

```text
pre_open_plan_2026-06-12.json
action_required = false
sell = null
buy = null
target_weights = {"159915": 1.0}
pending_max_defer_alert = false
```

重要状态提醒：

```text
operator_state.json 当前仍为 valid_for_shadow_date = 2026-06-11
suggested_operator_state_2026-06-12.json 已生成
auto_inherit_conditions_met = true
```

如果还未执行，下一窗口第一件事应运行：

```bash
cd /home/yuan/quant_projects/quant_etf

docker exec quant_jupyter sh -lc '
cd /home/jovyan/work/quant_etf &&
python3 strategy/d_shadow_run_v1.py --accept-state 2026-06-12
'
```

执行后再确认：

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

预期：

```text
valid_for_shadow_date = 2026-06-12
valid_for_pre_open_date = 2026-06-12
current_holding = 159915
operator_state_version = 3
```

---

## 当前策略定性

当前 D 策略不能被简化为“MA200赚钱”。更准确的归因：

```text
核心收益来源 = 牛市动量轮动 + 熊市防守轮动
基础风控来源 = MA200 + 止损/最小持仓执行壳
尾部治理来源 = RuleC_clean 对 2015 式过热事件的修复
```

需要谨慎：

- RuleC_clean 是 2015 式过热尾部修复，不是已证明的通用风控。
- 20日动量窗口是基于常识的冻结启发式参数，不是后验最优结论。
- 当前 510300 离 MA200 较近，后续可能出现牛熊切换；不要提前改规则，shadow 会按规则生成 pending。
- 当前牛市池三只 20日动量均为负，继续持有 159915 是“最不差”逻辑，不是异常。

---

## 下一步建议

优先级建议：

1. **继续每日 shadow run**
   - 每日收盘后更新数据，跑当天 shadow。
   - 如果 `action_required=false` 且 auto-inherit 条件满足，执行 `--accept-state 下一交易日`。
   - 如果出现 pending、交易、override 或 WARN，先审计状态，不要手工改 JSON。

2. **先做执行质量优化研究，不先调策略参数**
   - 研究实际滑点、开盘成交、分批/VWAP、跳空执行。
   - 只进入执行审计，不反向修改策略参数。

3. **再做机制审计**
   - MA200 临界/切换振荡审计。
   - min_hold、止损后路径、RuleC 非2015区间表现。
   - 所有研究需预注册，不直接改变生产规则。

明确不要做：

- 不要扩 ETF 池。
- 不要新增风控机制。
- 不要调整 20 日动量窗口。
- 不要因为某天 MA200 接近或市场下跌而主观提前切仓。
- 不要手工编辑 `operator_state.json` 或 `operator_state_history.jsonl`；用 `--accept-state` / `--init-state`。

---

## 复现命令

编译检查：

```bash
docker exec quant_jupyter sh -lc "cd /home/jovyan/work/quant_etf && python3 -m py_compile strategy/d_shadow_run_v1.py"
```

每日 shadow run 示例：

```bash
docker exec quant_jupyter sh -lc "
cd /home/jovyan/work/quant_etf &&
python3 strategy/d_shadow_run_v1.py \
  --run-date 2026-06-11 \
  --market-data-date 2026-06-11
"
```

状态确认：

```bash
docker exec quant_jupyter sh -lc "
python3 - <<'PY'
import json
from pathlib import Path
root = Path('/home/jovyan/data/research_outputs/quant_etf/d_shadow_run_v1')
for name in ['operator_state.json', 'shadow_daily_2026-06-11.json', 'pre_open_plan_2026-06-12.json']:
    print('---', name)
    print((root / name).read_text()[:1000])
PY
"
```

Git 检查：

```bash
cd /home/yuan/quant_projects/quant_etf
git status --short --branch
git log --oneline -n 8
```

---

## 新窗口提示词

可以在新对话粘贴：

```text
请先阅读 /home/yuan/quant_projects/quant_etf/docs/handoff_20260611_shadow_operator_state.md，
并以它作为当前权威上下文。

当前状态：
- D100 RuleC_clean @ 2026-06-09 是冻结基线。
- shadow run / operator_state 闭环已实现并提交。
- 2026-06-11 shadow_status = PASS，final_executable_target = 159915，action_required = false，pass_streak = 2。
- suggested_operator_state_2026-06-12.json 已生成；如果还未 accept，下一步先执行 --accept-state 2026-06-12。

下一步不要扩 ETF 池，不要新增风控机制，不要调整 20 日动量窗口。
请继续每日 shadow run 操作闭环；如讨论优化，请优先讨论执行质量/滑点审计，其次机制审计，不要直接改生产规则。
```

---

## 版本漂移警告

本文生成后如果有新提交，以 `git log` 为准。  
如果 `operator_state.json` 的 `valid_for_shadow_date` 与下一次 `market_data_date` 不匹配，不要手工编辑 JSON；先检查是否漏执行上一日 `--accept-state`。  
如果 shadow run 出现 WARN/FAIL，先读 `shadow_daily_YYYY-MM-DD.json` 的 `acceptance.warnings`、`hard_failures`、`state_check` 和 `production_governance`。
