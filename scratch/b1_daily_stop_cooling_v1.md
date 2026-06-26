# B1 机制筛查记录 — daily_stop_cooling

- 日期: 2026-06-24
- 问题: -7% daily_stop 进防守资产后,对 raw 动量信号的"回 bull"再入场施加冷却/延迟,是否构成可被针对的单向保护机制?(承接 _context.md 标注的"daily_stop_cooling net +18.40pp 暂不研究")
- 机制结论: **不支持升级(B1 关闭)**。+18.40pp 是单一 2015 episode 撑起的假象;冻结基线 cooldown_days=0,该收益已由既有 min_hold/T+1 捕获;无干净生产变更,且单向性不成立。

## 关键事实(只读既有闭环审计产物,事件/episode 描述统计)
来源: `d_execution_shell_conflict_audit_v1/{path_summary.csv, execution_shell_episodes.csv}`(执行壳审计已闭环)。
1. **冻结基线无显式冷却**: `etf_momentum_rotation_compare.py:182 cooldown_days: int = 0`,生产 RuleC_clean 不开冷却。+18.40pp 的 `daily_stop_then_cooling_block` 保护实际来自**既有 min_hold(10日)/T+1 挡回**——已在生产 track record 内,不是待捞的新增收益。
2. **+18.40pp 净额 = 单 episode**: 10 个 episode,2015-06-29 单个 +18.96pp(2015_crash,持 511010 防守、raw 想回 510300、挡住避开续跌)> 全部净和。其余 9 个净 −0.56pp。
3. **两头分布**: 4/10 为负(−6.50/−3.03/−1.47/−1.07),中位数仅 +1.13pp。按年:2015 +11.64(n=5,但 ex 那一单为 −7.32)、2020 +0.77(n=1)、2024 +5.99(n=4)。
4. **有效独立样本 ≈ 1**: 远低于研究员 Q3 的"事件数 < 5 结论可靠性极低"红线。

## 为什么不升级
- 单向性 fail: 4/10 负、净额由单一崩盘 episode 主导 = governance B1→B2 标准明确拒绝的"两头都有、净额由个别样本撑起"形态。
- 已捕获 + 无干净变更: 生产已含 min_hold 挡回收益;"研究 daily_stop_cooling"若指**新增**显式 cooldown(cooldown_days>0,variant_e),是另一个前瞻反事实问题,+18.40pp 对它零证据(它本就不在产生该数的口径里)。
- 污染约束: +18.40pp 是已观察绩效归因,按 governance 规则3 不能作为任何后续 A 通道 gate;即便立项也无法引用。

## 与队列其他路径同形(meta 信号)
执行壳审计已分解的全部路径都是同一形态: momentum_min_hold_block −4.77(两头)、t1_pending ~0(噪声)、blind_zone 无 edge、trend_down_breaks_min_hold +7.17(小、碎)、daily_stop_cooling +18.40(单 episode)。**执行壳/止损/min_hold 这条矿脉已挖尽:壳在干降噪的活,无可捞残余 edge。** 下一方向应离开这条轴,且须有先验单向机制才写文档。
