from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.paths import RESEARCH_OUTPUT_DIR
from data_pipeline.tdx_daily_to_parquet import normalize_code


SIGNAL_COLUMNS = [
    "cross_up",
    "final_signal",
    "final_signal_down_3pct",
    "final_signal_down_5pct",
]


def load_price(path: str | Path) -> pd.DataFrame:
    df = pd.read_parquet(path)
    return normalize_price_frame(df)


def normalize_price_frame(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["date"] = pd.to_datetime(out["date"], errors="coerce")
    if "code" in out.columns:
        out["code"] = out["code"].astype(str).map(normalize_code)
    keep = [c for c in ["date", "code", "market", "open", "high", "low", "close", "amount", "volume"] if c in out]
    out = out[keep].dropna(subset=["date", "close"]).sort_values("date")
    return out.reset_index(drop=True)


def load_margin(path: str | Path) -> pd.DataFrame:
    df = pd.read_csv(path)
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    if "code" in df.columns:
        df["code"] = df["code"].astype(str).map(normalize_code)
    return df.dropna(subset=["date", "code", "rz_balance"]).sort_values("date").reset_index(drop=True)


def load_shareholders(path: str | Path) -> pd.DataFrame:
    df = pd.read_csv(path)
    for col in ["report_date", "publish_date"]:
        if col in df.columns:
            df[col] = pd.to_datetime(df[col], errors="coerce")
    if "code" in df.columns:
        df["code"] = df["code"].astype(str).map(normalize_code)
    return df.dropna(subset=["publish_date", "holder_count"]).sort_values("publish_date").reset_index(drop=True)


def rolling_zscore(series: pd.Series, window: int) -> pd.Series:
    min_periods = max(3, min(window, 20))
    mean = series.rolling(window=window, min_periods=min_periods).mean()
    std = series.rolling(window=window, min_periods=min_periods).std(ddof=0)
    return (series - mean) / std.replace(0, np.nan)


def attach_visible_holder_count(features: pd.DataFrame, holders: pd.DataFrame) -> pd.DataFrame:
    left = features.sort_values("date").copy()
    right = holders.copy()
    right["publish_date"] = pd.to_datetime(right["publish_date"], errors="coerce")
    right = right.dropna(subset=["publish_date", "holder_count"]).sort_values("publish_date")
    keep = [
        "publish_date",
        "report_date",
        "holder_count",
        "prev_holder_count",
        "holder_change",
        "holder_change_pct",
        "holder_down",
    ]
    right = right[[col for col in keep if col in right.columns]].copy()
    return pd.merge_asof(
        left,
        right,
        left_on="date",
        right_on="publish_date",
        direction="backward",
        allow_exact_matches=True,
    )


def build_feature_frame(
    price: pd.DataFrame,
    margin: pd.DataFrame,
    window: int = 60,
    holders: pd.DataFrame | None = None,
) -> pd.DataFrame:
    price_in = normalize_price_frame(price)
    margin_in = margin.copy()
    margin_in["date"] = pd.to_datetime(margin_in["date"], errors="coerce")
    margin_in["code"] = margin_in["code"].astype(str).map(normalize_code)
    if "code" not in price_in.columns:
        codes = margin_in["code"].dropna().unique()
        if len(codes) != 1:
            raise ValueError("price frame has no code and margin frame is not single-code")
        price_in["code"] = codes[0]

    df = pd.merge(price_in, margin_in, on=["date", "code"], how="inner", suffixes=("", "_margin"))
    if df.empty:
        raise ValueError("no overlapping dates between price and margin data")

    for col in ["rz_balance", "rq_volume", "rq_balance", "rzrq_balance", "margin_diff"]:
        if col not in df.columns:
            df[col] = pd.NA
        df[col] = pd.to_numeric(df[col], errors="coerce")

    missing_rq_balance = df["rq_balance"].isna()
    df.loc[missing_rq_balance, "rq_balance"] = df.loc[missing_rq_balance, "rq_volume"] * df.loc[
        missing_rq_balance, "close"
    ]
    df["rzrq_balance"] = df["rzrq_balance"].fillna(df["rz_balance"] + df["rq_balance"])
    df["margin_diff"] = df["margin_diff"].fillna(df["rz_balance"] - df["rq_balance"])

    df["price_z"] = rolling_zscore(df["close"], window=window)
    df["margin_diff_z"] = rolling_zscore(df["margin_diff"], window=window)
    df["spread_z"] = df["price_z"] - df["margin_diff_z"]
    df["cross_up"] = (df["spread_z"] > 0) & (df["spread_z"].shift(1) <= 0)

    if holders is not None and not holders.empty:
        df = attach_visible_holder_count(df, holders)
        df["final_signal"] = df["cross_up"] & df["holder_down"].fillna(False)
        df["final_signal_down_3pct"] = df["cross_up"] & (df["holder_change_pct"] <= -3.0)
        df["final_signal_down_5pct"] = df["cross_up"] & (df["holder_change_pct"] <= -5.0)
    else:
        df["final_signal"] = df["cross_up"]
        df["final_signal_down_3pct"] = False
        df["final_signal_down_5pct"] = False

    return df.sort_values("date").reset_index(drop=True)


def event_returns(
    features: pd.DataFrame,
    horizons: Sequence[int] = (5, 10, 20, 30),
    signal_col: str = "cross_up",
) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    signals = features[features[signal_col].fillna(False)].copy()
    for idx, row in signals.iterrows():
        item: dict[str, object] = {
            "date": row["date"],
            "code": row["code"],
            "signal": signal_col,
            "close": row["close"],
            "price_z": row["price_z"],
            "margin_diff_z": row["margin_diff_z"],
        }
        for optional_col in [
            "publish_date",
            "report_date",
            "holder_count",
            "prev_holder_count",
            "holder_change_pct",
            "holder_down",
        ]:
            if optional_col in row.index:
                item[optional_col] = row[optional_col]
        for horizon in horizons:
            next_idx = idx + int(horizon)
            item[f"ret_{horizon}d"] = (
                features.loc[next_idx, "close"] / row["close"] - 1.0 if next_idx < len(features) else np.nan
            )
        rows.append(item)
    return pd.DataFrame(rows)


def summarize_events(events: pd.DataFrame, horizons: Iterable[int] = (5, 10, 20, 30)) -> pd.DataFrame:
    rows: list[dict[str, float | int]] = []
    for horizon in horizons:
        col = f"ret_{horizon}d"
        if events.empty or col not in events.columns:
            rows.append({"horizon": horizon, "count": 0, "win_rate": np.nan, "mean_ret": np.nan, "median_ret": np.nan})
            continue
        returns = pd.to_numeric(events[col], errors="coerce").dropna()
        rows.append(
            {
                "horizon": horizon,
                "count": int(len(returns)),
                "win_rate": float((returns > 0).mean()) if len(returns) else np.nan,
                "mean_ret": float(returns.mean()) if len(returns) else np.nan,
                "median_ret": float(returns.median()) if len(returns) else np.nan,
            }
        )
    return pd.DataFrame(rows)


def run_event_study(
    price_path: Path,
    margin_path: Path,
    holders_path: Path | None,
    signal_col: str,
    window: int = 60,
    horizons: Sequence[int] = (5, 10, 20, 30),
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    price = load_price(price_path)
    margin = load_margin(margin_path)
    holders = load_shareholders(holders_path) if holders_path else None
    features = build_feature_frame(price=price, margin=margin, holders=holders, window=window)
    events = event_returns(features, horizons=horizons, signal_col=signal_col)
    summary = summarize_events(events, horizons=horizons)
    return features, events, summary


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build margin-cross features and event-study outputs.")
    parser.add_argument("--price", type=Path, required=True)
    parser.add_argument("--margin", type=Path, required=True)
    parser.add_argument("--holders", type=Path)
    parser.add_argument("--signal", choices=SIGNAL_COLUMNS, default="final_signal")
    parser.add_argument("--window", type=int, default=60)
    parser.add_argument("--out-dir", type=Path, default=RESEARCH_OUTPUT_DIR / "margin_cross_smoke")
    parser.add_argument("--prefix", default="")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    features, events, summary = run_event_study(
        price_path=args.price,
        margin_path=args.margin,
        holders_path=args.holders,
        signal_col=args.signal,
        window=args.window,
    )
    args.out_dir.mkdir(parents=True, exist_ok=True)
    code = str(features["code"].iloc[0]) if not features.empty else "unknown"
    prefix = args.prefix or f"{code}_{args.signal}"
    features_path = args.out_dir / f"{prefix}_features.csv"
    events_path = args.out_dir / f"{prefix}_events.csv"
    summary_path = args.out_dir / f"{prefix}_summary.csv"
    meta_path = args.out_dir / f"{prefix}_meta.json"
    features.to_csv(features_path, index=False, encoding="utf-8")
    events.to_csv(events_path, index=False, encoding="utf-8")
    summary.to_csv(summary_path, index=False, encoding="utf-8")
    meta = {
        "code": code,
        "signal": args.signal,
        "window": args.window,
        "features_rows": int(len(features)),
        "events_rows": int(len(events)),
        "features_path": str(features_path),
        "events_path": str(events_path),
        "summary_path": str(summary_path),
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(meta, ensure_ascii=False, indent=2))
    print(summary.to_string(index=False))


if __name__ == "__main__":
    main()
