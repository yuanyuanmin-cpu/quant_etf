# 当前阅读优先级（每次更新后维护此文件）

## 最新交接文档
- docs/handoffs/handoff_20260617_research_ma200_v1b_nogo_closed.md  ← 最新（v1b 全流程闭环：预注册→实现→回测→审计 confirm no-go；方向关闭并归档；本地 handoff，不进 git）
- docs/handoffs/handoff_20260617_engineering_to_audit_ma200_v1b.md  ← v1b 开发 + 独立审计完成（本地 handoff，不进 git）
- docs/handoffs/handoff_20260617_research_ma200_v1b_preregister_locked.md  ← v1b 预注册 + 防 HARKing 背景
- docs/handoffs/handoff_20260616_research_ma200_v1a_go_committed.md  ← v1a go 已 commit
- docs/handoffs/handoff_20260614_engineering_research_impl_ready.md
- docs/handoffs/handoff_20260612_shadow_pending_20260615.md

## 当前研究状态
- **新研究预注册已创建（待实现 / 待运行）**：`docs/research_d_execution_shell_conflict_audit_v1.md`。性质为执行壳解释审计，审计 `min_hold` / T+1 / `daily_stop` / 趋势切换优先级的路径冲突；只允许路径计数、episode 分布、局部归因，禁止输出任何参数候选或生产规则修改建议。
- **v1b 方向已闭环关闭并归档**——MA200 牛转熊"确认/延迟翻转"审计 confirm no-go，证据链完整，基线未动。**无强制下一步，研究队列处于"等用户指方向"**。
- docs/research_d_ma200_break_audit_v1b.md  ← v1b 预注册+结果+审计定论（全闭环）。G2 ΔCalmar -0.60 / G3 ΔCAGR -2.31pp fail；Calmar 1.37→0.78，MDD -16.58%→-26.31%。损害集中 2015 股灾（-7% daily_stop 挡不住 5-6% 连阴跌的漏网区），机制教训见 nogo_closed handoff §机制教训。
- /home/jovyan/data/research_outputs/quant_etf/d_ma200_break_audit_v1b/audit_report.md  ← v1b 独立审计报告（不进 git）；唯一非阻塞 finding 为 G4 slow-down episode 粗口径标记，严格 `true_down ∧ action_impact` 复算 +1.84pp PASS、不改 no-go；脚本复用前须修。
- docs/research_d_ma200_break_audit_v1a.md  ← v1a 审计 confirm go（已闭环），含审计定论
- Git：v1b 全套在 `feat/ma200-v1b-impl`，领先 main 6 个 commit（含 docs/git_workflow.md）；`.claude/CLAUDE_*.md` 与本 _context.md 待提交。待 push + 提 PR 合 main，详见 nogo_closed handoff §Git 状态。

## 已结论方向
- MA200 牛转熊确认/延迟机制（v1b）：**审计确认 no-go**，含 N 日确认与固定 buffer，均未净改善；停止该方向，本轮不生产化。
- RuleC Entry Boundary Audit：no-go / observe（docs/research_d_rulec_entry_boundary_audit_v1.md）

## 冻结基线
D100 RuleC_clean @ 2026-06-09（CAGR 22.75% / MDD -16.58% / Sharpe 1.10 / Calmar 1.37）
