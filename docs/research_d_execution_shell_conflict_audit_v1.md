# Execution Shell Conflict Audit V1

**研究名:** `d_execution_shell_conflict_audit_v1`
**生成日期:** 2026-06-18
**基线:** `D100 RuleC_clean @ 2026-06-09`（CAGR 22.75%，MDD -16.58%，Sharpe 1.10，Calmar 1.37）
**性质判定:** 独立诊断 / 执行机制审计，不是生产变更，不是参数优化。
**前序背景:** `docs/research_d_ma200_break_audit_v1a.md`、`docs/research_d_ma200_break_audit_v1b.md`

---

## 【执行前锁定 - 预注册】

> 以下内容在脚本运行前写定，运行后不得修改。本文只定义诊断口径和后续研究准入 gate，不授权任何生产规则变更。

### 研究问题

在冻结基线 `D100 RuleC_clean @ 2026-06-09` 下，`min_hold`、T+1、`daily_stop`、MA200 趋势切换优先级之间，是否存在可重复、可分类、对压力窗口有集中贡献的执行路径冲突？

### 背景与动机

MA200 v1a 审计确认：510300 跌破 MA200 的事件中存在大量 false_break / ambiguous 事件，且这些事件会实际触发牛转熊换仓，说明 MA200 边界信号确实有脆弱性。

MA200 v1b 反事实回测随后证伪了“牛转熊延迟确认”这条路线：N=3 主配置相对同引擎 baseline 的 ΔCalmar = -0.5956，ΔCAGR = -2.31pp，MDD 从 -16.58% 恶化到 -26.31%，no-go。核心机制教训是：`-7% daily_stop` 与 MA200 即时切换的组合，在 2015 式连续下跌中存在一个漏网区。单日没有触发 `-7%`，但连续下跌叠加确认延迟会非线性放大代价。

这个 no-go 结果没有推翻当前基线，反而暴露了一个未还清的认知债务：当前执行壳在不同规则优先级下究竟如何处理路径冲突，尤其是：

- `min_hold` 是否阻止了某些本应更早发生的回归或换仓。
- MA200 牛转熊切换打破 `min_hold` 的路径，与 MA200 熊转牛恢复被 `min_hold` 阻止的路径，是否具有不对称代价。
- `daily_stop` 后的防守冷却与 T+1 约束，是否在快速反弹窗口中造成系统性踏空。
- 单日止损无法捕获的累计下跌漏网区，是否只集中在 2015，还是在其他压力窗口也存在同类路径。

因此，本轮研究只做解释审计：把执行壳的真实路径拆开、计数、分层、归因。它不调参，不反事实生产化，不提出候选规则。

### 核心假设

**主假设（可证伪）：** 在 `[2015-01-01, 2026-06-09]` 区间内，冻结基线的执行壳存在足够多的、可被互斥分类解释的路径冲突事件；这些事件在 episode 折叠后样本数不低于 5，并且至少一个路径类别具有足够的局部影响或压力窗口集中度，值得进入后续单独预注册研究。

若路径无法完整分类、episode 样本不足，或影响高度零散，则本方向仅记为 observe，不进入后续机制变更研究。

### 方法

**研究定位:** 诊断当前基线执行壳，不改变任何策略规则。

**数据源:** 正式 TDX parquet，沿用生产加载口径，与 `D100 RuleC_clean @ 2026-06-09` 完全一致。

**时间区间:** 2015-01-01 至 2026-06-09。

**回放引擎:** 复用生产一致的 shadow replay / baseline replay 口径。脚本只读取并重放冻结基线行为，记录规则路径和局部归因，不生成替代 NAV 曲线作为生产候选。

**raw target 重建口径:** `raw_target` 必须由同一 replay 引擎在每日决策点逐日计算并落字段，不能通过运行一个“不施加 min_hold / T+1 / stop 约束”的替代策略反推。具体顺序固定为：先按当日收盘数据计算 MA200 market mode、20 日 momentum rank、RuleC 权重、熊市双负 fallback，得到 `raw_signal_target` / `raw_signal_weights` / `raw_signal_reason`；再按生产优先级依次应用 `daily_stop`、趋势切换、pending / T+1、`min_hold` / hold_days 约束，得到 `final_executable_target`。审计只比较同一日的 raw signal 字段与 final executable 字段，不把 raw signal 串成独立 NAV 策略。若现有 replay 无法直接输出这些中间字段，开发工程师应先补记录字段，再运行审计；不得用事后成交结果倒推 raw target。

**脚本路径:** `strategy/d_execution_shell_conflict_audit_v1.py`

**输出目录:** `/home/jovyan/data/research_outputs/quant_etf/d_execution_shell_conflict_audit_v1/`

### 关键变量定义

#### 1. material_conflict_event

满足以下任一条件的交易日或 pending 路径，记为一个 `material_conflict_event`：

- 原始目标与最终可执行目标不同，且差异由 `min_hold`、T+1、`daily_stop`、趋势切换优先级之一解释。
- 当前持仓处于 bull exposure，未触发单日 `daily_stop`，但在退出前出现累计下跌漏网区 episode。
- 发生趋势切换、止损、pending 覆盖、或回归信号被阻止，导致执行路径与“当日 raw signal”不同。

连续同一主因、同一持仓、同一 raw target 的事件日折叠为一个 episode，避免连续信号重复计数。

#### 2. 互斥路径分类

每个 event / episode 必须归入且只能归入以下一个主分类：

| 分类 | 定义 |
|------|------|
| `trend_down_breaks_min_hold` | 510300 从牛市状态切为熊市状态，并打破尚未满足的 `min_hold`，生成 T+1 防守换仓 |
| `trend_up_blocked_by_min_hold` | 510300 从熊市状态恢复牛市状态，raw target 指向牛市池，但最终执行被 `min_hold` 或持仓锁定阻止；不含止损后冷却，后者由 `daily_stop_then_cooling_block` 优先捕获 |
| `daily_stop_then_cooling_block` | `daily_stop` 已触发并进入防守资产，随后 raw target 尝试回归或切换，但被 T+1 / `min_hold` / 冷却路径阻止 |
| `t1_pending_overwrite_or_delay` | T 日已有 pending，T+1 执行前后出现新信号，导致 pending 被延迟、覆盖、或继续等待 |
| `blind_zone_drawdown` | bull exposure 中未出现任一单日 `daily_stop_signal`，但从局部峰值到退出前的累计当前主目标跌幅达到或超过现有 `-7%` 止损幅度 |
| `momentum_min_hold_block` | 仅因 20 日动量排名变化导致 raw target 改变，但最终被 `min_hold` 阻止，且不涉及趋势切换或止损 |
| `other_classified` | 上述分类未覆盖，但脚本能给出明确、可复核的规则原因 |
| `unclassified` | 无法解释的路径。此类只用于质量控制，不允许在 memo 中被解释为策略现象 |

分类优先级固定如下：

```text
daily_stop_then_cooling_block
trend_down_breaks_min_hold
trend_up_blocked_by_min_hold
t1_pending_overwrite_or_delay
blind_zone_drawdown
momentum_min_hold_block
other_classified
unclassified
```

若同一日满足多个条件，按以上优先级归类，并在明细中保留 secondary_flags。

#### 3. blind_zone_drawdown

`blind_zone_drawdown` 只用现有 `-7%` 止损阈值定义，不引入任何候选阈值。

一个 `blind_zone_drawdown` episode 需要同时满足：

- 当前主目标为 bull pool ETF，或 RuleC 半仓中存在 bull exposure。
- episode 内任一单日当前主目标 close-to-close 跌幅均未达到 `<= -7%`，即没有触发 `daily_stop_signal`。
- 从 episode 局部峰值到退出前最低点，当前主目标累计跌幅 `<= -7%`。
- episode 结束于实际趋势切换、止损、换仓、或累计 drawdown 从局部低点恢复超过一半。恢复超过一半的公式固定为：若局部峰值价格为 `peak_price`、局部最低价为 `trough_price`，则 `trough_drawdown = trough_price / peak_price - 1`；当后续价格 `close_t >= trough_price + (peak_price - trough_price) * 0.5` 时，视为从低点恢复超过一半。

该定义只用于识别“单日止损捕获不到的累计下跌路径”，不得解释为“止损阈值应改为某个新数字”。

#### 4. local_impact_pp

为避免直接设计替代策略，本轮只计算局部归因，不生成可生产化 counterfactual NAV。

非 `blind_zone_drawdown` 的路径，`local_impact_pp` 按 episode 记录以下观察值：

- `actual_nav_return_during_block`：episode 期间真实基线 NAV 收益。
- `raw_target_return_during_block`：同期间 raw target 的价格收益或组合近似收益。
- `current_holding_return_during_block`：同期间实际持仓主腿收益。
- `local_impact_pp = actual_nav_return_during_block - raw_target_return_during_block`。

`blind_zone_drawdown` 没有“被拦截的 raw target”作为自然对照，当前持仓通常就是 raw target，因此不得使用上述差值口径。该类 episode 单独记录：

- `blind_zone_actual_nav_return_pp`：episode 期间真实基线 NAV 收益。
- `blind_zone_primary_drawdown_pp`：episode 内当前主目标从局部峰值到退出前最低点的跌幅。
- `blind_zone_max_1d_return_pp`：episode 内当前主目标最大单日跌幅，用于确认未触发 `daily_stop_signal`。

`blind_zone_drawdown` 的损失量级不得与其他类别的 `local_impact_pp` 横向比较，只能在 `blind_zone_episodes.csv` 和 memo 的专门段落中解释。所有局部影响指标只用于判断路径是否值得后续研究，不得直接作为生产规则收益预测。

### 输出文件

| 文件 | 内容 |
|------|------|
| `execution_shell_events.csv` | event-level 明细，含日期、持仓、raw target、final target、主分类、secondary_flags、rule fields |
| `execution_shell_episodes.csv` | episode-level 折叠表，含起止日期、主分类、压力窗口标签、event_count、exposure_days、local_impact_pp；`blind_zone_drawdown` 行的 `local_impact_pp` 留空 |
| `path_summary.csv` | 按路径分类汇总 event_count、episode_count、exposure_days、local_impact_pp 分布；另列 `trend_down_breaks_min_hold` vs `trend_up_blocked_by_min_hold` 的 episode_count、sum_local_impact_pp、median_local_impact_pp 对比 |
| `stress_window_summary.csv` | 2015 / 2018 / 2021 / 2022 / 2024 / 2026 压力窗口内各路径分布 |
| `blind_zone_episodes.csv` | `blind_zone_drawdown` 专表，含累计跌幅、单日最大跌幅、实际 NAV 收益、是否触发趋势切换、是否触发止损 |
| `gate_results.json` | 机器可读 gate 结果 |
| `decision_memo.md` | 人工可读结论，只允许解释路径，不允许提出参数候选；必须包含 `trend_down_breaks_min_hold` 与 `trend_up_blocked_by_min_hold` 的不对称代价小节 |

### Gate 定义（后续研究准入门槛）

本轮 gate 只判断“是否值得后续单独预注册研究”，不判断“是否改生产规则”。

| Gate | 指标 | 门槛 | 通过条件 | 含义 |
|------|------|------|----------|------|
| G1 | `classification_coverage` | 95% | `classified_events / material_conflict_events >= 95%` | 路径可解释，审计有效 |
| G2 | `unclassified_event_count` | 5 | `<= 5` | 未解释路径不能太多 |
| G3 | `material_episode_count` | 5 | `>= 5` | episode 样本达到最低可靠性 |
| G4 | `dominant_path_materiality` | 见下 | 至少一个主路径满足 materiality 条件 | 存在值得后续研究的路径簇 |
| G5 | `forbidden_parameter_recommendation_count` | 0 | `== 0` | 输出未越界到参数建议 |

`dominant_path_materiality` 的通过条件为以下任一项成立：

- 任一非 `blind_zone_drawdown` 主路径 `episode_count >= 3` 且 `abs(sum(local_impact_pp)) >= 2.0pp`。
- 任一主路径覆盖 `>= 2` 个压力窗口，且每个窗口至少有 1 个 episode。
- `blind_zone_drawdown` 至少有 1 个 episode，且该 episode 的累计当前主目标跌幅 `<= -7%`，并落在已定义压力窗口内。

G1、G2 是审计质量 gate。G3、G4 是后续研究准入 gate。G5 是角色边界 gate。由于 v1b 已经暴露 2015 连续下跌漏网区，G4 的 `blind_zone_drawdown` 子条件若通过并不应被解释为惊喜发现；它只用于把已知机制教训制度化归档，并检查同类路径是否还出现在其他压力窗口。

### 成功标准（go）

G1-G5 全部通过：判定为 **go for follow-up preregistration**。含义是：执行壳存在足够清晰且足够重要的路径簇，下一步可以围绕具体路径写单独预注册研究。

go 后允许的下一步只有：

- 写一个新的机制研究预注册，例如 `d_<specific_path>_v1`。
- 在新预注册中重新定义假设、样本、gate。
- 继续禁止直接修改 `min_hold`、T+1、`daily_stop`、MA200 规则。

### 失败标准（observe / no-go）

- 若 G1 或 G2 失败：判定为 **no-go for this audit implementation**。含义是分类口径或脚本质量不足，需要先修审计工具，不能解读结果。
- 若 G1、G2 通过，但 G3 或 G4 失败：判定为 **observe**。含义是路径可解释，但样本不足或影响不集中，不进入后续机制变更研究。
- 若 G5 失败：判定为 **invalid / role violation**。含义是 memo 越界提出了参数或生产规则候选，必须重写 memo，且不得使用越界结论。

### 样本量预估

依据已有文档的事前信息：

- MA200 v1a 检出 36 次 downcross，其中 32 次为 action_impact，事件层样本足够。
- v1b episode 折叠后存在 18 个 downcross episode，且 2015、2018、2021、2024 等压力窗口均有相关路径。
- `research_d_shadow_run_v1.md` 已要求记录 `min_hold_blocked`、`pending_order_after`、`daily_stop_signal` 等字段，说明执行壳路径在生产审计中本来就是高价值对象。

预期 event 数足够，但 episode 独立样本可能偏少。因此本轮不做统计显著性检验，只用 episode 数、路径集中度、局部影响量级作为后续研究准入条件。

### 本轮不覆盖的内容

- 不修改 `10 日 min_hold`，不提出任何新 `min_hold` 天数。
- 不修改 `-7% daily_stop`，不提出任何新止损阈值。
- 不修改 T+1 约束。
- 不修改 MA200 牛熊判断。
- 不修改 20 日动量窗口。
- 不修改 ETF 池。
- 不生产化任何路径规则。
- 不生成“如果把规则改成 X，绩效会怎样”的完整替代策略回测。
- 不输出探索性新阈值口径，例如 `-5%` 累计下跌窗口；若未来要放宽 `blind_zone_drawdown` 定义，须另立观察性附录或新预注册，且不得参与本轮 gate。
- 不使用本轮局部归因结果直接提出生产变更。
- 不允许在 `decision_memo.md` 中出现“建议改为 N 日”“阈值改为 X%”“T+1 改为 T+0”等候选参数句式。

### 冻结规则对照

以下冻结规则在本研究中只作为被审计对象，不作为变量：

| 冻结规则 | 本研究处理 |
|----------|-----------|
| 20 日动量窗口 | 不修改，只记录 raw target 与 blocked target |
| 25% RuleC 阈值 | 不修改，只记录 RuleC exposure 对 `blind_zone_drawdown` 的影响 |
| 10 日最小持仓 | 不修改，只审计阻止或被打破的路径 |
| 成本假设（万 0.6 单边） | 不修改，不以交易成本优化为目标 |
| ETF 池（牛 510300/510500/159915，熊 518880/511010） | 不修改 |
| -7% 单日止损 | 不修改，只识别单日止损捕获不到的累计下跌路径 |
| T+1 / hold_days 约束 | 不修改，只审计 pending / delay / overwrite 路径 |
| 牛熊判断只看 510300 | 不修改 |

---

## 【执行后填写 - 研究结果】

> 以下内容由开发工程师实现并运行脚本后填写。运行前不得修改上方预注册内容。

### 验证结果

- instrumentation：`strategy/d_shadow_run_v1.py` 已补齐审计字段 `raw_signal_target`、`raw_signal_weights`、`raw_signal_reason`；字段由同一 `run_shadow_replay` 每日决策点已有 `normal_target` / `normal_ratio` / `normal_target_mode` 派生，仅用于落日志，不参与执行分支。
- 审计脚本：`strategy/d_execution_shell_conflict_audit_v1.py`。
- 运行命令：
  - `python3 -m py_compile strategy/d_shadow_run_v1.py`
  - `python3 -m py_compile strategy/d_execution_shell_conflict_audit_v1.py`
  - `python3 strategy/d_execution_shell_conflict_audit_v1.py`
- 输出目录：`/home/jovyan/data/research_outputs/quant_etf/d_execution_shell_conflict_audit_v1/`
- 已生成预注册要求的 7 个文件：`execution_shell_events.csv`、`execution_shell_episodes.csv`、`path_summary.csv`、`stress_window_summary.csv`、`blind_zone_episodes.csv`、`gate_results.json`、`decision_memo.md`。
- 样本结果：`material_conflict_events=704`，`classified_events=704`，`material_episode_count=406`，`blind_zone_drawdown` episodes = 15。
- `blind_zone_drawdown` 已按单独影响口径输出；`execution_shell_episodes.csv` 中该类 `local_impact_pp` 非空数为 0。
- P2 修复后已重跑脚本：`blind_zone_drawdown` 的 `trough_pos` 由最终 episode 区间 `[start_pos, end_pos]` 内重新计算，并新增校验 `start_date <= trough_date <= end_date`、`blind_zone_drawdown.local_impact_pp` 为空、`blind_zone_max_1d_return_pp` 未触发 `daily_stop_signal` 口径。
- P2 修复后复核结果：`blind_zone_episodes.csv` 日期顺序异常行数 = 0；`BZ-0001` 修正为 `start_date=2015-06-12`、`trough_date=2015-06-25`、`end_date=2015-06-25`；`blind_zone_drawdown.local_impact_pp` 非空数 = 0；`blind_zone_max_1d_return_pp` 最小值 = `-6.7237pp`，未达到 `-7%` 单日止损口径。

### Gate 结果汇总

| Gate | 实际值 | 门槛 | 是否通过 |
|------|--------|------|----------|
| G1 | 100.00%（704 / 704） | classified_events / material_conflict_events >= 95% | PASS |
| G2 | 0 | unclassified_event_count <= 5 | PASS |
| G3 | 406 | material_episode_count >= 5 | PASS |
| G4 | pass；主要证据包括 `t1_pending_overwrite_or_delay` 192 episodes、`momentum_min_hold_block` 130 episodes、`trend_down_breaks_min_hold` 26 episodes、`daily_stop_then_cooling_block` 10 episodes、`blind_zone_drawdown` 覆盖 6 个压力窗口 | dominant_path_materiality pass | PASS |
| G5 | 0 | forbidden_parameter_recommendation_count == 0 | PASS |

### 结论

**go for follow-up preregistration**。

### 解读

- 审计质量 gate 通过：704 个 material conflict event 均被分类，未出现 `unclassified` event。
- episode 样本量充足：406 个 material episode，覆盖 `min_hold`、T+1 pending、`daily_stop` 后冷却、趋势切换与累计下跌漏网区等路径。
- `trend_down_breaks_min_hold` 与 `trend_up_blocked_by_min_hold` 呈现明显不对称：前者 26 episodes，后者 0 episodes。该结果只说明当前执行壳路径的历史分布，不直接推导生产规则变化。
- `blind_zone_drawdown` 共 15 episodes，其中 2015、2018、2021、2024、2026 等压力窗口均有命中；该类只使用 `blind_zone_actual_nav_return_pp`、`blind_zone_primary_drawdown_pp`、`blind_zone_max_1d_return_pp` 解释，不与其他路径的 `local_impact_pp` 横向比较。
- 审计 P2 的 `BZ-0001 trough_date > end_date` 问题已修正；修正后 `blind_zone_drawdown` episode 数和 G1-G5 gate 结论不变。
- `path_summary.csv` 中主要路径 episode 数：`t1_pending_overwrite_or_delay=192`、`momentum_min_hold_block=130`、`other_classified=33`、`trend_down_breaks_min_hold=26`、`blind_zone_drawdown=15`、`daily_stop_then_cooling_block=10`。

### 后续建议

交给审计员复核。若审计确认本轮 gate 与分类口径有效，后续只能围绕某个已观测路径另立新的预注册研究，并重新定义假设、样本与 gate；本轮结果不授权任何生产规则变更。

---

## 【审计定论 - 2026-06-18】

**审计结论:** 未发现 P0/P1 阻塞问题。最终结论：`confirm go for follow-up preregistration`。

这里的 go 仅表示允许后续另立预注册研究，不表示生产化，不授权修改 `min_hold` / T+1 / `daily_stop` / MA200 / RuleC / ETF 池等冻结规则。

### Findings

| 严重级别 | 结论 |
|----------|------|
| P0 | 无 |
| P1 | 无 |
| P2 | 原 `blind_zone_drawdown` 有 1 条 episode 日期口径错误。`strategy/d_execution_shell_conflict_audit_v1.py` 在遇到 `daily_stop_signal` 时先更新 `trough_pos`，随后把 `end_pos` 回拨到 `breach_pos - 1`，导致 `blind_zone_episodes.csv` 中 `BZ-0001` 出现 `trough_date=2015-06-26` 晚于 `end_date=2015-06-17`。该问题已由 `8db9621` 修复并经审计复核通过；修复后 `blind_zone_episodes.csv` 日期顺序异常行数为 0，非 blind-zone 路径和 G1-G5 gate 结果未变。 |
| P3 | 输出目录说明有环境映射差异。预注册 / 回填写的是 `/home/jovyan/data/...`，当前可见产物实际在 `D:/Quant/data/research_outputs/quant_etf/d_execution_shell_conflict_audit_v1/`。7 个要求文件均存在；这是可复核性说明问题，不影响结果本身。 |
| P3 | `blind_zone_drawdown` 以 synthetic event 追加，部分日期与普通 event 同日并存。每行 event / episode 都只有一个主分类，`secondary_flags` 未改变主分类；但同一日期存在普通路径与 blind-zone synthetic event 并列，后续文档最好明确 blind-zone event 是 episode 标记，不是同一日优先级分类的第二主分类。 |

### 核验摘要

- 证据链通过：`b433427` 预注册早于 `66fe16f` instrumentation、`520a8c0` 实现、`f84bc32` 结果回填。
- 预注册区 hash 一致，结果只回填在【执行后填写】区域。
- 规则边界通过：未发现生产策略规则修改；instrumentation 只在 `run_shadow_replay` 追加 `raw_signal_target` / `raw_signal_weights` / `raw_signal_reason` 日志字段。
- 独立复算 gate：G1 = 704 / 704 = 100%，G2 = 0，G3 = 406，G4 = PASS，G5 = 0。
- `path_summary.csv` / memo 已包含 `trend_down_breaks_min_hold=26` vs `trend_up_blocked_by_min_hold=0` 的不对称对比。

### 审计后处理

- 本轮可标记为 `confirm go for follow-up preregistration`。
- P2 已由开发工程师修复并经审计复核通过：`8db9621` 在 `strategy/d_execution_shell_conflict_audit_v1.py` 中增加区间内重算 trough 与输出前校验；`blind_zone_episodes.csv` 日期顺序异常行数为 0，`BZ-0001` 已修正为 `2015-06-12 <= 2015-06-25 <= 2015-06-25`；非 blind-zone 路径和 G1-G5 gate 结果未变。
- 本轮结果仍不授权任何生产规则变更；后续若要研究具体路径，必须重新预注册。

### P2 修复复核

审计复核确认 P2 已修复：`blind_zone_episodes.csv` 当前日期顺序异常行数为 0；`BZ-0001` 已修正为 `2015-06-12 <= 2015-06-25 <= 2015-06-25`；`blind_zone_drawdown.local_impact_pp` 非空数仍为 0。非 `blind_zone_drawdown` 路径未被意外改变，Gate 结果未变：G1 100%（704/704）、G2 0、G3 406、G4 PASS、G5 0，overall 仍为 `go for follow-up preregistration`。预注册区 hash 仍与 `b433427` 一致；修复只影响执行后记录和审计脚本，不授权任何生产规则变更。
