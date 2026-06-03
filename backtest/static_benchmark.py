from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

try:
    from config.paths import TDX_DAILY_DIR
    from backtest.metrics import nav_from_returns, performance_stats
except ModuleNotFoundError:  # pragma: no cover - allows direct script execution from repo root
    TDX_DAILY_DIR = Path("/mnt/d/Quant/data/processed/tdx_daily")
    from metrics import nav_from_returns, performance_stats


SB1_WEIGHTS = {"510300": 0.40, "518880": 0.20, "511260": 0.40}


@dataclass(frozen=True)
class StaticReplayConfig:
    start_date: str
    end_date: str
    cost_bps: float = 2.3
    turnover_scale: float = 0.5


def resolve_price_file(parquet_dir: Path, code: str) -> Path:
    candidates = [
        parquet_dir / f"sh_{code}.parquet",
        parquet_dir / f"sz_{code}.parquet",
        parquet_dir / f"etf_{code}.parquet",
        parquet_dir / f"stock_{code}.parquet",
        parquet_dir / f"{code}.parquet",
    ]
    for path in candidates:
        if path.exists():
            return path
    raise FileNotFoundError(f"price parquet not found for {code}: {candidates}")


def load_price_series(path: Path, field: str = "close") -> pd.Series:
    df = pd.read_parquet(path)
    if "date" in df.columns:
        df["date"] = pd.to_datetime(df["date"], errors="coerce")
        df = df.set_index("date")
    else:
        df.index = pd.to_datetime(df.index, errors="coerce")
    df = df[~df.index.isna()].sort_index()
    df = df[~df.index.duplicated(keep="last")]
    column = next((c for c in df.columns if str(c).lower() == field.lower()), None)
    if column is None:
        raise ValueError(f"{field} column not found in {path}")
    series = pd.to_numeric(df[column], errors="coerce").dropna()
    if series.empty:
        raise ValueError(f"empty price series in {path}")
    return series


def load_price_matrix(parquet_dir: Path, weights: dict[str, float], field: str = "close") -> pd.DataFrame:
    series_by_code = {
        code: load_price_series(resolve_price_file(parquet_dir, code), field=field) for code in weights
    }
    prices = pd.concat(series_by_code, axis=1, join="inner").sort_index()
    prices.columns = list(series_by_code.keys())
    if prices.empty:
        raise ValueError("no overlapping price dates for benchmark universe")
    return prices


def quarter_rebalance_days(index: pd.DatetimeIndex) -> set[pd.Timestamp]:
    signal_days = pd.Series(index=index, data=index).groupby(index.to_period("Q")).last()
    signal_set = set(pd.Timestamp(value) for value in signal_days)
    days: set[pd.Timestamp] = set()
    ordered = list(index)
    for i, day in enumerate(ordered[:-1]):
        if day in signal_set:
            days.add(ordered[i + 1])
    return days


def normalize_weights(weights: dict[str, float]) -> dict[str, float]:
    total = float(sum(weights.values()))
    if total <= 0:
        raise ValueError("weight sum must be positive")
    return {code: float(weight) / total for code, weight in weights.items()}


def drift_weights(weights: dict[str, float], returns: pd.Series) -> tuple[dict[str, float], float]:
    pnl = float(sum(weights.get(code, 0.0) * float(returns.get(code, 0.0)) for code in weights))
    nav_factor = 1.0 + pnl
    if nav_factor <= 0:
        raise ValueError("portfolio nav collapsed below zero")
    drifted = {
        code: weights.get(code, 0.0) * (1.0 + float(returns.get(code, 0.0))) / nav_factor
        for code in weights
    }
    return drifted, pnl


def turnover(prev_weights: dict[str, float], next_weights: dict[str, float], scale: float = 0.5) -> float:
    codes = set(prev_weights) | set(next_weights)
    return float(sum(abs(next_weights.get(code, 0.0) - prev_weights.get(code, 0.0)) for code in codes) * scale)


def run_static_rebalance(
    prices: pd.DataFrame,
    target_weights: dict[str, float],
    config: StaticReplayConfig,
) -> pd.DataFrame:
    target = normalize_weights(target_weights)
    start = pd.Timestamp(config.start_date)
    end = pd.Timestamp(config.end_date)
    prices = prices[(prices.index >= start) & (prices.index <= end)].copy()
    if len(prices) < 2:
        raise ValueError("need at least two price rows in replay window")

    daily_returns = prices.pct_change().fillna(0.0)
    rebal_days = quarter_rebalance_days(prices.index)
    exec_weights = dict(target)
    nav = 1.0
    rows: list[dict[str, object]] = []

    for i, day in enumerate(prices.index):
        if i == 0:
            pnl_gross = 0.0
            cost = 0.0
            day_turnover = 0.0
        else:
            drifted, pnl_gross = drift_weights(exec_weights, daily_returns.loc[day])
            if day in rebal_days:
                day_turnover = turnover(drifted, target, scale=config.turnover_scale)
                cost = day_turnover * config.cost_bps / 10000.0
                exec_weights = dict(target)
            else:
                day_turnover = 0.0
                cost = 0.0
                exec_weights = drifted

        pnl_net = pnl_gross - cost
        nav *= 1.0 + pnl_net
        rows.append(
            {
                "date": day,
                "pnl_gross": pnl_gross,
                "pnl_cost": cost,
                "pnl_day": pnl_net,
                "nav": nav,
                "turnover": day_turnover,
                "is_rebalance_day": int(day in rebal_days),
                **{f"w_{code}": exec_weights.get(code, 0.0) for code in target},
            }
        )

    return pd.DataFrame(rows)


def summarize_path(path: pd.DataFrame) -> dict[str, object]:
    stats = performance_stats(path["pnl_day"])
    nav = nav_from_returns(path["pnl_day"])
    return {
        **stats.as_dict(),
        "final_nav": float(nav.iloc[-1]) if not nav.empty else 1.0,
        "rebalance_days": int(path["is_rebalance_day"].sum()),
        "total_turnover": float(path["turnover"].sum()),
        "total_cost": float(path["pnl_cost"].sum()),
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Replay SB1 static ETF benchmark.")
    parser.add_argument("--parquet-dir", type=Path, default=TDX_DAILY_DIR)
    parser.add_argument("--start-date", default="2022-01-01")
    parser.add_argument("--end-date", required=True)
    parser.add_argument("--cost-bps", type=float, default=2.3)
    parser.add_argument("--out-csv", type=Path)
    parser.add_argument("--out-summary-json", type=Path)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    prices = load_price_matrix(args.parquet_dir, SB1_WEIGHTS)
    path = run_static_rebalance(
        prices,
        SB1_WEIGHTS,
        StaticReplayConfig(
            start_date=args.start_date,
            end_date=args.end_date,
            cost_bps=args.cost_bps,
        ),
    )
    summary = summarize_path(path)

    if args.out_csv:
        args.out_csv.parent.mkdir(parents=True, exist_ok=True)
        path.to_csv(args.out_csv, index=False, encoding="utf-8")
    if args.out_summary_json:
        args.out_summary_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_summary_json.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
