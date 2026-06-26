# 项目环境地图

> **本文件的作用**：把代码仓库、数据盘、容器三者的路径映射、操作位置、docker 命令集中到一处。
>
> **会话启动顺序**：4 个角色文档（`.claude/CLAUDE.md` / `CLAUDE_RESEARCH.md` / `CLAUDE_DEV.md` / `CLAUDE_AUDIT.md`）启动 Checklist 第一步是先读本文件，再读 `docs/_context.md`。
>
> **维护规则**：路径或容器名变更时，只更新本文件 + 修改本机实际配置；不要回头改 4 个角色文档里的「项目数据边界」节，那一节统一指向本文件。

---

## 1. 三套路径是同一份 bind mount

### 代码仓库（同一个目录，三种访问方式）

代码只放在 WSL，Windows 没有独立副本。

| 角色 | 路径 |
|---|---|
| WSL（本机，主） | `/home/yuan/quant_projects/quant_etf` |
| Windows（UNC 访问 WSL 文件系统） | `\\wsl.localhost\Ubuntu\home\yuan\quant_projects\quant_etf\` |
| 容器内（quant_jupyter，bind mount） | `/home/jovyan/work/quant_etf` |

> Windows 端 IDE / 编辑器要看代码，走 UNC 路径打开（资源管理器地址栏直接粘 `\\wsl.localhost\Ubuntu\home\yuan\quant_projects\quant_etf\`），不要往 `D:\Quant\` 下复制副本。`D:\Quant\` 只放数据，不放代码。

### 数据盘（同一份 bind mount）

| 角色 | 路径 |
|---|---|
| Windows | `D:\Quant\data\` |
| WSL（本机） | `/mnt/d/Quant/data/` |
| 容器内（quant_jupyter） | `/home/jovyan/data/` |

### TDX 行情源（只读）

| 角色 | 路径 |
|---|---|
| Windows | `D:\new_tdx\vipdoc\` |
| WSL（本机） | `/mnt/d/new_tdx/vipdoc/` |
| 容器内（quant_jupyter） | `/mnt/d/new_tdx:ro`（容器实际读 `vipdoc/` 下层） |

> 同一文件在三处看到的修改时间、内容完全一致；没有「同步」操作要做。

---

## 2. 操作结论：在哪改、在哪跑

| 动作 | 在哪做 |
|---|---|
| 编辑代码 / 文档 | WSL（本项目目录）或 Windows 编辑器都可以，二者是同一份文件 |
| 跑回测、研究脚本、数据采购 | **容器内**（`docker exec quant_jupyter ...`），因为 Python 环境（numpy 1.26.4 / pandas 2.1.4 / akshare）安装在容器里 |
| `python3 -m py_compile` 语法检查 | WSL 或容器都行（不依赖第三方包） |
| 查 shadow 输出、研究输出 CSV/JSON | WSL 用 `/mnt/d/Quant/data/research_outputs/quant_etf/...`，Windows 用 `D:\Quant\data\research_outputs\quant_etf\...`，容器里用 `/home/jovyan/data/research_outputs/quant_etf/...` |
| `git status / diff / log` | WSL（容器里也能跑，但 git user 配置在 WSL，统一在 WSL 操作） |

**禁止**：
- 把生成数据写进代码仓库 `/home/yuan/quant_projects/quant_etf/`（`.gitignore` 已经屏蔽常见生成目录，但仍要主动避开）。
- 在 WSL 本机 pip install 任何包，容器环境是权威环境。

---

## 3. docker exec 模板

### 容器状态确认

```bash
docker ps --filter name=quant_jupyter --format "table {{.Names}}\t{{.Status}}"
```

正常输出：

```text
NAMES           STATUS
quant_jupyter   Up X hours
```

容器没起来时，由用户在 Windows 启动；不要试图在 WSL 里 `docker start`，可能权限不一样。

### 在容器内跑脚本

```bash
docker exec -w /home/jovyan/work/quant_etf quant_jupyter \
  python -u <script_path_in_container> <args...>
```

**关键点**：
- `-w` 指定容器内工作目录；不指定的话默认在 `/home/jovyan`。
- `python -u` 让 stdout 不缓冲，长任务能实时看进度。
- 脚本路径用容器视角的路径（`/home/jovyan/work/...`），不要混入 WSL 视角的路径（`/home/yuan/...`）。
- 输出路径用容器视角的 `/home/jovyan/data/...`；写完后从 WSL `/mnt/d/Quant/data/...` 同一份能读到。

### 示例

```bash
# 跑 TDX 日线导出
docker exec -w /home/jovyan/work/quant_etf quant_jupyter \
  python -u data_pipeline/tdx_daily_to_parquet.py \
    --codes 510300,518880,511260 \
    --filename-style market_code

# 跑 shadow run（示例）
docker exec -w /home/jovyan/work/quant_etf quant_jupyter \
  python -u strategy/d_shadow_run_v1.py --date 2026-06-26
```

### 容器内交互式 shell（少用）

```bash
docker exec -it -w /home/jovyan/work/quant_etf quant_jupyter bash
```

> 默认不走交互式 shell，所有命令尽量一次性 `docker exec` 完成，便于日志归档和 replay。

---

## 4. 关键子目录清单

### 数据盘（`D:\Quant\data\` ↔ `/mnt/d/Quant/data/` ↔ `/home/jovyan/data/`）

| 子目录 | 用途 | 状态 |
|---|---|---|
| `processed/tdx_daily/` | TDX 导出的 ETF / 股票日线 parquet（含 `market`、`code`、OHLCV、`amount`） | 现役 |
| `processed/margin/` | 个股两融 CSV | 现役 |
| `processed/etf_margin/` | ETF 两融 parquet | 现役 |
| `processed/shareholder/` | 股东户数 CSV | 现役 |
| `processed/metadata/` | 个股行业元数据 CSV | 现役 |
| `cache/` | 抓数中间缓存（`etf_margin_detail/` 等） | 现役 |
| `research_outputs/quant_etf/d_shadow_run_v1/` | shadow 每日输出 | 现役 |
| `research_outputs/quant_etf/<研究名>/` | 各研究的实验输出（不进 git） | 按需 |
| `macro/` | 宏观日频外部数据（CN10Y、USDCNH） | **待创建（bear_pool_selection A v1 G0 数据采购）** |
| `raw/` | 原始落地（API 抓取） | 现役 |
| `backup/`、`backups/` | 历史快照 | 现役 |

### 代码仓库重点目录

| 子目录 | 用途 |
|---|---|
| `data_pipeline/` | 数据采购脚本（`tdx_daily_to_parquet.py` / `fetch_margin.py` / `fetch_etf_margin.py` / `fetch_shareholder.py` / `fetch_stock_metadata.py`，新增 `fetch_macro_data.py` 即落在此处） |
| `strategy/` | 策略与研究脚本（`d_shadow_run_v1.py` / `d_*_audit_v*.py` 等） |
| `config/paths.py` | 数据盘根目录的环境变量入口（`DATA_ROOT` / `TDX_DAILY_DIR` 等） |
| `docs/` | 角色文档、策略文档、研究预注册、handoff（`docs/handoffs/` 不进 git） |
| `.claude/` | 4 个角色提示词，`settings.local.json` 等 |

### `config/paths.py` 的环境变量回退顺序

`DATA_ROOT` 优先：

1. `$QUANT_ETF_DATA_ROOT`（环境变量）
2. `/home/jovyan/data`（容器内存在）
3. `/mnt/d/Quant/data`（WSL 视角）
4. 兜底 `/mnt/d/Quant/data`

`TDX_DAILY_DIR = DATA_ROOT / "processed/tdx_daily"`，下游 dir 同理。**只要 `config/paths.py` 没改，脚本在容器和 WSL 跑出来的写盘位置都是同一处。**

---

## 5. Git 边界

### 进 git 的

- `docs/` 下除 `handoffs/` 外的所有 `.md`（环境地图、角色文档、策略文档、研究预注册、retrospective 等）
- `data_pipeline/` / `strategy/` / `config/` / `.claude/` 下的代码
- `.gitignore` / `pyproject.toml` 等仓库元文件

### 不进 git 的

- `docs/handoffs/`（跨会话本地工作记忆）
- 数据盘下所有内容（`processed/`、`research_outputs/`、`cache/`、`raw/`、`macro/` 等）
- `*.parquet` / `*.csv` / `*.json` 生成产物（除非是策略配置 JSON）
- `__pycache__/`、`.ipynb_checkpoints/`、`*Zone.Identifier`

`.gitignore` 已覆盖 `data/`、`raw/`、`processed/`、`cache/`、`outputs/`、`research_outputs/`、`logs/`、`exports/`、`docs/handoffs/`、`*Zone.Identifier`、`claude_session_*.log`。

---

## 6. 当前已知差异 / TODO

- `macro/` 子目录尚未创建。bear_pool_selection A v1 的 G0 数据前置验证需要采购 USDCNH 与 CN10Y 日频序列，由 `data_pipeline/fetch_macro_data.py` 落到 `D:\Quant\data\macro\macro_usdcnh.parquet` 与 `D:\Quant\data\macro\macro_cn_10y_yield.parquet`。脚本由开发工程师按 CLAUDE_DEV.md Phase 0 顺序实现。
- TDX 数据源是只读 bind mount；如果 Windows 端 TDX 软件停止更新，容器内看到的也是旧数据，需要先在 Windows 上拉新行情。
