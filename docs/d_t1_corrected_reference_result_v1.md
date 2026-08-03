# D100 RuleC_clean T1-corrected-v1 reference 结果记录

**生成日期：** 2026-08-03  
**基线 ID：** `D100 RuleC_clean @ 2026-06-09 / T1-corrected-v1`  
**实现 commit：** `1bba6d51cc449ff1c6d209ae3a30c0abecfac5dd`  
**实现工作树：** `git_tree_clean=true`  
**性质：** 执行语义更正后的 immutable reference，不是候选策略结果

## 运行命令

```bash
python strategy/d_t1_corrected_reference_v1.py
```

容器内项目路径：

```text
/home/jovyan/work/quant_etf_t1_impl_20260803
```

输出目录：

```text
/home/jovyan/data/research_outputs/quant_etf/d100_rulec_clean_baseline_20260609_t1_corrected_v1
```

## 完整指标

| 指标 | 旧 reference | T1-corrected-v1 | 变化 |
|---|---:|---:|---:|
| CAGR | 22.75% | 21.5993% | -1.1507pp |
| MDD | -16.58% | -19.4172% | 恶化 2.8372pp |
| Sharpe | 1.10 | 1.054872 | -0.045128 |
| Calmar | 1.37 | 1.112379 | -0.257621 |
| 交易数 | 194 | 202 | +8 |

样本实际首尾日期为 `2015-01-05` 至 `2026-06-09`。更正后的完整指标确认了语义锁定前
初步重跑的方向与量级；不得因指标下降而恢复旧的 `hold_days >= 2` 行为。

## 输出哈希

| 文件 | SHA-256 |
|---|---|
| `d100_rulec_clean_reference_nav_20260609.csv` | `089c4e4a0a35bf6def5d6bcc043ca60b79a99f48011d7b60a34be44d9f8320fa` |
| `d100_rulec_clean_reference_trades_20260609.csv` | `e1255c635d0f8f55fbbe7ed44df431908d8e3087a7b1e7b432808e5b90c959e4` |
| `summary.json` | `1b3fca49fb7043954f305119f21f02bf8b21f1269196a0dc9929d9301f5fe150` |

`provenance.json` 另外记录五只 ETF parquet 的路径与 SHA-256、运行参数、命令、生成时间、
实现 commit 和 clean-tree 状态。该文件不包含自身哈希，避免自引用。

## 验证

- T+1 helper contract：通过；
- `hold_days=1` validator：通过；
- 同日卖出拒绝：通过；
- shadow replay 的 T 建仓、T 收盘 regime switch、T+1 开盘换仓集成测试：通过；
- Python 语法检查：通过；
- reference 从干净实现 commit 生成：通过。

## 状态边界

```text
T+1 code implementation: CLOSED
T1-corrected immutable reference: CLOSED
shadow historical rerun and operator-state migration: OPEN
downstream legacy-result audit: OPEN
```

本 reference 已满足后续 selection 研究的 G0 基线前置条件，但不代表生产 shadow 已迁移完成。
