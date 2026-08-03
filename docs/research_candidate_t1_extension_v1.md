# T+1 更正后候选扩展清单 v1

**记录日期：** 2026-08-03
**上游分支：** `research/etf-t1-selection-improvement-v1`
**性质：** 探索候选 backlog，不是预注册，不是实现任务，不是生产授权
**状态：** 仅记录；任何候选运行前必须另立文档、分支和事前 gate

## 1. 使用边界

本清单只保存 T+1 语义更正后值得继续问的问题，避免把想法混入已经锁定的 selection v1。
它不授权：

- 编写或修改策略代码；
- 运行候选回测、网格搜索或参数扫描；
- 改写 `dual_horizon_consensus_20_60_v1` 的预注册；
- 修改 production、shadow、reference 或 operator state；
- 从旧的 `hold_days >= 2` 结果选择参数或门槛。

所有候选共同前置条件：T+1 实现、immutable reference 和 shadow 迁移先完成干净闭环。若上游
selection v1 尚未判读，以下候选默认保持冻结。

## 2. 候选优先级原则

候选进入正式预注册前，按以下顺序审查：

1. 是否有单一、可证伪的机制假设；
2. 是否能只改变一个研究层，保持 attribution 清晰；
3. 是否使用 point-in-time 可得数据；
4. 是否有足够事件样本和可复核的 daily trace；
5. 是否能在 shadow 中被观察和解释；
6. 是否能事前写出失败门槛，而不是只描述上涨空间。

不满足任一项的想法保留为背景，不进入 A 通道。

## 3. Selection 候选

### C1. 波动率调整后的同池动量

**问题：** 单纯累计收益可能偏好高波动 ETF；按事前波动率缩放后，leader 是否更稳定？
**最小变量：** 只替换同池 selection score，市场状态和 execution 全冻结。
**主要风险：** 波动率窗口与 score 形式容易形成参数搜索；正式预注册只能选一个公式。
**进入条件：** selection v1 显示 leader 抖动仍存在，且 daily trace 能区分收益变化与换手变化。

### C2. Selection confidence / abstain

**问题：** 当第一、第二名动量差很小时，保持当前资产能否减少低置信度互切？
**最小变量：** 只在同池 target 产生阶段增加一个事前固定的置信度定义。
**主要风险：** 差值阈值极易后验调参，也可能与 `min_hold` 重复。
**进入条件：** 先证明低 margin 事件有足够样本，并能与 execution 阻塞事件正交计数。

### C3. 熊市池外部 regime gate

**问题：** 已处于熊市防御池后，PIT 可得的汇率/利率状态是否能过滤金债之间的错误互切？
**最小变量：** 只控制 `518880` 与 `511010` 的池内 selection，不改变何时进入或退出熊市。
**主要风险：** CN10Y 历史发布时间、修订历史与缺失值可能导致前视；数据门应先于绩效。
**进入条件：** 若复用既有 `bear_pool_selection A v1` 思路，必须先针对
`T1-corrected-v1` 追加或重写预注册并重新审计 gate；旧预注册不自动授权执行。

### C4. ETF 池扩展

**问题：** 在不改变 regime 的情况下，增加低相关、可交易 ETF 是否提供稳定的 selection edge？
**最小变量：** 每轮只新增一个预先指定资产，并保留原池对照。
**主要风险：** 上市时间差、幸存者偏差、流动性、指数口径变化和多重比较。
**进入条件：** 候选资产必须先完成上市时点、成交额、停牌、申赎与数据覆盖审计。

## 4. Execution 候选

以下问题与 selection 分开。即使 selection v1 失败，也不得把它们作为同轮补救。

### E1. Pending signal 生命周期

**问题：** T+1 可卖后，信号在 `min_hold` 或其他约束下被阻塞时，应保持、刷新还是取消？
**研究重点：** 明确 pending 的生成日、有效期、替代优先级和可审计状态迁移。
**主要风险：** 隐式改变交易时点，导致回测与 pre-open plan 再次分叉。
**前置证据：** 更正后 replay 中所有 blocked/overwritten pending 事件的完整 trace。

### E2. 同一开盘的卖出与再买入顺序

**问题：** 允许 T+1 卖出后，同一开盘发生全量换仓时，现金、成本和成交顺序是否在回测、
shadow 与 broker 操作中完全一致？
**研究重点：** 这是执行一致性审计，不是收益优化。
**主要风险：** 重复计费、短暂超配、同资产卖后买或交易数口径不一致。
**前置证据：** 人工构造的 T、T+1、T+2 replay fixture 与 ledger 对账。

### E3. 涨跌停、停牌与不可成交

**问题：** 合法可卖不等于市场可成交；不可成交时 pending 如何延续？
**研究重点：** 使用真实可得的交易状态字段，定义 deterministic fallback。
**主要风险：** 历史状态数据不完整、把收盘后信息用于开盘成交判断。
**前置证据：** 数据源 PIT 审计和最小事件样本计数。

### E4. 部分成交与滑点偏离

**问题：** shadow/production 的实际仓位未完全达到 target 时，下一日计划如何继承差额？
**研究重点：** 状态与账本一致性，不改变策略信号。
**主要风险：** 手工 override 与自动 suggested state 冲突。
**前置证据：** 独立的 operator state 状态机规范、hash-chain 测试和恢复流程。

## 5. 验证与研究基础设施候选

### V1. Execution-semantics contract tests

把 `hold_days=0/1/2`、趋势切换、daily stop、`min_hold`、pending 与 pre-open plan 组合成共享
fixture，要求 backtest、research replay 和 shadow 输出一致。该项属于测试基础设施，不得夹带
策略行为变化。

### V2. Baseline lineage registry

为每个 baseline 保存 ID、父版本、语义变更、代码 commit、数据截止日、文件哈希和 supersede
关系，阻止旧指标被误当成当前基线。先设计 schema，再独立评审；不得回写历史 artifact。

### V3. Result contamination marker

研究输出显式记录 `preregister_commit`、`implementation_commit`、`git_tree_clean` 与
`prior_result_seen`，让预注册、实现和结果污染边界可机器检查。该项不改变任何绩效计算。

## 6. 明确排除

以下方向不进入候选队列：

- 恢复 `hold_days >= 2`，或增加等价的隐式等待日；
- 以恢复旧 CAGR 22.75% 为目标调参；
- 同一轮同时改 selection、execution、ETF 池和成本；
- 查看多组参数后只为最好结果补写预注册；
- 覆盖旧 reference、shadow JSON、operator state 或历史研究输出；
- 把交易所语义纠错包装为 alpha 因子。

## 7. 候选转正流程

任一候选只有经过以下顺序才能离开本清单：

```text
机制说明
-> 数据与样本可行性审计
-> 独立预注册 commit
-> 独立实现 commit
-> 干净树运行与 immutable outputs
-> 研究判读
-> 独立审计
-> 用户决定是否进入下一阶段
```

本清单本身不构成流程中的任何一个通过结论。
