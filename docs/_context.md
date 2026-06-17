# 当前阅读优先级（每次更新后维护此文件）

## 最新交接文档
- docs/handoffs/handoff_20260617_engineering_to_audit_ma200_v1b.md  ← 最新（v1b 开发 + 独立审计完成，给研究员复盘/归档；本地 handoff，不进 git）
- docs/handoffs/handoff_20260617_research_ma200_v1b_preregister_locked.md  ← v1b 预注册 + 防 HARKing 背景
- docs/handoffs/handoff_20260616_research_ma200_v1a_go_committed.md  ← v1a go 已 commit
- docs/handoffs/handoff_20260614_engineering_research_impl_ready.md
- docs/handoffs/handoff_20260612_shadow_pending_20260615.md

## 当前研究状态
- docs/research_d_ma200_break_audit_v1b.md  ← **v1b 反事实回测已闭环，独立审计 confirm no-go**（G2 ΔCalmar -0.60 / G3 ΔCAGR -2.31pp fail；Calmar 1.37→0.78，MDD -16.58%→-26.31%，损害集中 2015 股灾）。【执行后填写】与【审计定论】均已回填。
- /home/jovyan/data/research_outputs/quant_etf/d_ma200_break_audit_v1b/audit_report.md  ← v1b 独立审计报告（不进 git）；唯一非阻塞 finding 为 slow-down episode 标记粗口径，严格 `true_down ∧ action_impact` 复算不改 no-go。
- docs/research_d_ma200_break_audit_v1a.md  ← v1a 审计 confirm go（已闭环），含审计定论
- 下一步：研究员阅读最新 handoff 与审计定论，归档 v1b 为 **审计确认 no-go**。本轮不生产化；如未来重启 N=2、upcross 再入场或 regime anchor 替代，必须单独立项、重新预注册。

## 已结论方向
- MA200 牛转熊确认/延迟机制（v1b）：**审计确认 no-go**，含 N 日确认与固定 buffer，均未净改善；停止该方向，本轮不生产化。
- RuleC Entry Boundary Audit：no-go / observe（docs/research_d_rulec_entry_boundary_audit_v1.md）

## 冻结基线
D100 RuleC_clean @ 2026-06-09（CAGR 22.75% / MDD -16.58% / Sharpe 1.10 / Calmar 1.37）
