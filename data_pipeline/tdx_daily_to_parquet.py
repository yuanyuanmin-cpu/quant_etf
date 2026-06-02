from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd


DEFAULT_TDX_ROOT = Path("/mnt/d/new_tdx/vipdoc")
DEFAULT_OUTPUT_DIR = Path("/home/jovyan/data/processed/tdx_daily")
RECORD_SIZE = 32
FUND_PREFIXES = ("51", "15", "16", "50", "18")

TDX_DAY_DTYPE = np.dtype(
    [
        ("date", "<u4"),
        ("open", "<u4"),
        ("high", "<u4"),
        ("low", "<u4"),
        ("close", "<u4"),
        ("amount", "<f4"),
        ("volume", "<u4"),
        ("reserved", "<u4"),
    ]
)


def normalize_code(code: str) -> str:
    value = code.strip()
    if not value:
        raise ValueError("empty code")
    return value[-6:].zfill(6)


def split_market_code(raw_code: str) -> tuple[str | None, str]:
    value = raw_code.strip().lower()
    if value.startswith(("sh", "sz")):
        return value[:2], normalize_code(value[2:])
    return None, normalize_code(value)


def get_price_divisor(code: str) -> float:
    if code[:2] in FUND_PREFIXES:
        return 1000.0
    return 100.0


def find_day_file(tdx_root: Path, code: str, market: str | None = None) -> tuple[str, Path]:
    markets = [market] if market else ["sh", "sz"]
    candidates = [(m, tdx_root / m / "lday" / f"{m}{code}.day") for m in markets]
    for m, path in candidates:
        if path.exists():
            return m, path
    raise FileNotFoundError(f"TDX .day file not found for {code}: {candidates}")


def read_tdx_day(day_file: Path, code: str) -> pd.DataFrame:
    size = day_file.stat().st_size
    if size < RECORD_SIZE:
        return pd.DataFrame()

    record_count = size // RECORD_SIZE
    records = np.fromfile(day_file, dtype=TDX_DAY_DTYPE, count=record_count)
    if records.size == 0:
        return pd.DataFrame()

    price_divisor = get_price_divisor(code)
    df = pd.DataFrame(
        {
            "date": pd.to_datetime(records["date"].astype(str), format="%Y%m%d", errors="coerce"),
            "open": records["open"].astype("float64") / price_divisor,
            "high": records["high"].astype("float64") / price_divisor,
            "low": records["low"].astype("float64") / price_divisor,
            "close": records["close"].astype("float64") / price_divisor,
            "volume": records["volume"].astype("int64"),
            "amount": records["amount"].astype("float64"),
        }
    )
    df = df.dropna(subset=["date"])
    df = df[(df["date"] >= "1990-01-01") & (df["date"] <= "2100-01-01")]
    df = df.sort_values("date").drop_duplicates(subset=["date"], keep="last")
    return df.reset_index(drop=True)


def export_codes(
    codes: list[str],
    tdx_root: Path = DEFAULT_TDX_ROOT,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    market: str | None = None,
) -> tuple[dict[str, int], int]:
    output_dir.mkdir(parents=True, exist_ok=True)
    counts = {"sh": 0, "sz": 0}
    skipped_empty = 0

    for raw_code in codes:
        code_market, code = split_market_code(raw_code)
        found_market, day_file = find_day_file(tdx_root, code, market or code_market)
        df = read_tdx_day(day_file, code)
        if df.empty:
            skipped_empty += 1
            continue

        output_file = output_dir / f"{found_market}_{code}.parquet"
        df.to_parquet(output_file, index=False)
        counts[found_market] += 1

    return counts, skipped_empty


def print_sample_validation(output_dir: Path) -> None:
    sample_path = output_dir / "sz_510300.parquet"
    if not sample_path.exists():
        sample_path = output_dir / "sh_510300.parquet"
    if not sample_path.exists():
        return

    df = pd.read_parquet(sample_path)
    print(f"\u793a\u4f8b\u9a8c\u8bc1\uff08{sample_path.name}\uff09\uff1a")
    print(f"  \u884c\u6570\uff1a{len(df)}")
    if df.empty:
        print("  date\u8303\u56f4\uff1a\u7a7a")
        print("  \u6700\u540e5\u884c\uff1a[]")
        return
    print(f"  date\u8303\u56f4\uff1a{df['date'].min().date()} ~ {df['date'].max().date()}")
    print("  \u6700\u540e5\u884c\uff1a")
    print(df.tail(5).to_string(index=False))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Export local TDX .day files to parquet.")
    parser.add_argument("--codes", required=True, help="Comma-separated codes, e.g. 510300,600000")
    parser.add_argument("--tdx-root", type=Path, default=DEFAULT_TDX_ROOT)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--market", choices=["sh", "sz"], help="Optional market hint for all codes.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    codes = [item.strip() for item in args.codes.split(",") if item.strip()]
    if not codes:
        raise SystemExit("no codes provided")

    counts, skipped_empty = export_codes(
        codes=codes,
        tdx_root=args.tdx_root,
        output_dir=args.output_dir,
        market=args.market,
    )
    print(
        f"\u5904\u7406\u5b8c\u6210\uff1ash {counts['sh']}\u53ea\uff0c"
        f"sz {counts['sz']}\u53ea\uff0c"
        f"\u8df3\u8fc7\u7a7a\u6587\u4ef6 {skipped_empty}\u4e2a"
    )
    print_sample_validation(args.output_dir)


if __name__ == "__main__":
    main()
