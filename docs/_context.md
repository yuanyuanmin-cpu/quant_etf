# 当前阅读优先级（每次更新后维护此文件）

历史研究和输出查找入口：`docs/research_index.md`。

## 最新交接文档
- docs/handoffs/handoff_20260624_audit_bear_pool_b2_verdict.md  ← bear_pool_selection B2 审计结论：三项复核全部通过，允许进入 A 通道筹备；A gate 需第二轮实测复核；本地 handoff，进 git
- docs/handoffs/handoff_20260619_research_blind_zone_v1_closed.md  ← 最新（blind_zone 漏网区刻画 v1 全流程闭环：预注册锁定 `8768dac`→实现+结果回填 `3e46234`→审计 `confirm flag-for-future`；零生产动作；防 HARKing 链经独立复核完整；本地 handoff，不进 git）
- docs/handoffs/handoff_20260619_engineering_to_audit_blind_zone.md  ← blind_zone 开发→审计交接（本地，不进 git）
- docs/handoffs/handoff_20260619_research_to_engineering_blind_zone_impl.md  ← blind_zone 研究→开发实现交接（本地，不进 git）
- docs/handoffs/handoff_20260618_research_execution_shell_conflict_audit_v1_closed.md  ← 执行壳冲突审计 v1 全流程闭环：审计 confirm go for follow-up preregistration；blind_zone 即其授权的 follow-up；本地 handoff，不进 git
- docs/handoffs/handoff_20260617_research_ma200_v1b_nogo_closed.md  ← v1b 全流程闭环：预注册→实现→回测→审计 confirm no-go；方向关闭并归档；本地 handoff，不进 git
- docs/handoffs/handoff_20260617_engineering_to_audit_ma200_v1b.md  ← v1b 开发 + 独立审计完成（本地 handoff，不进 git）
- docs/handoffs/handoff_20260617_research_ma200_v1b_preregister_locked.md  ← v1b 预注册 + 防 HARKing 背景
- docs/handoffs/handoff_20260616_research_ma200_v1a_go_committed.md  ← v1a go 已 commit
- docs/handoffs/handoff_20260614_engineering_research_impl_ready.md
- docs/handoffs/handoff_20260612_shadow_pending_20260615.md

## 当前研究状态
- **bear_pool_selection A v1 预注册已 commit，待开发**。`docs/research_d_bear_pool_selection_a_v1.md` 含完整【执行前锁定 - 预注册】区，已通过两轮研究员头脑风暴 + 字段一致性自查 + GPT/Kimi 多方评审，覆盖：CN10Y PIT 前置验证（G0 硬门槛）、`gate_touched_switch_count` 精确定义、`current_asset` 时点定义、`gate_reason` / `execution_status` 两列正交、regime 强度诊断列、fallback 与 gate 优先级、第二轮审计清单。最近 commits：`7e5ecd4`(预注册) → `1c98ec4`(gate 澄清) → `9f8d331`(输出收紧) → `1e53e0d`(execution status)。**下一步：开发工程师按 CLAUDE_DEV.md Phase 0(G0 数据前置验证) 顺序实施 `strategy/d_bear_pool_selection_a_v1.py`**；G0 验证失败即 invalid / data no-go，不进入后续阶段。开发完成后需研究员判读 + 审计员第二轮 gate 盲设复核，才能成为 candidate；本轮不直接授权生产规则变更。
- **bear_pool_selection B2 已审计通过，允许进入 A 通道筹备**。证据链：协议锁定 5ec5c78→Errata-1 5241310→clarification f4b8786→研究员裁决 114f44a→降噪 e0718e2→审计 confirm go for A prep。但 A 预注册必须重新盲设 gate，立项内核是机制可重复性 + 机会成本，不得继承 B2 数值；审计员须二轮复核 gate 实际执行。
- **`blind_zone_drawdown` 漏网区刻画 v1 已全流程闭环**（预注册锁定 `8768dac`→实现+结果回填 `3e46234`→审计 `confirm flag-for-future`）。`docs/research_d_blind_zone_drawdown_audit_v1.md` 含预注册+结果+审计定论三段。承接执行壳审计 follow-up 授权。**结论 flag-for-future = 零生产动作**：G3 slow_grind_share=53.65%<70%(−5%)，near-miss 子模式贡献 46.35% 触发 flag 分支；但三切点 33.90/53.65/75.05(−4/−5/−6%) 高度敏感、−6% 翻 observe-only ⇒ near-miss 与 slow_grind 是连续谱、无干净断点——这是「不应改止损」的最强证据，flag-for-future 仅登记为未来候选、绝不可读作「值得追的止损改动」。防 HARKing 链经审计独立复核完整（锁定先于实现+锁定区零改动+SHA256 一致+G4/G5 文级核查非仅信计数器）。唯一 finding P3（segment 代理，仅脚本复用须修）。**研究队列回到「等用户指方向」**。
- **`momentum_min_hold_block` 路径已归档关闭**：`docs/research_retrospective_d_momentum_min_hold_block_v1.md`（retrospective，非预注册）。判定"真实因果、历史无 edge"（130/130 episode 非零影响但加总仅 −4.77pp、两头分布），区别于 `t1_pending` 那种零影响噪声（45/192 episode 非零）。`daily_stop_cooling`（net +18.40pp 保护）暂不研究。
- **执行壳冲突审计 v1 已闭环**：`docs/research_d_execution_shell_conflict_audit_v1.md` 预注册→instrumentation→实现→结果回填→审计回填完成，审计结论 `confirm go for follow-up preregistration`。含义仅为允许后续另立预注册研究，不生产化、不改冻结规则。P2：原 `blind_zone_drawdown` 中 `BZ-0001 trough_date > end_date` 日期口径错误已由 `8db9621` 修复并经审计复核通过；修复后 gate 不变，结论仍为 `confirm go for follow-up preregistration`。
- **v1b 方向已闭环关闭并归档**——MA200 牛转熊"确认/延迟翻转"审计 confirm no-go，证据链完整，基线未动。
- docs/research_d_ma200_break_audit_v1b.md  ← v1b 预注册+结果+审计定论（全闭环）。G2 ΔCalmar -0.60 / G3 ΔCAGR -2.31pp fail；Calmar 1.37→0.78，MDD -16.58%→-26.31%。损害集中 2015 股灾（-7% daily_stop 挡不住 5-6% 连阴跌的漏网区），机制教训见 nogo_closed handoff §机制教训。
- /home/jovyan/data/research_outputs/quant_etf/d_ma200_break_audit_v1b/audit_report.md  ← v1b 独立审计报告（不进 git）；唯一非阻塞 finding 为 G4 slow-down episode 粗口径标记，严格 `true_down ∧ action_impact` 复算 +1.84pp PASS、不改 no-go；脚本复用前须修。
- docs/research_d_ma200_break_audit_v1a.md  ← v1a 审计 confirm go（已闭环），含审计定论
- Git：`feat/execution-shell-conflict-audit-v1` 已通过 PR #16 合并进 main（`94c3da4`）。研究治理规则 v1（`docs/d_research_governance_v1.md`）已通过 PR #17 合并进 main（`dd299dc`）。**main 当前干净，是下一个研究分支的起点。** 本地 feat 分支仍有无关 WIP 脏文件（`.claude/CLAUDE.md`、`tools/*.ps1` 等），不要混入任何新研究 commit。下一步：从 main 拉新分支，开始 bear_pool_selection A 通道预注册筹备；A gate 须重新盲设并二轮审计。

## 已结论方向
- bear_pool_selection B2：**审计确认允许进入 A 通道筹备**。但仅为 candidate 资格，不是生产结论；A 预注册需重新盲设 gate，且把 edge 定性为机会成本。
- blind_zone 漏网区刻画（v1）：**审计确认 flag-for-future（零生产动作，可归档）**。−7% 单日止损盲区是跨 9 年/3 ETF/6 窗口的真实结构属性，但 near-miss↔slow_grind 为连续谱、无干净断点（切点高度敏感），不构成可针对的 edge；登记为未来候选，不改任何冻结规则。任何未来「重审止损」提案须重新预注册并迈过 v1b 代价证据。
- 执行壳冲突审计（v1）：**审计确认 go for follow-up preregistration**；只授权后续另立预注册研究，不生产化。P2 blind-zone 日期口径已由 `8db9621` 修复并经审计复核通过。
- MA200 牛转熊确认/延迟机制（v1b）：**审计确认 no-go**，含 N 日确认与固定 buffer，均未净改善；停止该方向，本轮不生产化。
- RuleC Entry Boundary Audit：no-go / observe（docs/research_d_rulec_entry_boundary_audit_v1.md）

## 冻结基线
D100 RuleC_clean @ 2026-06-09（CAGR 22.75% / MDD -16.58% / Sharpe 1.10 / Calmar 1.37）
