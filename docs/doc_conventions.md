


## 前缀体系
research_d_*.md   → 研究文档（预注册 + 结果，主体内容）
research_retrospective_d_*.md → 历史研究补档（非事前预注册，只整理入口和结论）
handoff_YYYYMMDD_*.md → 交接文档（跨会话状态传递）
d_*.md            → 核心系统文档（策略规则、状态机、手册）
data_contract.md  → 数据合约（单独一个）
research_index.md → 研究索引（长期查找入口）



## 目录与 git 归属
docs/                  → 进 git：research_d_* / research_retrospective_d_* / research_index / d_* / data_contract / handoff_template_v1 / doc_conventions 等长期文档
docs/handoffs/         → 不进 git（.gitignore）：具体的 handoff_YYYYMMDD_* 交接文件
docs/archive/          → 进 git：已搁置研究线的存档（保留 no-go/pending 结论的证据链，不删）



## handoff 生命周期（git 规则）
handoff 是本地工作内存，服务于跨会话接力，用完即废，不进版本库。

- 新写 handoff：直接写入 `docs/handoffs/`，git 自动忽略，**无需任何 git 操作**。
- 备份：日后整机备份即可覆盖，不依赖 git 跨机同步（当前仅单机跑）。
- 模板例外：`handoff_template_v1.md` 是格式规范，留在 `docs/` 根并进 git，供所有窗口共享。
- 只有「已跟踪文件改变 git 命运」才需要显式命令（归档进 archive、删除已合并文档等），这是低频的状态转换，不是每次会话都有。



## research_d 文件的生命周期
现在（执行前）          跑完脚本后
research_d_ma200_break_audit_v1a.md
├── 【执行前锁定】       ← 你现在写的内容，跑前不再修改
│   Summary
│   Key Changes
│   Implementation Details
│   Test Plan
│   Assumptions
│
└── 【执行后填写】       ← 跑完再填，现在留空占位
    验证结果
    结论（go / no-go / observe）
    解读
    后续建议

### 举例 MA200 Downcross Audit V1a：
MA200 Downcross Audit V1a 执行计划.md   ← 有空格、有中文、无前缀
应该是：
research_d_ma200_break_audit_v1a.md     ← 对应脚本 d_ma200_break_audit_v1a.py
三段镜像关系要一一对应：
脚本：strategy/d_ma200_break_audit_v1a.py
文档：docs/research_d_ma200_break_audit_v1a.md   ← 命名完全对应
输出：/home/jovyan/data/research_outputs/quant_etf/d_ma200_break_audit_v1a/


#### 【执行前锁定 — 预注册】
研究问题 / 假设 / 方法 / 成功标准 / no-go 条件
← 写完这部分，执行前不再修改

---

#### 【执行后填写 — 研究结果】
关键结果 / 结论（go/no-go/observe）/ 下一步
← 跑完脚本后再填

### 正确节奏(下次照做)

研究员写完预注册【执行前锁定】区
        ↓
你立刻 commit  ← 关键!此时结果还不存在
        ↓
交开发工程师实现脚本
        ↓
复杂研究建议脚本实现后、首次成功跑数前再 commit 一次
        ↓
开发工程师跑脚本，输出写入 research_outputs（不进 git）
        ↓
工程师回填【执行后填写】区
        ↓
你再 commit 一次(把结果钉进去)
        ↓
审计员复核；审计员不设计研究 gate，只设计复核清单、独立核验/重跑口径
        ↓
回填【审计定论】并 commit；如有 P2 修复，再单独 commit 修复与复核回填

至少两次 commit,不是一次:
- 第一次(预注册定版后,跑之前):这是防 HARKing 的关键。因为 commit 时间戳在结果产生之前,git 历史能硬证明"门槛是先定的"。这正是这次 v1a 缺的那一环。
- 第二次(结果回填后):把验证结果入库。
- 第三次(如有审计):把审计定论入库；如审计发现非阻塞修复,修复和复核回填应单独提交。



## retrospective 文件的生命周期

`research_retrospective_d_*.md` 只用于历史研究补档，适合早期已经完成但缺少长期主入口的分析。

必须满足：

- 明确写出 `retrospective` / `非事前预注册`。
- 明确写出不能作为防 HARKing 证据。
- 只整理已有 handoff、脚本、输出目录、主 memo、结论和后续承接。
- 不新增 gate，不重写成跑前锁定口吻，不伪装成 `research_d_*`。

若补档后要继续研究，必须另写新的 `research_d_*` 预注册，并按“正确节奏”执行。



## research_index 维护规则

`docs/research_index.md` 是新人查找研究资料的长期入口。

以下情况必须同步更新索引：

- 新增 `docs/research_d_*.md`。
- 新增 `docs/research_retrospective_d_*.md`。
- 研究结果、审计定论或状态发生变化。
- 主脚本、输出目录或主 memo 路径发生变化。

索引只指向长期主文档和稳定输出入口。`docs/handoffs/` 是本地工作内存，不应作为长期唯一入口。

## Git 分支切换防丢规则

### 问题
分支切换时，untracked 文件不会自动跟随，导致"文件消失"的错觉。

### 铁律
1. **切换分支前**：先 `git status`，确认没有未 commit 的改动。
2. **untracked 文件必须立即处理**：看到 untracked 文件，要么 `git add + commit`，要么 `rm` 删除，不允许长期留在 working directory。
3. **基础设施文件尽早进 main**：`d_research_governance_v1.md` 等跨研究共享的文档，定稿后必须合并到 `main`，不能依附于单个 feature 分支。
4. **feature 分支切出后，定期 merge main**：`git merge main` 保持同步，防止 main 上的新文件在 feature 分支上"消失"。
5. **删除已完成的分支**：单用途分支（如 `docs/research-governance-v1`）合并后立即删除，避免分支堆积造成混淆。

### 操作检查清单
切换分支前运行：
```bash
git status
# 如果有未 commit 的改动：
#   - 需要保留 → git add + commit
#   - 不需要 → git checkout -- &lt;file&gt; 或 rm &lt;file&gt;
# 如果有 untracked 文件：
#   - 需要保留 → git add + commit
#   - 不需要 → rm &lt;file&gt;
# 确认 clean 后再切换分支

## 路径依赖规则的写法

涉及跨日状态、累计窗口、回补/触发/退出、容器切换的规则，不能只写 pandas/numpy 公式。expanding(), rolling(), cummax(), shift(), groupby(), ffill() 等表达式只能作为实现提示，不能替代研究协议。

必须同时写清楚三层内容：

1. **状态机语义**：列出状态变量、初始值、每日更新顺序、触发条件、结束条件、reset 条件。
2. **边界归属**：说明触发日/结束日是否包含在事件内，容器退出当天是否仍属旧容器，t 日信号使用 t 还是 t-1 状态。
3. **玩具序列 trace**：用 5-8 行手工价格序列列出每一天的输入、状态、输出，覆盖至少一个正常触发、一次回补、一次二次触发、一次容器退出。

推荐模板：

~~~text
state:
  in_event = false
  peak = ...

for each date t:
  1. update container membership
  2. update/reset peak
  3. compute drawdown
  4. if not in_event and trigger: start event
  5. if in_event and exit/recovery: end event
~~~

玩具 trace 表：

| t | close | container? | peak_before | drawdown | action | peak_after | event_id |
|---|------:|------------|------------:|---------:|--------|-----------:|---------:|
| 1 | ... | ... | ... | ... | ... | ... | ... |

写协议时，如果公式和状态机语义冲突，**以状态机语义为准**，并删掉或改写会误导开发的公式。不要把“口头意图 + 某个 pandas 表达式”混在一起当成锁定规格。

实现完成后，路径依赖规则必须先产结构诊断，再产 KPI 或裁决数字。结构诊断至少包括：容器数、事件数、容器到事件数量分布、长事件是否符合预期、关键边界样例。若结构诊断偏离预期，先停下来澄清规格，不要先解释 KPI。

Errata 只能修正“实现偏离已锁定状态机”的问题。若事后发现状态机本身没写清楚，新增 reset、边界归属、窗口定义等语义，必须标记为“规格补充/新口径”，不能伪装成 implementation bug fix。
