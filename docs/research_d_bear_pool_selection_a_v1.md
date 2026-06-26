# Bear Pool Selection A V1

**研究名:** `d_bear_pool_selection_a_v1`
**生成日期:** 2026-06-25
**基线:** `D100 RuleC_clean @ 2026-06-09`
**性质判定:** A 通道预注册 / 机制反事实研究计划，不是生产变更，不是参数优化。
**承接来源:** `scratch/b1_bear_pool_selection_v1.md`、`scratch/b2_protocol_bear_pool_selection_v1.md`、`scratch/verdict_bear_pool_selection_b2_final.md`、`docs/handoffs/handoff_20260624_audit_bear_pool_b2_verdict.md`。

---

## 【执行前锁定 - 预注册】

> 以下内容在实现和运行前写定。运行后不得修改本锁定区；若实现发现锁定口径自相矛盾，只能按 Errata 机制登记并交审计复核。本文只定义 A 通道研究，不授权任何生产规则变更。

### 研究问题

在冻结基线 `D100 RuleC_clean @ 2026-06-09` 下，策略已经转入熊市防守池后，现有 20 日动量在 `518880`（黄金）与 `511010`（国债）之间的快速切换，是否可以被一个事前可得、机制盲设的 regime-confirmed switch gate 节流，从而回收一部分避险资产选择的机会成本，同时不恶化防守 sleeve 的回撤质量？

本研究只回答：

- 已经处于熊市防守状态时，金/债之间是否应该更少互切。
- 这种互切节流是否带来正的防守 sleeve 机会成本回收。
- 该效果是否不依赖 2015 或单一压力 episode。

本研究不回答：

- 何时从牛市资产转入防守资产。
- 是否应该改变 MA200 牛熊判断、`daily_stop`、`min_hold`、T+1、ETF 池或 20 日动量窗口。
- 是否应该直接生产化任何新规则。

### 背景与动机

B1 机制筛查显示，熊市池选择具备进入 A 通道的机制基础：

- 冻结基线中有 91 笔熊市交易。
- `518880` / `511010` 使用接近对半，非单资产或 fallback 主导。
- 样本跨 2015-2026，不是单年孤例。
- 熊市池内换仓非常活跃，连续两笔换资产比例高，且 `min_hold(10)` 已经 binding；这说明问题不是“忘了加最小持有”，而是 20 日动量本身可能不适合金/债这对更慢的防守 regime。

B1 也记录了一个重要反证：基线熊市交易两边都不是明显亏损。也就是说，当前机制缺陷不能被包装成“熊市流血”或“止损失败”。更诚实的 edge 定性是：

```text
已转防守后，避险资产选择没有拿到事后更优那只资产的机会成本。
```

B2 是受控污染探索，只能给出 candidate 资格，不能提供 A gate。审计已允许进入 A 通道筹备，但附加两个强制约束：

- A 预注册的立项内核必须来自机制可重复性和干净 B1，不得来自 B2 的事后诊断数值。
- A gate 写出后必须再次交审计员复核 gate 盲设，确认未继承 B2 数值或 leg 明细。

### Prior B2 Exploration Disclosure

本研究承认并披露：在 A 预注册前，项目已经完成 bear_pool_selection B2 受控窥视。以下信息已经污染，**只作为流程披露，不作为本研究 gate、阈值、变量方向、成功标准或解释强度的依据**：

- `scratch/b2_pollution_log.md` 登记的基线熊市交易读数：`518880 +1.36% / win 57%`、`511010 +0.14% / win 64%`。
- B2 crash leg 诊断中的 leg 数量、选错比例、单 leg 贡献、总选错回撤、容器到 leg 映射、B+C 计数、任意 leg 明细。
- B2 对每段 leg 内“实际 sleeve vs 事后最优静态资产”的诊断结果。

本 A 预注册的候选 gate 只允许来自以下来源：

- 干净 B1 的机制陈述：20 日动量对金/债防守对可能过快。
- 交易成本 / 换仓摩擦 / 防守 sleeve 稳定性这一类事前成本。
- 事前可得的市场定价日频 regime 序列：`USDCNH` 20 日变化、10Y 国债收益率 20 日变化。
- 明确的边界护栏：只控制已在熊市防守池内的金/债互切。

### 核心假设

**主假设 H1:** 对 `518880` / `511010` 这对防守资产，20 日动量信号的切换频率快于宏观 regime 的持续频率。若只在外部 regime 状态与 20 日动量目标一致时允许金/债互切，则可减少防守 sleeve 的无效切换，并提高扣成本后的防守 sleeve 收益。

**风险护栏 H2:** 该节流不能通过牺牲防守质量换收益。候选方案不得显著恶化熊市防守 sleeve 的最大回撤、压力窗口表现或 2015 / 非 2015 分层表现。

**可证伪点 H3:** 如果节流只减少换仓但不提升净收益，或提升来自单一年份 / 单一压力窗口，或回撤质量变差，则本方向 no-go 或 observe，不进入生产规则讨论。

### 样本定义

#### 主样本

主样本为冻结基线中所有真实熊市防守池暴露日与防守池交易事件：

- 市场状态由冻结基线既有规则决定：`510300 close < MA200(200)` 为熊市状态。
- 防守池资产只包含 `518880` 与 `511010`。
- 使用冻结基线真实路径重放，不人工筛选 crash leg，不使用 blind zone 子集，不剔除亏损点或异常点。
- 起止区间固定为 `2015-01-01` 至 `2026-06-09`。

#### 事件分母

本研究须在任何绩效指标前先输出样本量：

- `bear_trade_count`: 冻结基线实际熊市交易笔数。
- `bear_sleeve_day_count`: 实际处于 `518880` / `511010` 防守 sleeve 的交易日数。
- `bear_intra_switch_attempt_count`: 已在 `518880` / `511010` 中持有一只，raw 20 日动量目标指向另一只的尝试次数。
- `gate_allowed_switch_count`: 候选 gate 允许互切的次数。
- `gate_blocked_switch_count`: 候选 gate 阻止互切的次数。
- `year_count` 与按年份的 `bear_intra_switch_attempt_count`。

若 `bear_trade_count < 40` 或 `bear_intra_switch_attempt_count < 20`，则禁止给出 go 结论，只能输出 observe 诊断。根据 B1，预期样本量足够；但实际实现仍必须先报告。

#### Minimum Effective Sample Requirement

除主样本量外，本研究还必须报告 gate 实际作用后的有效样本：

- `gate_touched_switch_count = gate_allowed_switch_count + gate_blocked_switch_count`
- `gate_blocked_switch_count`
- `gate_allowed_switch_count`

`gate_touched_switch_count` 只统计满足以下条件的事件：

- `current_asset` 属于 `{518880, 511010}`，即已经在防守池内。
- `raw_bear_target != current_asset`，即存在真实互切尝试。

不统计 `raw_bear_target == current_asset` 的保持日；黄金继续黄金、国债继续国债不属于 gate 触达样本。

若 `gate_touched_switch_count < 15`，则结果只能视为探索性证据，禁止给出 `go for second-round audit review`。理由是：A 通道验证的是候选机制是否能稳定改变系统行为；若 gate 实际触达样本过少，则任何收益 / 回撤差异都可能由少数交易决定，不具备可审计的机制稳定性。

### 候选规则：Regime-Confirmed Switch Gate

本候选只作用于熊市防守池内部互切。它不改变进入熊市防守的日期，也不改变从熊市恢复牛市的日期。

#### 输入变量

每日在决策点使用以下 PIT 数据，全部按 `t` 日收盘可得并在 `t+1` 执行：

| 变量 | 定义 | 方向解释 |
|---|---|---|
| `usd_cnh_20d_ret` | `USDCNH_close_t / USDCNH_close_{t-20} - 1` | 上升表示人民币贬值 / 美元压力上升，偏向黄金防守 |
| `cn10y_20d_bp` | `CN10Y_yield_t - CN10Y_yield_{t-20}`，单位 bp | 上升表示国债价格压力，偏向黄金；下降表示国债价格支持，偏向国债 |

数据可得性要求：

- `USDCNH` 必须使用日频市场价格序列。
- `CN10Y_yield` 必须使用日频市场收益率序列。
- 若某数据源只能提供事后修订或发布日期不明确的数据，本研究实现必须 no-go for data quality，不得用宏观月度发布数据替代。
- 若任一输入当日缺失，`external_regime_target = none`，不得前填超过 5 个交易日。

CN10Y 数据源验证是 G0 前置审计项。实现可以编写数据审计代码，但在完成以下验证前，不得解释绩效结果或判定任何 gate：

- 明确记录 `CN10Y_yield` 的数据源名称、口径和实际发布时间。
- 验证 t 日数值在 t+1 执行前可得；若发布时间不明确，或可能用到 t+1 后才修订完成的 t 日数值，则判定 `invalid / data no-go`。
- 检查样本期内是否存在事后修订；若存在修订，必须使用首次发布值。若无法取得首次发布值或无法验证修订历史，必须在 `sample_diagnostics.csv` 中披露，并按 G0 风险处理。
- `USDCNH` 与 `CN10Y_yield` 均需输出按年缺失率，避免总缺失率掩盖早期年份或单一压力窗口的数据质量问题。

#### 外部 regime target

外部 regime target 固定如下：

| 条件 | `external_regime_target` |
|---|---|
| `usd_cnh_20d_ret > 0` 且 `cn10y_20d_bp >= 0` | `518880` |
| `usd_cnh_20d_ret <= 0` 且 `cn10y_20d_bp < 0` | `511010` |
| 其他情况 | `none` |

解释：

- 人民币贬值压力与国债收益率上行同时出现时，黄金相对更符合防守机制。
- 国债收益率下行且没有人民币贬值压力时，国债相对更符合防守机制。
- 两个信号冲突或不充分时，不用外部 regime 预测资产，只保持现有防守资产，避免把噪声包装成信号。

`external_regime_target = none` 是显式设计，不是缺失分支。它表示外部 regime 没有形成可执行共识；由于 `raw_bear_target` 只能是 `518880` 或 `511010`，所以 `raw_bear_target == external_regime_target` 必然为 false，互切会被阻止，系统保持当前防守资产。

#### 状态机语义

状态变量：

```text
current_asset        当前实际持有标的
market_mode          冻结基线 MA200 牛熊状态
raw_bear_target      冻结基线熊市池 20 日动量目标，含双负 fallback
external_regime_target
candidate_target
```

`current_asset` 固定指 decision date 收盘后、下一交易日执行前的实际持仓状态；不得在同一决策日内改用候选 gate 后或执行壳处理后的临时目标解释。

每日更新顺序固定：

1. 按冻结基线计算 `market_mode`。
2. 按冻结基线计算 `raw_bear_target`。
3. 用 `USDCNH` 与 `CN10Y` 计算 `external_regime_target`。
4. 若 `market_mode != bear`，候选规则不介入，完全使用冻结基线目标。
5. 若 `market_mode == bear` 且 `current_asset` 不在 `518880` / `511010`，说明正在进入防守池，候选规则不拦截首次防守进入，使用冻结基线 `raw_bear_target`。
6. 若 `market_mode == bear` 且 `current_asset`、`raw_bear_target` 都在防守池：
   - 若 `raw_bear_target == current_asset`，保持。
   - 若 `raw_bear_target != current_asset` 且 `raw_bear_target == external_regime_target`，允许互切。
   - 若 `raw_bear_target != current_asset` 且 `raw_bear_target != external_regime_target`，阻止互切，继续持有 `current_asset`。
7. 再按冻结基线既有 T+1、`min_hold`、成本和执行约束生成可执行路径。

边界归属：

- t 日信号使用 t 日收盘数据，交易仍按冻结基线 T+1。
- 熊市首次进入防守池不被本 gate 阻止，避免改变“何时转防守”。
- 从熊市恢复牛市时，本 gate 立即失效，恢复路径完全由冻结基线决定。
- 双负 fallback 仍由冻结基线决定；若 fallback 使 `raw_bear_target = 511010`，它仍需通过上述互切 gate，除非是首次进入防守池。
- fallback 与 gate 的优先级固定为：冻结基线先产生 `raw_bear_target`，candidate gate 再决定是否允许熊市池内部互切。也就是说，candidate 选择 `regime gate` 优先于“已在防守池内的 fallback 互切执行”。若因此导致防守 sleeve 回撤或压力窗口收益恶化，则责任归属于候选机制，并按 G4 或压力窗口护栏判定失败；不得事后解释为 fallback 应该绕过 gate。

#### 玩具 trace

| t | market_mode | current_asset | raw_bear_target | usd_cnh_20d_ret | cn10y_20d_bp | external_regime_target | candidate action |
|---|---|---|---|---:|---:|---|---|
| 1 | bull | 510300 | n/a | 0.2% | 3 | 518880 | 不介入 |
| 2 | bear | 510300 | 518880 | 0.3% | 5 | 518880 | 首次进防守，允许 518880 |
| 3 | bear | 518880 | 511010 | 0.4% | 6 | 518880 | 阻止互切，继续 518880 |
| 4 | bear | 518880 | 511010 | -0.1% | -4 | 511010 | 允许切至 511010 |
| 5 | bear | 511010 | 518880 | -0.2% | -3 | 511010 | 阻止互切，继续 511010 |
| 5a | bear | 518880 | 511010 | 0.3% | 4 | 518880 | 阻止 fallback 切换，继续 518880（独立示例，非接续 row 5） |
| 6 | bear | 511010 | 518880 | 0.5% | 2 | 518880 | 允许切至 518880 |
| 7 | bull | 518880 | n/a | 0.1% | 1 | 518880 | gate 失效，按冻结基线恢复牛市 |

### 方法

#### 研究定位

本研究实现一个独立研究脚本，重放冻结基线与候选 gate 路径。候选路径只用于 A 通道评估，不进入生产代码，不写 shadow 状态，不改 operator state。

#### 脚本路径

预期脚本：

```text
strategy/d_bear_pool_selection_a_v1.py
```

#### 输出目录

```text
/home/jovyan/data/research_outputs/quant_etf/d_bear_pool_selection_a_v1/
```

#### 输出文件

| 文件 | 内容 |
|---|---|
| `sample_diagnostics.csv` | 样本量、年份分布、数据缺失、可用性诊断；必须包含 `cn10y_data_source`、`cn10y_revision_count` 或无法验证修订历史的披露、`usdcnh_missing_by_year`、`cn10y_missing_by_year` |
| `daily_path.csv` | baseline 与 candidate 每日目标、持仓、regime 输入、gate 决策；必须包含 `abs_usdcnh_20d_ret`、`abs_cn10y_20d_bp` 作为解释诊断列，不参与 gate 决策 |
| `switch_events.csv` | 熊市池内部互切尝试、允许 / 阻止原因、决策日 / 实际执行日、执行约束状态；必须区分 `gate_reason = allowed / regime_mismatch / regime_none` 与 `execution_status = executed / delayed_by_min_hold / n/a`；`execution_status` 只对 `gate_reason = allowed` 的事件取值，若 `gate_reason != allowed`，则阻止原因完全由 `gate_reason` 承载 |
| `sleeve_performance.csv` | baseline 与 candidate 防守 sleeve 日收益、成本、净值、回撤 |
| `year_summary.csv` | 年度与 2015 / 非 2015 分层结果 |
| `stress_window_summary.csv` | 固定压力窗口结果 |
| `gate_results.json` | 机器可读 gate 结果 |
| `decision_memo.md` | 人工可读结论，必须披露所有 gate 与 no-go 风险 |

#### 固定压力窗口

压力窗口固定为：

| Window | Start | End |
|---|---:|---:|
| `2015_crash` | 2015-06-15 | 2015-08-26 |
| `2018_full` | 2018-01-01 | 2018-12-31 |
| `2021_full` | 2021-01-01 | 2021-12-31 |
| `2022_full` | 2022-01-01 | 2022-12-31 |
| `2024_full` | 2024-01-01 | 2024-12-31 |

压力窗口只用于稳健性和解释，不用于选择阈值。

### 评价指标

所有指标均先计算 baseline，再计算 candidate。成本假设沿用冻结基线，不新增成本参数。

#### 主指标

| 指标 | 定义 |
|---|---|
| `delta_bear_sleeve_net_return_pp` | candidate 防守 sleeve 扣成本累计收益 - baseline 防守 sleeve 扣成本累计收益 |
| `switch_reduction_pct` | 1 - candidate 熊市池内部互切次数 / baseline 熊市池内部互切次数 |
| `delta_bear_sleeve_mdd_pp` | candidate 防守 sleeve MDD - baseline 防守 sleeve MDD，恶化为负 |

#### 机会成本定义

本研究的“机会成本回收”只用以下预注册指标定义，不允许事后改用更好看的指标：

- 防守 sleeve 扣成本累计收益是否高于 baseline：`delta_bear_sleeve_net_return_pp > 0`。
- 熊市池内部互切次数是否实质下降：`switch_reduction_pct >= 25%`。
- 换仓摩擦是否下降：candidate 的防守池内部交易成本总额低于 baseline。
- 持有期是否更符合低频防守机制：candidate 的防守池资产平均持有天数高于 baseline。

`delta_bear_sleeve_net_return_pp` 是主收益口径；减少交易、降低成本、增加持有期是机制解释口径，不能单独构成 go。

#### 分层指标

- `delta_bear_sleeve_net_return_pp_2015`
- `delta_bear_sleeve_net_return_pp_non2015`
- 各压力窗口 `delta_bear_sleeve_net_return_pp`
- 各年份 `delta_bear_sleeve_net_return_pp`
- `gate_blocked_switch_count` 与 `gate_allowed_switch_count`
- 输入数据缺失率与前填天数分布
- `switch_events.csv` 是否显式区分 `decision_date`、`actual_execution_date` 与 `execution_status`
- `switch_events.csv` 中 `execution_status` 是否只对 `gate_reason = allowed` 的事件取 `executed / delayed_by_min_hold`，并在 `gate_reason != allowed` 时保持 `n/a`，避免与 `gate_reason` 重复表达阻止原因

### Gate 定义

本轮 gate 只判断是否值得进入后续“生产候选前复核 / 更严格 A2”讨论，不直接授权生产规则。

| Gate | 指标 | 门槛 | 通过条件 |
|---|---|---:|---|
| G0 | `data_quality` | 固定 | `USDCNH` 与 `CN10Y` PIT 可得，缺失率不超过 5%，无发布日期前视；CN10Y 数据源前置验证完成且写入 `sample_diagnostics.csv` |
| G1 | `sample_size` | 固定 | `bear_trade_count >= 40`、`bear_intra_switch_attempt_count >= 20` 且 `gate_touched_switch_count >= 15` |
| G2 | `switch_reduction_pct` | 25% | candidate 熊市池内部互切次数至少减少 25% |
| G3 | `delta_bear_sleeve_net_return_pp` | 0 | candidate 扣成本防守 sleeve 累计收益高于 baseline |
| G4 | `drawdown_guardrail` | -1.0pp | `delta_bear_sleeve_mdd_pp >= -1.0pp`，且任一压力窗口净收益恶化不超过 1.0pp |
| G5 | `single_year_dependency` | 固定 | 非 2015 分层 `delta_bear_sleeve_net_return_pp_non2015 >= 0`；若总改善完全依赖 2015，则不通过 |
| G6 | `role_boundary` | 0 | `decision_memo.md` 不提出生产化、调参、改 MA200、改防守时机、改 ETF 池建议 |

#### Gate 门槛来源说明

G2 的 25% 是机制影响门槛，不是收益回测阈值。候选 gate 的研究目标是节流熊市池内部过快互切；若互切次数下降不足 25%，说明它对系统行为的改变太弱，即使个别绩效指标改善，也不足以证明机制有效。

G4 的 `-1.0pp` 是防守质量护栏，不是优化出来的容忍度。本研究的 edge 被定义为机会成本回收，而不是用更大回撤换收益；因此 candidate 的防守 sleeve MDD 和任一固定压力窗口净收益都只能有极小恶化空间。若恶化超过 1.0pp，则说明候选机制可能牺牲了防守质量，直接 no-go。
若 G3 通过但 `delta_bear_sleeve_net_return_pp < 0.5pp`，`decision_memo.md` 必须分解改善来源：成本节省、持有期变化、交易次数变化；若未提供分解，则视为 G6 违规，而不是把 G3 改判为不通过。

`gate_touched_switch_count >= 15` 是最低有效样本门槛。该门槛只判断结果是否足以被审计解释，不用于挑选候选版本；若低于该门槛，即便 G2-G4 表面通过，也只能输出 observe。

若 `gate_touched_switch_count` 在 15-25 之间，`decision_memo.md` 必须披露“样本量接近最低门槛，机制解释置信度有限”，不得使用强结论语言。

### 成功标准

若 G0-G6 全部通过，结论为：

```text
go for second-round audit review
```

含义仅为：候选 gate 在 A 通道中表现足够干净，值得交审计员做第二轮 gate 盲设复核与实现复核。即使通过，也不得直接改生产规则。

### 失败标准

- G0 失败：`invalid / data no-go`。不得解读任何绩效结果。
- G1 失败：`observe only`。主样本或 gate 实际触达样本不足，不给 go。
- G2 失败：`no-go`。节流机制没有实际发生。
- G3 失败：`no-go`。节流没有回收机会成本。
- G4 失败：`no-go`。收益来自牺牲防守质量。
- G5 失败：`observe / no-go`。若仅 2015 贡献且非 2015 为负，判定 no-go；若 2015 为主但非 2015 不负，判定 observe，交审计决定是否需要 A2。
- G6 失败：`invalid / role violation`。memo 越界，必须重写，不得使用越界结论。

### 稳健性检查

必须输出但不用于挑选更好版本：

- 2015 vs 非 2015 分层。
- 按年份结果表。
- 固定压力窗口表。
- 去除成本与加入冻结成本的对照表。
- `external_regime_target = none` 的天数占比。
- 若 `external_regime_target = none` 占比超过 50%，`decision_memo.md` 必须单列“真 regime 冲突阻止次数”与“无共识阻止次数”，避免把无共识误读成 regime 失败。
- `gate_reason` 分布：`allowed`、`regime_mismatch`、`regime_none` 的次数与占比。
- `gate_allowed_switch` 事件发生时，`abs_usdcnh_20d_ret` 与 `abs_cn10y_20d_bp` 的 p10 / p25 / p50 / p75 / p90 分位数；若允许切换主要集中在近零弱信号区域，`decision_memo.md` 必须披露并解释，但不得据此新增阈值。
- 被阻止的 switch 中，下一次允许互切前的等待天数分布。

### 禁止事项

本研究禁止：

- 使用 B2 leg 数值、B2 leg 明细或 B2 事后最优资产路径设计 gate。
- 使用 blind zone 子集作为主样本。
- 修改 MA200 牛熊判断。
- 修改何时进入或退出防守状态。
- 修改 `daily_stop`、`min_hold`、T+1、20 日动量窗口、ETF 池。
- 尝试多个 lookback、多个阈值后选择最好结果。
- 使用机器学习、回归拟合、网格搜索或遗传优化。
- 用 CPI、M2、社融等存在公布滞后的宏观总量，除非另写实际可得日对齐协议并重新预注册。
- 将本研究结果写成实时交易建议或生产规则变更。

### 冻结规则对照

| 冻结规则 | 本研究处理 |
|---|---|
| 510300 MA200 牛熊判断 | 不修改，只决定 gate 是否生效 |
| 熊市池 `518880` / `511010` | 不修改 |
| 20 日动量排序 | 不修改，只作为 `raw_bear_target` |
| 双负 fallback 到 `511010` | 不修改 |
| `min_hold(10)` | 不修改，candidate target 之后仍按冻结执行壳处理 |
| T+1 | 不修改 |
| 成本假设 | 不修改；候选路径成本计算完全沿用 `D100 RuleC_clean @ 2026-06-09` 的成本配置 |
| `daily_stop` | 不修改 |
| RuleC | 不修改；熊市防守池内部研究不触碰 RuleC |

### 第二轮审计要求

本预注册完成并 commit 后，必须交审计员复核以下事项，审计通过前不得交工程实现：

- gate 是否确实未继承 B2 数值、B2 leg 明细、B2 事后诊断路径。
- `USDCNH` / `CN10Y` 数据是否 PIT 可得。
- 状态机是否只控制已在防守池内的金/债互切，未改变防守进入 / 退出时点。
- 成功标准是否围绕机会成本回收，而不是“防熊市流血”叙事。
- G2 / G4 / 最低有效样本门槛是否具备事前机制解释，而不是看数后阈值。
- `external_regime_target = none` 的占比是否同步披露，并与“真 regime 冲突阻止次数”分开解释。
- regime 冲突处理是否严格按以下逻辑实现：`USDCNH` 与 `CN10Y` 信号冲突时 `external_regime_target = none`，`none` 与 `{518880, 511010}` 中任何 `raw_bear_target` 都不相等，因此阻止互切并保持 `current_asset`。
- `external_regime_target = none` 与 fallback 优先级是否在实现中严格按本文状态机执行。
- fallback 与 gate 的优先级是否严格实现为：冻结基线先产生含双负 fallback 的 `raw_bear_target`，candidate gate 再决定是否允许熊市池内部互切；若 fallback 产生的 `raw_bear_target` 被 gate 阻止，系统保持 `current_asset`，且若因此恶化防守 sleeve，责任归属于候选机制并按 G4 判定。
- 输出 memo 是否禁止生产规则建议。

---

## 【执行后填写 - 研究结果】

> 待实现和运行后填写。不得在执行前预填任何结果。

### 样本诊断

待填写。

### Gate 结果

待填写。

### 关键结果

待填写。

### 结论

待填写：`go for second-round audit review` / `observe` / `no-go` / `invalid`。

### 审计定论

待第二轮审计后填写。
