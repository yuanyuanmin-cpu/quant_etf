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

## 严禁操作（沿用项目护栏）

```text
git push --force / push -f 到 main
git reset --hard（除非明确知道在丢弃什么）
git checkout / switch 时覆盖未提交改动
删分支前不确认其独有 commit 是否已并入 main
删远端分支前不确认是否会关闭关联 open PR
```

> 删分支前自检：`git log --oneline main..<branch>` 看该分支有哪些 main 没有的 commit；为空才可安全删。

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
