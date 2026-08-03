# T+1 执行语义更正研究结论 v1

**结论日期：** 2026-08-03
**基线对象：** `D100 RuleC_clean @ 2026-06-09`
**更正记录：** `docs/d_baseline_correction_t1_execution_v1.md`（commit `c5cc16a`）
**结论性质：** 产品级执行语义纠错结论，不是策略优化，不是候选规则授权
**状态：** 研究结论已闭环；实现、immutable reference 与 shadow 迁移尚未闭环

## 1. 最终结论

`hold_days` 的冻结定义为：

```text
hold_days = current_trading_day_index - entry_trading_day_index
```

唯一有效的卖出资格语义为：

```text
hold_days = 0：同一交易日，不可卖
hold_days >= 1：下一交易日及以后，可以卖
```

因此，T 日开盘买入后，若 T 日收盘生成反向信号，T+1 日开盘允许卖出。旧实现使用
`hold_days >= 2`，实际把最早卖出时点推迟到 T+2，属于生产执行语义错误。

本更正必须采纳。不得因更正后回测指标下降而恢复旧判断，也不得把旧判断重新命名为“保守
T+1”。正确性优先于历史绩效连续性。

## 2. 已见影响

语义锁定前，项目已在未提交工作树上看到一次初步重跑。该结果只用于量级披露，不是新的
权威 reference：

| 指标 | 旧 reference | 初步 T+1 更正结果 | 变化 |
|---|---:|---:|---:|
| CAGR | 22.75% | 21.60% | -1.15pp |
| MDD | -16.58% | -19.42% | 恶化 2.84pp |
| 交易数 | 194 | 202 | +8 |
| Sharpe | 1.10 | 待干净重跑 | 不判定 |
| Calmar | 1.37 | 待干净重跑 | 不判定 |

这组方向性结果说明旧错误确实改变了交易路径，并对绩效形成了有利偏差。它不能被解释为
“更正伤害了一个原本有效的策略”；正确表述是旧 reference 混入了不符合冻结执行语义的
路径，必须迁移。

## 3. 证据边界

截至本结论：

- 更正语义及文档影响面已由 `c5cc16a` 锁定；
- 原工作区存在把 `can_sell()`、`can_sell_all()` 和 T+1 校验统一为 `>= 1` 的实现 WIP；
- 该 WIP 已见 T+1 单元测试与相关 shadow 测试通过，以及 Python 语法检查通过；
- 原工作区同时混有 operator override 等非本更正改动，不能作为干净实现提交；
- 初步结果来自未提交工作树，缺少可引用的实现 commit、完整指标、输出哈希与干净树证明。

因此，本文件关闭的是“语义应如何定义、旧结果应如何定性、下一步研究从何处起算”三个
问题，不宣称代码、reference、shadow 或生产切换已经完成。

## 4. 产品处置

| 对象 | 处置 |
|---|---|
| `D100 RuleC_clean @ 2026-06-09` 旧 reference | 原样保留并标记 `legacy / pre-T1-correction`，不得覆盖 |
| 旧 CAGR/MDD/Sharpe/Calmar | 只可作为历史证据，不得代表当前可执行基线 |
| 新 reference | 从干净实现 commit 重跑，使用独立 baseline ID 和目录 |
| 既有 shadow 输出 | 保留原文件；按新实现 commit 重跑，不得手工回写 provenance |
| 依赖共享卖出入口的研究 | 结果先标记 legacy；需要继续使用时按更正后引擎重跑 |
| 后续优化研究 | 必须以 T+1-corrected baseline 为唯一比较基准 |

## 5. 实现闭环门槛

以下条件全部满足前，不得把状态写成“生产更正已闭环”：

1. T+1 实现与测试位于独立、干净的 feature commit；
2. `can_sell()`、`can_sell_all()`、validator 与 shadow 共享同一卖出资格口径；
3. 单元测试、replay 集成测试和语法检查从该 commit 运行通过；
4. 新 immutable reference 记录 commit、工作树状态、命令、数据截止日和文件哈希；
5. 完整记录新旧 CAGR、MDD、Sharpe、Calmar 与交易数；
6. shadow 从该干净 commit 重跑并完成状态、NAV、交易与 provenance 对账；
7. 共享执行入口的下游研究完成差异审计或显式 legacy 标记。

## 6. 对后续研究的约束

本更正不是新的收益假设。后续研究不得：

- 为追回旧 CAGR 而调节 T+1、`min_hold`、止损或交易成本；
- 在同一研究中同时修改 selection 与 execution；
- 用旧 reference 的 22.75% / -16.58% 作为候选方案 gate 的有效锚点；
- 把语义更正造成的指标变化计为候选策略的收益或损失贡献。

下一轮只允许在更正后的冻结执行壳上研究 selection layer，并且必须先预注册、后实现、后
运行。任何扩大到执行机制的想法，进入独立的探索候选清单，不与 selection 研究混跑。

## 7. 决策标签

```text
T+1 semantics: CORRECT-AND-MIGRATE
legacy baseline: PRESERVE-BUT-DO-NOT-USE-AS-CURRENT
research conclusion: CLOSED
production implementation/reference/shadow: OPEN
```
