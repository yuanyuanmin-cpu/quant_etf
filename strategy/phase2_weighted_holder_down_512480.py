from __future__ import annotations

import argparse
import re
import sys
import time
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.paths import PROCESSED_DATA_DIR, RESEARCH_OUTPUT_DIR, SHAREHOLDER_DIR
from data_pipeline.fetch_shareholder import SHAREHOLDER_COLUMNS, fetch_shareholder_history
from data_pipeline.tdx_daily_to_parquet import normalize_code
from strategy.industry_breadth_etf_backtest import (
    BacktestConfig,
    nonholding_forward_returns,
    run_nonoverlap_trades,
    save_table_png,
    summarize_trades,
    trade_mdd,
    trade_sharpe,
)


CODE = "512480"
INDUSTRY = "\u7535\u5b50"
TOP_N = 20
SIGNAL_THRESHOLD = 2
HOLD_DAYS = 20
MIN_COVERAGE = 0.50
HOLDER_THRESHOLDS = [0.40, 0.50, 0.60]

COL_RANK = "\u5e8f\u53f7"
COL_CODE = "\u80a1\u7968\u4ee3\u7801"
COL_NAME = "\u80a1\u7968\u540d\u79f0"
COL_WEIGHT = "\u5360\u51c0\u503c\u6bd4\u4f8b"
COL_QUARTER = "\u5b63\u5ea6"

DEFAULT_FINAL_DIR = RESEARCH_OUTPUT_DIR / "industry_breadth_etf_backtest_v1_final"
DEFAULT_HOLDINGS_PATH = PROCESSED_DATA_DIR / "etf_holdings" / f"{CODE}_top{TOP_N}_holdings.csv"
DEFAULT_OUTPUT_DIR = RESEARCH_OUTPUT_DIR / "512480_weighted_holder_down_v1"


def parse_quarter_label(value: object) -> tuple[int, int]:
    text = str(value)
    match = re.search(r"(\d{4})\u5e74([1-4])\u5b63\u5ea6", text)
    if not match:
        raise ValueError(f"cannot parse quarter label: {text}")
    return int(match.group(1)), int(match.group(2))


def quarter_end(year: int, quarter: int) -> pd.Timestamp:
    month_day = {
        1: (3, 31),
        2: (6, 30),
        3: (9, 30),
        4: (12, 31),
    }[quarter]
    return pd.Timestamp(date(year, month_day[0], month_day[1]))


def conservative_available_date(year: int, quarter: int) -> pd.Timestamp:
    # Public fund holdings are not usable at quarter-end. These dates intentionally
    # lag regular disclosure deadlines to reduce look-ahead risk.
    if quarter == 1:
        return pd.Timestamp(date(year, 5, 1))
    if quarter == 2:
        return pd.Timestamp(date(year, 9, 1))
    if quarter == 3:
        return pd.Timestamp(date(year, 11, 1))
    return pd.Timestamp(date(year + 1, 4, 1))


def fetch_holdings(symbol: str, years: list[int], sleep_seconds: float) -> pd.DataFrame:
    import akshare as ak

    frames: list[pd.DataFrame] = []
    for year in years:
        try:
            raw = ak.fund_portfolio_hold_em(symbol=symbol, date=str(year))
        except Exception as exc:
            print(f"holdings fetch failed year={year}: {exc}")
            continue
        if raw is None or raw.empty:
            continue
        required = {COL_RANK, COL_CODE, COL_NAME, COL_WEIGHT, COL_QUARTER}
        if not required.issubset(set(raw.columns)):
            raise ValueError(f"unexpected holdings columns for {year}: {list(raw.columns)}")
        data = raw[[COL_RANK, COL_CODE, COL_NAME, COL_WEIGHT, COL_QUARTER]].copy()
        data["_source_order"] = range(len(data))
        data = data.rename(
            columns={
                COL_RANK: "rank",
                COL_CODE: "stock_code",
                COL_NAME: "stock_name",
                COL_WEIGHT: "weight",
                COL_QUARTER: "quarter_label",
            }
        )
        data["etf_code"] = symbol
        data["stock_code"] = data["stock_code"].astype(str).map(normalize_code)
        data["stock_name"] = data["stock_name"].astype(str).str.strip()
        data["rank"] = pd.to_numeric(data["rank"], errors="coerce")
        data["weight"] = pd.to_numeric(data["weight"], errors="coerce")
        parsed = data["quarter_label"].map(parse_quarter_label)
        data["report_year"] = parsed.map(lambda item: item[0])
        data["report_quarter"] = parsed.map(lambda item: item[1])
        data["report_date"] = [
            quarter_end(int(row.report_year), int(row.report_quarter)) for row in data.itertuples(index=False)
        ]
        data["available_date"] = [
            conservative_available_date(int(row.report_year), int(row.report_quarter))
            for row in data.itertuples(index=False)
        ]
        frames.append(data)
        if sleep_seconds > 0:
            time.sleep(sleep_seconds)

    if not frames:
        raise ValueError("no holdings fetched")
    holdings = pd.concat(frames, ignore_index=True)
    holdings = holdings.dropna(subset=["rank", "weight", "report_date", "available_date"])
    holdings = holdings.sort_values(["report_date", "_source_order", "stock_code"])
    holdings = holdings.drop_duplicates(["report_date", "stock_code"], keep="first")
    holdings = holdings.groupby("report_date", group_keys=False).head(TOP_N).copy()
    holdings["rank"] = holdings.groupby("report_date").cumcount() + 1
    holdings = holdings.drop(columns=["_source_order"])
    return holdings.reset_index(drop=True)


def load_or_fetch_holdings(path: Path, refresh: bool, years: list[int], sleep_seconds: float) -> pd.DataFrame:
    if path.exists() and not refresh:
        data = pd.read_csv(path)
    else:
        data = fetch_holdings(CODE, years, sleep_seconds)
        path.parent.mkdir(parents=True, exist_ok=True)
        data.to_csv(path, index=False, encoding="utf-8")

    for col in ["report_date", "available_date"]:
        data[col] = pd.to_datetime(data[col], errors="coerce")
    data["stock_code"] = data["stock_code"].astype(str).map(normalize_code)
    data["rank"] = pd.to_numeric(data["rank"], errors="coerce")
    data["weight"] = pd.to_numeric(data["weight"], errors="coerce")
    return data.dropna(subset=["report_date", "available_date", "rank", "weight"]).reset_index(drop=True)


def empty_shareholder(code: str) -> pd.DataFrame:
    data = pd.DataFrame(columns=SHAREHOLDER_COLUMNS)
    data["code"] = pd.Series(dtype="object")
    return data


def shareholder_path(code: str) -> Path:
    return SHAREHOLDER_DIR / f"holders_{normalize_code(code)}.csv"


def load_shareholder(code: str, refresh: bool, sleep_seconds: float) -> pd.DataFrame:
    path = shareholder_path(code)
    if path.exists() and not refresh:
        data = pd.read_csv(path)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            data = fetch_shareholder_history(code)
        except Exception as exc:
            print(f"shareholder fetch failed code={code}: {exc}")
            data = empty_shareholder(code)
        data.to_csv(path, index=False, encoding="utf-8")
        if sleep_seconds > 0:
            time.sleep(sleep_seconds)

    for col in ["report_date", "publish_date"]:
        if col in data.columns:
            data[col] = pd.to_datetime(data[col], errors="coerce")
    for col in ["holder_count", "prev_holder_count", "holder_change", "holder_change_pct"]:
        if col in data.columns:
            data[col] = pd.to_numeric(data[col], errors="coerce")
    if "holder_down" in data.columns:
        data["holder_down"] = parse_bool(data["holder_down"])
    else:
        data["holder_down"] = data["holder_count"] < data["prev_holder_count"]
    return data.dropna(subset=["publish_date"]).sort_values("publish_date").reset_index(drop=True)


def parse_bool(series: pd.Series) -> pd.Series:
    if series.dtype == bool:
        return series.fillna(False)
    values = series.fillna(False)
    if pd.api.types.is_numeric_dtype(values):
        return values.astype(float) != 0.0
    text = values.astype(str).str.strip().str.lower()
    return text.isin({"true", "1", "yes", "y", "t"})


def load_all_shareholders(codes: list[str], refresh: bool, sleep_seconds: float) -> dict[str, pd.DataFrame]:
    result: dict[str, pd.DataFrame] = {}
    for idx, code in enumerate(codes, start=1):
        print(f"shareholder {idx}/{len(codes)} code={code}")
        result[code] = load_shareholder(code, refresh=refresh, sleep_seconds=sleep_seconds)
    return result


def latest_holding_slice(holdings: pd.DataFrame, signal_date: pd.Timestamp) -> pd.DataFrame:
    usable = holdings[holdings["available_date"] <= signal_date]
    if usable.empty:
        return usable
    latest_date = usable["report_date"].max()
    return usable[usable["report_date"] == latest_date].sort_values("rank").head(TOP_N).copy()


def latest_shareholder_row(data: pd.DataFrame, signal_date: pd.Timestamp) -> pd.Series | None:
    if data.empty:
        return None
    usable = data[data["publish_date"] <= signal_date]
    if usable.empty:
        return None
    return usable.iloc[-1]


def holder_metrics_for_date(
    signal_date: pd.Timestamp,
    holdings: pd.DataFrame,
    shareholders: dict[str, pd.DataFrame],
) -> dict[str, object]:
    holding = latest_holding_slice(holdings, signal_date)
    if holding.empty:
        return {
            "holding_report_date": pd.NaT,
            "holding_available_date": pd.NaT,
            "holding_weight_sum": np.nan,
            "holder_valid_weight": 0.0,
            "holder_coverage": 0.0,
            "holder_n_valid": 0,
            "holder_n_down": 0,
            "weighted_holder_down": np.nan,
            "weighted_holder_change_pct": np.nan,
        }

    weight_sum = float(holding["weight"].sum())
    valid_weight = 0.0
    down_weight = 0.0
    pct_weighted_sum = 0.0
    n_valid = 0
    n_down = 0

    for row in holding.itertuples(index=False):
        code = normalize_code(row.stock_code)
        weight = float(row.weight)
        holder = latest_shareholder_row(shareholders.get(code, pd.DataFrame()), signal_date)
        if holder is None:
            continue
        holder_down = bool(holder.get("holder_down", False))
        holder_change_pct = holder.get("holder_change_pct", np.nan)
        valid_weight += weight
        down_weight += weight if holder_down else 0.0
        n_valid += 1
        n_down += int(holder_down)
        if not pd.isna(holder_change_pct):
            pct_weighted_sum += weight * float(holder_change_pct)

    return {
        "holding_report_date": holding["report_date"].iloc[0],
        "holding_available_date": holding["available_date"].iloc[0],
        "holding_weight_sum": weight_sum,
        "holder_valid_weight": valid_weight,
        "holder_coverage": valid_weight / weight_sum if weight_sum > 0 else np.nan,
        "holder_n_valid": n_valid,
        "holder_n_down": n_down,
        "weighted_holder_down": down_weight / valid_weight if valid_weight > 0 else np.nan,
        "weighted_holder_change_pct": pct_weighted_sum / valid_weight if valid_weight > 0 else np.nan,
    }


def load_final_features(path: Path) -> pd.DataFrame:
    data = pd.read_csv(path)
    data["date"] = pd.to_datetime(data["date"], errors="coerce")
    for col in ["open", "close", "signal_count", "valid_count", "breadth"]:
        data[col] = pd.to_numeric(data[col], errors="coerce")
    return data.dropna(subset=["date", "close"]).sort_values("date").reset_index(drop=True)


def add_holder_metrics(
    features: pd.DataFrame,
    holdings: pd.DataFrame,
    shareholders: dict[str, pd.DataFrame],
) -> pd.DataFrame:
    rows = [holder_metrics_for_date(pd.Timestamp(value), holdings, shareholders) for value in features["date"]]
    metrics = pd.DataFrame(rows)
    return pd.concat([features.reset_index(drop=True), metrics], axis=1)


def run_filtered(features: pd.DataFrame, holder_threshold: float | None, min_coverage: float) -> tuple[pd.DataFrame, dict[str, object]]:
    data = features.copy()
    if holder_threshold is not None:
        keep = (
            (data["signal_count"] >= SIGNAL_THRESHOLD)
            & (data["holder_coverage"] >= min_coverage)
            & (data["weighted_holder_down"] >= holder_threshold)
        )
        data.loc[~keep, "signal_count"] = 0
    config = BacktestConfig(threshold=SIGNAL_THRESHOLD, hold_days=HOLD_DAYS)
    trades = run_nonoverlap_trades(data, config)
    baseline = nonholding_forward_returns(data, trades, HOLD_DAYS)
    summary = summarize_trades(CODE, INDUSTRY, trades, baseline, HOLD_DAYS)
    if not trades.empty:
        signal_metrics = data[
            [
                "date",
                "holder_coverage",
                "weighted_holder_down",
                "weighted_holder_change_pct",
                "holding_report_date",
            ]
        ].rename(columns={"date": "signal_date"})
        trades = pd.merge(trades, signal_metrics, on="signal_date", how="left")
    summary["holder_threshold"] = "none" if holder_threshold is None else holder_threshold
    summary["min_coverage"] = np.nan if holder_threshold is None else min_coverage
    summary["avg_weighted_holder_down"] = (
        float(pd.to_numeric(trades["weighted_holder_down"], errors="coerce").mean()) if not trades.empty else np.nan
    )
    summary["avg_holder_coverage"] = (
        float(pd.to_numeric(trades["holder_coverage"], errors="coerce").mean()) if not trades.empty else np.nan
    )
    return trades, summary


def year_breakdown(trades: pd.DataFrame, variant: str) -> pd.DataFrame:
    if trades.empty:
        return pd.DataFrame(
            columns=["variant", "year", "n_trades", "win_rate", "mean_ret", "median_ret", "MDD", "sharpe"]
        )
    data = trades.copy()
    data["signal_date"] = pd.to_datetime(data["signal_date"], errors="coerce")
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


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Phase 2 prototype: 512480 weighted holder_down confirmation.")
    parser.add_argument("--final-dir", type=Path, default=DEFAULT_FINAL_DIR)
    parser.add_argument("--holdings-path", type=Path, default=DEFAULT_HOLDINGS_PATH)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--start-year", type=int, default=2019)
    parser.add_argument("--end-year", type=int, default=2026)
    parser.add_argument("--refresh-holdings", action="store_true")
    parser.add_argument("--refresh-shareholders", action="store_true")
    parser.add_argument("--sleep-seconds", type=float, default=0.35)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    years = list(range(args.start_year, args.end_year + 1))
    holdings = load_or_fetch_holdings(
        args.holdings_path,
        refresh=args.refresh_holdings,
        years=years,
        sleep_seconds=args.sleep_seconds,
    )
    codes = sorted(holdings["stock_code"].dropna().astype(str).map(normalize_code).unique().tolist())
    shareholders = load_all_shareholders(codes, refresh=args.refresh_shareholders, sleep_seconds=args.sleep_seconds)
    features = load_final_features(args.final_dir / CODE / "features.csv")
    features = add_holder_metrics(features, holdings, shareholders)
    features.to_csv(args.output_dir / "features_weighted_holder_down.csv", index=False, encoding="utf-8")

    rows: list[dict[str, object]] = []
    year_frames: list[pd.DataFrame] = []
    no_filter_trades, no_filter_summary = run_filtered(features, holder_threshold=None, min_coverage=MIN_COVERAGE)
    no_filter_trades.to_csv(args.output_dir / "trades_no_holder_filter.csv", index=False, encoding="utf-8")
    no_filter_summary["variant"] = "final_signal_no_holder_filter"
    rows.append(no_filter_summary)
    year_frames.append(year_breakdown(no_filter_trades, "final_signal_no_holder_filter"))

    for threshold in HOLDER_THRESHOLDS:
        trades, summary = run_filtered(features, holder_threshold=threshold, min_coverage=MIN_COVERAGE)
        tag = str(threshold).replace(".", "p")
        trades.to_csv(args.output_dir / f"trades_weighted_holder_down_ge_{tag}.csv", index=False, encoding="utf-8")
        summary["variant"] = f"weighted_holder_down_ge_{threshold:.2f}"
        rows.append(summary)
        year_frames.append(year_breakdown(trades, f"weighted_holder_down_ge_{threshold:.2f}"))

    summary_df = pd.DataFrame(rows)
    ordered_cols = [
        "variant",
        "holder_threshold",
        "min_coverage",
        "code",
        "industry",
        "n_trades",
        "win_rate",
        "mean_ret",
        "median_ret",
        "MDD",
        "sharpe",
        "nonholding_20d",
        "excess",
        "avg_weighted_holder_down",
        "avg_holder_coverage",
    ]
    summary_df = summary_df[ordered_cols]
    summary_df.to_csv(args.output_dir / "summary.csv", index=False, encoding="utf-8")
    save_table_png(
        summary_df,
        args.output_dir / "summary_table.png",
        [
            "win_rate",
            "mean_ret",
            "median_ret",
            "MDD",
            "nonholding_20d",
            "excess",
            "avg_weighted_holder_down",
            "avg_holder_coverage",
        ],
    )

    coverage = features[features["signal_count"] >= SIGNAL_THRESHOLD][
        ["date", "signal_count", "holder_coverage", "weighted_holder_down", "weighted_holder_change_pct"]
    ].copy()
    coverage.to_csv(args.output_dir / "signal_date_holder_metrics.csv", index=False, encoding="utf-8")
    year_df = pd.concat(year_frames, ignore_index=True)
    year_df.to_csv(args.output_dir / "year_breakdown.csv", index=False, encoding="utf-8")

    print(f"holdings={args.holdings_path} rows={len(holdings)} unique_codes={len(codes)}")
    print(f"output_dir={args.output_dir}")
    print(summary_df.to_string(index=False))
    print("")
    print(year_df.to_string(index=False))
    low_n = summary_df[summary_df["n_trades"] < 10]["variant"].astype(str).tolist()
    if low_n:
        print("WARNING n_trades < 10: " + ",".join(low_n))


if __name__ == "__main__":
    main()
