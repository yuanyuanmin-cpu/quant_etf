# Step 2 D策略归因与鲁棒性交接 2026-06-10

**Handoff ID:** `HANDOFF_D_STEP2_ATTRIBUTION_ROBUSTNESS_20260610`  
**当前日期:** 2026-06-10  
**当前分支:** `codex/p0-d-strategy-baseline-20260609`  
**写入本文件前最新代码提交:** `6c286c1 Tighten D memo governance notes`  
**当前状态:** Step 2 归因、成本鲁棒性、时间鲁棒性辅助分析已经完成并写入中文 memo。  

## 新窗口启动顺序

新窗口开始后先阅读：

```text
/home/yuan/quant_projects/quant_etf/docs/handoff_20260609_p0_code_alignment.md
/home/yuan/quant_projects/quant_etf/docs/handoff_20260610_step2_attribution_robustness.md
/home/yuan/quant_projects/quant_etf/docs/d_strategy_current_v1.md
/home/yuan/quant_projects/quant_etf/docs/data_contract.md
```

本交接文档是 Step 2 之后的当前权威上下文。不要从旧实验继续发散。

## Git 状态

远端仓库：

```text
git@github.com:yuanyuanmin-cpu/quant_etf.git
```

当前分支已推送并与远端同步：

```text
codex/p0-d-strategy-baseline-20260609
```

相关提交：

```text
6dbc631 Align D strategy stop rules and document RuleC baseline
746b680 Add D baseline attribution and robustness analyses
cd22c0b Clarify D attribution memo decision rules
da10c6c Localize D attribution decision memo
ac99e45 Localize D robustness decision memo
ad9038d Clarify D robustness memo metrics
6c286c1 Tighten D memo governance notes
```

如果本文件有新提交，推送命令：

```bash
cd /home/yuan/quant_projects/quant_etf
git push origin codex/p0-d-strategy-baseline-20260609
```

## 冻结基线

当前冻结基线是：

```text
D100 RuleC_clean @ 2026-06-09
```

参考文件：

```text
/home/jovyan/data/research_outputs/quant_etf/d100_rulec_clean_baseline_20260609/d100_rulec_clean_reference_nav_20260609.csv
/home/jovyan/data/research_outputs/quant_etf/d100_rulec_clean_baseline_20260609/d100_rulec_clean_reference_trades_20260609.csv
```

基线结果：

```text
V5 / D100 RuleC_clean CAGR = 22.75%
MDD = -16.58%
Sharpe = 1.10
Calmar = 1.37
trades = 194
```

V5 对齐状态：

```text
max_abs_nav_diff = 1.7763568394002505e-15
trade_exact_signature_match = true
max_abs_target_ratio_diff = 0.0
```

## 已完成脚本

新增脚本：

```text
/home/yuan/quant_projects/quant_etf/strategy/d_baseline_attribution_v1.py
/home/yuan/quant_projects/quant_etf/strategy/d_baseline_robustness_v1.py
/home/yuan/quant_projects/quant_etf/strategy/d_baseline_time_robustness_v1.py
```

所有生成产物写入外部研究目录，不进入 repo：

```text
/home/jovyan/data/research_outputs/quant_etf/
```

`exports/` 已加入 `.gitignore`，不要提交生成产物。

## Step 2 归因输出

输出目录：

```text
/home/jovyan/data/research_outputs/quant_etf/d_baseline_attribution_v1/
```

关键文件：

```text
decision_memo.md
attribution_summary.csv
attribution_annual_returns.csv
attribution_annual_marginal_contribution.csv
attribution_stress_windows.csv
attribution_nav_series.csv
attribution_trade_count.csv
attribution_mechanism_diagnostics.csv
bootstrap_ci_variants.csv
bootstrap_runtime.json
v5_alignment_check.json
```

`decision_memo.md` 已中文化并使用 `utf-8-sig` 写出，Windows 路径可正常打开：

```text
D:\Quant\data\research_outputs\quant_etf\d_baseline_attribution_v1\decision_memo.md
```

V0-V5 核心结果：

| 变体 | CAGR | MDD | Sharpe | Calmar |
|---|---:|---:|---:|---:|
| V0 buyhold 510300 | 2.44% | -46.31% | 0.22 | 0.05 |
| V1 MA200 switch | 3.76% | -41.59% | 0.31 | 0.09 |
| V2 stop/min-hold shell | 5.99% | -24.81% | 0.46 | 0.24 |
| V3 bull momentum | 17.65% | -29.90% | 0.87 | 0.59 |
| V4 bear momentum | 22.53% | -29.90% | 1.02 | 0.75 |
| V5 full D RuleC_clean | 22.75% | -16.58% | 1.10 | 1.37 |

预注册判断要点：

- `V3_minus_V2` 标注为“双向显著”：CAGR/Sharpe 有强正贡献，但 MDD 恶化 5.10pct。
- `V2_minus_V1` 是“止损/最小持仓执行壳”的合并贡献，不能单独归因于止损。
- RuleC_clean 的主要价值用 Calmar 最清楚：V4 `0.75` 提升到 V5 `1.37`。
- RuleC_clean 的命名压力窗口 MDD 改善 100% 集中在 `2015_crash`。
- 除 `2015_crash` 外，其余命名压力窗口 V4/V5 MDD 改善均为 `0.00%`，按 `1e-10` 容差视为精确相等。
- RuleC_clean 应定义为“2015 式过热/尾部事件修复”，不是已证明的泛化风控机制。
- V5 与 V1 的 bootstrap 90% CI 在 annual_ret、Sharpe、Calmar 上均有重叠，不能声称统计分离。
- Bootstrap 基础 seed 为 `20260609`，正式变体 seed 为 `20760609` 到 `20765609`。

## 成本鲁棒性输出

输出目录：

```text
/home/jovyan/data/research_outputs/quant_etf/d_baseline_robustness_v1/
```

关键文件：

```text
decision_memo.md
robustness_cost_summary.csv
robustness_cost_delta_vs_baseline_cost.csv
robustness_key_spreads.csv
robustness_rank_by_cost.csv
robustness_stress_windows.csv
baseline_alignment_check.json
```

Windows 路径：

```text
D:\Quant\data\research_outputs\quant_etf\d_baseline_robustness_v1\decision_memo.md
```

正式判定：

```text
PASS
```

判定理由：在最严成本 `cost_wan_10` 下，V5 的年化收益、Calmar 和 MDD 仍明显优于 V2/V3。

关键数字：

```text
cost_wan_10 V5 CAGR = 18.90%
cost_wan_10 V5 MDD = -17.02%
cost_wan_10 V5 Sharpe = 0.94
cost_wan_10 V5 Calmar = 1.11
```

成本耐受结构：

```text
V2 MDD: -24.81% -> -26.97%，恶化 2.17pct
V5 MDD: -16.58% -> -17.02%，恶化 0.44pct
```

结论：V5 的成本耐受性不是来自交易次数少，而是动量轮动收益足以覆盖较高换手成本，同时 RuleC_clean 保持回撤约束。后续如扩池，必须重点检查新增 ETF 是否进一步提高交易频率。

## 时间鲁棒性输出

输出目录：

```text
/home/jovyan/data/research_outputs/quant_etf/d_baseline_time_robustness_v1/
```

关键文件：

```text
decision_memo.md
time_slice_summary.csv
time_slice_key_spreads.csv
rolling_3y_summary.csv
rolling_3y_key_spreads.csv
leave_one_year_out_summary.csv
leave_one_year_out_key_spreads.csv
annual_marginal_concentration.csv
time_robustness_check.json
```

Windows 路径：

```text
D:\Quant\data\research_outputs\quant_etf\d_baseline_time_robustness_v1\decision_memo.md
```

治理口径：

```text
探索性辅助分析。
不是原 Step 2 / Step 3 预注册主链的一部分。
不作为参数调整、扩池或新增风控机制的依据。
```

关键结论：

- leave-one-year-out 下，V5 相比 V3 的年化收益增量最小值为 `3.47%`，说明收益优势不依赖单一年份。
- 去掉 2015 后，V5 相比 V4 的 MDD 改善为 `0.00%`。
- 2022 年以后，V5 相比 V4 的 MDD 改善为 `0.00%`。
- `recent_2025_2026` 不是 2025 单年，而是 `2025-01-02 ~ 2026-06-09` 区间；V5 年化收益 `57.07%`，区间总收益 `90.89%`。
- `V5_minus_V4` 的 `77.9%` 是年度收益边际贡献的绝对值集中度，不是 MDD 改善集中度。对应年份是 2025，年度收益边际为 `4.52%`。
- `attribution_stress_windows.csv` 没有 `2025_full` 窗口，`2026_ytd` 不代表 2025 年。

## 当前策略定性

D策略当前不能被简化为“MA200赚钱”。更准确的归因是：

```text
核心收益来源 = 牛市动量轮动 + 熊市防守轮动
基础风控来源 = MA200 + 止损/最小持仓执行壳
尾部治理来源 = RuleC_clean 对 2015 式过热事件的修复
```

但需要谨慎：

- V3 是最大 CAGR 增量层，但伴随 MDD 恶化。
- RuleC_clean 不是泛化 alpha，也不是跨环境已验证的通用回撤机制。
- Bootstrap 不支持“V5 统计显著优于 V1”的强表述。
- V4/V5 有大量 `min_hold_skip_count`，实盘执行纪律是关键风险。
- 518880 信号/成交比约 `14:1`，大量熊市黄金信号被执行规则过滤。

## 下一步建议

不要扩 ETF 池，不要新增风控机制。

建议先做“实盘执行审计 / shadow run”：

1. 每天输出一份决策日志：MA200 状态、动量目标、RuleC 状态、止损状态、T+1 pending、最终可执行目标。
2. 明确记录每次 `min_hold_skip`：想换什么、为什么被拦、还剩几天。
3. 记录熊市 518880 信号被过滤的原因：已有持仓、最小持仓、趋势切换、T+1。
4. 用最近若干交易日做 shadow run，确认每日助手和回测引擎给出的目标完全一致。

这一步只解决“回测规则能不能稳定落地执行”，不改策略。

## 复现命令

在容器中运行：

```bash
docker exec quant_jupyter sh -lc "cd /home/jovyan/work/quant_etf && python3 strategy/d_baseline_attribution_v1.py"
docker exec quant_jupyter sh -lc "cd /home/jovyan/work/quant_etf && python3 strategy/d_baseline_robustness_v1.py"
docker exec quant_jupyter sh -lc "cd /home/jovyan/work/quant_etf && python3 strategy/d_baseline_time_robustness_v1.py"
```

本地 git 检查：

```bash
cd /home/yuan/quant_projects/quant_etf
git status --short --branch
git log --oneline -n 8
```

## 新窗口提示词

可以在新窗口粘贴：

```text
请先阅读 /home/yuan/quant_projects/quant_etf/docs/handoff_20260610_step2_attribution_robustness.md，
并以它作为当前权威上下文。

当前状态：P0 规则一致性已完成；D100 RuleC_clean 新冻结基线截止 2026-06-09；
Step 2 V0-V5 归因、成本鲁棒性、时间鲁棒性辅助分析均已完成。
V5 与新冻结 D100 NAV 精确对齐，max_abs_nav_diff = 1.7763568394002505e-15。

下一步不要扩 ETF 池，不要新增风控机制。
请先做实盘执行审计 / shadow run 方案：
每天记录 MA200 状态、动量目标、RuleC 状态、止损状态、T+1 pending、最终可执行目标；
重点记录 min_hold_skip 和 518880 熊市信号被过滤的原因；
目标是确认每日助手和回测引擎规则一致，不调整策略参数。
```
