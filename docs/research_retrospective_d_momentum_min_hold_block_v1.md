# Retrospective: momentum_min_hold_block 路径归档 V1

**类型:** 事后描述补档（retrospective）。**非事前预注册，不能作为防 HARKing 证据。**
**生成日期:** 2026-06-19
**基线:** `D100 RuleC_clean @ 2026-06-09`（CAGR 22.75%，MDD -16.58%，Sharpe 1.10，Calmar 1.37）
**来源:** 执行壳冲突审计 v1 既有产物的只读后验。
**用途:** 正式关闭 `momentum_min_hold_block` 路径，记录其判定为"真实因果、历史无可捞 edge"，区别于"噪声路径"。供审计员复核。

---

## 背景

执行壳冲突审计 v1 中 `momentum_min_hold_block` 是事件数最多的路径之一（130 episodes / 401 events），曾被怀疑可能与 `t1_pending_overwrite_or_delay` 类似——大比例是"信号没变、只是在等满 10 日"的噪声，从而研究价值缩水。本补档用既有产物数据检验该猜测。

## 数据与口径（可复现）

数据源：`/home/jovyan/data/research_outputs/quant_etf/d_execution_shell_conflict_audit_v1/`（Windows：`D:/Quant/data/research_outputs/quant_etf/d_execution_shell_conflict_audit_v1/`）。

| 检验 | 口径 | 结果 |
|------|------|------|
| 路径规模 | `execution_shell_episodes.csv` 中 `path_category == 'momentum_min_hold_block'` | 130 episodes |
|  | `execution_shell_events.csv` 同上 | 401 events |
| "信号未变"占比 | events 中 `raw_target == current_holding` 的计数 | **0 / 401** |
| 实际净值影响 | episodes 的 `local_impact_pp`：非空 / 非零计数、加总、极值 | 130 非空、**130 非零**；加总 **−4.77pp**；区间 **[−6.42, +3.36]** |

## 结论

**该路径是"真实因果、历史无可捞 edge"，不是噪声路径。** 关闭，不立项。

1. **不是噪声（与 t1_pending 本质不同）：** `raw_target == current_holding` 计数为 **0**——该路径定义上即要求 raw≠current，"信号没变只是等 10 日"的猜测被同义反复地证伪。每个 episode 都是"动量信号真想换、被 min_hold 挡下"。**episode 级 `local_impact_pp` 同口径对照：** `momentum_min_hold_block` **130/130** 非零（0 个零影响）vs `t1_pending` 仅 **45/192** 非零（147 个零影响）——后者才是真正的零影响记账噪声。

   > 口径说明（防混淆）：上面的 **45/192 是 episode 级非零影响数**（分母 192 episodes），与 event 级的噪声指标——`t1_pending` 197 events 中 159 个满足 `pending_before==raw==final`——是**两个不同口径**，不要互相套用或相减。本对照两侧统一用 episode 级 `local_impact_pp` 非零计数。
2. **但无可捞 edge：** 130 个 episode 的影响加总仅 **−4.77pp**（约 11 年累计），且两头都有（单 episode −6.42 ~ +3.36）。这正是 min_hold 在干降噪：挡掉的换仓有时亏有时赚，净额接近洗平、略带轻微拖累。没有可被利用的系统性偏差。

## 治理意义

"噪声路径"与"真实但无 edge 路径"在治理上处理不同：前者应直接排除出研究视野；后者**有真实因果，应正式归档说明"为何不值得另立预注册"**，而不是悄悄略过——否则未来可能被误读为"这条路径没人看过"。本补档即为该归档。

## 不覆盖

不做任何 min_hold 参数 / T+1 的反事实或变更建议；不触碰任何冻结规则。`blind_zone_drawdown` 路径另见预注册 `docs/research_d_blind_zone_drawdown_audit_v1.md`。
