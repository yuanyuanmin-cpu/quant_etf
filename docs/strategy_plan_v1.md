# Quant ETF Strategy Plan v1.0

## Portfolio Roles

| Layer | Role | Default treatment |
|---|---|---|
| SB1 Core | Survival and benchmark | `510300 / 518880 / 511260 = 40 / 20 / 40`, quarterly rebalance |
| Industry Breadth | Primary alpha candidate | Stocks generate signals; industry ETFs express trades |
| BBI-DEMA | Risk gate candidate | Only gate equity/industry active exposure after validation |

## v1.0 Research Sequence

1. Rebuild data and benchmark infrastructure. Done for TDX daily and SB1 smoke.
2. Replay SB1 and, when calibration is available, SB2.
3. Restore margin/shareholder signals. Initial modules and one-stock smoke are done.
4. Aggregate stock-level signals to industry breadth.
5. Restore BBI-DEMA diagnostics, but keep it out of core.
6. Backtest `SB1 + industry breadth`.
7. Backtest `SB1 + industry breadth + BBI-DEMA gate`.

## Acceptance Gates

| Gate | Requirement |
|---|---|
| Data | No known price-divisor error, no future-function holder alignment |
| Robustness | Parameter perturbation, rolling windows, stress periods, and cost sensitivity |
| Portfolio | Total portfolio improves SB1 without materially worsening drawdown |
| Risk | Target total MDD `<= -12% to -13%`; hard active-sleeve pause near `-15%` |
| Personal fit | Low frequency, ETF-only, simple enough to execute without subjective overrides |

## Default Comparison Set

- `SB1`: minimum-complexity static benchmark.
- `SB2`: inverse-vol static benchmark when calibration data is ready.
- `SB1 + active`: only evaluated at total portfolio level.

The active sleeve does not need to beat SB1 as a standalone strategy. It must improve the total portfolio.

## Current Smoke Evidence

| Check | Result |
|---|---|
| TDX export | `510300 / 518880 / 511260` latest close values match expected samples |
| SB1 replay | 2022-01-01 to 2026-05-28 path reproduced with MDD near old archive |
| Margin-cross module | `000423 final_signal` smoke generated features, events, and summary into Windows data storage |
| Batch signal runner | 3-stock smoke generated per-code features/events/summary into Windows data storage |
| Industry breadth | Smoke aggregation generated `industry_breadth_final_signal.csv` using temporary metadata |
| Selected-100 batch | Full old `lrye` selected-100 signal batch generated into Windows data storage |
| BBI-DEMA gate | Lightweight gate generated on SB1 ETFs; remains active-sleeve-only candidate |

## Next Dependency

Formal industry breadth needs a real stock metadata table with at least:

`code, industry`

The current `lrye` selected-100 file only contains codes, so the next research step is to create or import a trustworthy industry classification file before interpreting breadth results.
