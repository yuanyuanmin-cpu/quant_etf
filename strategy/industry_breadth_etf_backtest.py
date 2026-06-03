from __future__ import annotations

import argparse
import math
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.paths import RESEARCH_OUTPUT_DIR, TDX_DAILY_DIR
from data_pipeline.tdx_daily_to_parquet import infer_market, normalize_code


ETF_INDUSTRY_MAP = {
    "512480": "电子",
    "512170": "医药生物",
    "512800": "银行",
}

DEFAULT_BREADTH_PATH = (
    RESEARCH_OUTPUT_DIR
    / "industry_breadth_prototype"
    / "cross_up"
    / "selected100_sw1_cross_up_breadth.csv"
)
DEFAULT_OUTPUT_DIR = RESEARCH_OUTPUT_DIR / "industry_breadth_etf_backtest_v1"
SIGNAL_THRESHOLD = 2
HOLD_DAYS = 20


@dataclass(frozen=True)
class BacktestConfig:
    threshold: int = SIGNAL_THRESHOLD
    hold_days: int = HOLD_DAYS


def resolve_price_file(price_dir: Path, code: str) -> Path:
    normalized = normalize_code(code)
    market = infer_market(normalized)
    candidates = [
        price_dir / f"{market}_{normalized}.parquet",
        price_dir / f"sh_{normalized}.parquet",
        price_dir / f"sz_{normalized}.parquet",
        price_dir / f"{normalized}.parquet",
    ]
    for path in candidates:
        if path.exists():
            return path
    raise FileNotFoundError(f"price parquet not found for {normalized}: {candidates}")


def load_price(path: Path, code: str) -> pd.DataFrame:
    data = pd.read_parquet(path)
    required = {"date", "open", "close"}
    if not required.issubset(set(data.columns)):
        raise ValueError(f"price file missing columns {required - set(data.columns)}: {path}")
    data = data.copy()
    data["date"] = pd.to_datetime(data["date"], errors="coerce")
    if "code" in data.columns:
        data["code"] = data["code"].astype(str).map(normalize_code)
    else:
        data["code"] = normalize_code(code)
    data = data[data["code"] == normalize_code(code)].copy()
    data["open"] = pd.to_numeric(data["open"], errors="coerce")
    data["close"] = pd.to_numeric(data["close"], errors="coerce")
    data["open"] = data["open"].fillna(data["close"])
    return data[["date", "code", "open", "close"]].dropna(subset=["date", "close"]).sort_values("date").reset_index(drop=True)


def load_breadth(path: Path) -> pd.DataFrame:
    data = pd.read_csv(path)
    required = {"date", "industry", "valid_count", "signal_count", "breadth"}
    if not required.issubset(set(data.columns)):
        raise ValueError(f"breadth file missing columns {required - set(data.columns)}: {path}")
    data = data.copy()
    data["date"] = pd.to_datetime(data["date"], errors="coerce")
    data["industry"] = data["industry"].astype(str).str.strip()
    data["signal_count"] = pd.to_numeric(data["signal_count"], errors="coerce").fillna(0)
    data["valid_count"] = pd.to_numeric(data["valid_count"], errors="coerce")
    data["breadth"] = pd.to_numeric(data["breadth"], errors="coerce")
    data = data.dropna(subset=["date", "industry"])
    return data.sort_values(["industry", "date"]).reset_index(drop=True)


def validate_industry_mapping(breadth: pd.DataFrame, etf_map: dict[str, str]) -> None:
    industries = sorted(breadth["industry"].dropna().astype(str).str.strip().unique().tolist())
    print("breadth industries:")
    print(", ".join(industries))
    missing = sorted(set(etf_map.values()) - set(industries))
    if missing:
        raise SystemExit(
            "ETF_INDUSTRY_MAP contains industries not present in breadth file: "
            + ", ".join(missing)
            + "\nActual industries: "
            + ", ".join(industries)
        )


def build_feature_frame(price: pd.DataFrame, breadth: pd.DataFrame, industry: str) -> pd.DataFrame:
    signal = breadth[breadth["industry"] == industry][["date", "industry", "valid_count", "signal_count", "breadth"]].copy()
    if signal.empty:
        raise ValueError(f"no breadth rows for industry: {industry}")
    data = pd.merge(price, signal, on="date", how="left")
    data["industry"] = data["industry"].fillna(industry)
    data["signal_count"] = data["signal_count"].fillna(0)
    data["valid_count"] = data["valid_count"].fillna(0)
    data["breadth"] = data["breadth"].fillna(0.0)
    return data.sort_values("date").reset_index(drop=True)


def execution_price(row: pd.Series) -> float:
    value = row.get("open", np.nan)
    if pd.isna(value) or float(value) <= 0:
        value = row.get("close", np.nan)
    return float(value)


def run_nonoverlap_trades(features: pd.DataFrame, config: BacktestConfig) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    n = len(features)
    i = 0
    while i < n:
        if float(features.loc[i, "signal_count"]) < config.threshold:
            i += 1
            continue

        entry_idx = i + 1
        exit_idx = entry_idx + config.hold_days
        if exit_idx >= n:
            break

        entry_price = execution_price(features.loc[entry_idx])
        exit_price = execution_price(features.loc[exit_idx])
        if entry_price <= 0 or exit_price <= 0:
            i += 1
            continue

        hold_ret = exit_price / entry_price - 1.0
        rows.append(
            {
                "code": features.loc[i, "code"],
                "signal_date": features.loc[i, "date"],
                "industry": features.loc[i, "industry"],
                "signal_count": int(features.loc[i, "signal_count"]),
                "entry_date": features.loc[entry_idx, "date"],
                "entry_price": entry_price,
                "exit_date": features.loc[exit_idx, "date"],
                "exit_price": exit_price,
                "hold_ret": hold_ret,
                "win": bool(hold_ret > 0),
            }
        )
        i = exit_idx

    return pd.DataFrame(
        rows,
        columns=[
            "code",
            "signal_date",
            "industry",
            "signal_count",
            "entry_date",
            "entry_price",
            "exit_date",
            "exit_price",
            "hold_ret",
            "win",
        ],
    )


def held_dates(features: pd.DataFrame, trades: pd.DataFrame) -> set[pd.Timestamp]:
    dates: set[pd.Timestamp] = set()
    if trades.empty:
        return dates
    for _, trade in trades.iterrows():
        entry = pd.Timestamp(trade["entry_date"])
        exit_ = pd.Timestamp(trade["exit_date"])
        subset = features[(features["date"] >= entry) & (features["date"] <= exit_)]["date"]
        dates.update(pd.Timestamp(value) for value in subset)
    return dates


def nonholding_forward_returns(features: pd.DataFrame, trades: pd.DataFrame, hold_days: int) -> pd.Series:
    blocked_dates = held_dates(features, trades)
    returns: list[float] = []
    for entry_idx in range(0, len(features) - hold_days):
        entry_date = pd.Timestamp(features.loc[entry_idx, "date"])
        if entry_date in blocked_dates:
            continue
        exit_idx = entry_idx + hold_days
        entry_price = execution_price(features.loc[entry_idx])
        exit_price = execution_price(features.loc[exit_idx])
        if entry_price > 0 and exit_price > 0:
            returns.append(exit_price / entry_price - 1.0)
    return pd.Series(returns, dtype="float64")


def trade_mdd(returns: pd.Series) -> float:
    clean = pd.to_numeric(returns, errors="coerce").dropna()
    if clean.empty:
        return np.nan
    trade_nav = (1.0 + clean).cumprod()
    return float((trade_nav / trade_nav.cummax() - 1.0).min())


def trade_sharpe(returns: pd.Series, hold_days: int) -> float:
    clean = pd.to_numeric(returns, errors="coerce").dropna()
    if len(clean) < 2:
        return np.nan
    std = float(clean.std(ddof=0))
    if std <= 0:
        return np.nan
    return float(clean.mean() / std * math.sqrt(252.0 / hold_days))


def summarize_trades(code: str, industry: str, trades: pd.DataFrame, baseline: pd.Series, hold_days: int) -> dict[str, object]:
    returns = pd.to_numeric(trades["hold_ret"], errors="coerce").dropna() if not trades.empty else pd.Series(dtype="float64")
    nonholding = float(baseline.mean()) if len(baseline) else np.nan
    mean_ret = float(returns.mean()) if len(returns) else np.nan
    return {
        "code": code,
        "industry": industry,
        "n_trades": int(len(returns)),
        "win_rate": float((returns > 0).mean()) if len(returns) else np.nan,
        "mean_ret": mean_ret,
        "median_ret": float(returns.median()) if len(returns) else np.nan,
        "MDD": trade_mdd(returns),
        "sharpe": trade_sharpe(returns, hold_days),
        "nonholding_20d": nonholding,
        "excess": float(mean_ret - nonholding) if not pd.isna(mean_ret) and not pd.isna(nonholding) else np.nan,
    }


def run_one(
    code: str,
    industry: str,
    breadth: pd.DataFrame,
    price_dir: Path,
    output_dir: Path,
    config: BacktestConfig,
) -> tuple[dict[str, object], pd.DataFrame, pd.DataFrame]:
    price = load_price(resolve_price_file(price_dir, code), code)
    features = build_feature_frame(price, breadth, industry)
    trades = run_nonoverlap_trades(features, config)
    baseline = nonholding_forward_returns(features, trades, config.hold_days)

    code_dir = output_dir / code
    code_dir.mkdir(parents=True, exist_ok=True)
    trades.to_csv(code_dir / "trades.csv", index=False, encoding="utf-8")
    features.to_csv(code_dir / "features.csv", index=False, encoding="utf-8")

    summary = summarize_trades(code, industry, trades, baseline, config.hold_days)
    comparison_rows: list[dict[str, object]] = []
    for threshold in [1, 2, 3]:
        threshold_config = BacktestConfig(threshold=threshold, hold_days=config.hold_days)
        t_trades = run_nonoverlap_trades(features, threshold_config)
        t_baseline = nonholding_forward_returns(features, t_trades, threshold_config.hold_days)
        t_summary = summarize_trades(code, industry, t_trades, t_baseline, threshold_config.hold_days)
        comparison_rows.append(
            {
                "code": code,
                "threshold": threshold,
                "n_trades": t_summary["n_trades"],
                "win_rate": t_summary["win_rate"],
                "mean_ret": t_summary["mean_ret"],
                "excess": t_summary["excess"],
            }
        )
    return summary, trades, pd.DataFrame(comparison_rows)


def save_table_png(data: pd.DataFrame, output: Path, percent_cols: list[str]) -> None:
    try:
        import matplotlib.pyplot as plt

        show = data.copy()
        display_names = {
            "电子": "Electronics",
            "医药生物": "Healthcare",
            "银行": "Banks",
        }
        for col in show.columns:
            if show[col].dtype == object:
                show[col] = show[col].map(lambda x: display_names.get(x, x))
        for col in percent_cols:
            if col in show.columns:
                show[col] = show[col].map(lambda x: "" if pd.isna(x) else f"{float(x) * 100:.2f}%")
        if "sharpe" in show.columns:
            show["sharpe"] = show["sharpe"].map(lambda x: "" if pd.isna(x) else f"{float(x):.2f}")
        fig_h = max(2.8, 0.42 * (len(show) + 1))
        fig, ax = plt.subplots(figsize=(12, fig_h))
        ax.axis("off")
        table = ax.table(cellText=show.values, colLabels=show.columns, cellLoc="center", loc="center")
        table.auto_set_font_size(False)
        table.set_fontsize(9)
        table.scale(1, 1.35)
        for (r, _c), cell in table.get_celld().items():
            if r == 0:
                cell.set_text_props(weight="bold", color="white")
                cell.set_facecolor("#2f4858")
            elif r % 2 == 0:
                cell.set_facecolor("#f5f7fa")
        fig.tight_layout()
        fig.savefig(output, dpi=180, bbox_inches="tight")
        plt.close(fig)
    except Exception as exc:
        print(f"table png skipped: {exc}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Backtest industry breadth signals on mapped industry ETFs.")
    parser.add_argument("--breadth", type=Path, default=DEFAULT_BREADTH_PATH)
    parser.add_argument("--price-dir", type=Path, default=TDX_DAILY_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--threshold", type=int, default=SIGNAL_THRESHOLD)
    parser.add_argument("--hold-days", type=int, default=HOLD_DAYS)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    breadth = load_breadth(args.breadth)
    validate_industry_mapping(breadth, ETF_INDUSTRY_MAP)
    args.output_dir.mkdir(parents=True, exist_ok=True)

    summaries: list[dict[str, object]] = []
    comparisons: list[pd.DataFrame] = []
    config = BacktestConfig(threshold=args.threshold, hold_days=args.hold_days)
    for code, industry in ETF_INDUSTRY_MAP.items():
        summary, _trades, comparison = run_one(code, industry, breadth, args.price_dir, args.output_dir, config)
        summaries.append(summary)
        comparisons.append(comparison)

    summary_df = pd.DataFrame(summaries)
    comparison_df = pd.concat(comparisons, ignore_index=True)
    summary_path = args.output_dir / "summary.csv"
    comparison_path = args.output_dir / "threshold_comparison.csv"
    summary_df.to_csv(summary_path, index=False, encoding="utf-8")
    comparison_df.to_csv(comparison_path, index=False, encoding="utf-8")
    save_table_png(
        summary_df,
        args.output_dir / "summary_table.png",
        ["win_rate", "mean_ret", "median_ret", "MDD", "nonholding_20d", "excess"],
    )
    save_table_png(
        comparison_df,
        args.output_dir / "threshold_comparison_table.png",
        ["win_rate", "mean_ret", "excess"],
    )

    print(f"summary={summary_path}")
    print(summary_df.to_string(index=False))
    print(f"threshold_comparison={comparison_path}")
    print(comparison_df.to_string(index=False))
    low_n = summary_df[summary_df["n_trades"] < 10]["code"].astype(str).tolist()
    if low_n:
        print(f"WARNING n_trades < 10: {','.join(low_n)}")


if __name__ == "__main__":
    main()
