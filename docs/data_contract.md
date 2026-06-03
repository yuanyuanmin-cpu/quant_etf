# Data Contract

All generated data must live on the Windows data drive, not inside the WSL code repo.

## Runtime Paths

| Purpose | Container path | Windows path |
|---|---|---|
| Processed TDX daily | `/home/jovyan/data/processed/tdx_daily` | `D:\Quant\data\processed\tdx_daily` |
| Margin data | `/home/jovyan/data/processed/margin` | `D:\Quant\data\processed\margin` |
| Shareholder data | `/home/jovyan/data/processed/shareholder` | `D:\Quant\data\processed\shareholder` |
| Stock metadata | `/home/jovyan/data/processed/metadata` | `D:\Quant\data\processed\metadata` |
| Research outputs | `/home/jovyan/data/research_outputs/quant_etf` | `D:\Quant\data\research_outputs\quant_etf` |

## TDX Daily Parquet

Writer: `data_pipeline/tdx_daily_to_parquet.py`

Required columns:

| Column | Meaning |
|---|---|
| `market` | `sh` or `sz` |
| `code` | six-digit security code |
| `date` | trading date |
| `open/high/low/close` | adjusted by inferred TDX price divisor |
| `volume` | TDX volume field |
| `amount` | TDX amount field |

Price divisor rule:

- Codes starting with `5` or `1`: divide raw prices by `1000`.
- Index-like codes starting with `000` or `399`: divide by `100`.
- Other A-shares: divide by `100`.

## Margin CSV

Writer: `data_pipeline/fetch_margin.py`

Filename convention: `margin_{code}.csv`

Required columns:

| Column | Meaning |
|---|---|
| `date` | exchange margin trading date |
| `code` | six-digit stock code |
| `name` | security name when available |
| `rz_balance` | financing balance |
| `rz_buy` | financing buy amount |
| `rz_repay` | financing repay amount |
| `rq_volume` | securities lending balance volume |
| `rq_sell_volume` | securities lending sell volume |
| `rq_repay_volume` | securities lending repay volume |
| `rq_balance` | securities lending balance amount |
| `rzrq_balance` | total margin balance |
| `margin_diff` | `rz_balance - rq_balance` |
| `source` | data source label |

## Shareholder CSV

Writer: `data_pipeline/fetch_shareholder.py`

Filename convention: `holders_{code}.csv`

Required columns:

| Column | Meaning |
|---|---|
| `code` | six-digit stock code |
| `name` | company name |
| `report_date` | holder-count report date |
| `publish_date` | public announcement date |
| `holder_count` | current holder count |
| `prev_holder_count` | previous holder count |
| `holder_change` | count change |
| `holder_change_pct` | percent change |
| `holder_down` | `holder_count < prev_holder_count` |

Signal research must align shareholder data by `publish_date`, not `report_date`, to avoid future-function leakage.

## Margin-Cross Features

Writer: `strategy/margin_cross.py`

Main signals:

| Signal | Definition |
|---|---|
| `cross_up` | `price_z - margin_diff_z` crosses from `<= 0` to `> 0` |
| `final_signal` | `cross_up AND holder_down` |
| `final_signal_down_3pct` | `cross_up AND holder_change_pct <= -3` |
| `final_signal_down_5pct` | `cross_up AND holder_change_pct <= -5` |

Default z-score window: `60` trading days.

The module is research-only. It generates stock-level signals for industry breadth aggregation; it does not authorize stock trading.

## Batch Margin-Cross Outputs

Writer: `strategy/batch_margin_cross.py`

Default output root:

`/home/jovyan/data/research_outputs/quant_etf/margin_cross_batch`

Per-code layout:

| File | Meaning |
|---|---|
| `{code}/features.csv` | daily feature and signal frame |
| `{code}/events.csv` | signal-triggered forward returns |
| `{code}/summary.csv` | event-study summary by signal and horizon |
| `{code}/meta.json` | input/output lineage |

Batch-level files:

| File | Meaning |
|---|---|
| `batch_summary.csv` | concatenated per-code summaries |
| `batch_meta.csv` | loaded-code lineage |
| `batch_missing.csv` | missing input files or failed codes |

## Industry Breadth

Writer: `strategy/industry_breadth.py`

Required metadata input:

| Column | Meaning |
|---|---|
| `code` | six-digit stock code, or compatible vendor format such as `000001.XSHE` |
| `industry` | explicit industry bucket |

Output columns:

| Column | Meaning |
|---|---|
| `date` | trading date |
| `industry` | industry bucket |
| `valid_count` | stocks with usable feature rows that day |
| `signal_count` | stocks with the selected signal true that day |
| `breadth` | `signal_count / valid_count` |

The repository currently does not contain official industry metadata. Formal breadth research must provide a separate metadata file in Windows data storage.

## Stock Industry Metadata

Writer: `data_pipeline/fetch_stock_metadata.py`

Default output:

`/home/jovyan/data/processed/metadata/stock_industry_current_em.csv`

Required columns:

| Column | Meaning |
|---|---|
| `code` | six-digit stock code |
| `name` | stock name |
| `industry` | Eastmoney current industry board name |
| `industry_code` | Eastmoney industry board code |
| `source` | metadata source label |
| `asof_date` | fetch date |

This is current industry metadata, not historical constituent membership. It is acceptable for Phase 1 prototype screening, but any Phase 2 ETF constituent research must use historically aligned constituents and weights.

Fetch methods:

| Method | CLI | Use |
|---|---|---|
| Board constituents | `--method board` | Preferred; fetches Eastmoney industry boards and constituents |
| Individual stock info | `--method individual` | Fallback for selected-100 when board API is unstable |
