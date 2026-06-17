# MA200 Downcross Confirmation V1b

**研究名:** `d_ma200_break_audit_v1b`
**生成日期:** 2026-06-17
**基线:** `D100 RuleC_clean @ 2026-06-09`（CAGR 22.75%，MDD -16.58%，Sharpe 1.10，Calmar 1.37）
**性质判定:** 机制研究——MA200 牛转熊翻转的"连续确认"反事实回测。**不是生产变更。** go 仅意味着"机制净改善值得提生产变更提案"，不等于自动生产化。
**前置参考:** 2026-06-17 Option 3 诊断备忘录（`/tmp/d_ma200_v1b_scoping_memo_20260617.md`，不进 git）。
**前序研究:** `docs/research_d_ma200_break_audit_v1a.md`（已 commit `175c334`，审计 confirm go）。

---

## 【执行前锁定 — 预注册】

> ⚠️ 以下内容在脚本运行前写定，运行后不得修改。所有 gate 数值在看到任何 v1b 回测结果前盲设。

### 研究问题

对 510300 牛转熊（close 跌破 MA200）的 regime 翻转施加 **N 日连续确认**（仅在 close 连续 N 个交易日 ≤ MA200 后才切熊市池），相对生产即时翻转规则，是否在全周期回测中**净改善**风险调整收益（Calmar / MDD / CAGR / 换仓 / cost），且不在缓慢下跌场景显著恶化最坏 episode 回撤？

### 背景与动机

v1a（审计 confirm go）证实：510300 跌破 MA200 的 36 次事件中 58.33% 为假跌破，其中 32 次直接驱动牛转熊换仓，24 次（75%）由事后被证伪/模糊的信号驱动——构成可量化的信号脆弱性与不必要换仓成本。

Option 3 诊断进一步确认风险结构可控：

- **快速崩盘由 -7% daily_stop 接管，不在确认机制的成本敞口内**（2015-08-18、2020-02-03 的牛市池退出 impact_reason=`no_trend_change`，由 daily_stop 驱动；2015_crash 在 action_impact true_down 中 = 0）。
- 8 次 true_down action_impact 全为缓慢下跌（2018×1 / 2021×2 / 2024×2 / 无 tag×3），延迟代价渐进、有界。
- false_break 实质全为市场震荡（非分红跳空），机制方向倾向"连续确认"优于固定 buffer（确认不依赖跌破深度，对深破后 V 回同样有效）。

生产文档 `d_strategy_current_v1.md` §2（已知坑点）指出："牛市末期亏损发生在 510300 正式跌破 MA200 之前，不能靠缩短牛熊切换执行时间解决。" 确认机制**延长**切换时间，故在牛市末期缓慢下跌中可能加重回撤——这正是 G4 worst-case 护栏要约束的方向。

### 核心假设

**主假设（可证伪）：** 对牛转熊翻转施加 **3 日连续确认**（主配置），相对生产即时翻转，在 `[2015-01-01, 2026-06-09]` 全周期回测中使 **Calmar 改善 ≥ +0.10**，**CAGR 恶化不超过 0.5pp**，**全周期牛转熊换仓次数下降**，且**任一缓慢下跌 episode 的 MDD 恶化不超过 2pp**。

若任一条件不成立，主假设证伪 → no-go。

### 方法

**单一变量：** 牛转熊 regime 翻转的确认窗口 N（生产 N=0/即时 → 主配置 N=3）。**其余冻结规则一律不动**（见冻结规则对照）。

**机制定义：**

```
生产（baseline）：close_t <= MA200_t           → 当日即判 bear（次日 T+1 执行）
v1b 主配置：      close 连续 3 个交易日 <= MA200 → 第 3 日判 confirmed-bear（次日 T+1 执行）
```

- 确认仅作用于 **downcross（牛转熊）**；upcross（熊转牛）维持生产即时规则（见执行语义 §3）。
- 生产 `etf_momentum_rotation.build_market_mode(close, trend_ma, buffer)` 已内置 buffer 参数（buffer 机制为次级 sensitivity）；**N 日连续确认为新逻辑，由开发工程师在 replay 引擎中实现**，须与生产规则优先级（`d_strategy_current_v1.md` §196-214）完全对齐，仅改 regime 翻转时点。

**数据源：** 正式 TDX parquet，沿用 `etf_momentum_rotation.load_price_panel` 加载口径，与生产 `close_panel` 完全一致。510300 不复权（与生产一致，跟随 v1a）。MA200 = 过去 200 交易日 close SMA，口径与生产一致。

**回测引擎：** 复用 `strategy.d_shadow_run_v1.run_shadow_replay`（纯 replay，不写 shadow / operator_state 产物），在其中接入确认窗口参数。**baseline 与 v1b 各配置在同一脚本、同一引擎、同一区间 `[2015-01-01, 2026-06-09]` 内重算**，所有 gate 评估基于**同引擎 Δ**，不与外部文档基线数字直接比较（规避口径差）。

**时间区间：** 2015-01-01 至 2026-06-09（冻结基线截止日）。

**关键变量定义（全部 a-priori 锁定）：**

- **确认窗口 N（主变量）**：主配置 N=3。候选集 N ∈ {2, 3}，**a-priori 依据为执行延迟 / T+1 + 技术分析"3 日确认破位"通用先验，非拟合 Option 3 §2 观测的 recovery 分布**。N=3 为主 gate 配置，N=2 仅作 robustness 报告。
- **buffer X（次级 sensitivity，非主变量）**：候选 X ∈ {0.5%, 1.0%}，**a-priori 整数阈值，明确声明未从 v1a `distance_to_ma200` 分布选取**。仅作 sensitivity 报告，不参与主 gate。
- **bull→bear switch count**：全周期 regime 由牛市池切熊市池的实际成交换仓次数（`exit_reason=trend_change`，daily_stop 退出不计入此计数）。
- **episode（worst-case 护栏计算基础，见执行语义 §7）**：一个 downcross episode 从某次 downcross 日开始，到 510300 close **连续 ≥ 10 个交易日站回 MA200 上方**（close > MA200）为止；其后的新 downcross 才算新 episode。**Z=10 a-priori 锁定（与 min_hold 同量级），独立于观测 recovery 分布。**
- **缓慢下跌 episode**：与 Option 3 §3 一致的 true_down action_impact 所属 episode（2018 / 2021 H2 / 2024 / 2020-03 / 2023），按上述 episode 定义折叠。

**执行语义（7 条，全部 a-priori 锁定，开发工程师不得临场默选）：**

1. **min_hold / T+1 时钟原点**：确认完成日为新的 signal_date，次日 T+1 执行换仓，hold_days 从执行日算起。与生产"信号日→T+1 执行→hold 计数"完全一致，确认机制只把 signal_date 后移。
2. **确认窗口重置**：N 日**连续**确认；窗口内任一日 close > MA200 即**清零重数**，不累计。
3. **buffer / 确认对称性**：v1b **仅对 downcross（牛转熊）施加确认**；upcross（熊转牛）维持生产即时规则（close > MA200 即牛）。理由：v1a 已 scope out upcross；本轮单变量，避免双向耦合；牛市再入场延迟属另一研究。
4. **与 RuleC 优先级**：regime（含确认）先定牛熊 → RuleC 在确认后的 regime 下照常决定仓位。确认机制只改 regime 翻转时点，不改生产规则优先级。
5. **min_hold 排队 vs 重判**：确认完成产生的 trend_change 信号**打破 10 日 min_hold**（生产 §181-183 规定趋势切换可打破 min_hold），按 T+1 执行，与生产 trend_change 行为一致，无需排队。
6. **buffer 延迟期内 -7% daily_stop 优先级**：daily_stop **优先于**未完成的确认（生产 §211"止损优先于趋势判断"）。确认窗口进行中若主目标 ETF 触发当日 -7%，立即按 daily_stop 切熊市池，确认窗口作废。**此条保留 Option 3 §1/§3 的 daily_stop 封顶效应——快速崩盘仍由止损接管，确认机制不会延迟尾部退出。**
7. **episode 定义**：见上"关键变量定义"，Z=10 连续站回交易日。

**脚本路径：** `strategy/d_ma200_break_audit_v1b.py`

**输出目录：** `/home/jovyan/data/research_outputs/quant_etf/d_ma200_break_audit_v1b/`

**输出文件（至少）：**

| 文件 | 内容 |
|------|------|
| `v1b_config_metrics.csv` | baseline + 各配置（N=3 主、N=2、buffer 0.5%/1.0%）的 CAGR/MDD/MDD 区间/Sharpe/Calmar/换仓次数/cost |
| `v1b_stress_windows.csv` | 各配置在 2015/2018/2021/2022/2024 压力窗口的回撤（对齐 `d_strategy_current_v1.md` §507-525 比较口径） |
| `v1b_episode_table.csv` | episode 折叠表（episode 边界、所属类型、baseline vs N=3 的 episode MDD），worst-case 护栏与次级 episode 胜负口径的计算基础 |
| `v1b_gates.json` | 机器可读 gate 结果，`overall_result` 短路求值单一来源 |
| `decision_memo.md` | 人工可读结论 + gate pass/fail + 主/次配置对比 + episode 加权 robustness |

### Gate 定义（go / no-go 门槛）

**全部 gate 仅在主配置 N=3 上评估，vs 同引擎重算的 baseline（N=0）。** 次级配置（N=2、buffer）不参与 gate，仅作 robustness/sensitivity 报告，**不得用次级配置救主配置的 gate 失败**（防 cherry-picking）。

| Gate | 指标 | 门槛 | 通过条件 | 性质 |
|------|------|------|----------|------|
| G1 | Δ(bull→bear switch count) = N3 − baseline | < 0 | 换仓次数下降 | 机制对症性下限（必要非充分） |
| G2 | ΔCalmar = Calmar(N3) − Calmar(baseline) | +0.10 | >= +0.10 | 风险调整净改善（核心） |
| G3 | ΔCAGR = CAGR(N3) − CAGR(baseline) | -0.5pp | >= -0.5pp | 不以大幅牺牲 CAGR 换 MDD |
| G4 | max over 缓慢下跌 episode 的 (episode MDD 恶化) | +2pp | <= +2pp | worst-case 护栏（来自 Q2 成本边界） |

> G1、G2、G3、G4 **全部通过**才判 go。任一未通过 → no-go。所有值由脚本算出写入 `v1b_gates.json`，机器判定，不依赖人工记忆。

**gate 数值 a-priori 依据（看结果前盲设）：**

- **G2 = +0.10 Calmar**：机制新增 7 条执行语义 + 缓慢下跌延迟成本，只有带来非平凡风险调整收益才值得提生产化。+0.10（约基线 1.37 的 7% 相对改善）是"值得这份复杂度"的最低经济门槛，由成本收益论证，非由结果倒推。
- **G3 = −0.5pp CAGR**：对齐生产原则（`d_strategy_current_v1.md` §519"不能只靠牺牲大量 CAGR 换取小幅 MDD 改善"），允许极小 CAGR 让步但不允许实质牺牲。
- **G4 = +2pp episode MDD**：风险预算上界。生产压力窗口 D100 MDD（2018 -12.89% / 2021 -16.58% / 2024 -16.28%）上 2pp 容差为可接受的缓慢下跌延迟代价；快速崩盘因 daily_stop 封顶（执行语义 §6）不构成此护栏主约束。
- **G1 < 0**：纯方向性下限。若换仓次数未下降，说明确认机制未发挥作用，机制本身可疑。

### ⛔ 防 HARKing 不可越线项（明账）

- v1a 表的 `distance_to_ma200` 与 `ret_20d` **已可见**；本预注册所有 gate 阈值由成本收益 / 风险预算论证，**不引用已实现事件结果**。
- 确认窗口 N 与 buffer X 候选集 **a-priori 预设，未拟合 Option 3 §2 的 recovery 分布**；Option 3 §2"连续确认为主"仅为机制假设，不作参数取值依据。
- 主 gate 配置（N=3）在执行前锁定；看到 v1b 结果后**不得**改 N、改候选集、改 gate 数值、或用次级配置替换主配置。
- episode 边界 Z=10 在执行前锁定，看结果后不得调整。

### 成功标准（go）

G1、G2、G3、G4 全部通过：机制净改善且 worst-case 受控。建议写**生产变更提案**（另立项，走正式变更流程），并交审计员复核。**本轮不生产化。**

### 失败标准（no-go）

任一 gate 未通过：标记 **no-go**，停止 MA200 确认机制方向。记录全部配置指标、episode 表、robustness 供未来参考，但不启动生产变更。

**sensitivity 不得救主配置（明写，防跑完后倒推）：** 若主配置 N=3 未**同时**通过 G1-G4，则 v1b 判定 **no-go**；任何 sensitivity 配置（N=2 或 buffer X∈{0.5%, 1.0%}）数字更好，**不得改变该结论**。N=2 若要测，须**单独立项、重新预注册**——当前预注册的授权仅覆盖 N=3 主配置。跑完结果后出现"但 N=2 其实更好"不构成 go 依据。

**特别地**：若 G1 通过（换仓下降）但 G2 未通过（无 Calmar 改善），说明机制做了它该做的事但未净改善 → no-go for 生产，数据留档。

> 注：G1 是 sanity check（任何有效确认机制几乎必然减少换仓；若上了确认窗口换仓反而增加，说明脚本实现有 bug），不是真实决策门槛。**G2 / G3 / G4 才是决策门槛**，G1 通过不代表机制有价值。

### 样本量预估

确认机制作用于 v1a 的 36 次 downcross；但按 Option 3 / 审计约束，**有效独立拉锯期仅 ~10-12 个 episode**。故：

- gate 设计为**经济意义阈值**，不要求统计显著性（与模板 §143-148 及生产文档惯例一致）。
- episode 胜负口径仅作 robustness，且**按 episode 加权**（不得当 36 个独立样本），结构规则为"改善 episode 数严格多于恶化 episode 数"，不设贴合可见胜场的水平值。
- 主结论以全周期聚合净指标（G1-G4）为准，episode 口径不作主成功标准。

### 本轮不覆盖的内容

- **upcross（熊转牛）确认/再入场延迟**——执行语义 §3 明确不做，另立项。
- **生产化**——go 仅产出变更提案，不直接改生产。
- **Regime anchor 替代（中证全指 MA200 vs 510300 MA200）**——另立项，不并入。
- **RuleC 迟滞机制**——已 no-go，不重开。
- **扩池 / 新风控 overlay**——不涉及。
- **N > 3 或 buffer > 1% 的更宽参数**——超出 a-priori 候选集，本轮不扫。

### 冻结规则对照

以下参数在本研究中**不作为变量，不修改**：

| 冻结规则 | 本研究处理 |
|----------|-----------|
| 20 日动量窗口 | 不修改；replay 中照常 |
| 25% RuleC 阈值 | 不修改；regime 确认后照常运行 |
| 10 日最小持仓 | 不修改；趋势切换照生产打破规则 |
| 成本假设（万 0.6 单边） | 不修改 |
| ETF 池（牛 510300/510500/159915，熊 518880/511010） | 不修改 |
| -7% 单日止损 | 不修改；执行语义 §6 保留其对确认窗口的优先级 |
| T+1 / hold_days 约束 | 不修改；确认只后移 signal_date |
| 牛熊判断只看 510300 | 不修改；唯一改动是 downcross 翻转加 N 日确认 |

---

## 【执行后填写 — 研究结果】

> 运行日期 2026-06-17。脚本 `strategy/d_ma200_break_audit_v1b.py`（实现先于结果，已 commit
> `a9db52c` + hold_etf 表示修复 commit）。回测在容器 `quant_jupyter` 内运行，区间
> `[2015-01-01, 2026-06-09]`，输出目录 `/home/jovyan/data/research_outputs/quant_etf/d_ma200_break_audit_v1b/`。

### 验证结果

- **完整性断言 PASS**：`run_confirmed_replay(confirm_n=0, buffer=0)` vs 生产 `run_shadow_replay`：
  `date_mismatch=0`，`max_abs_nav_diff=0.0`，`hold_mismatch=0`，`trade_signature_match=true`，
  trades 194/194 完全一致 → **baseline 即生产引擎，gate Δ 同引擎有效**。
- baseline 同引擎重算 CAGR 22.75% / MDD -16.58% / Sharpe 1.10 / Calmar 1.372，与冻结基线
  公布数字（CAGR 22.75% / MDD -16.58% / Sharpe 1.10 / Calmar 1.37）一致（交叉验证通过）。
- 检出 36 次 downcross、18 个 episode（7 个 slow-down）；无 NaN / 空结果异常。

### Gate 结果汇总

| Gate | 指标 | 实际值 | 门槛 | 是否通过 |
|------|------|--------|------|----------|
| G1 | Δ(bull→bear switch count) | **-7** | < 0 | ✅ PASS |
| G2 | ΔCalmar | **-0.5956** | >= +0.10 | ❌ FAIL |
| G3 | ΔCAGR | **-2.31pp** | >= -0.5pp | ❌ FAIL |
| G4 | max 缓慢下跌 episode MDD 恶化 | **+1.84pp** | <= +2pp | ✅ PASS |

`v1b_gates.json` 中 `overall_result` = **no-go**

### 配置对比（主 + 次级，供解读）

| 配置 | CAGR | MDD | Sharpe | Calmar | 换仓次数 | cost |
|------|------|-----|--------|--------|---------|------|
| baseline (N=0) | 22.75% | -16.58% | 1.10 | 1.372 | 29 | 7343.88 |
| **N=3（主）** | 20.44% | **-26.31%** | 1.02 | **0.777** | 22 | 5636.15 |
| N=2 | 20.27% | -26.31% | 1.00 | 0.770 | 24 | 5740.85 |
| buffer 0.5% | 22.10% | -16.58% | 1.08 | 1.333 | 20 | 6279.12 |
| buffer 1.0% | 20.71% | -16.58% | 1.03 | 1.250 | 13 | 5257.62 |

> cost = 全周期成交手续费累计（货币，万0.6 单边）。N=3 MDD 区间 = 2015-06-12 ~ 2015-11-09。

### 结论

**no-go。**

主配置 N=3 未通过 gate：核心决策门槛 **G2（ΔCalmar = -0.5956，需 ≥ +0.10）与 G3（ΔCAGR =
-2.31pp，需 ≥ -0.5pp）大幅失败**。机制虽减少换仓（G1 -7 通过）、缓慢下跌 episode 局部最坏回撤
恶化压线达标（G4 +1.84pp ≤ +2pp），但**全周期风险调整收益显著恶化**：Calmar 从 1.37 崩到 0.78，
MDD 从 -16.58% 恶化到 -26.31%。机制净亏损，无生产化价值。

### 解读

- **机制对症但净恶化**：G1（换仓 -7）证明确认窗口确实抑制了部分换仓，但代价是全周期回撤与 Calmar
  大幅恶化——确认机制做了"它该做的事"却未带来净改善（预注册 §127 明示此情形即 no-go）。
- **损害集中在 2015 股灾**：压力窗口 `dd_2015_crash` baseline -11.65% vs N=3/N=2 **-23.24%**；
  2018/2021/2022/2024/2026 各窗口几乎不变（差异 < 0.05pp）。全周期 MDD -26.31% 的区间正是
  2015-06-12 ~ 2015-11-09。根因：确认窗口**推迟**牛转熊翻转，快速崩盘中多持牛市 ETF；§6 daily_stop
  虽接管单日 -7%，但 2015 的多日连跌使全周期回撤仍被显著放大。
- **印证生产已知坑点**：`d_strategy_current_v1.md` §2"牛市末期亏损发生在 510300 正式跌破 MA200
  之前，不能靠缩短牛熊切换执行时间解决"。本轮反向**延长**切换时间，结果更差，从反方向证实了该论断。
- **G2 与 G4 的互补性**：G4（episode 局部最坏 +1.84pp）压线通过、未捕获全周期损害——因 2015 的
  峰→谷跨越 episode 边界被拆分（episode 2 起点 2015-08-18 时大跌已发生，窗口内局部 MDD 仅 -7.06%）。
  G2（全周期 Calmar）正确捕获聚合损害并失败。这与预注册"主结论以全周期聚合净指标为准、episode 口径
  仅 robustness"完全一致：决策由 G2/G3 驱动，G4 仅护栏。
- **sensitivity 无救援空间**：N=2 同样崩坏（Calmar 0.770）；buffer 0.5%/1.0% Calmar 1.333/1.250
  均**低于**基线 1.372，亦无改善。任何次级配置都未净改善，不存在"次级救主配置"的诱惑（预注册明锁
  sensitivity 不得救主配置）。

### 后续建议

- 标记 **no-go**，停止 MA200 牛转熊"确认 / 延迟翻转"方向（含 N 日连续确认与固定 buffer）。本轮不生产化、
  不改任何冻结规则。
- 全部配置指标 / episode 表 / stress 表 / gate JSON 已留档（输出目录，不进 git）供未来参考。
- 交**审计员（CLAUDE_AUDIT.md）**复核：重点核 ① 完整性断言（baseline = 生产引擎）；② 7 条执行语义
  实现与预注册一致；③ G2/G3 失败口径与 no-go 短路求值。
- 若未来重启该方向（如 N=2 单测、upcross 再入场、regime anchor 替代），须**单独立项、重新预注册**；
  本轮授权仅覆盖 N=3 主配置，跑后"N=2 更好/buffer 更好"均不构成 go 依据。

---

## 【审计定论 — 2026-06-17】

**审计结论：confirm no-go / reject go / 不改判。**

独立审计复跑 `strategy/d_ma200_break_audit_v1b.py --output-dir /tmp/audit_v1b_rerun`，正式输出与重跑输出
`v1b_gates.json`、`v1b_config_metrics.csv`、`v1b_episode_table.csv`、`v1b_stress_windows.csv`
SHA256 完全一致。完整性断言复现 PASS：`run_confirmed_replay(confirm_n=0, buffer=0)` vs 生产
`run_shadow_replay` 的 `date_mismatch=0`、`max_abs_nav_diff=0.0`、`hold_mismatch=0`、
`trade_signature_match=true`、trades `194/194`；baseline Calmar `1.372` 落在 D100 RuleC_clean
合理范围。

7 条执行语义整体按预注册实现。重点复核 §6：确认窗口内触发 `daily_stop` 的日期为 `2015-08-18`、
`2020-02-03`，均生成 `pending_reason=daily_stop`、`pending_target=518880`，确认计数清零，未生成未完成确认的
`trend_change`；该读法与生产 `daily_stop` 优先覆盖 pending、但不突变 `market_mode` 标签的行为一致。§7
episode 边界按 Z=10 连续站回 MA200 折叠，未见重复开 episode 或无声 cap。

发现 1 个非阻塞口径偏差：脚本用“episode 含任一 `true_down` 分类”标记 `is_slow_down`，而预注册文字是
“`true_down action_impact` 所属 episode”。审计按严格 `true_down ∧ action_impact` 口径重算后，slow-down
episode 集合从 `[2,5,7,11,13,14,15]` 变为 `[5,7,11,13,14,15]`，G4 最坏 MDD 恶化仍为 `+1.8423pp`，
不影响 G4 PASS；最终 no-go 仍由 G2 `ΔCalmar=-0.5956`、G3 `ΔCAGR=-2.31pp` 大幅失败驱动。

未发现 P0/P1 阻塞问题。v1b no-go 判定实质可信；本轮不生产化，不改冻结规则。审计报告已写入
`/home/jovyan/data/research_outputs/quant_etf/d_ma200_break_audit_v1b/audit_report.md`。
