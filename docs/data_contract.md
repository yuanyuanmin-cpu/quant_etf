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

Official corporate-action adjustments: `data_pipeline/price_adjustments.py`

Required columns:

| Column | Meaning |
|---|---|
| `market` | `sh` or `sz` |
| `code` | six-digit security code |
| `date` | trading date |
| `open/high/low/close` | adjusted by inferred TDX price divisor and registered official corporate actions |
| `volume` | TDX volume field |
| `amount` | TDX amount field |

Price divisor rule:

- Codes starting with `5` or `1`: divide raw prices by `1000`.
- Index-like codes starting with `000` or `399`: divide by `100`.
- Other A-shares: divide by `100`.

Registered official price adjustments:

| Code | Event | Rule | Source |
|---|---|---|---|
| `510500` | 2015-04-15 fund-share conversion | multiply all pre-2015-04-15 `open/high/low/close` by `1 / 0.28032483` | [SSE announcement](https://www.sse.com.cn/disclosure/fund/announcement/c/2015-04-15/510500_20150415_2.pdf) |

`tdx_daily_to_parquet.py` writes `tdx_price_adjustments.csv` next to the exported parquet files. This audit file must be checked after rebuilding TDX daily data. A registered adjustment is applied only when the resume-date close jump exceeds the event threshold, so rerunning against already-adjusted data will not double-adjust it.

## ETF Jump Data Quality Check

Closed on 2026-06-08. The formal TDX daily parquet files in `/home/jovyan/data/processed/tdx_daily/` were checked for possible unregistered fund-share conversions or price discontinuities.

Thresholds:

| ETF | Threshold |
|---|---:|
| `510300` | `abs(daily_return) > 15%` |
| `159915` | `abs(daily_return) > 15%` |
| `518880` | `abs(daily_return) > 10%` |
| `511010` | `abs(daily_return) > 3%` |
| `511260` | `abs(daily_return) > 3%` |

Result:

| ETF | Status | Notes |
|---|---|---|
| `510300` | clean | No suspicious jumps. |
| `159915` | clean | 2024-09/10 flagged moves are confirmed market events during the broad market surge/crash window. |
| `518880` | clean | 2026-02-02 `-10.00%` was checked against chart software and confirmed as a real market move, not a data break. |
| `511010` | clean | No suspicious jumps. |
| `511260` | clean | No suspicious jumps. |

No additional official price adjustment is registered from this check.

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
