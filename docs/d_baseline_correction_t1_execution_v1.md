# D100 RuleC_clean T+1 执行语义更正记录 v1

**记录日期：** 2026-08-03
**更正性质：** 生产执行语义一致性纠错，不是参数优化，不是候选策略研究
**旧基线标识：** `D100 RuleC_clean @ 2026-06-09`
**更正后基线标识：** `D100 RuleC_clean @ 2026-06-09 / T1-corrected-v1`
**状态：** 语义已锁定；代码、reference artifact、shadow 与下游影响等待独立提交和审计闭环

## 1. 更正结论

本项目中 `hold_days` 定义为当前交易日索引减持仓建仓交易日索引：

```text
hold_days = current_idx - entry_idx
```

冻结执行语义统一为：

```text
同一交易日：hold_days = 0，不允许卖出
下一交易日：hold_days = 1，允许在开盘卖出
```

因此卖出资格必须为：

```text
current_idx - entry_idx >= 1
```

T 日开盘买入后，若 T 日收盘生成反向信号，允许在 T+1 开盘卖出。禁止的只有
同一交易日买入后卖出；不得再把 T+1 误实现成 T+2。

## 2. 根因

旧实现使用：

```text
current_idx - entry_idx >= 2
```

该判断把“至少跨过一个交易日”的 T+1 约束错写为“至少跨过两个交易日”，导致最早
到 T+2 才具备卖出资格。`check_t1_constraint()` 同时把 `hold_days = 1` 误判为违规。

pre-open plan 没有共享同一个错误限制，因而可能出现“operator plan 要求卖出，但 replay
仍把旧持仓视为不可卖”的状态冲突。

## 3. 被本更正取代的旧描述

以下描述自本记录起不再作为当前生产语义：

| 文件 | 旧描述 | 处理方式 |
|---|---|---|
| `docs/execution_rules_d70_sb30_v1.md` | T 日买入后，T+1 反向信号延迟到 T+2 | 更正为 T+1 开盘允许卖出 |
| `docs/research_d_shadow_run_v1.md` | `hold_days >= 2`，最快 T+3 回归 | 更正为 `hold_days >= 1`，最快 T+2 回归 |
| `docs/handoff_template_v1.md` | 示例沿用 `hold_days >= 2` | 模板更正为 `hold_days >= 1` |
| `docs/research_d_v2_split_518880_audit_v1.md` | 按旧语义形成的历史审计定义和结果 | 保留原文并追加 Errata；结果不得直接复用 |

## 4. 范围与非目标

本次只统一卖出资格判断及其验证，不修改：

- ETF 池；
- 20 日动量窗口；
- MA200 牛熊判断；
- RuleC 25% 阈值；
- `-7%` 单日止损；
- 10 日 `min_hold`；
- 交易成本假设；
- 信号在收盘生成、下一交易日开盘执行的时点。

本更正会改变历史交易路径与绩效，但这种变化来自执行时点纠错，不构成调参收益声明。

## 5. 已见结果与污染披露

本记录不是盲态预注册。语义锁定前已经观察到一次工作区未提交状态下的初步重跑结果：

| 指标 | 旧 reference | 初步更正结果 |
|---|---:|---:|
| CAGR | 22.75% | 21.60% |
| MDD | -16.58% | -19.42% |
| 交易数 | 194 | 202 |

上述新值只用于披露更正的潜在影响，不是最终权威 reference。最终值必须从更正代码 commit
的干净工作树重跑，并补齐 Sharpe、Calmar、命令、数据截止日、输出路径和文件哈希。

2026-07-15 的既有 shadow 输出虽然为 `PASS`，但文件记录的仍是
`git_commit=165fa79`，且当时工作树包含未提交修复，因此不能事后宣称它基于未来的更正
commit。禁止手工改写 shadow JSON、report 或 operator state；必须在更正 commit 后重跑。

## 6. 代码范围

实现提交只允许包含以下 T+1 相关修改：

- `strategy/etf_momentum_rotation.py::can_sell`
- `strategy/etf_momentum_rotation.py::check_t1_constraint`
- `strategy/etf_momentum_rule_c.py::can_sell_all`
- `strategy/d_shadow_run_v1.py` 对共享 `can_sell_all()` 的调用
- T+1 单元与 replay 集成测试
- baseline/reference 版本标识和 shadow 代码溯源字段

`manual_override`、`override_hold`、其他研究 retrospective 与临时 PDF 不属于本更正。

## 7. Reference artifact 迁移

旧 reference 必须原样保留，不得覆盖：

```text
d100_rulec_clean_baseline_20260609/
```

更正后 reference 写入新目录：

```text
d100_rulec_clean_baseline_20260609_t1_corrected_v1/
```

新目录至少包含更正后的 NAV、trade ledger、summary 和 provenance。shadow 只能在新 reference
生成并通过完整性对账后切换到新 baseline ID。

## 8. 下游影响

`can_sell()` / `can_sell_all()` 是共享执行入口。以下模块产生的历史数值可能使用旧语义：

- `strategy/d_baseline_attribution_v1.py`
- `strategy/etf_momentum_rotation_compare.py`
- `strategy/d_shadow_run_v1.py`
- `strategy/d_ma200_break_audit_v1b.py`
- `strategy/d_rulec_entry_boundary_audit_v1.py`
- `strategy/d_v2_split_518880_audit_v1.py`
- `strategy/defense_fallback_v1.py`

旧输出继续作为 legacy evidence 保存，但在重跑或差异审计前不得作为更正后基线的生产或研究
依据。已锁定的 A 通道预注册若继续执行，必须追加不改变 gate 的 Errata，明确 baseline
execution semantics 已由本记录统一更正。

## 9. 闭环条件

只有同时满足以下条件，状态才可从“语义已锁定”改为“更正已闭环”：

1. 文档锁定提交早于实现提交；
2. 单元测试、replay 集成测试和语法检查全部通过；
3. 从干净实现 commit 生成新 immutable reference；
4. 完整记录旧/新 CAGR、MDD、Sharpe、Calmar 和交易数；
5. 2026-07-15 shadow 从干净实现 commit 重跑并对账；
6. shadow provenance 同时记录 commit 和工作树是否干净；
7. 独立检查共享执行入口的下游影响；
8. 审计闭环后再更新 `docs/_context.md` 等长期状态面。
