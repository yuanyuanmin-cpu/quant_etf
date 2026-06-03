# Current Research Status

## Restored

| Item | Status |
|---|---|
| Docker/Jupyter runtime | Available at `http://127.0.0.1:8888/lab` |
| Code/data separation | Code in WSL; generated data in Windows data mount |
| TDX daily export | Restored and validated on SB1 ETFs |
| SB1 replay | Restored and validated against archived result range |
| Margin/shareholder signal modules | Restored |
| Selected-100 batch signal generation | Restored using old `lrye` local data |
| Industry breadth module | Implemented; waiting on real industry metadata |
| BBI-DEMA gate | Lightweight gate smoke implemented on SB1 ETFs |

## Selected-100 Batch Result

Source:

`/home/jovyan/data/research_outputs/quant_etf/margin_cross_100_lrye/batch_summary.csv`

Horizon: `20` trading days.

| Signal | Stock count | Total events | Avg win rate | Avg mean return | Positive stock ratio |
|---|---:|---:|---:|---:|---:|
| `cross_up` | 100 | 8221 | 50.88% | +1.43% | 81.00% |
| `final_signal` | 95 | 4451 | 51.79% | +1.72% | 77.89% |
| `final_signal_down_3pct` | 95 | 2484 | 49.85% | +1.24% | 63.16% |
| `final_signal_down_5pct` | 95 | 1776 | 47.53% | +0.85% | 52.63% |

Current interpretation:

- `final_signal = cross_up AND holder_down` remains the main stock-sensor signal.
- The 3% and 5% holder-decline thresholds are too restrictive in this rerun and should stay as robustness tests, not the primary signal.
- These are stock-level sensor results only. They do not authorize individual-stock trading.

## Next Gate

Create or fetch a reliable `code, industry` metadata file, then run `strategy/industry_breadth.py` on `margin_cross_100_lrye`.

Until that metadata exists, formal industry breadth conclusions remain pending.

## BBI-DEMA Gate Smoke

Source:

`/home/jovyan/data/research_outputs/quant_etf/bbi_dema_gate_smoke/bbi_dema_gate_summary.csv`

This is a lightweight close-to-close gate diagnostic, not the old full independent-account BBI-DEMA backtest.

| Code | Annual return | MDD | Buy-hold annual | Buy-hold MDD | Interpretation |
|---|---:|---:|---:|---:|---|
| `510300` | -1.00% | -42.66% | +4.85% | -46.31% | Not acceptable as a core timing replacement |
| `518880` | +8.73% | -24.89% | +10.60% | -24.89% | Does not improve gold enough to justify core use |
| `511260` | +2.52% | -5.00% | +3.78% | -4.62% | Does not improve bond sleeve enough |

Current interpretation:

- BBI-DEMA should not be used to replace SB1 core rules.
- Its only v1.0 role is as a possible risk gate for equity or industry ETF active sleeves.
- The next valid test is `industry_breadth active sleeve` with and without this gate, not BBI-DEMA as a standalone core strategy.
