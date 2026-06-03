from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from industry_breadth_etf_backtest import (
    BacktestConfig,
    nonholding_forward_returns,
    run_nonoverlap_trades,
    save_table_png,
    summarize_trades,
    trade_mdd,
    trade_sharpe,
)


CODE = "512480"
INDUSTRY = "电子"
HOLD_DAYS = 20
DEFAULT_CROSS_UP_DIR = Path("/home/jovyan/data/research_outputs/quant_etf/industry_breadth_etf_backtest_v1")
DEFAULT_FINAL_DIR = Path("/home/jovyan/data/research_outputs/quant_etf/industry_breadth_etf_backtest_v1_final")
DEFAULT_OUTPUT_DIR = Path("/home/jovyan/data/research_outputs/quant_etf/512480_stress")


def load_trades(path: Path) -> pd.DataFrame:
    data = pd.read_csv(path)
    for col in ["signal_date", "entry_date", "exit_date"]:
        if col in data.columns:
            data[col] = pd.to_datetime(data[col], errors="coerce")
    if "hold_ret" in data.columns:
        data["hold_ret"] = pd.to_numeric(data["hold_ret"], errors="coerce")
    return data.dropna(subset=["signal_date", "hold_ret"]).reset_index(drop=True)


def load_features(path: Path) -> pd.DataFrame:
    data = pd.read_csv(path)
    data["date"] = pd.to_datetime(data["date"], errors="coerce")
    for col in ["open", "close", "signal_count", "valid_count", "breadth"]:
        if col in data.columns:
            data[col] = pd.to_numeric(data[col], errors="coerce")
    return data.dropna(subset=["date", "close"]).sort_values("date").reset_index(drop=True)


def year_breakdown(trades: pd.DataFrame, variant: str) -> pd.DataFrame:
    if trades.empty:
        return pd.DataFrame(
            columns=[
                "variant",
                "year",
                "n_trades",
                "win_rate",
                "mean_ret",
                "median_ret",
                "MDD",
                "sharpe",
            ]
        )
    data = trades.copy()
    data["year"] = data["signal_date"].dt.year
    rows: list[dict[str, object]] = []
    for year, group in data.groupby("year", sort=True):
        returns = pd.to_numeric(group["hold_ret"], errors="coerce").dropna()
        rows.append(
            {
                "variant": variant,
                "year": int(year),
                "n_trades": int(len(returns)),
                "win_rate": float((returns > 0).mean()) if len(returns) else np.nan,
                "mean_ret": float(returns.mean()) if len(returns) else np.nan,
                "median_ret": float(returns.median()) if len(returns) else np.nan,
                "MDD": trade_mdd(returns),
                "sharpe": trade_sharpe(returns, HOLD_DAYS),
            }
        )
    return pd.DataFrame(rows)


def read_summary_row(path: Path, variant: str, threshold: int = 2) -> dict[str, object]:
    summary = pd.read_csv(path)
    row = summary[summary["code"].astype(str) == CODE].iloc[0].to_dict()
    return {
        "variant": variant,
        "threshold": threshold,
        "n_trades": row.get("n_trades"),
        "win_rate": row.get("win_rate"),
        "mean_ret": row.get("mean_ret"),
        "median_ret": row.get("median_ret"),
        "MDD": row.get("MDD"),
        "sharpe": row.get("sharpe"),
        "nonholding_20d": row.get("nonholding_20d"),
        "excess": row.get("excess"),
    }


def add_ma60_gate(features: pd.DataFrame) -> pd.DataFrame:
    data = features.copy()
    data["ma60"] = data["close"].rolling(60, min_periods=20).mean()
    data["above_ma60"] = data["close"] > data["ma60"]
    data["raw_signal_count"] = data["signal_count"]
    data.loc[~data["above_ma60"].fillna(False), "signal_count"] = 0
    return data


def run_gated_thresholds(features: pd.DataFrame, output_dir: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    rows: list[dict[str, object]] = []
    threshold2_trades = pd.DataFrame()
    for threshold in [1, 2, 3]:
        config = BacktestConfig(threshold=threshold, hold_days=HOLD_DAYS)
        trades = run_nonoverlap_trades(features, config)
        baseline = nonholding_forward_returns(features, trades, HOLD_DAYS)
        summary = summarize_trades(CODE, INDUSTRY, trades, baseline, HOLD_DAYS)
        rows.append(
            {
                "variant": "final_signal_ma60_gate",
                "threshold": threshold,
                "n_trades": summary["n_trades"],
                "win_rate": summary["win_rate"],
                "mean_ret": summary["mean_ret"],
                "median_ret": summary["median_ret"],
                "MDD": summary["MDD"],
                "sharpe": summary["sharpe"],
                "nonholding_20d": summary["nonholding_20d"],
                "excess": summary["excess"],
            }
        )
        if threshold == 2:
            threshold2_trades = trades

    threshold2_trades.to_csv(output_dir / "512480_ma60_gate_trades.csv", index=False, encoding="utf-8")
    features.to_csv(output_dir / "512480_ma60_gate_features.csv", index=False, encoding="utf-8")
    return pd.DataFrame(rows), threshold2_trades


def percent_table(data: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    show = data.copy()
    for col in columns:
        if col in show.columns:
            show[col] = show[col].map(lambda x: "" if pd.isna(x) else f"{float(x) * 100:.2f}%")
    if "sharpe" in show.columns:
        show["sharpe"] = show["sharpe"].map(lambda x: "" if pd.isna(x) else f"{float(x):.2f}")
    return show


def print_section(title: str, data: pd.DataFrame, percent_cols: list[str]) -> None:
    print("")
    print(title)
    print(percent_table(data, percent_cols).to_string(index=False))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Stress tests for 512480 industry breadth ETF signal.")
    parser.add_argument("--cross-up-dir", type=Path, default=DEFAULT_CROSS_UP_DIR)
    parser.add_argument("--final-dir", type=Path, default=DEFAULT_FINAL_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    cross_trades = load_trades(args.cross_up_dir / CODE / "trades.csv")
    final_trades = load_trades(args.final_dir / CODE / "trades.csv")
    features = load_features(args.final_dir / CODE / "features.csv")
    gated_features = add_ma60_gate(features)

    cross_year = year_breakdown(cross_trades, "cross_up")
    final_year = year_breakdown(final_trades, "final_signal")
    gated_summary, gated_trades = run_gated_thresholds(gated_features, args.output_dir)
    gated_year = year_breakdown(gated_trades, "final_signal_ma60_gate")

    stress_summary = pd.DataFrame(
        [
            read_summary_row(args.cross_up_dir / "summary.csv", "cross_up"),
            read_summary_row(args.final_dir / "summary.csv", "final_signal"),
            gated_summary[gated_summary["threshold"] == 2].iloc[0].to_dict(),
        ]
    )

    cross_year.to_csv(args.output_dir / "cross_up_year_breakdown.csv", index=False, encoding="utf-8")
    final_year.to_csv(args.output_dir / "final_signal_year_breakdown.csv", index=False, encoding="utf-8")
    gated_year.to_csv(args.output_dir / "ma60_gate_year_breakdown.csv", index=False, encoding="utf-8")
    stress_summary.to_csv(args.output_dir / "stress_summary.csv", index=False, encoding="utf-8")
    gated_summary.to_csv(args.output_dir / "ma60_gate_threshold_comparison.csv", index=False, encoding="utf-8")

    save_table_png(
        stress_summary,
        args.output_dir / "stress_summary_table.png",
        ["win_rate", "mean_ret", "median_ret", "MDD", "nonholding_20d", "excess"],
    )
    save_table_png(
        gated_summary,
        args.output_dir / "ma60_gate_threshold_comparison_table.png",
        ["win_rate", "mean_ret", "median_ret", "MDD", "nonholding_20d", "excess"],
    )

    pct_cols = ["win_rate", "mean_ret", "median_ret", "MDD", "nonholding_20d", "excess"]
    print(f"output_dir={args.output_dir}")
    print_section("stress_summary", stress_summary, pct_cols)
    print_section("cross_up_year_breakdown", cross_year, ["win_rate", "mean_ret", "median_ret", "MDD"])
    print_section("final_signal_year_breakdown", final_year, ["win_rate", "mean_ret", "median_ret", "MDD"])
    print_section("ma60_gate_threshold_comparison", gated_summary, pct_cols)
    print_section("ma60_gate_year_breakdown", gated_year, ["win_rate", "mean_ret", "median_ret", "MDD"])

    focus_years = [2022, 2024]
    focus = pd.concat([cross_year, final_year, gated_year], ignore_index=True)
    focus = focus[focus["year"].isin(focus_years)].sort_values(["year", "variant"])
    print_section("focus_2022_2024", focus, ["win_rate", "mean_ret", "median_ret", "MDD"])


if __name__ == "__main__":
    main()
