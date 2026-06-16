# D 工程窗口交接：研究实施准备 2026-06-14

**Handoff ID:** `HANDOFF_D_ENGINEERING_RESEARCH_IMPL_READY_20260614`  
**生成日期:** 2026-06-14  
**当前分支:** `codex/p0-d-strategy-baseline-20260609`  
**当前权威基线:** `D100 RuleC_clean @ 2026-06-09`  
**当前工程状态:** shadow/operator_state 执行闭环已可继续；下一步工程重点是周一 pending 执行状态推进，以及承接研究窗口产出的诊断计划。

---

## 新工程窗口启动顺序

新工程窗口先阅读：

```text
/home/yuan/quant_projects/quant_etf/docs/handoff_20260614_engineering_research_impl_ready.md
/home/yuan/quant_projects/quant_etf/docs/handoff_20260612_shadow_pending_20260615.md
/home/yuan/quant_projects/quant_etf/docs/handoff_20260612_shadow_calendar_pass_streak.md
/home/yuan/quant_projects/quant_etf/docs/handoff_20260611_shadow_operator_state.md
/home/yuan/quant_projects/quant_etf/docs/d_shadow_daily_runbook_v1.md
/home/yuan/quant_projects/quant_etf/docs/d_shadow_operator_state_v1.md
/home/yuan/quant_projects/quant_etf/docs/d_strategy_current_v1.md
```

本文是当前工程窗口最新交接。旧 handoff 里关于 `--accept-state 2026-06-12` 的提示已过期。

---

## Git 状态

远端仓库：

```text
git@github.com:yuanyuanmin-cpu/quant_etf.git
```

当前分支：

```text
codex/p0-d-strategy-baseline-20260609
```

最新提交：

```text
03d6753 Clarify shadow execution state workflow
85699c1 Add June 12 shadow pending handoff
843ff45 Fix shadow trading calendar and pass streak audit
50952a3 Ignore local Claude session logs
fe228ed Add Claude audit instructions
33370e6 Add D shadow daily runbook
```

当前已知本地未跟踪文件：

```text
claude_session_20260612_092619.log
```

不要提交该日志。

---

## 当前 Shadow / Operator State

正式输出目录：

```text
/home/jovyan/data/research_outputs/quant_etf/d_shadow_run_v1/
D:\Quant\data\research_outputs\quant_etf\d_shadow_run_v1\
```

当前正式 `operator_state.json`：

```text
valid_for_shadow_date = 2026-06-12
valid_for_pre_open_date = 2026-06-12
current_holding = 159915
operator_state_version = 3
```

已存在：

```text
shadow_daily_2026-06-12.json
pre_open_plan_2026-06-15.json
```

不存在：

```text
suggested_operator_state_2026-06-15.json
```

这说明 2026-06-12 不是无交易自动继承，而是产生了 2026-06-15 开盘 pending。

---

## 2026-06-15 Pending 执行计划

2026-06-12 shadow 结果：

```text
shadow_status = PASS
action_required = true
final_executable_target = 510300
next_shadow_date = 2026-06-15
```

`pre_open_plan_2026-06-15.json`：

```text
sell = 159915
buy = 510300
target_weights = {"510300": 1.0}
pending_order.status = open
```

不要执行：

```bash
python3 strategy/d_shadow_run_v1.py --accept-state 2026-06-15
```

原因：没有 `suggested_operator_state_2026-06-15.json`，且本次是待执行交易，不是无交易继承。

---

## 周一成交后的工程流程

如果 2026-06-15 实际或模拟执行了这笔换仓，收盘后先创建：

```text
/home/jovyan/data/research_outputs/quant_etf/d_shadow_run_v1/actual_execution_2026-06-15.json
```

模拟盘也按真实模拟成交价和费用填写。模拟盘手续费偏高也要如实记录；这是执行审计输入，不反向修改策略成本假设。

然后推进已执行后的正式状态：

```bash
docker exec quant_jupyter sh -lc '
cd /home/jovyan/work/quant_etf &&
python3 strategy/d_shadow_run_v1.py --record-execution-state 2026-06-15
'
```

预期：

```text
valid_for_shadow_date = 2026-06-15
current_holding = 510300
last_trade_date = 2026-06-15
operator_state_version = 4
```

之后再更新 2026-06-15 收盘行情，并跑当天 shadow。

如果 2026-06-15 没有执行 pending，不要使用 `--record-execution-state`；先记录未执行原因，再人工复核。

---

## 本轮新增工程能力

`strategy/d_shadow_run_v1.py` 已增加：

```bash
python3 strategy/d_shadow_run_v1.py --record-execution-state YYYY-MM-DD
```

用途：

- 读取 `pre_open_plan_YYYY-MM-DD.json`
- 读取 `actual_execution_YYYY-MM-DD.json`
- 校验 `pending_status=executed` 和 `resolution=executed`
- 校验计划目标与实际买入目标一致
- 将正式 `operator_state.json` 推进到交易日
- 追加 `operator_state_history.jsonl`

终端输出已增加中文短注释，例如：

```text
market_data_date=2026-06-12 （行情日期：本次用哪天收盘数据审计）
shadow_status=PASS （PASS=检查通过；WARN/FAIL=先停下来复核）
final_executable_target=510300 （最终目标持仓：沪深300ETF）
action_required=True （需要动作：查看下一交易日 pre_open_plan）
production_action_allowed=False （自动生产放行：否，需人工复核/授权）
```

已验证：

```text
python3 -m py_compile strategy/d_shadow_run_v1.py
隔离 /tmp 目录测试 --record-execution-state 2026-06-15 成功
隔离 /tmp 目录测试 shadow 输出中文注释成功
```

---

## 工程窗口与研究窗口分工

研究窗口负责：

```text
头脑风暴
论文启发
机制假设
预注册研究计划
诊断指标设计
```

工程窗口负责：

```text
实现诊断脚本
跑验证
产出 CSV/JSON/Markdown
维护 runbook / handoff
检查 Git 状态
确保不污染生产规则
```

研究窗口产出的计划贴回工程窗口后，工程窗口应先判断：

```text
是否是诊断而非生产规则变更
是否单独立项
输出目录是否独立
是否需要 docs/research_*.md
是否会碰 operator_state 或 shadow 产物
是否需要进入 Git
```

默认研究输出路径：

```text
/home/jovyan/data/research_outputs/quant_etf/<research_name_vN>/
```

默认研究 memo 路径：

```text
/home/yuan/quant_projects/quant_etf/docs/research_<research_name_vN>.md
```

---

## 接下来可能承接的研究计划

当前用户准备在研究窗口讨论：

1. 信号脆弱性诊断
   - MA200 附近牛熊反复
   - 20 日动量第一/第二名差距
   - RuleC 25% 边界
   - min_hold / T+1 / 止损冲突
2. 风险调整动量 rank divergence
   - 当前：20 日收益排名
   - 候选：20 日收益 / 20 日波动
   - 第一阶段只看排名差异，不直接生产化
3. Regime 指标替代审计
   - 当前：510300 MA200
   - 主候选：中证全指 MA200
   - 对照：万得全A MA200、上证指数 MA200
4. RuleC 迟滞机制
5. MA200 buffer / 连续确认机制

工程实现原则：

- 第一轮优先做诊断，不做策略替换。
- 所有研究必须以 `D100 RuleC_clean @ 2026-06-09` 为基线。
- 不扩 ETF 池、不改 20 日窗口、不改生产 shadow。
- 研究脚本单独命名、单独输出、单独 memo。

---

## 新工程窗口提示词

可以直接粘贴：

```text
请先阅读并以此作为当前工程权威上下文：

/home/yuan/quant_projects/quant_etf/docs/handoff_20260614_engineering_research_impl_ready.md

同时参考：
/home/yuan/quant_projects/quant_etf/docs/handoff_20260612_shadow_pending_20260615.md
/home/yuan/quant_projects/quant_etf/docs/handoff_20260612_shadow_calendar_pass_streak.md
/home/yuan/quant_projects/quant_etf/docs/d_shadow_daily_runbook_v1.md
/home/yuan/quant_projects/quant_etf/docs/d_shadow_operator_state_v1.md
/home/yuan/quant_projects/quant_etf/docs/d_strategy_current_v1.md

当前角色：工程执行窗口，不是策略研究窗口。

当前状态：
- 冻结基线是 D100 RuleC_clean @ 2026-06-09。
- 2026-06-12 shadow_status=PASS，但 action_required=true。
- 2026-06-15 有 pending：卖 159915，买 510300。
- 不要执行 --accept-state 2026-06-15。
- 如果 2026-06-15 实际/模拟成交，先填写 actual_execution_2026-06-15.json，再执行 --record-execution-state 2026-06-15。
- 然后更新 2026-06-15 行情并跑当天 shadow。

工程边界：
- 不扩 ETF 池。
- 不新增生产风控。
- 不调整 20 日动量窗口。
- 不改 MA200 / RuleC / -7% 止损 / 10 日 min_hold / T+1 生产逻辑。
- 不手工编辑 operator_state.json 或 operator_state_history.jsonl。
- 数据和 shadow 产物不进 Git。

后续如果我贴研究窗口产出的计划，请先判断它是诊断、机制研究还是生产变更；优先实现独立诊断脚本和研究 memo，不要直接改生产规则。
```

---

## Git 边界

应进 Git：

```text
strategy/*.py 的研究脚本或治理脚本
docs/research_*.md
docs/handoff_*.md
docs/*runbook*.md
config/*.csv 中可审计配置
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
claude_session_*.log
```

