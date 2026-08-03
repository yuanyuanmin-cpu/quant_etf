# [项目/里程碑] 交接 YYYY-MM-DD

**Handoff ID:** `HANDOFF_项目_里程碑_YYYYMMDD`  
**生成日期:** YYYY-MM-DD HH:MM  
**当前分支:** `branch-name`  
**写入本文件前最新代码提交:** `hash commit-message`  
**前置交接:** `HANDOFF_xxx_YYYYMMDD`（如无则写"无"）  
**当前权威基线:** `baseline_name @ YYYY-MM-DD`  
**当前状态:** 一句话概括当前完成到什么阶段、还有什么阻塞。

---

## 新窗口启动顺序

新窗口开始后先阅读（按顺序）：

```text
/path/to/this_handoff.md          ← 本文件，当前权威上下文
/path/to/previous_handoff.md      ← 前置交接（如有）
/path/to/strategy_spec.md         ← 策略规格书
/path/to/data_contract.md         ← 数据契约
```

> **重要：** 本交接文档是当前权威上下文。不要从旧实验继续发散。所有后续研究都必须以`[冻结基线名称]`为比较基线，单独立项、单独输出、单独写 decision memo。

---

## Git / 工作区状态

远端仓库：

```text
git@github.com:username/repo.git
```

当前分支：

```text
branch-name
```

远端同步状态：

```text
已推送并同步 / 本地领先 / 本地落后 / 有未推送提交
```

`git status --short --branch`：

```text
## branch-name...origin/branch-name
 M path/to/modified_file
?? path/to/untracked_file
```

> 若存在未提交文件，必须说明哪些是本轮新增、哪些是用户已有变更。不要在新窗口默认回退任何未提交内容。

相关提交（按时间倒序）：

```text
hash1 最新的提交 message
hash2 次新的提交 message
hash3 更早的提交 message
```

如果本文件有新提交，推送命令：

```bash
cd /path/to/repo
git push origin branch-name
```

---

## 冻结基线

当前冻结基线是：

```text
基线名称 @ YYYY-MM-DD
```

参考文件（Linux 路径）：

```text
/path/to/baseline/reference_nav_YYYYMMDD.csv
/path/to/baseline/reference_trades_YYYYMMDD.csv
```

Windows 路径：

```text
D:\Quant\data\...\reference_nav_YYYYMMDD.csv
```

基线结果：

```text
CAGR = xx.xx%
MDD = -xx.xx%
Sharpe = x.xx
Calmar = x.xx
trades = xxx
```

对齐状态：

```text
max_abs_nav_diff = x.xxxxxxxxxxxxxxxe-xx
trade_exact_signature_match = true/false
max_abs_target_ratio_diff = x.x
```

---

## 决策与口径变更记录

记录本轮新增的治理口径、纠错和重要边界，防止新窗口按旧理解继续：

| 日期 | 变更/纠错 | 原因 | 是否改变生产规则 |
|---|---|---|---|
| YYYY-MM-DD | 例如：20日动量窗口定义为朴素冻结参数 | 防止误当作后验最优参数 | 否 |
| YYYY-MM-DD | 例如：T+1卖出约束为`hold_days >= 1` | 与交易所 T+1 语义保持一致 | 否 |

---

## 本次完成的工作

### 新增/修改的脚本

```text
/path/to/repo/strategy/new_script_v1.py
/path/to/repo/strategy/modified_script_v2.py
```

### 输出目录

所有生成产物写入外部研究目录，不进入 repo：

```text
/path/to/external/research_outputs/project_name/
```

`exports/` 已加入 `.gitignore`，不要提交生成产物。

### 关键输出文件

```text
decision_memo.md
summary.csv
key_spreads.csv
alignment_check.json
...
```

`decision_memo.md` 已中文化并使用 `utf-8-sig` 写出，Windows 路径可正常打开：

```text
D:\Quant\data\...\decision_memo.md
```

---

## 执行/Shadow 状态（如适用）

若本轮涉及实盘执行、paper trade 或 shadow run，必须填写；否则写“不适用”。

当前实盘/影子状态来源：

```text
state_file = /path/to/shadow_state.json
manual_state_source = 券商持仓截图 / 手工输入 / 上日ledger
```

当前状态：

```text
current_holding = ...
current_weights = ...
last_trade_date = ...
days_since_last_trade = ...
pending_order_before = ...
```

执行口径：

```text
T+1 / hold_days 约束 = ...
min_hold 规则 = ...
stop 检查口径 = ...
```

最近一次 shadow/pass 检查：

```text
date = YYYY-MM-DD
shadow_status = PASS/WARN/FAIL
rule_mismatch_count = 0
data_warn_count = 0
```

---

## 核心结论

### 关键数字

| 指标/变体 | ... | ... | ... |
|---|---:|---:|---:|
| ... | ... | ... | ... |

### 预注册判定结果

```text
PASS / no-go / hold
```

判定理由：...

预注册触发状态：

| 触发器名称 | 状态 | 说明 |
|---|---|---|
| `trigger_name_1` | ✅ 触发 / ❌ 未触发 | ... |
| `trigger_name_2` | ✅ 触发 / ❌ 未触发 | ... |

### 治理口径

```text
探索性辅助分析 / 预注册主链的一部分 / 生产切换依据
是否可作为后续研究依据：是 / 否 / 有条件
```

### 不可外推的结论

- ...（例如：某指标只描述 filtered episodes，不代表整个资产低质量）
- ...（例如：某辅助分析不能作为参数调整依据）

---

## 当前策略定性

用一句话概括：

```text
核心收益来源 = ...
基础风控来源 = ...
尾部治理来源 = ...
```

但需要谨慎：

- ...（明确"是什么"）
- ...（明确"不是什么"）
- ...（已知局限）

## 开放项与延后项

| 优先级 | 项目 | 当前状态 | 为什么现在不做 / 下一步触发条件 |
|---|---|---|---|
| P0 | ... | ... | ... |
| P1 | ... | ... | ... |
| P2 | ... | ... | ... |

---

## 下一步建议

不要扩 ETF 池，不要新增风控机制。（根据实际情况调整护栏）

建议优先做：

1. **任务名称**
   - 目标：...
   - 阻塞项/依赖：...
   - 验收标准：...

2. **任务名称**
   - 目标：...
   - 阻塞项/依赖：...
   - 验收标准：...

### 明确不要做

- 不要...
- 不要...
- 不要...

---

## 复现命令

在容器中运行：

```bash
docker exec container_name sh -lc "cd /path/to/work && python3 strategy/script_name.py"
```

本地 git 检查：

```bash
cd /path/to/repo
git status --short --branch
git log --oneline -n 8
```

关键输出验收：

```bash
cat /path/to/alignment_check.json
cat /path/to/reconciliation_check.json
```

---

## 新窗口提示词

可以在新窗口粘贴：

```text
请先阅读 /path/to/this_handoff.md，
并以它作为当前权威上下文。

当前状态：[一句话状态]

下一步不要[护栏1]，不要[护栏2]。
请先做[下一步任务]：
[具体指令]
```

---

## 版本漂移警告

> ⚠️ 本文件生成后如有新提交，以 `git log` 为准。  
> 若 `max_abs_nav_diff` 等校验值与本文不符，立即检查是否遗漏提交或基线已被覆盖。

## 模板使用提醒

- 数字结论必须写清楚口径：样本、窗口、是否含成本、是否为事后审计。
- 预注册阈值和事后描述性指标要分开写。
- 输出目录默认写外部研究目录，生成产物不要提交进 repo。
- 新窗口提示词必须包含护栏和下一步任务，不要只写“继续研究”。
