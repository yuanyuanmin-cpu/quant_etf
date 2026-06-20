# Blind-Zone Drawdown Characterization V1

> 🔒 **【已锁定 / LOCKED @ 2026-06-19】**
> 用户已 review 并确认锁定：gate 数值 **G1=8 / G3 切点 −5% / G3 门槛 70%**，**① 独立定义不改**，并采纳"−4%/−5%/−6% 三切点描述性附注"（不参与 gate）。
> 【执行前锁定】部分**自此冻结，运行后不得修改**。
> 下一步：由用户 commit（研究员无 commit 权限）→ 才交开发工程师实现。见 memory `preregister-commit-before-impl`。

**研究名:** `d_blind_zone_drawdown_audit_v1`
**生成日期:** 2026-06-19
**基线:** `D100 RuleC_clean @ 2026-06-09`（CAGR 22.75%，MDD -16.58%，Sharpe 1.10，Calmar 1.37）
**性质判定:** 独立诊断 / 机制刻画审计。**不是生产变更，不是止损规则研究。** 本研究的最强产出是"边界化刻画 + 治理护栏"，不是 edge。
**前序研究:** `docs/research_d_execution_shell_conflict_audit_v1.md`（审计 `confirm go for follow-up preregistration`，P2 已由 `8db9621` 修复并复核）。本研究是其授权的"另立具体路径预注册"之一。
**机制关联:** `docs/research_d_ma200_break_audit_v1b.md`（审计 `confirm no-go`）。v1b 已证明：2015 型连续阴跌的损害靠改翻转时机救不了；本研究的红线（G4/G5）直接转译 v1b 教训。

---

## 【执行前锁定 — 预注册】

> ⚠️ 以下内容在脚本运行前写定，运行后不得修改。所有 gate 数值在看到 G3 判据指标（`blind_zone_max_1d_return_pp`）分布前盲设。
> 研究员声明：本轮已读取既有 `blind_zone_episodes.csv` 的 episode 计数、日期、`peak_price/trough_price`、`blind_zone_primary_drawdown_pp`、`end_reason`（这些是前序审计已产出的描述性产物）；但**刻意未查看 `blind_zone_max_1d_return_pp` 列**，以保住 G3 的可证伪性。

### 研究问题

当前冻结的 **−7% 单日止损** 存在一个"盲区"：持仓段累计跌幅达到 / 超过 −7%，但其间**没有任何单日触及 −7%**，因此单日止损从未触发。本研究只做一件事——**描述性刻画**这个盲区，并回答：

> 这个盲区是**任何单日止损设计都不可约的属性**（连续阴跌在数学上无法被单日阈值捕捉），还是**集中于某个可被描述的子模式**（例如"接近触发的单日大跌"主导），从而值得未来另立预注册研究？

### 背景与动机

执行壳冲突审计 v1 把 `blind_zone_drawdown` 列为一条真实存在、跨窗口的结构路径（15 个 episode，横跨 2015/16/18/19/20/21/24/25/26）。该审计同时给出机制教训：**最大计数路径 ≠ 坏路径**；blind_zone 是少数"真有风险代价"的候选，但前序审计明确禁止从该专表直接推生产规则。本研究承接这条线，把"止损有盲区"这个模糊担忧，固化成有边界、有数字、带 git 哈希链的既定事实。

**为什么用预注册而非 retrospective memo（A 决策）：** 这是全项目最容易诱发不当生产变更的区域（v1b 已用 Calmar 1.37→0.78 证明代价）。预注册 + 审计闭环提供的制度阻力（不可改的执行前锁定 + commit 哈希）远强于非正式 memo，能让未来任何"重新审视止损"的提案被迫先迈过本研究的护栏。本研究的价值在**治理**，不在发现。

### 核心假设（可证伪）

- **H1（样本充分性，弱/sanity）：** 按机制原生定义合并后，有效独立 blind-zone episode 数 ≥ 8。
- **H2（跨域普遍性，弱/sanity，近重言）：** episode 跨 ≥3 个不同压力窗口 且 涉及 ≥2 只 bull ETF。
- **H3（核心可证伪）：** 逃逸跌幅是否由"慢磨型"episode 主导。具体见 G3。
  - **慢磨主导（slow_grind_share ≥ 70%）** → 盲区是单日止损的不可约属性 → `observe-only`，**关闭线程，不授权任何未来反事实**。
  - **near-miss 子模式贡献 ≥30% 逃逸跌幅** → 存在可描述子模式 → 仅**记录**为"未来可另立预注册的候选"，当前仍 `observe-only`、零参数动作。
  - 注意：**两个分支当前动作都是"不改任何生产规则"**。H3 只决定线程如何归档（硬关闭 vs 标记待议）。

### 方法

- **数据源：** 前序审计 P2 修复后（post-`8db9621`）的 `blind_zone_episodes.csv`、`execution_shell_episodes.csv`、`execution_shell_events.csv`。开发工程师须先从 pin 定的脚本重生成并核对哈希，再做本研究后处理。
- **时间区间：** 跟随基线全回测区间（2015 起至 2026-06-09）。
- **关键变量定义：**
  - **独立 episode（① 机制原生定义，零自由参数）：** 直接复用脚本 `detect_blind_zone_episodes`（`strategy/d_execution_shell_conflict_audit_v1.py:765-865`）的机制切分（segment 结束 / `daily_stop` 触发 / `half_recovery` 50% 回补）。**额外合并规则：** 仅当两条 episode 属于**同一只 bull ETF 的同一连续持仓段、且中间未创出新 peak** 时，合并为一个独立单位。**不使用任何日历间隔阈值 N**（实测 BZ-0008/0009 是 159915→510500 轮动造成的日历相邻，日历 N 规则会错误合并跨资产独立事件）。
  - **逃逸跌幅 escaped_dd：** 每个独立 episode 的 `|blind_zone_primary_drawdown_pp|`。
  - **worst_1d：** 每个独立 episode 的 `blind_zone_max_1d_return_pp`（构造上 ∈ (−7%, 0]，因为盲区定义已排除任何单日 ≤ −7%）。
  - **慢磨 vs near-miss 分类：** worst_1d ≤ −5%（即最坏单日落在 −5%~−7% 之间，"接近触发单日止损"）→ `near_miss`；否则 → `slow_grind`。
  - **slow_grind_share：** Σ escaped_dd over `slow_grind` episodes / Σ escaped_dd over all（按跌幅量纲加权；同时报 count 占比）。
  - **切点稳健性附注（描述性，不参与 gate，不触发 G4）：** memo 须同时报告 worst_1d 切点 = −4% / −5% / −6% 三档下的 `slow_grind_share`，作为 G3 结论的稳健性证据，预防"−5% 是否凑出来"的质疑。此为对**同一批已实现 worst_1d 换分类标签**，不模拟任何替代止损、不重算净值、不计算"能救回多少"，故不构成反事实、不触发 G4。**gate 判定仅用锁定的 −5% 档**，另两档仅作描述性附注。
- **脚本路径：** `strategy/d_blind_zone_drawdown_audit_v1.py`（只读消费上述 CSV 的后处理脚本，由开发工程师实现）。
- **输出目录：** `/home/jovyan/data/research_outputs/quant_etf/d_blind_zone_drawdown_audit_v1/`（Windows 可见：`D:/Quant/data/research_outputs/quant_etf/d_blind_zone_drawdown_audit_v1/`）。

### Gate 定义（go/no-go 门槛）

| Gate | 指标 | 门槛 | 通过条件 | 性质 |
|------|------|------|----------|------|
| G1 | `effective_independent_episode_count`（机制原生定义） | 8 | >= | 弱 / sanity，预期必过（实测约 14-15），仅排除"样本荒" |
| G2 | `distinct_stress_window_count` 且 `distinct_bull_etf_count` | ≥3 窗口 且 ≥2 ETF | >= | 弱 / sanity，近重言 |
| G3 | `slow_grind_share`（逃逸跌幅加权） | 70% | 见下分支 | **核心可证伪**（判据指标盲设） |
| G4 | `counterfactual_simulation_count` | 0 | == | **方法层红线（⑥）** |
| G5 | `forbidden_parameter_recommendation_count` | 0 | == | **输出治理红线（④）** |

### 成功标准（go）

本研究**不存在"go = 生产化"**。所谓成功 = **产出一份通过 G1/G2/G4/G5、且按 G3 给出明确归档判定的边界化刻画 memo**。

- **`observe-only`（预期最可能，且视为成功）：** G3 慢磨主导 → 盲区不可约 → 线程硬关闭。**预先承诺：observe-only 是成功结果，不是失败，不得借机滑向"改止损"。**
- **`flag-for-future`：** G3 near-miss 子模式显著 → 仅记录候选方向，仍零生产动作。

### 失败标准（no-go / 作废）

- G4 ≠ 0 或 G5 ≠ 0：**研究作废**。一旦脚本计算了任何反事实（见下"红线"）或输出了任何参数变更建议，本研究即违反执行前锁定，结论不可采信，须废弃重做。
- G1 < 8：样本不足，降级为 `observe`，不出结构性结论。

### ⑥ 方法层红线（最硬约束，G4 落地）

本研究**只刻画已实现的、已经发生的量**。**严禁计算任何反事实退出 / 时机模拟**，明确包括且不限于：

1. 任何替代单日止损阈值（如 −5% / −6%）"能救回多少跌幅"的计算；
2. 任何累计 / trailing / 回撤止损的模拟；
3. **任何"连续 N 日确认 / 延迟翻转"对这些 episode 的反事实**（v1b 已 no-go 的近亲方向，禁止借"我没碰止损阈值"侧门重开）；
4. 任何形式的"如果当时这样做，结果会更好 X%"的数字。

理由（v1b 教训转译）：逃逸跌幅本就相对 `DAILY_STOP` 算出，"省了多少"的数字只要被算出来摆进 memo，G5 的"零参数建议"在心理上就守不住。v1b 的真正教训不是"建议改了规则"，而是"反事实数字一旦存在就构成推力"。故在方法层掐断源头，而非在输出层靠纪律。

### ④ 输出治理红线（G5 落地）

输出文件必须包含一段**强制反向论证**：即使 G3 判为"存在子模式"，也必须论证"为什么这仍不能被解读为应该改止损阈值 / 加新止损"，并强制引用 v1b 的 Calmar 1.37→0.78。该段是输出文件的硬条款，独立于数据结果存在。

### 样本量预估

约 **14-15 个有效独立 episode**，横跨 **9 个日历年**（2015/16/18/19/20/21/24/25/26）、**2 种 regime**、**3 只 bull ETF**（510300/510500/159915）。依据：本轮已从既有 `blind_zone_episodes.csv` 核对 15 条原始 episode 的 code/peak/日期，按 ① 机制原生定义最多合并 1 对（BZ-0011/0012，且中间有换仓退出，严格说亦可不合并）。高于"事件数 <5 慎重立项"的下限。

### 本轮不覆盖的内容

- 任何止损阈值 / 止损机制设计或其反事实（见 ⑥）。
- `daily_stop_then_cooling_block` 路径深挖（其历史 `local_impact_pp` 加总 +18.40pp，净保护，另行归档，本轮不研究）。
- `momentum_min_hold_block` 路径（单独 retrospective memo 归档为"真实因果、无可捞 edge"）。
- 任何新信号 / alpha 探索。

### 冻结规则对照

本研究**不修改**任何冻结参数：20 日动量窗口、25% RuleC 阈值、10 日最小持仓、成本假设、ETF 池、**−7% 单日止损**、T+1 / hold_days。本研究仅围绕 `DAILY_STOP` 既有行为做只读描述性诊断。

---

## 【执行后填写 — 研究结果】

> 以下内容由开发工程师运行脚本后填写。预注册锁定+commit 前保持空白。

### 验证结果

- **运行环境：** 容器 `quant_jupyter`（numpy 1.26.4 / pandas 2.1.4），脚本 `strategy/d_blind_zone_drawdown_audit_v1.py`，`python3 -m py_compile` 通过。
- **输入复现性（防漂移）：** 实现前从已 commit（`8db9621`）的执行壳审计脚本重跑到临时目录，`blind_zone_episodes.csv` 与现有产物 **SHA256 完全一致**（`7cac4f3a…`，16 行 = 1 表头 + 15 episode，逐行 `diff` 为空）。在未漂移输入上继续。
- **输出目录：** `/home/jovyan/data/research_outputs/quant_etf/d_blind_zone_drawdown_audit_v1/`（非 repo），产物：`gate_results.json` / `decision_memo.md`（utf-8-sig） / `blind_zone_independent_episodes.csv` / `merge_decisions.csv`。
- **方法层自检：** `counterfactual_simulation_count = 0`（脚本只对已实现量重新打标签/聚合，无任何替代止损 / 累计 / trailing / N 日确认反事实）；`forbidden_parameter_recommendation_count = 0`（memo 文本经禁用模式扫描）。
- **独立性合并自检：** 15 条源 episode → **15 个独立单位，0 合并**；14 对相邻判定逐对落盘（`merge_decisions.csv`），`effective_independent_episode_count` 由规则算出、未硬编码。同码相邻对均被「`actual_exit_or_segment_end` 段终止」子句挡住（BZ-0003/0004、BZ-0009/0010、BZ-0011/0012）；唯一同码且段延续的 BZ-0007→BZ-0008（均 159915、`half_recovery`）被「无新 peak」子句正确判不合并（curr.peak 3.293 > prev.peak 2.195，2020 vs 2021 不同段）。BZ-0008/0009 为 159915→510500 轮动，按同码子句天然不合并——**未使用任何日历间隔 N**。

### Gate 结果汇总

| Gate | 实际值 | 门槛 | 是否通过 |
|------|--------|------|----------|
| G1 | `effective_independent_episode_count` = 15 | 8 | ✅ 通过（>=） |
| G2 | 6 个压力窗口 / 3 只 bull ETF | ≥3 窗口 / ≥2 ETF | ✅ 通过 |
| G3 | `slow_grind_share`（−5% 档，跌幅加权）= **53.65%** | 70% | 分支判定：**< 70% → flag-for-future** |
| G4 | `counterfactual_simulation_count` = 0 | 0 | ✅ 通过（==） |
| G5 | `forbidden_parameter_recommendation_count` = 0 | 0 | ✅ 通过（==） |

> 三切点稳健性附注（描述性，不参与 gate）：`slow_grind_share` = **33.90%（−4%）/ 53.65%（−5%）/ 75.05%（−6%）**。

### 结论

**`flag-for-future`（零生产动作）。**

−5% 档 `slow_grind_share` = 53.65% < 70%，即 near-miss 子模式（最坏单日落在 −5%~−7%、接近触发单日止损）贡献了 46.35% ≥ 30% 的逃逸跌幅，按预注册 H3 分支判为 **flag-for-future**：存在一个可描述子模式，仅作为「未来可另立预注册研究」的候选**记录在案**，**当前仍零生产动作**。

> 说明：本结果与 handoff「预期大概率 observe-only」的事前估计**不同**——以脚本实算为准。两个分支（observe-only / flag-for-future）当前动作都是「不改任何生产规则」，H3 只决定线程归档方式（硬关闭 vs 标记待议）。本轮 G1/G2/G4/G5 全部通过、G3 给出明确分支判定，按预注册「成功标准」即为**成功产出**（本研究不存在「go = 生产化」）。

### 解读

- **盲区是真实且跨域的结构属性，但不构成可针对的 edge。** 15 个独立 episode 横跨 2015/16/18/19/20/21/24/25/26 共 9 个日历年、3 只 bull ETF、6 个压力窗口，证明「累计跌幅达 −7% 但无单日触发单日止损」是一条贯穿全样本的结构路径，而非偶发。
- **near-miss 与 slow_grind 之间是连续谱，无干净断点。** `slow_grind_share` 随切点从 33.90%（−4%）单调升到 75.05%（−6%），跨度极大且在 −6% 档会翻转为「慢磨主导」。这说明「子模式」高度依赖切点位置，是连续分布的产物，不是一个可被单日阈值精准切除的离散结构。该敏感性本身就是「不应据此改止损」的核心证据。
- **逃逸跌幅口径为已实现价格量，无反事实。** escaped_dd = 合并单位 peak→trough 的已实现跌幅；worst_1d = 已实现最坏单日。全程未计算任何「换个阈值能救回多少」的数字（G4=0），故 memo 中不存在任何支持改止损的量化推力——这正是预注册⑥红线（v1b 教训转译）要在方法层掐断的源头。
- **与 v1b 的机制一致性。** 本研究的盲区损害正是 2015 型连续阴跌；v1b 已用全周期回测证明此类损害靠「连续 N 日确认 / 延迟翻转」救不回来（Calmar 1.37→0.78），直接反驳「改止损时机能更好」的直觉。

### 后续建议

- **本轮：零生产变更。** 不改 −7% 单日止损或任何冻结规则（20 日动量 / 25% RuleC / 10 日 min_hold / MA200 / ETF 池 / T+1 / 成本）。
- **登记而非启动：** 仅把「near-miss 子模式」登记为未来候选方向，不在本轮启动任何实现或反事实研究。
- **未来若研究，须重新立项：** 须单独预注册（新假设 / 新样本 / 新 gate），并在预注册阶段即承诺红线（禁「能救回多少」反事实、禁参数倒推），复用本研究 G4/G5 护栏。任何「重新审视止损」的提案，须先迈过本研究的执行前锁定 + commit 哈希链与 v1b 的代价证据。
- **治理价值已兑现：** 本研究把「止损有盲区」的模糊担忧固化为有边界、有数字、带 git 哈希链的既定事实——这是其预先声明的最强产出。

---

## 【审计定论】

> 由审计员（CLAUDE_AUDIT.md）独立复核后填写。研究员据审计报告如实记录。

**判定：`confirm flag-for-future`（零生产动作，可归档）。结论可采信，基线未动。**

审计方式：不采信脚本自报，所有关键量在 `/tmp/audit_*.py` 独立复算 / 容器内独立重跑。

- **防 HARKing 链完整：** `8768dac`（预注册锁定）是 `3e46234`（实现+回填）的祖先且时间戳早于它；`git diff 8768dac 3e46234` 改动仅在【执行后填写】区，**【执行前锁定】区零改动**。
- **输入未漂移：** 从 `8db9621` 重跑，`blind_zone_episodes.csv` SHA256 与产物完全一致、逐行 diff 为空。
- **G3 独立复算精确吻合：** 按 Σ\|escaped_dd\| 跌幅加权重算 = 33.90% / 53.65% / 75.05%；并确证非 episode 计数平均（−5% 档若按计数为 9/15=60% ≠ 53.65%）。单调性方向成立。
- **G4/G5 非仅信计数器：** 通读脚本全文 + grep memo，确认零反事实（无替代/累计/trailing 止损、无 N 日确认、无「能救回多少」）、零参数建议；强制反向论证段确用三切点敏感性（连续谱⇒无干净断点⇒不可干预）+ v1b Calmar 1.37→0.78，非泛泛带过。
- **独立性合并复核：** 审计自建合并逻辑 → 0 合并 / 15 单位，14 对与 `merge_decisions.csv` 完全一致，未用日历 N。

**Findings：未发现 P0 / P1 / P2。** 唯一 finding 为 **P3（非阻塞，文档性）**：「同一连续持仓段」在源 CSV 无显式 segment id，实现以 `end_reason` 作代理；该代理充分但非严格 segment-id，唯一歧义对 BZ-0007/0008 由「无新 peak」这一**与代理无关的已实现价格事实**正确拦下，故 0 合并结论稳健。**建议（仅脚本复用时）：** 在 `same_code ∧ segment_continued` 相邻对上以「无新 peak」兜底，或从 `run_shadow_replay` 逐日 `current_code_after_open` 重建 segment id。本轮无需改动。

**审计报告（非 repo）：** `/home/jovyan/data/research_outputs/quant_etf/d_blind_zone_drawdown_audit_v1/audit_report.md`（如生成）。
