from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


DEFAULT_OUTPUT = PROJECT_ROOT / "config" / "a_share_trade_calendar.csv"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Update local A-share trading calendar from AkShare.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--min-end-date", default=None, help="Require calendar coverage through this date, e.g. 2026-12-31.")
    return parser.parse_args()


def fetch_calendar() -> pd.DataFrame:
    import akshare as ak

    data = ak.tool_trade_date_hist_sina().copy()
    if "trade_date" not in data.columns:
        data = data.rename(columns={data.columns[0]: "trade_date"})
    result = data[["trade_date"]].copy()
    result["trade_date"] = pd.to_datetime(result["trade_date"], errors="raise").dt.date.astype(str)
    result = result.drop_duplicates().sort_values("trade_date").reset_index(drop=True)
    if result.empty:
        raise ValueError("AkShare returned an empty A-share trade calendar")
    if result["trade_date"].duplicated().any():
        raise ValueError("A-share trade calendar contains duplicate dates after normalization")
    return result


def main() -> None:
    args = parse_args()
    calendar = fetch_calendar()
    min_end_date = pd.Timestamp(args.min_end_date).date().isoformat() if args.min_end_date else None
    if min_end_date and calendar["trade_date"].iloc[-1] < min_end_date:
        raise ValueError(
            f"calendar coverage ends at {calendar['trade_date'].iloc[-1]}, before required {min_end_date}"
        )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(calendar.to_csv(index=False), encoding="utf-8")
    print("=== A-share trade calendar updated ===")
    print(f"output={args.output}")
    print(f"rows={len(calendar)}")
    print(f"first_trade_date={calendar['trade_date'].iloc[0]}")
    print(f"last_trade_date={calendar['trade_date'].iloc[-1]}")


if __name__ == "__main__":
    main()
