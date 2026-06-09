from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

try:
    from config.paths import DEFAULT_TDX_ROOT, TDX_DAILY_DIR
except ModuleNotFoundError:  # pragma: no cover - supports direct script reuse
    DEFAULT_TDX_ROOT = Path("/mnt/d/new_tdx/vipdoc")
    TDX_DAILY_DIR = Path("/mnt/d/Quant/data/processed/tdx_daily")

from data_pipeline.price_adjustments import adjustment_log_columns, apply_price_adjustments

DEFAULT_OUTPUT_DIR = TDX_DAILY_DIR
RECORD_SIZE = 32

MARKET_HINTS = {
    "600": "sh",
    "601": "sh",
    "603": "sh",
    "605": "sh",
    "688": "sh",
    "000": "sz",
    "001": "sz",
    "002": "sz",
    "003": "sz",
    "300": "sz",
    "301": "sz",
}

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
    value = str(code).strip()
    if not value:
        raise ValueError("empty code")
    match = re.search(r"(\d{6})", value)
    if match:
        return match.group(1)
    digits = re.sub(r"\D", "", value)
    if not digits:
        raise ValueError(f"invalid code: {code}")
    return digits[-6:].zfill(6)


def split_market_code(raw_code: str) -> tuple[str | None, str]:
    value = str(raw_code).strip().lower()
    if value.startswith(("sh", "sz")):
        return value[:2], normalize_code(value[2:])
    return None, normalize_code(value)


def infer_market(code: str) -> str:
    normalized = normalize_code(code)
    for prefix, market in MARKET_HINTS.items():
        if normalized.startswith(prefix):
            return market
    if normalized.startswith(("5", "6", "9")):
        return "sh"
    return "sz"


def get_price_divisor(code: str, explicit: float | None = None) -> float:
    if explicit is not None:
        return float(explicit)

    normalized = normalize_code(code)
    if normalized.startswith(("000", "399")):
        return 100.0
    if normalized.startswith(("5", "1")):
        return 1000.0
    return 100.0


def find_day_file(tdx_root: Path, code: str, market: str | None = None) -> tuple[str, Path]:
    preferred = market or infer_market(code)
    markets = [preferred] + [m for m in ("sh", "sz") if m != preferred]
    candidates = [(m, tdx_root / m / "lday" / f"{m}{code}.day") for m in markets]
    for found_market, path in candidates:
        if path.exists():
            return found_market, path
    raise FileNotFoundError(f"TDX .day file not found for {code}: {candidates}")


def read_tdx_day(day_file: Path, code: str, price_divisor: float | None = None) -> pd.DataFrame:
    size = day_file.stat().st_size
    if size < RECORD_SIZE:
        return pd.DataFrame()

    record_count = size // RECORD_SIZE
    records = np.fromfile(day_file, dtype=TDX_DAY_DTYPE, count=record_count)
    if records.size == 0:
        return pd.DataFrame()

    divisor = get_price_divisor(code, explicit=price_divisor)
    df = pd.DataFrame(
        {
            "date": pd.to_datetime(records["date"].astype(str), format="%Y%m%d", errors="coerce"),
            "open": records["open"].astype("float64") / divisor,
            "high": records["high"].astype("float64") / divisor,
            "low": records["low"].astype("float64") / divisor,
            "close": records["close"].astype("float64") / divisor,
            "volume": records["volume"].astype("int64"),
            "amount": records["amount"].astype("float64"),
        }
    )
    df = df.dropna(subset=["date", "open", "high", "low", "close"])
    df = df[(df["date"] >= "1990-01-01") & (df["date"] <= "2100-01-01")]
    df = df.sort_values("date").drop_duplicates(subset=["date"], keep="last")
    return df.reset_index(drop=True)


def output_name(market: str, code: str, filename_style: str) -> str:
    if filename_style == "market_code":
        return f"{market}_{code}.parquet"
    if filename_style == "etf_code":
        return f"etf_{code}.parquet"
    if filename_style == "stock_code":
        return f"stock_{code}.parquet"
    if filename_style == "code":
        return f"{code}.parquet"
    raise ValueError(f"unsupported filename style: {filename_style}")


def export_codes(
    codes: Iterable[str],
    tdx_root: Path = DEFAULT_TDX_ROOT,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    market: str | None = None,
    filename_style: str = "market_code",
    price_divisor: float | None = None,
) -> pd.DataFrame:
    output_dir.mkdir(parents=True, exist_ok=True)
    summaries: list[dict[str, object]] = []
    adjustment_logs: list[pd.DataFrame] = []

    for raw_code in codes:
        code_market, code = split_market_code(raw_code)
        found_market, day_file = find_day_file(tdx_root, code, market or code_market)
        df = read_tdx_day(day_file, code, price_divisor=price_divisor)
        if df.empty:
            summaries.append(
                {
                    "market": found_market,
                    "code": code,
                    "rows": 0,
                    "start": "",
                    "end": "",
                    "last_close": np.nan,
                    "price_divisor": get_price_divisor(code, explicit=price_divisor),
                    "price_adjustment_count": 0,
                    "price_adjustment_status": "",
                    "source": str(day_file),
                    "output": "",
                    "status": "empty",
                }
            )
            continue

        df, adjustment_log = apply_price_adjustments(df, code)
        if not adjustment_log.empty:
            adjustment_logs.append(adjustment_log)
        applied_adjustments = int((adjustment_log["status"] == "applied").sum()) if not adjustment_log.empty else 0
        adjustment_status = ";".join(adjustment_log["status"].astype(str).tolist()) if not adjustment_log.empty else ""

        df.insert(0, "market", found_market)
        df.insert(1, "code", code)
        output_file = output_dir / output_name(found_market, code, filename_style)
        df.to_parquet(output_file, index=False)
        summaries.append(
            {
                "market": found_market,
                "code": code,
                "rows": int(len(df)),
                "start": df["date"].min().date().isoformat(),
                "end": df["date"].max().date().isoformat(),
                "last_close": float(df["close"].iloc[-1]),
                "price_divisor": get_price_divisor(code, explicit=price_divisor),
                "price_adjustment_count": applied_adjustments,
                "price_adjustment_status": adjustment_status,
                "source": str(day_file),
                "output": str(output_file),
                "status": "ok",
            }
        )

    summary = pd.DataFrame(summaries)
    summary.to_csv(output_dir / "tdx_export_summary.csv", index=False, encoding="utf-8")
    if adjustment_logs:
        adjustments = pd.concat(adjustment_logs, ignore_index=True)
    else:
        adjustments = pd.DataFrame(columns=adjustment_log_columns())
    adjustments.to_csv(output_dir / "tdx_price_adjustments.csv", index=False, encoding="utf-8")
    return summary


def parse_codes(args: argparse.Namespace) -> list[str]:
    codes: list[str] = []
    if args.codes:
        codes.extend(item.strip() for item in args.codes.split(",") if item.strip())
    if args.codes_file:
        codes.extend(
            line.strip()
            for line in args.codes_file.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        )
    if not codes:
        raise SystemExit("no codes provided")
    return codes


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Export local TDX .day files to parquet.")
    parser.add_argument("--codes", help="Comma-separated codes, e.g. 510300,518880,511260")
    parser.add_argument("--codes-file", type=Path, help="Text file with one code per line.")
    parser.add_argument("--tdx-root", type=Path, default=DEFAULT_TDX_ROOT)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--market", choices=["sh", "sz"], help="Optional market hint for all codes.")
    parser.add_argument(
        "--filename-style",
        choices=["market_code", "etf_code", "stock_code", "code"],
        default="market_code",
        help="Output filename convention.",
    )
    parser.add_argument("--price-divisor", type=float, help="Override inferred TDX price divisor.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    summary = export_codes(
        codes=parse_codes(args),
        tdx_root=args.tdx_root,
        output_dir=args.output_dir,
        market=args.market,
        filename_style=args.filename_style,
        price_divisor=args.price_divisor,
    )
    ok = int((summary["status"] == "ok").sum()) if not summary.empty else 0
    empty = int((summary["status"] == "empty").sum()) if not summary.empty else 0
    print(f"processed: ok={ok}, empty={empty}, output_dir={args.output_dir}")
    if ok:
        print(summary[summary["status"] == "ok"].tail(5).to_string(index=False))


if __name__ == "__main__":
    main()
