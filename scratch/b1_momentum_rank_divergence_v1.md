# B1 机制筛查记录 — momentum_rank_divergence

- 日期: 2026-06-24
- 问题: 牛市中 `choose_target` 对 3 个 bull ETF（510300/510500/159915）按 20 日动量取 idxmax，当 rank#1 与 rank#2 动量近似平局（"rank divergence"）时，选择是否存在可被针对的、系统性单向劣势？
- 机制结论: **不支持升级（B1 关闭 / 待澄清，不进 B2、不进 A）**。

## 事件分布（只读既有 signals_debug.csv，纯信号结构，无前瞻收益、无替代绩效）
来源: `/mnt/d/Quant/data/research_outputs/quant_etf/etf_momentum_rotation_v1/signals_debug.csv`（裸轮动引擎；mom_* 与 MA200 regime 口径与冻结基线一致）。全日历 2769 个有效日（3 个 bull 动量均有定义，≥2015）。
- rank1−rank2 动量差中位数 2.11pp；gap<1pp 占 28.0%、<2pp 占 47.7%。
- rank#1 身份日间翻转 12.8%（353/2768），约每 8 日换一次头名。
- 34.2% 的日子整组 bull 动量为负。
- bull 笔数 172（summary.json，裸引擎）；近似平局入场的 bull 笔约 40–50 量级 → 样本量不是杀手。

## 为什么不升级（机制理由，先于任何绩效数字）
1. 近似平局按构造意味着两只 ETF 近期路径几乎相同 → 前瞻离散度本就最小 → "选错"的金额代价是全样本里最小的一档，不是最大。这与 blind_zone 的"连续谱、无干净断点"同形。
2. 平局处 rank#1 继续 vs 反转是经典 momentum/reversal 两难，在 3 只高相关、已被 MA200 regime 过滤的 ETF 池上没有稳健的单向已知机制。
3. 12.8% 的日间翻转已被冻结执行壳（min_hold=10 / T+1）大量吸收；"信号 vs 持仓"的偏离即 `momentum_min_hold_block` 路径，已归档关闭（真实因果、历史无 edge）。
4. 据此能写出的机制陈述只能是"两头都有、净额接近零"形态 —— 治理规则 B1→B2 升级标准明确判定该形态**不达标**。

## 解释依赖（呈给用户的 fork）
- 解释A 近似平局噪声 → 关闭（无单向机制；冻结参数相邻方向，治理规则要求直接关闭、不进 B2）。
- 解释B 执行壳导致的"信号 vs 持仓"偏离 → 已被 min_hold_block retrospective 回答（关闭）。
- 解释C 头名动量反转作为择时信号 → 机制陈述过泛，需用户给出更锐利的单向假设后才谈得上 B1 升级；且触碰冻结的 20 日窗口。

三解释下的 headline 一致: 本轮不进入 A 通道预注册。
