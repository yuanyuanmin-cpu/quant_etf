# Environment Rebuild Checklist

This project is being rebuilt around an ETF-only trading plan:

- Stocks are signal sensors.
- ETFs are trading instruments.
- SB1 remains the core benchmark.
- Industry margin breadth is the primary active-sleeve research line.
- BBI-DEMA is a candidate risk gate for equity active exposure, not a core holding rule.

## Paths

| Item | Path |
|---|---|
| Workspace | `/home/yuan/quant_projects/quant_etf` |
| Code location rule | WSL only |
| Data location rule | Windows data drive only |
| TDX root in WSL/container | `/mnt/d/new_tdx/vipdoc` |
| Data root in WSL | `/mnt/d/Quant/data` |
| Processed data in container | `/home/jovyan/data/processed` |
| Processed data on Windows | `D:\Quant\data\processed` |
| lrye source archive | `D:\doing\lianghua\lrye` |
| Macro strategy archive | `D:\doing\lianghua\Macro_Strategy` |

The runtime should use the existing Docker/Jupyter container:

| Item | Value |
|---|---|
| Jupyter URL | `http://127.0.0.1:8888/lab` |
| Container | `quant_jupyter` |
| Code mount | `/home/jovyan/work/quant_etf` |
| Data mount | `/home/jovyan/data` |
| TDX mount | `/mnt/d/new_tdx:ro` |

Do not depend on WSL system Python for research execution. The WSL system Python may be minimal after reinstall; the Docker/Jupyter container is the authoritative runtime.

The shared path module is `config.paths`. Scripts should default to:

- `QUANT_ETF_DATA_ROOT` if explicitly set.
- `/home/jovyan/data` when running from the Docker/Jupyter container.
- `/mnt/d/Quant/data` when running directly from WSL.

Do not write generated parquet, CSV reports, caches, or research outputs into the code repo.

## First Verification Targets

After exporting TDX daily parquet, the latest close values should match:

| Code | Expected latest close |
|---|---:|
| `510300` | `4.932` |
| `518880` | `9.132` |
| `511260` | `135.975` |

## Rebuild Order

1. Confirm TDX daily export works and price divisors are correct.
2. Rebuild SB1/SB2 benchmark replay before active strategy work.
3. Restore margin and shareholder data loaders.
4. Reproduce stock-level `final_signal` research.
5. Convert stock signals into industry breadth.
6. Test `SB1 + industry breadth`, then add BBI-DEMA as an active-sleeve risk gate.

## Guardrails

- Do not trade individual stocks in this project.
- Do not use leverage, inverse ETFs, or high-frequency rules.
- Do not let active sleeves modify SB1 core weights.
- Review total-portfolio drawdown at `-10%`, de-risk active sleeves near `-12%`, and pause active sleeves beyond `-15%`.
