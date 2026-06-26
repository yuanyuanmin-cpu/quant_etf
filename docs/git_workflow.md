# Git 工作流铁律

本文件是本仓库的 git 操作规则书，适用于所有角色（人类、研究员、开发工程师、审计员，以及 Codex / web agent）。
违反这些规则会导致分支错乱、防 HARKing 证据链断裂、main 历史污染。

---

## 三条铁律

### 铁律 1：不直接 commit 到 main

所有改动必须走 feature 分支，再通过合并 / PR 带回 main。

```bash
git switch -c feat/<简短描述>     # 先切分支
# ... 改动、提交 ...
# 再合并 / 提 PR 回 main
```

> 本仓库已安装本地 `pre-commit` 钩子硬拦截直接提交 main（见文末"环境保障"）。
> 确需直接提交 main（极少数情况）：`git commit --no-verify`，但要清楚自己在做什么。

### 铁律 2：commit 前先确认当前分支

```bash
git branch --show-current     # 或看终端提示符里的 (分支名)
```

历史教训：曾因看不到当前分支、误以为在 feature 分支，把预注册直接 commit 进 main。终端提示符现已显示当前分支（见文末）。

### 铁律 3：预注册定版即 commit，先于脚本与回测

研究预注册文档（`docs/research_d_*.md`）的【执行前锁定】区一旦定版，**立即 commit**，再交开发工程师实现脚本、再跑回测。

> Why：防 HARKing 的核心是用 git 时间戳证明"门槛先于结果锁定"。若文档跑完才 commit，无法追溯证明门槛未被倒推。
> 详见 memory `preregister-commit-before-impl` 与 v1a 的 P2 教训。

---

## 标准流程（feature 分支 → 合并 main）

```bash
# 1. 从最新 main 起新分支
git switch main && git pull
git switch -c feat/<描述>

# 2. 改动 + 提交（在 feature 分支上，钩子放行）
git add <files>
git commit -m "<message>"

# 3. 推送 feature 分支
git push -u origin feat/<描述>

# 4. 在 GitHub 提 PR 合并到 main（单人仓库可自审自合）

# 5. 合并后清理
git switch main && git pull
git branch -d feat/<描述>
git push origin --delete feat/<描述>     # 删远端分支前先确认无关联 open PR
```

---

## Git 操作分级授权

适用于所有 agent 角色（Research / Dev / Audit / Governance，Methodology 待 v2 立项后加入）。PM（人类用户）保留最终合并权。

| Level | 操作 | 谁执行 | 说明 |
|---|---|---|---|
| L0 | `status` / `diff` / `log` / `fetch` / `branch -a` / `show` | agent 自由 | 只读 |
| L1 | `add <具体文件>` / `restore --staged <file>` | agent 自由 | 暂存区可逆，禁 `add .` |
| L2 | `commit`（本地，feature 分支） | agent 可执行，过 commit checklist | 本地操作，不影响远端 |
| L3 | `push <feature 分支>` | agent 可执行，过 push checklist | blast radius 限于支线 |
| L4 | `reset --hard` / `rebase -i` / `--amend` 已推送 commit / `push --force` / 丢弃工作区改动 | 仅用户当次明确授权 | 不可逆 |
| L5 | merge feature → main | 仅用户在 web / 终审 | agent 不执行合并 |

### commit checklist（每次 commit 前过一遍）

1. `git branch --show-current` 确认不在 main / master（铁律 2）
2. `git status` 把待 commit 文件列给用户看
3. 显式 `git add <file1> <file2> ...`，**禁止 `git add .` / `git add -A`**
4. 检查待 add 文件不在禁列：
   - `.claude/*` 的 WIP 脏文件（非本次任务文件）
   - `*.parquet` / `*.csv` / `*.json`（策略配置 JSON 除外）
   - `docs/handoffs/*`
   - `operator_state.json` / `operator_state_history.jsonl`
   - `> 1 MB` 的非代码文件
   - `*Zone.Identifier`
5. commit message 用 heredoc，结尾按角色加 Co-Authored-By（见下）
6. commit 后 `git log -1 --stat` 复核

### push checklist（每次 push 前过一遍）

1. `git branch --show-current` 确认不是 main / master
2. 不带 `--force` / `--force-with-lease`（如需 force，停下来问用户，属 L4）
3. 首次推该分支用 `git push -u origin <branch>`，后续 `git push origin <branch>`
4. push 完告诉用户：「已推送到 `origin/<branch>`，可在 web 创建 PR」

### PR 起草

- agent 可以：起草 PR title 与 description 文本，供用户复制
- agent 不可以：`gh pr create` / `gh pr merge`——PR 创建与合并由用户在 web 操作（L5）

---

## Co-Authored-By 署名规范

commit 的协作者署名按 **Role** 记录，不按模型记录——责任来自 Role，模型只是 Identity。

格式：`AIPlatform-Role-Index`

```text
Co-Authored-By: Claude-Research-01 <claude-research-01@quant-etf.local>
Co-Authored-By: Codex-Research-01 <codex-research-01@quant-etf.local>
Co-Authored-By: Claude-Dev-01 <claude-dev-01@quant-etf.local>
Co-Authored-By: Claude-Audit-01 <claude-audit-01@quant-etf.local>
Co-Authored-By: Claude-Governance-01 <claude-governance-01@quant-etf.local>
```

规则：

- 用 `.local` 保留域，不误关联真实邮箱 / 账户，署名纯审计语义
- 一次 commit 由多个角色协作时，每个角色各占一行
- PM（人类用户）是 commit 的 author，不出现在 Co-Authored-By
- Role 清单：Research / Dev / Audit / Governance（Methodology 待 v2 立项后加入）
- 多实例 / 跨平台用 Index 区分：`Claude-Research-01` / `Claude-Research-02` / `GPT-Research-01`

---

## 严禁操作（不可逆 / 高破坏，须用户当次明确授权 = L4/L5）

```text
git push --force / push -f （任何分支）
git push 到 main / master
git reset --hard
git rebase -i
git commit --amend  对已推送的 commit
git add . / git add -A
git checkout -- <file> / git checkout .   丢弃工作区改动
git checkout -f / git switch -f           强制覆盖未提交改动
git restore <file>（不带 --staged）         丢弃工作区改动
git branch -D / 删远端分支
```

### 切分支安全规则

`git switch <branch>` / `git checkout <branch>`（切分支，非丢文件）：

1. 先 `git status` 确认工作区
2. 干净 → 直接切
3. 不干净 → **停下来问用户**，由用户决定 commit 还是 stash，agent 不自作主张 stash

> git 本身在「切分支会覆盖未提交改动」时会拒绝；本规则强制 agent 先看一眼，避免误判。

> 删分支前自检：`git log --oneline main..<branch>` 看该分支有哪些 main 没有的 commit；为空才可安全删。删远端分支前确认无关联 open PR。

---

## 环境保障（本地，不随仓库分发）

以下为本地开发机配置，新机器需重新设置：

| 保障 | 位置 | 作用 |
|------|------|------|
| `pre-commit` 钩子 | `.git/hooks/pre-commit` | 硬拦截直接 commit 到 main |
| 提示符分支显示 | `~/.bashrc`（`__git_branch`） | 命令行实时显示当前分支 |

> `.git/hooks/` 不随 `git clone` 分发；换机器后需手动重建钩子。

---

## 分支保护说明（为什么不用 GitHub ruleset）

GitHub 的 branch protection / ruleset 在**私有仓库 + 个人免费账户**下不会被强制执行
（需 GitHub Pro/Team 或 public 仓库）。故本仓库的 main 保护依赖**本地 pre-commit 钩子**，
而非 GitHub 端规则。
