# 当前阅读优先级（每次更新后维护此文件）

## 最新交接文档
- docs/handoffs/handoff_20260618_research_execution_shell_conflict_audit_v1_closed.md  ← 最新（执行壳冲突审计 v1 全流程闭环：预注册→instrumentation→实现→结果→审计 confirm go for follow-up preregistration；不生产化；P2 blind_zone 日期口径已由 `8db9621` 修复并经审计复核通过；本地 handoff，不进 git）
- docs/handoffs/handoff_20260617_research_ma200_v1b_nogo_closed.md  ← v1b 全流程闭环：预注册→实现→回测→审计 confirm no-go；方向关闭并归档；本地 handoff，不进 git
- docs/handoffs/handoff_20260617_engineering_to_audit_ma200_v1b.md  ← v1b 开发 + 独立审计完成（本地 handoff，不进 git）
- docs/handoffs/handoff_20260617_research_ma200_v1b_preregister_locked.md  ← v1b 预注册 + 防 HARKing 背景
- docs/handoffs/handoff_20260616_research_ma200_v1a_go_committed.md  ← v1a go 已 commit
- docs/handoffs/handoff_20260614_engineering_research_impl_ready.md
- docs/handoffs/handoff_20260612_shadow_pending_20260615.md

## 当前研究状态
- **执行壳冲突审计 v1 已闭环**：`docs/research_d_execution_shell_conflict_audit_v1.md` 预注册→instrumentation→实现→结果回填→审计回填完成，审计结论 `confirm go for follow-up preregistration`。含义仅为允许后续另立预注册研究，不生产化、不改冻结规则。P2：原 `blind_zone_drawdown` 中 `BZ-0001 trough_date > end_date` 日期口径错误已由 `8db9621` 修复并经审计复核通过；修复后 gate 不变，结论仍为 `confirm go for follow-up preregistration`。
- **v1b 方向已闭环关闭并归档**——MA200 牛转熊"确认/延迟翻转"审计 confirm no-go，证据链完整，基线未动。**无强制下一步，研究队列处于"等用户指方向"**。
- docs/research_d_ma200_break_audit_v1b.md  ← v1b 预注册+结果+审计定论（全闭环）。G2 ΔCalmar -0.60 / G3 ΔCAGR -2.31pp fail；Calmar 1.37→0.78，MDD -16.58%→-26.31%。损害集中 2015 股灾（-7% daily_stop 挡不住 5-6% 连阴跌的漏网区），机制教训见 nogo_closed handoff §机制教训。
- /home/jovyan/data/research_outputs/quant_etf/d_ma200_break_audit_v1b/audit_report.md  ← v1b 独立审计报告（不进 git）；唯一非阻塞 finding 为 G4 slow-down episode 粗口径标记，严格 `true_down ∧ action_impact` 复算 +1.84pp PASS、不改 no-go；脚本复用前须修。
- docs/research_d_ma200_break_audit_v1a.md  ← v1a 审计 confirm go（已闭环），含审计定论
- Git：当前执行壳审计分支 `feat/execution-shell-conflict-audit-v1` 已 push 到 `origin`，含 `b433427` 预注册、`66fe16f` instrumentation、`520a8c0` 实现、`f84bc32` 结果回填、`d208bc9` 审计回填、`8db9621` P2 修复、`f7f24ae` P2 复核回填。当前仍有无关本地脏文件 `.claude/CLAUDE.md` 与 `tools/*.ps1`，不要混入本研究 commit。

## 已结论方向
- 执行壳冲突审计（v1）：**审计确认 go for follow-up preregistration**；只授权后续另立预注册研究，不生产化。P2 blind-zone 日期口径已由 `8db9621` 修复并经审计复核通过。
- MA200 牛转熊确认/延迟机制（v1b）：**审计确认 no-go**，含 N 日确认与固定 buffer，均未净改善；停止该方向，本轮不生产化。
- RuleC Entry Boundary Audit：no-go / observe（docs/research_d_rulec_entry_boundary_audit_v1.md）

## 冻结基线
D100 RuleC_clean @ 2026-06-09（CAGR 22.75% / MDD -16.58% / Sharpe 1.10 / Calmar 1.37）
