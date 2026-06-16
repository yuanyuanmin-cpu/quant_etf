


## 前缀体系
research_d_*.md   → 研究文档（预注册 + 结果，主体内容）
handoff_YYYYMMDD_*.md → 交接文档（跨会话状态传递）
d_*.md            → 核心系统文档（策略规则、状态机、手册）
data_contract.md  → 数据合约（单独一个）



## 目录与 git 归属
docs/                  → 进 git：research_d_* / d_* / data_contract / handoff_template_v1 / doc_conventions 等长期文档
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
交开发工程师实现 + 跑脚本
        ↓
工程师回填【执行后填写】区
        ↓
你再 commit 一次(把结果和定论钉进去)

两次 commit,不是一次:
- 第一次(预注册定版后,跑之前):这是防 HARKing 的关键。因为 commit 时间戳在结果产生之前,git 历史能硬证明"门槛是先定的"。这正是这次 v1a 缺的那一环。
- 第二次(结果回填后):把验证结果、审计定论一起入库,完成完整记录。