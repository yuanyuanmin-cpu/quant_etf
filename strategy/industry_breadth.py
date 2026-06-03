from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.paths import RESEARCH_OUTPUT_DIR
from data_pipeline.tdx_daily_to_parquet import normalize_code


def load_metadata(path: Path, industry_col: str) -> pd.DataFrame:
    meta = pd.read_csv(path)
    if "code" not in meta.columns:
        raise ValueError("metadata must contain a code column")
    if industry_col not in meta.columns:
        raise ValueError(f"metadata missing industry column: {industry_col}")
    meta = meta[["code", industry_col]].copy()
    meta["code"] = meta["code"].astype(str).map(normalize_code)
    meta = meta.rename(columns={industry_col: "industry"})
    meta["industry"] = meta["industry"].astype(str).str.strip()
    meta = meta[meta["industry"] != ""]
    return meta.drop_duplicates("code", keep="last")


def load_feature_file(path: Path, signal_col: str) -> pd.DataFrame:
    df = pd.read_csv(path)
    if "code" not in df.columns or "date" not in df.columns:
        raise ValueError(f"feature file missing code/date columns: {path}")
    if signal_col not in df.columns:
        raise ValueError(f"feature file missing signal column {signal_col}: {path}")
    out = df[["date", "code", signal_col]].copy()
    out["date"] = pd.to_datetime(out["date"], errors="coerce")
    out["code"] = out["code"].astype(str).map(normalize_code)
    out[signal_col] = parse_bool_series(out[signal_col])
    return out.dropna(subset=["date", "code"]).rename(columns={signal_col: "signal"})


def parse_bool_series(series: pd.Series) -> pd.Series:
    if series.dtype == bool:
        return series.fillna(False)
    values = series.fillna(False)
    if pd.api.types.is_numeric_dtype(values):
        return values.astype(float) != 0.0
    text = values.astype(str).str.strip().str.lower()
    return text.isin({"true", "1", "yes", "y", "t"})


def load_batch_features(batch_dir: Path, signal_col: str) -> pd.DataFrame:
    frames: list[pd.DataFrame] = []
    for path in sorted(batch_dir.glob("*/features.csv")):
        frames.append(load_feature_file(path, signal_col=signal_col))
    if not frames:
        raise ValueError(f"no features.csv files found under {batch_dir}")
    return pd.concat(frames, ignore_index=True)


def compute_industry_breadth(
    features: pd.DataFrame,
    metadata: pd.DataFrame,
    min_valid_count: int = 3,
) -> pd.DataFrame:
    merged = pd.merge(features, metadata, on="code", how="inner")
    if merged.empty:
        raise ValueError("no feature rows overlap with metadata codes")
    grouped = merged.groupby(["date", "industry"], as_index=False).agg(
        valid_count=("code", "nunique"),
        signal_count=("signal", "sum"),
    )
    grouped["breadth"] = grouped["signal_count"] / grouped["valid_count"]
    grouped = grouped[grouped["valid_count"] >= int(min_valid_count)].copy()
    return grouped.sort_values(["date", "industry"]).reset_index(drop=True)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Aggregate stock-level margin signals into industry breadth.")
    parser.add_argument("--batch-dir", type=Path, default=RESEARCH_OUTPUT_DIR / "margin_cross_batch")
    parser.add_argument("--metadata", type=Path, required=True, help="CSV with code and industry column.")
    parser.add_argument("--industry-col", default="industry")
    parser.add_argument("--signal", default="final_signal")
    parser.add_argument("--min-valid-count", type=int, default=3)
    parser.add_argument("--output", type=Path)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    metadata = load_metadata(args.metadata, args.industry_col)
    features = load_batch_features(args.batch_dir, args.signal)
    breadth = compute_industry_breadth(features, metadata, min_valid_count=args.min_valid_count)
    output = args.output or (args.batch_dir / f"industry_breadth_{args.signal}.csv")
    output.parent.mkdir(parents=True, exist_ok=True)
    breadth.to_csv(output, index=False, encoding="utf-8")
    print(f"rows={len(breadth)} output={output}")
    if not breadth.empty:
        print(breadth.tail(10).to_string(index=False))


if __name__ == "__main__":
    main()
