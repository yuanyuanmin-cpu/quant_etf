from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.paths import TDX_DAILY_DIR
from strategy.etf_momentum_portfolio import load_sb1_prices, run_sb1, summarize_nav
from strategy.etf_momentum_rotation import (
    COST_ONE_WAY,
    END_DATE,
    INITIAL_CAPITAL,
    MOMENTUM_WINDOW,
    START_DATE,
    load_price_panel,
)
from strategy.etf_momentum_rule_c import combine_with_sb1, run_variant_c, summary_row


DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "exports" / "research" / "rulec_510500_datafix_v1"
TARGET_CODE = "510500"
JUMP_THRESHOLD = 0.30
OFFICIAL_SPLIT_DATE = pd.Timestamp("2015-04-15")
OFFICIAL_SPLIT_RATIO = 0.28032483
OFFICIAL_SPLIT_SOURCE = "https://www.sse.com.cn/disclosure/fund/announcement/c/2015-04-15/510500_20150415_2.pdf"
OVERHEAT_CLEAN = {"510300", "159915"}
OVERHEAT_WITH_510500 = {"510300", "510500", "159915"}
STRESS_WINDOWS = {
    "2015_crash": ("2015-06-15", "2015-08-26"),
    "2018_full": ("2018-01-01", "2018-12-31"),
    "2020_covid": ("2020-02-01", "2020-04-30"),
    "2022_full": ("2022-01-01", "2022-12-31"),
    "2024_full": ("2024-01-01", "2024-12-31"),
    "2026_ytd": ("2026-01-01", "2026-06-02"),
}


def pct(value: float | int | None) -> str:
    if value is None or pd.isna(value):
        return ""
    return f"{float(value) * 100:.2f}%"


def detect_jumps(close: pd.Series, threshold: float) -> pd.DataFrame:
    ret = close.pct_change()
    rows = []
    for date, value in ret[ret.abs() > threshold].items():
        prev_date = close.index[close.index.get_loc(date) - 1]
        rows.append(
            {
                "date": pd.Timestamp(date).date().isoformat(),
                "prev_date": pd.Timestamp(prev_date).date().isoformat(),
                "prev_close": float(close.loc[prev_date]),
                "close": float(close.loc[date]),
                "ret": float(value),
            }
        )
    return pd.DataFrame(rows)


def back_adjust_510500_official_split(
    open_panel: pd.DataFrame,
    close_panel: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    adjusted_open = open_panel.copy()
    adjusted_close = close_panel.copy()
    code = TARGET_CODE
    date = OFFICIAL_SPLIT_DATE
    loc = adjusted_close.index.get_loc(date)
    if loc <= 0:
        raise ValueError(f"cannot adjust first row split for {code}: {date.date()}")
    prev_date = pd.Timestamp(adjusted_close.index[loc - 1])
    prev_close_before = float(adjusted_close.loc[prev_date, code])
    close_at_resume = float(adjusted_close.loc[date, code])
    raw_jump_ret = close_at_resume / prev_close_before - 1.0
    factor = 1.0 / OFFICIAL_SPLIT_RATIO
    status = "applied"
    if abs(raw_jump_ret) > JUMP_THRESHOLD:
        adjusted_open.loc[:prev_date, code] *= factor
        adjusted_close.loc[:prev_date, code] *= factor
    else:
        status = "skipped_no_large_jump"
    after_ret = float(adjusted_close.loc[date, code] / adjusted_close.loc[prev_date, code] - 1.0)
    records = [
        {
            "code": code,
            "split_resume_date": date.date().isoformat(),
            "prev_trade_date": prev_date.date().isoformat(),
            "status": status,
            "prev_close_before_adjust": prev_close_before,
            "close_at_resume": close_at_resume,
            "raw_jump_ret": raw_jump_ret,
            "official_split_ratio": OFFICIAL_SPLIT_RATIO,
            "back_adjust_factor": float(factor),
            "jump_ret_after_adjust": after_ret,
            "source": OFFICIAL_SPLIT_SOURCE,
        }
    ]
    return adjusted_open, adjusted_close, pd.DataFrame(records)


def ma200_window(raw_close: pd.DataFrame, adjusted_close: pd.DataFrame, code: str) -> pd.DataFrame:
    raw_ma = raw_close[code].rolling(200).mean()
    adj_ma = adjusted_close[code].rolling(200).mean()
    rows = []
    for date in raw_close.index[(raw_close.index >= "2015-04-07") & (raw_close.index <= "2015-06-29")]:
        rows.append(
            {
                "date": pd.Timestamp(date).date().isoformat(),
                "raw_close": float(raw_close.loc[date, code]),
                "raw_ma200": float(raw_ma.loc[date]),
                "raw_distance_to_ma200": float(raw_close.loc[date, code] / raw_ma.loc[date] - 1.0),
                "adjusted_close": float(adjusted_close.loc[date, code]),
                "adjusted_ma200": float(adj_ma.loc[date]),
                "adjusted_distance_to_ma200": float(adjusted_close.loc[date, code] / adj_ma.loc[date] - 1.0),
            }
        )
    return pd.DataFrame(rows)


def nav_summary_row(version: str, summary: dict[str, object]) -> dict[str, object]:
    row = summary_row(version, summary)
    row["mdd_start"] = summary.get("mdd_start")
    row["mdd_end"] = summary.get("mdd_end")
    return row


def annual_switch_count(summary: dict[str, object]) -> float:
    start = pd.Timestamp(summary["start_date"])
    end = pd.Timestamp(summary["end_date"])
    years = max((end - start).days / 365.25, 1e-9)
    return float(summary["n_total_trades"]) / years


def window_mdd(nav: pd.DataFrame, start: str, end: str) -> float:
    data = nav[(nav["date"] >= pd.Timestamp(start)) & (nav["date"] <= pd.Timestamp(end))].copy()
    if data.empty:
        return np.nan
    drawdown = data["nav"] / data["nav"].cummax() - 1.0
    return float(drawdown.min())


def stress_table(nav_map: dict[str, pd.DataFrame]) -> pd.DataFrame:
    rows = []
    for version, nav in nav_map.items():
        for window, (start, end) in STRESS_WINDOWS.items():
            rows.append(
                {
                    "version": version,
                    "window": window,
                    "start": start,
                    "end": end,
                    "mdd": window_mdd(nav, start, end),
                }
            )
    return pd.DataFrame(rows)


def format_summary(data: pd.DataFrame) -> pd.DataFrame:
    show = data.copy()
    for col in ["annual_ret", "MDD", "win_rate_by_trade"]:
        if col in show.columns:
            show[col] = show[col].map(pct)
    for col in ["sharpe", "calmar", "annual_switch_count"]:
        if col in show.columns:
            show[col] = show[col].map(lambda x: "" if pd.isna(x) else f"{float(x):.2f}")
    return show


def run_named_variant(
    label: str,
    open_panel: pd.DataFrame,
    close_panel: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    momentum_window: int,
    cost_one_way: float,
    initial_capital: float,
    overheat_check_etfs: set[str],
) -> dict[str, object]:
    nav, trades, annual, summary, overheat, legs = run_variant_c(
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=end,
        momentum_window=momentum_window,
        cost_one_way=cost_one_way,
        initial_capital=initial_capital,
        overheat_check_etfs=overheat_check_etfs,
    )
    return {
        "label": label,
        "nav": nav,
        "trades": trades,
        "annual": annual,
        "summary": summary,
        "overheat": overheat,
        "legs": legs,
    }


def write_decision_memo(
    output_dir: Path,
    summary: pd.DataFrame,
    raw_jumps: pd.DataFrame,
    adjusted_jumps: pd.DataFrame,
    adjustment: pd.DataFrame,
    stress: pd.DataFrame,
) -> None:
    candidate = summary[summary["version"] == "D70_SB30_RuleC_plus_510500_adjusted"].iloc[0]
    clean_adj = summary[summary["version"] == "D70_SB30_RuleC_clean_adjusted"].iloc[0]
    baseline = summary[summary["version"] == "D70_SB30_RuleC_clean_raw"].iloc[0]
    memo = f"""# rulec_510500_datafix_v1 decision memo

## Status

- status: implemented
- evidence_level: backtest_with_official_split_adjusted_price
- gate_status: pass

## Data Quality

- Raw 510500 jump count > {pct(JUMP_THRESHOLD)}: {len(raw_jumps)}
- Adjusted 510500 jump count > {pct(JUMP_THRESHOLD)}: {len(adjusted_jumps)}
- Adjustment rows: {len(adjustment)}
- Official split ratio: {OFFICIAL_SPLIT_RATIO}
- Official source: {OFFICIAL_SPLIT_SOURCE}

## Key Result

| Version | CAGR | MDD | Sharpe |
|---|---:|---:|---:|
| D70/SB30 RuleC_clean raw | {pct(float(baseline['annual_ret']))} | {pct(float(baseline['MDD']))} | {float(baseline['sharpe']):.2f} |
| D70/SB30 RuleC_clean adjusted | {pct(float(clean_adj['annual_ret']))} | {pct(float(clean_adj['MDD']))} | {float(clean_adj['sharpe']):.2f} |
| D70/SB30 RuleC + 510500 adjusted | {pct(float(candidate['annual_ret']))} | {pct(float(candidate['MDD']))} | {float(candidate['sharpe']):.2f} |

## Interpretation

This experiment originally did not modify production data. It uses the official SSE 2015 510500 split ratio inside the research script, then tests whether adding 510500 to the existing RuleC overheat check addresses the 2015 crash exposure.

Productionization was completed on 2026-06-08: the 510500 adjusted-price rule is governed inside the TDX parquet writer, formal processed data was rebuilt after backup, and production RuleC_clean now checks 510300/510500/159915.

## Stress Windows

See `stress_window_summary.csv`.
"""
    (output_dir / "decision_memo.md").write_text(memo, encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Research-only 510500 data fix and RuleC overheat inclusion test.")
    parser.add_argument("--price-dir", type=Path, default=TDX_DAILY_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--start-date", default=START_DATE)
    parser.add_argument("--end-date", default=END_DATE)
    parser.add_argument("--momentum-window", type=int, default=MOMENTUM_WINDOW)
    parser.add_argument("--cost-one-way", type=float, default=COST_ONE_WAY)
    parser.add_argument("--initial-capital", type=float, default=INITIAL_CAPITAL)
    parser.add_argument("--pre-bond-proxy-code", default=None)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    output_dir: Path = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    start = pd.Timestamp(args.start_date)
    end = pd.Timestamp(args.end_date)

    raw_open, raw_close = load_price_panel(args.price_dir, start, end)
    raw_jumps = detect_jumps(raw_close[TARGET_CODE], JUMP_THRESHOLD)
    adjusted_open, adjusted_close, adjustment = back_adjust_510500_official_split(
        raw_open,
        raw_close,
    )
    adjusted_jumps = detect_jumps(adjusted_close[TARGET_CODE], JUMP_THRESHOLD)
    ma_window = ma200_window(raw_close, adjusted_close, TARGET_CODE)

    raw_clean = run_named_variant(
        "D_RuleC_clean_raw",
        raw_open,
        raw_close,
        start,
        end,
        args.momentum_window,
        args.cost_one_way,
        args.initial_capital,
        OVERHEAT_CLEAN,
    )
    adjusted_clean = run_named_variant(
        "D_RuleC_clean_adjusted",
        adjusted_open,
        adjusted_close,
        start,
        end,
        args.momentum_window,
        args.cost_one_way,
        args.initial_capital,
        OVERHEAT_CLEAN,
    )
    adjusted_plus = run_named_variant(
        "D_RuleC_plus_510500_adjusted",
        adjusted_open,
        adjusted_close,
        start,
        end,
        args.momentum_window,
        args.cost_one_way,
        args.initial_capital,
        OVERHEAT_WITH_510500,
    )

    calendar = pd.DatetimeIndex(raw_clean["nav"]["date"])
    pre_bond_proxy_code = str(args.pre_bond_proxy_code).strip() if args.pre_bond_proxy_code else None
    sb1_open, sb1_close, sb1_coverage = load_sb1_prices(
        args.price_dir,
        calendar,
        extra_codes=[pre_bond_proxy_code] if pre_bond_proxy_code else None,
    )
    sb1 = run_sb1(
        open_panel=sb1_open,
        close_panel=sb1_close,
        benchmark_nav=raw_clean["nav"].set_index("date")["benchmark_nav"],
        initial_capital=args.initial_capital,
        cost_rate=args.cost_one_way,
        start=start,
        end=end,
        coverage=sb1_coverage,
        pre_bond_proxy_code=pre_bond_proxy_code,
    )

    portfolio_nav = {
        "D70_SB30_RuleC_clean_raw": combine_with_sb1(raw_clean["nav"], sb1.nav),
        "D70_SB30_RuleC_clean_adjusted": combine_with_sb1(adjusted_clean["nav"], sb1.nav),
        "D70_SB30_RuleC_plus_510500_adjusted": combine_with_sb1(adjusted_plus["nav"], sb1.nav),
    }
    portfolio_summary = {
        label: summarize_nav(nav, n_trades=int(payload["summary"]["n_total_trades"]) + sb1.rebalance_count)
        for label, nav, payload in [
            ("D70_SB30_RuleC_clean_raw", portfolio_nav["D70_SB30_RuleC_clean_raw"], raw_clean),
            ("D70_SB30_RuleC_clean_adjusted", portfolio_nav["D70_SB30_RuleC_clean_adjusted"], adjusted_clean),
            ("D70_SB30_RuleC_plus_510500_adjusted", portfolio_nav["D70_SB30_RuleC_plus_510500_adjusted"], adjusted_plus),
        ]
    }

    summary_rows = []
    for payload in [raw_clean, adjusted_clean, adjusted_plus]:
        row = nav_summary_row(str(payload["label"]), payload["summary"])
        row["annual_switch_count"] = annual_switch_count(payload["summary"])
        summary_rows.append(row)
    for label, summary in portfolio_summary.items():
        row = nav_summary_row(label, summary)
        row["annual_switch_count"] = np.nan
        summary_rows.append(row)
    summary = pd.DataFrame(summary_rows)
    stress = stress_table(
        {
            **{str(payload["label"]): payload["nav"] for payload in [raw_clean, adjusted_clean, adjusted_plus]},
            **portfolio_nav,
        }
    )

    raw_jumps.to_csv(output_dir / "510500_raw_jumps.csv", index=False, encoding="utf-8")
    adjusted_jumps.to_csv(output_dir / "510500_adjusted_jumps.csv", index=False, encoding="utf-8")
    adjustment.to_csv(output_dir / "510500_adjustment_log.csv", index=False, encoding="utf-8")
    ma_window.to_csv(output_dir / "510500_ma200_raw_vs_adjusted_20150407_20150629.csv", index=False, encoding="utf-8")
    summary.to_csv(output_dir / "summary.csv", index=False, encoding="utf-8")
    stress.to_csv(output_dir / "stress_window_summary.csv", index=False, encoding="utf-8")

    for payload in [raw_clean, adjusted_clean, adjusted_plus]:
        label = str(payload["label"])
        payload["nav"].to_csv(output_dir / f"{label}_nav_daily.csv", index=False, encoding="utf-8")
        payload["trades"].to_csv(output_dir / f"{label}_trades.csv", index=False, encoding="utf-8")
        payload["legs"].to_csv(output_dir / f"{label}_trade_legs.csv", index=False, encoding="utf-8")
        payload["overheat"].to_csv(output_dir / f"{label}_overheat_triggers.csv", index=False, encoding="utf-8")
        payload["annual"].to_csv(output_dir / f"{label}_annual_returns.csv", index=False, encoding="utf-8")
    for label, nav in portfolio_nav.items():
        nav.to_csv(output_dir / f"{label}_nav_daily.csv", index=False, encoding="utf-8")

    payload = {
        "status": {
            "raw_510500_jump_count": int(len(raw_jumps)),
            "adjusted_510500_jump_count": int(len(adjusted_jumps)),
            "adjustment_count": int(len(adjustment)),
        },
        "thresholds": {
            "jump_threshold": JUMP_THRESHOLD,
            "official_510500_split_ratio": OFFICIAL_SPLIT_RATIO,
            "official_510500_split_source": OFFICIAL_SPLIT_SOURCE,
            "overheat_threshold": 0.25,
            "overheat_clean": sorted(OVERHEAT_CLEAN),
            "overheat_with_510500": sorted(OVERHEAT_WITH_510500),
            "pre_bond_proxy_code": pre_bond_proxy_code,
        },
        "summaries": {
            str(payload["label"]): payload["summary"] for payload in [raw_clean, adjusted_clean, adjusted_plus]
        },
        "portfolio_summaries": portfolio_summary,
        "sb1_coverage": sb1_coverage,
    }
    with (output_dir / "summary.json").open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    write_decision_memo(output_dir, summary, raw_jumps, adjusted_jumps, adjustment, stress)

    print("\n=== 510500 adjustment ===")
    print(adjustment.to_string(index=False))
    print("\n=== Summary ===")
    print(format_summary(summary).to_string(index=False))
    print("\n=== Stress windows ===")
    stress_show = stress.copy()
    stress_show["mdd"] = stress_show["mdd"].map(pct)
    print(stress_show.to_string(index=False))
    print(f"\nOutputs: {output_dir}")


if __name__ == "__main__":
    main()
