# Research Index

本索引用于快速定位研究主文档、脚本、输出目录和结论。`docs/research_d_*.md` 是长期研究主文档；`docs/research_retrospective_d_*.md` 只用于历史补档，不是事前预注册。

## 总览

| 研究 ID | 类型 | 状态 / 结论 |
|---------|------|-------------|
| `d_step2_attribution_robustness_v1_retrospective` | retrospective | Step2 归因、成本鲁棒性、时间鲁棒性已完成；非事前预注册 |
| `d_v2_split_518880_audit_v1` | 机制审计 | V2 拆分与 518880 过滤审计完成；不改变生产规则 |
| `d_shadow_run_v1` | 执行审计计划 | 计划文档；用于每日 shadow run 与冻结回测引擎一致性审计 |
| `d_rulec_entry_boundary_audit_v1` | 机制准入审计 | `no-go / observe`；不进入 RuleC 迟滞或 entry-state 记忆机制 |
| `d_ma200_break_audit_v1a` | 机制诊断 | 审计 `confirm go`；允许立项 v1b 反事实回测 |
| `d_ma200_break_audit_v1b` | 机制反事实回测 | 审计 `confirm no-go`；停止 MA200 牛转熊确认 / 延迟翻转方向 |
| `d_execution_shell_conflict_audit_v1` | 执行机制审计 | 审计 `confirm go for follow-up preregistration`；不生产化 |
| `d_blind_zone_drawdown_audit_v1` | 机制刻画审计 | 审计 **confirm flag-for-future**（闭环，零生产动作）；near-miss↔slow_grind 连续谱、无 edge、不改止损 |
| `d_momentum_min_hold_block_v1` | retrospective | 路径归档：真实因果、历史无 edge；非预注册 |
| `d_bear_pool_selection_a_v1` | A 通道预注册 | 执行前锁定；研究已转防守后的金/债互切节流，不改变防守时点 |

## 详情

### `d_step2_attribution_robustness_v1_retrospective`

- 文档类型：`research_retrospective_d_*` / 历史补档。
- 主文档：`docs/research_retrospective_d_step2_attribution_robustness_v1.md`。
- 基线：`D100 RuleC_clean @ 2026-06-09`。
- 主脚本：
  - `strategy/d_baseline_attribution_v1.py`
  - `strategy/d_baseline_robustness_v1.py`
  - `strategy/d_baseline_time_robustness_v1.py`
- 输出目录：
  - `/home/jovyan/data/research_outputs/quant_etf/d_baseline_attribution_v1/`
  - `/home/jovyan/data/research_outputs/quant_etf/d_baseline_robustness_v1/`
  - `/home/jovyan/data/research_outputs/quant_etf/d_baseline_time_robustness_v1/`
- 主 memo：各输出目录下的 `decision_memo.md`。
- 备注：历史补档，非事前预注册，不能作为防 HARKing 证据。

### `d_v2_split_518880_audit_v1`

- 文档类型：`research_d_*` / 机制审计。
- 主文档：`docs/research_d_v2_split_518880_audit_v1.md`。
- 基线：`D100 RuleC_clean @ 2026-06-09`。
- 主脚本：`strategy/d_v2_split_518880_audit_v1.py`。
- 输出目录：`/home/jovyan/data/research_outputs/quant_etf/d_v2_split_518880_audit_v1/`。
- 主 memo：
  - `v2_split_decision_memo.md`
  - `bear_518880_filter_audit_memo.md`
- 备注：由 Step2 承接；支持执行壳/过滤机制解释，不支持直接生产化。

### `d_shadow_run_v1`

- 文档类型：`research_d_*` / 执行审计计划。
- 主文档：`docs/research_d_shadow_run_v1.md`。
- 基线：`D100 RuleC_clean @ 2026-06-09`。
- 主脚本：`strategy/d_shadow_run_v1.py`。
- 输出目录：`/home/jovyan/data/research_outputs/quant_etf/d_shadow_run_v1/`。
- 主 memo：`shadow_report_YYYY-MM-DD.md`。
- 备注：权威账本为 Python 生成的 JSON/JSONL/CSV/Markdown，不以浏览器 `localStorage` 为审计源。

### `d_rulec_entry_boundary_audit_v1`

- 文档类型：`research_d_*` / 机制准入审计。
- 主文档：`docs/research_d_rulec_entry_boundary_audit_v1.md`。
- 基线：`D100 RuleC_clean @ 2026-06-09`。
- 主脚本：`strategy/d_rulec_entry_boundary_audit_v1.py`。
- 输出目录：`/home/jovyan/data/research_outputs/quant_etf/d_rulec_entry_boundary_audit_v1/`。
- 主 memo：`decision_memo.md`。
- 备注：23%-27% entry 边界样本不足；不改 RuleC。

### `d_ma200_break_audit_v1a`

- 文档类型：`research_d_*` / 机制诊断。
- 主文档：`docs/research_d_ma200_break_audit_v1a.md`。
- 基线：`D100 RuleC_clean @ 2026-06-09`。
- 主脚本：`strategy/d_ma200_break_audit_v1a.py`。
- 输出目录：`/home/jovyan/data/research_outputs/quant_etf/d_ma200_break_audit_v1a/`。
- 主 memo：`decision_memo.md`。
- 备注：v1a 存在早期防 HARKing commit 链缺口，后续 v1b 已修正流程。

### `d_ma200_break_audit_v1b`

- 文档类型：`research_d_*` / 机制反事实回测。
- 主文档：`docs/research_d_ma200_break_audit_v1b.md`。
- 基线：`D100 RuleC_clean @ 2026-06-09`。
- 主脚本：`strategy/d_ma200_break_audit_v1b.py`。
- 输出目录：`/home/jovyan/data/research_outputs/quant_etf/d_ma200_break_audit_v1b/`。
- 主 memo：
  - `decision_memo.md`
  - `audit_report.md`
- 备注：N=3 主配置 G2/G3 失败；N=2 / buffer sensitivity 不救主配置。

### `d_execution_shell_conflict_audit_v1`

- 文档类型：`research_d_*` / 执行机制审计。
- 主文档：`docs/research_d_execution_shell_conflict_audit_v1.md`。
- 基线：`D100 RuleC_clean @ 2026-06-09`。
- 主脚本：`strategy/d_execution_shell_conflict_audit_v1.py`。
- 输出目录：`/home/jovyan/data/research_outputs/quant_etf/d_execution_shell_conflict_audit_v1/`。
- 主 memo：`decision_memo.md`。
- 备注：P2 blind-zone 日期口径已由 `8db9621` 修复并审计复核；下一步须另立具体路径预注册。

### `d_blind_zone_drawdown_audit_v1`

- 文档类型：`research_d_*` / 机制刻画审计。
- 主文档：`docs/research_d_blind_zone_drawdown_audit_v1.md`（预注册+结果+审计定论，全闭环）。
- 基线：`D100 RuleC_clean @ 2026-06-09`。
- 主脚本：`strategy/d_blind_zone_drawdown_audit_v1.py`（已实现，commit `3e46234`）。
- 输出目录：`/home/jovyan/data/research_outputs/quant_etf/d_blind_zone_drawdown_audit_v1/`。
- 主 memo：`decision_memo.md`（+ `gate_results.json` / `blind_zone_independent_episodes.csv` / `merge_decisions.csv`，均非 repo）。
- 备注：审计 `confirm flag-for-future`（零生产动作，可归档）。证据链：预注册锁定 `8768dac`→实现+回填 `3e46234`→审计定论。G3=53.65%<70%(−5%)，但 near-miss↔slow_grind 连续谱（三切点 33.90/53.65/75.05 高度敏感）⇒ 无 edge、不应改止损；纯描述、G4 零反事实/G5 零参数建议经审计文级核查。唯一 finding P3（segment 代理，仅脚本复用须修）。

### `d_momentum_min_hold_block_v1`

- 文档类型：`research_retrospective_d_*` / 事后补档。
- 主文档：`docs/research_retrospective_d_momentum_min_hold_block_v1.md`。
- 基线：`D100 RuleC_clean @ 2026-06-09`。
- 主脚本：无（只读后验执行壳审计既有产物）。
- 输出目录：`/home/jovyan/data/research_outputs/quant_etf/d_execution_shell_conflict_audit_v1/`（数据源）。
- 主 memo：本文档自身。
- 备注：关闭 `momentum_min_hold_block` 方向；判定真实因果、历史无 edge，区别于"噪声路径"；非预注册、非防 HARKing 证据。

### bear_pool_selection_b2

- 文档类型：scratch 协议 + B2 裁决 + handoff 审计结论；污染探索，不是 A 通道预注册主文档。
- 协议文件：scratch/b2_protocol_bear_pool_selection_v1.md。
- B1 记录：scratch/b1_bear_pool_selection_v1.md。
- 污染登记：scratch/b2_pollution_log.md。
- 研究员裁决：scratch/verdict_bear_pool_selection_b2_final.md。
- 审计结论：docs/handoffs/handoff_20260624_audit_bear_pool_b2_verdict.md。
- 主脚本：strategy/b2_peek_bear_pool_selection_v1.py。
- 输出目录：/home/jovyan/data/research_outputs/quant_etf/b2_peek_bear_pool_selection_v1/。
- 备注：审计允许进入 A 通道筹备，但仅为 candidate 资格；edge 定性为已转防守后避险资产选择的机会成本，不是防止熊市流血；A 预注册必须重新盲设 gate，不得继承 B2 数值，并须第二轮审计复核 gate 实际执行。


### `d_bear_pool_selection_a_v1`

- 文档类型：`research_d_*` / A 通道预注册。
- 主文档：`docs/research_d_bear_pool_selection_a_v1.md`。
- 基线：`D100 RuleC_clean @ 2026-06-09`。
- 主脚本：`strategy/d_bear_pool_selection_a_v1.py`（待实现）。
- 输出目录：`/home/jovyan/data/research_outputs/quant_etf/d_bear_pool_selection_a_v1/`（待生成）。
- 备注：研究对象限定为已转防守后 `518880` / `511010` 互切；候选 gate 基于 `USDCNH` 20 日变化与 10Y 国债收益率 20 日变化的 PIT regime confirmation。预注册披露 B2 污染，但禁止把 B2 数值或 leg 明细作为 gate 依据；实现前需第二轮审计复核 gate 盲设。

## 使用说明

- 新研究进入执行前预注册时，先新增 `docs/research_d_<name>_vN.md`，并同步添加本索引条目。
- 研究跑完回填结果或审计定论后，同步更新本索引的状态 / 结论。
- handoff 是本地交接，不作为长期主入口；长期引用应优先指向本索引和对应主文档。
