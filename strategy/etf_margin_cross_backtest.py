from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backtest.metrics import nav_from_returns, performance_stats
from config.paths import ETF_MARGIN_DIR, RESEARCH_OUTPUT_DIR, TDX_DAILY_DIR
from data_pipeline.tdx_daily_to_parquet import infer_market, normalize_code
from strategy.margin_cross import rolling_zscore


ETF_LIST = [
    "510300",
    "510050",
    "159919",
    "510500",
    "512480",
    "512170",
    "512880",
    "512800",
]


@dataclass(frozen=True)
class BacktestConfig:
    window: int = 60
    hold_days: int = 20
    round_trip_cost_bps: float = 0.0


def parse_codes(codes: str | None) -> list[str]:
    if not codes:
        return ETF_LIST.copy()
    return sorted({normalize_code(item.strip()) for item in codes.split(",") if item.strip()})


def resolve_market_file(directory: Path, code: str) -> tuple[str, Path]:
    normalized = normalize_code(code)
    market = infer_market(normalized)
    candidates = [
        directory / f"{market}_{normalized}.parquet",
        directory / f"sh_{normalized}.parquet",
        directory / f"sz_{normalized}.parquet",
        directory / f"{normalized}.parquet",
    ]
    for path in candidates:
        if path.exists():
            if path.name.startswith("sh_"):
                return "sh", path
            if path.name.startswith("sz_"):
                return "sz", path
            return market, path
    raise FileNotFoundError(f"parquet not found for {normalized}: {candidates}")


def load_price(path: Path) -> pd.DataFrame:
    data = pd.read_parquet(path)
    data["date"] = pd.to_datetime(data["date"], errors="coerce")
    data["code"] = data["code"].astype(str).map(normalize_code)
    for col in ["open", "close"]:
        data[col] = pd.to_numeric(data[col], errors="coerce")
    data["open"] = data["open"].fillna(data["close"])
    keep = ["date", "code", "open", "close"]
    return data[keep].dropna(subset=["date", "code", "close"]).sort_values("date").reset_index(drop=True)


def load_margin(path: Path) -> pd.DataFrame:
    data = pd.read_parquet(path)
    data["date"] = pd.to_datetime(data["date"], errors="coerce")
    data["code"] = data["code"].astype(str).map(normalize_code)
    for col in ["rz_balance", "margin_diff"]:
        data[col] = pd.to_numeric(data[col], errors="coerce")
    keep = ["date", "code", "rz_balance", "margin_diff"]
    return data[keep].dropna(subset=["date", "code", "rz_balance"]).sort_values("date").reset_index(drop=True)


def build_features(price: pd.DataFrame, margin: pd.DataFrame, window: int) -> pd.DataFrame:
    data = pd.merge(price, margin, on=["date", "code"], how="inner")
    if data.empty:
        raise ValueError("no overlapping price and margin dates")
    data = data.sort_values("date").reset_index(drop=True)
    data["margin_diff"] = data["margin_diff"].fillna(data["rz_balance"].diff())
    data["price_z"] = rolling_zscore(data["close"], window=window)
    data["margin_diff_z"] = rolling_zscore(data["margin_diff"], window=window)
    data["spread_z"] = data["price_z"] - data["margin_diff_z"]
    data["cross_up"] = (data["spread_z"] > 0) & (data["spread_z"].shift(1) <= 0)
    return data


def execution_price(row: pd.Series) -> float:
    value = row.get("open", np.nan)
    if pd.isna(value) or float(value) <= 0:
        value = row.get("close", np.nan)
    return float(value)


def run_nonoverlap_trades(features: pd.DataFrame, config: BacktestConfig) -> tuple[pd.DataFrame, pd.DataFrame]:
    rows: list[dict[str, object]] = []
    daily_ret = pd.Series(0.0, index=pd.DatetimeIndex(features["date"]), dtype="float64")
    n = len(features)
    i = 0
    cost = float(config.round_trip_cost_bps) / 10000.0

    while i < n:
        if not bool(features.loc[i, "cross_up"]):
            i += 1
            continue

        entry_idx = i + 1
        exit_idx = entry_idx + int(config.hold_days)
        if exit_idx >= n:
            break

        entry_price = execution_price(features.loc[entry_idx])
        exit_price = execution_price(features.loc[exit_idx])
        if entry_price <= 0 or exit_price <= 0:
            i += 1
            continue

        gross_ret = exit_price / entry_price - 1.0
        net_ret = gross_ret - cost
        rows.append(
            {
                "code": features.loc[i, "code"],
                "signal_date": features.loc[i, "date"],
                "entry_date": features.loc[entry_idx, "date"],
                "entry_price": entry_price,
                "exit_date": features.loc[exit_idx, "date"],
                "exit_price": exit_price,
                "hold_ret": gross_ret,
                "net_ret": net_ret,
                "win": bool(net_ret > 0),
                "price_z": features.loc[i, "price_z"],
                "margin_diff_z": features.loc[i, "margin_diff_z"],
            }
        )

        daily_ret.iloc[entry_idx] = features.loc[entry_idx, "close"] / entry_price - 1.0 - cost / 2.0
        for j in range(entry_idx + 1, exit_idx):
            daily_ret.iloc[j] = features.loc[j, "close"] / features.loc[j - 1, "close"] - 1.0
        daily_ret.iloc[exit_idx] = exit_price / features.loc[exit_idx - 1, "close"] - 1.0 - cost / 2.0
        i = exit_idx

    trades = pd.DataFrame(rows)
    nav = pd.DataFrame(
        {
            "date": features["date"],
            "daily_ret": daily_ret.to_numpy(),
        }
    )
    nav["nav"] = nav_from_returns(nav["daily_ret"])
    return trades, nav


def all_nonholding_forward_returns(
    features: pd.DataFrame,
    trades: pd.DataFrame,
    hold_days: int,
) -> pd.Series:
    held_dates: set[pd.Timestamp] = set()
    for _, trade in trades.iterrows():
        entry = pd.Timestamp(trade["entry_date"])
        exit_ = pd.Timestamp(trade["exit_date"])
        held_dates.update(pd.Timestamp(day) for day in features[(features["date"] >= entry) & (features["date"] <= exit_)]["date"])

    returns: list[float] = []
    for entry_idx in range(0, len(features) - int(hold_days)):
        entry_date = pd.Timestamp(features.loc[entry_idx, "date"])
        if entry_date in held_dates:
            continue
        exit_idx = entry_idx + int(hold_days)
        entry_price = execution_price(features.loc[entry_idx])
        exit_price = execution_price(features.loc[exit_idx])
        if entry_price > 0 and exit_price > 0:
            returns.append(exit_price / entry_price - 1.0)
    return pd.Series(returns, dtype="float64")


def summarize_code(
    code: str,
    features: pd.DataFrame,
    trades: pd.DataFrame,
    nav: pd.DataFrame,
    config: BacktestConfig,
) -> dict[str, object]:
    trade_returns = pd.to_numeric(trades["net_ret"], errors="coerce").dropna() if not trades.empty else pd.Series(dtype="float64")
    baseline_returns = all_nonholding_forward_returns(features, trades, config.hold_days)
    stats = performance_stats(nav["daily_ret"])
    return {
        "code": code,
        "start_date": features["date"].min().date().isoformat(),
        "end_date": features["date"].max().date().isoformat(),
        "feature_rows": int(len(features)),
        "signal_count": int(features["cross_up"].sum()),
        "n_trades": int(len(trades)),
        "sample_warning": "LOW_N" if len(trades) < 10 else "",
        "win_rate": float((trade_returns > 0).mean()) if len(trade_returns) else np.nan,
        "mean_ret": float(trade_returns.mean()) if len(trade_returns) else np.nan,
        "median_ret": float(trade_returns.median()) if len(trade_returns) else np.nan,
        "mdd": float(stats.max_drawdown),
        "sharpe": float(stats.sharpe),
        "final_nav": float(nav["nav"].iloc[-1]) if not nav.empty else 1.0,
        "baseline_nonholding_mean_20d": float(baseline_returns.mean()) if len(baseline_returns) else np.nan,
        "signal_mean_20d": float(trade_returns.mean()) if len(trade_returns) else np.nan,
        "excess_vs_nonholding": (
            float(trade_returns.mean() - baseline_returns.mean()) if len(trade_returns) and len(baseline_returns) else np.nan
        ),
    }


def save_optional_plot(nav: pd.DataFrame, output: Path, title: str) -> None:
    try:
        import matplotlib.pyplot as plt

        fig, ax = plt.subplots(figsize=(9, 4))
        ax.plot(nav["date"], nav["nav"], linewidth=1.5)
        ax.set_title(title)
        ax.grid(True, alpha=0.25)
        fig.tight_layout()
        fig.savefig(output, dpi=150)
        plt.close(fig)
    except Exception as exc:
        print(f"plot skipped for {title}: {exc}")


def run_one_code(
    code: str,
    price_dir: Path,
    margin_dir: Path,
    output_dir: Path,
    config: BacktestConfig,
    save_plots: bool,
) -> dict[str, object]:
    market, price_path = resolve_market_file(price_dir, code)
    _, margin_path = resolve_market_file(margin_dir, code)
    features = build_features(load_price(price_path), load_margin(margin_path), window=config.window)
    trades, nav = run_nonoverlap_trades(features, config=config)

    code_dir = output_dir / code
    code_dir.mkdir(parents=True, exist_ok=True)
    features.to_csv(code_dir / "features.csv", index=False, encoding="utf-8")
    trades.to_csv(code_dir / "trades.csv", index=False, encoding="utf-8")
    nav.to_csv(code_dir / "nav.csv", index=False, encoding="utf-8")
    if save_plots:
        save_optional_plot(nav, code_dir / "nav.png", f"{code} ETF margin_cross")

    summary = summarize_code(code, features, trades, nav, config=config)
    summary["market"] = market
    summary["price_path"] = str(price_path)
    summary["margin_path"] = str(margin_path)
    return summary


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Non-overlap ETF margin-cross backtest.")
    parser.add_argument("--codes", help="Comma-separated ETF codes. Defaults to Phase-1 ETF list.")
    parser.add_argument("--price-dir", type=Path, default=TDX_DAILY_DIR)
    parser.add_argument("--margin-dir", type=Path, default=ETF_MARGIN_DIR)
    parser.add_argument("--output-dir", type=Path, default=RESEARCH_OUTPUT_DIR / "etf_margin_cross_v1")
    parser.add_argument("--window", type=int, default=60)
    parser.add_argument("--hold-days", type=int, default=20)
    parser.add_argument("--round-trip-cost-bps", type=float, default=0.0)
    parser.add_argument("--plots", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    config = BacktestConfig(
        window=args.window,
        hold_days=args.hold_days,
        round_trip_cost_bps=args.round_trip_cost_bps,
    )
    summaries: list[dict[str, object]] = []
    for code in parse_codes(args.codes):
        summaries.append(
            run_one_code(
                code=code,
                price_dir=args.price_dir,
                margin_dir=args.margin_dir,
                output_dir=args.output_dir,
                config=config,
                save_plots=args.plots,
            )
        )

    summary = pd.DataFrame(summaries)
    summary_path = args.output_dir / "summary.csv"
    summary.to_csv(summary_path, index=False, encoding="utf-8")
    meta = {
        "window": config.window,
        "hold_days": config.hold_days,
        "round_trip_cost_bps": config.round_trip_cost_bps,
        "summary_path": str(summary_path),
        "codes": parse_codes(args.codes),
    }
    (args.output_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"summary={summary_path}")
    print(summary.to_string(index=False))
    low_n = summary[summary["n_trades"] < 10]["code"].astype(str).tolist()
    if low_n:
        print(f"样本量警告：交易次数 < 10 的 ETF: {','.join(low_n)}")


if __name__ == "__main__":
    main()
