# 当前阅读优先级（每次更新后维护此文件）

## 最新交接文档
- docs/handoffs/handoff_20260617_engineering_to_audit_ma200_v1b.md  ← 最新（v1b 开发完成、结论 no-go，待**独立审计**复核）
- docs/handoffs/handoff_20260617_research_ma200_v1b_preregister_locked.md  ← v1b 预注册 + 防 HARKing 背景
- docs/handoffs/handoff_20260616_research_ma200_v1a_go_committed.md  ← v1a go 已 commit
- docs/handoffs/handoff_20260614_engineering_research_impl_ready.md
- docs/handoffs/handoff_20260612_shadow_pending_20260615.md

## 当前研究状态
- docs/research_d_ma200_break_audit_v1b.md  ← **v1b 反事实回测实现完成，结论 no-go**（G2 ΔCalmar -0.60 / G3 ΔCAGR -2.31pp fail；Calmar 1.37→0.78，MDD -16.58%→-26.31%，损害集中 2015 股灾）。【执行后填写】已回填，**【审计定论】区待独立审计填写**。
- docs/research_d_ma200_break_audit_v1a.md  ← v1a 审计 confirm go（已闭环），含审计定论
- 下一步：**独立审计会话**（CLAUDE_AUDIT.md）复核 v1b no-go 是否实质可信——重点 ① §6 daily_stop 优先于未完成确认的实现读法 ② slow-down 分类口径（true_down vs true_down∧action_impact）③ 完整性断言（baseline=生产引擎）。两裁决点经开发自评对 no-go 不敏感，须独立确认。

## 已结论方向
- MA200 牛转熊确认/延迟机制（v1b）：**no-go（待审计确认）**，含 N 日确认与固定 buffer，均未净改善。
- RuleC Entry Boundary Audit：no-go / observe（docs/research_d_rulec_entry_boundary_audit_v1.md）

## 冻结基线
D100 RuleC_clean @ 2026-06-09（CAGR 22.75% / MDD -16.58% / Sharpe 1.10 / Calmar 1.37）
