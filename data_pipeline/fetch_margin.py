from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.paths import MARGIN_DIR, TDX_DAILY_DIR
from data_pipeline.tdx_daily_to_parquet import infer_market, normalize_code


MARGIN_COLUMNS = [
    "date",
    "code",
    "name",
    "rz_balance",
    "rz_buy",
    "rz_repay",
    "rq_volume",
    "rq_sell_volume",
    "rq_repay_volume",
    "rq_balance",
    "rzrq_balance",
    "margin_diff",
    "source",
]


@dataclass(frozen=True)
class FetchResult:
    code: str
    market: str
    rows: int
    output: Path
    failed_output: Path | None


def _first_col(df: pd.DataFrame, aliases: Iterable[str]) -> str | None:
    columns = {str(col).strip(): col for col in df.columns}
    for alias in aliases:
        if alias in columns:
            return columns[alias]
    return None


def _empty_frame() -> pd.DataFrame:
    return pd.DataFrame(columns=MARGIN_COLUMNS)


def normalize_margin_frame(df: pd.DataFrame | None, code: str | None = None, market: str | None = None) -> pd.DataFrame:
    if df is None or df.empty:
        return _empty_frame()

    out = df.copy()
    aliases = {
        "date": ["date", "信用交易日期", "交易日期", "日期"],
        "code": ["code", "标的证券代码", "证券代码"],
        "name": ["name", "标的证券简称", "证券简称"],
        "rz_balance": ["rz_balance", "融资余额"],
        "rz_buy": ["rz_buy", "融资买入额", "融资买入金额"],
        "rz_repay": ["rz_repay", "融资偿还额", "融资偿还金额"],
        "rq_volume": ["rq_volume", "融券余量"],
        "rq_sell_volume": ["rq_sell_volume", "融券卖出量"],
        "rq_repay_volume": ["rq_repay_volume", "融券偿还量"],
        "rq_balance": ["rq_balance", "融券余额", "融券余量金额"],
        "rzrq_balance": ["rzrq_balance", "融资融券余额"],
    }

    normalized: dict[str, pd.Series | str | float] = {}
    for target, names in aliases.items():
        source = _first_col(out, names)
        if source is not None:
            normalized[target] = out[source]

    if "code" not in normalized:
        if code is None:
            raise ValueError(f"margin frame missing code column: {list(df.columns)}")
        normalized["code"] = normalize_code(code)
    if "name" not in normalized:
        normalized["name"] = ""
    if "date" not in normalized:
        raise ValueError(f"margin frame missing date column: {list(df.columns)}")

    result = pd.DataFrame(normalized)
    result["date"] = pd.to_datetime(result["date"], errors="coerce")
    result["code"] = result["code"].astype(str).map(normalize_code)
    if code is not None:
        result = result[result["code"] == normalize_code(code)].copy()

    numeric_cols = [
        "rz_balance",
        "rz_buy",
        "rz_repay",
        "rq_volume",
        "rq_sell_volume",
        "rq_repay_volume",
        "rq_balance",
        "rzrq_balance",
    ]
    for col in numeric_cols:
        if col not in result.columns:
            result[col] = pd.NA
        result[col] = pd.to_numeric(result[col], errors="coerce")

    result["margin_diff"] = result["rz_balance"] - result["rq_balance"]
    result["source"] = f"{market or 'unknown'}_exchange_akshare"
    result = result[MARGIN_COLUMNS]
    result = result.dropna(subset=["date", "code"])
    return result.sort_values(["date", "code"]).drop_duplicates(["date", "code"], keep="last").reset_index(drop=True)


def fetch_margin_one_day(code: str, date: str, market: str | None = None) -> pd.DataFrame:
    import akshare as ak

    normalized_code = normalize_code(code)
    market = market or infer_market(normalized_code)
    date_arg = pd.to_datetime(date).strftime("%Y%m%d")
    if market == "sh":
        raw = ak.stock_margin_detail_sse(date=date_arg)
    elif market == "sz":
        raw = ak.stock_margin_detail_szse(date=date_arg)
    else:
        raise ValueError(f"unsupported market: {market}")
    return normalize_margin_frame(raw, code=normalized_code, market=market)


def read_trading_dates_from_price(code: str, price_dir: Path = TDX_DAILY_DIR) -> list[str]:
    normalized_code = normalize_code(code)
    candidates = [
        price_dir / f"sh_{normalized_code}.parquet",
        price_dir / f"sz_{normalized_code}.parquet",
        price_dir / f"stock_{normalized_code}.parquet",
        price_dir / f"{normalized_code}.parquet",
    ]
    for path in candidates:
        if path.exists():
            df = pd.read_parquet(path, columns=["date"])
            dates = pd.to_datetime(df["date"], errors="coerce").dropna().sort_values()
            return dates.dt.strftime("%Y-%m-%d").tolist()
    raise FileNotFoundError(f"price parquet not found for {normalized_code}: {candidates}")


def fetch_margin_history(
    code: str,
    dates: Iterable[str],
    output: Path,
    market: str | None = None,
    sleep_seconds: float = 0.25,
    retries: int = 3,
    retry_sleep: float = 2.0,
    resume: bool = True,
    flush_every: int = 10,
) -> FetchResult:
    normalized_code = normalize_code(code)
    market = market or infer_market(normalized_code)
    output.parent.mkdir(parents=True, exist_ok=True)
    failed_output = output.with_suffix(".failed.csv")

    existing = pd.DataFrame()
    done_dates: set[str] = set()
    if resume and output.exists():
        existing = pd.read_csv(output)
        if not existing.empty and "date" in existing.columns:
            existing["date"] = pd.to_datetime(existing["date"], errors="coerce")
            done_dates = set(existing["date"].dropna().dt.strftime("%Y-%m-%d"))

    frames: list[pd.DataFrame] = []
    failed_rows: list[dict[str, str]] = []

    def write_checkpoint() -> None:
        pieces = [frame for frame in [existing, *frames] if frame is not None and not frame.empty]
        data = pd.concat(pieces, ignore_index=True) if pieces else _empty_frame()
        if not data.empty:
            data["date"] = pd.to_datetime(data["date"], errors="coerce")
            data["code"] = data["code"].astype(str).map(normalize_code)
            data = data.sort_values("date").drop_duplicates(["date", "code"], keep="last")
        data.to_csv(output, index=False, encoding="utf-8")
        if failed_rows:
            pd.DataFrame(failed_rows).to_csv(failed_output, index=False, encoding="utf-8")

    processed = 0
    for raw_date in dates:
        date = pd.to_datetime(raw_date).strftime("%Y-%m-%d")
        if date in done_dates:
            continue

        last_error: Exception | None = None
        daily = pd.DataFrame()
        for attempt in range(1, max(1, retries) + 1):
            try:
                daily = fetch_margin_one_day(normalized_code, date, market=market)
                last_error = None
                break
            except Exception as exc:  # network/API errors are expected during backfill
                last_error = exc
                if attempt < retries:
                    time.sleep(retry_sleep * attempt)

        if last_error is None:
            if not daily.empty:
                frames.append(daily)
        else:
            failed_rows.append({"date": date, "code": normalized_code, "error": str(last_error)})

        processed += 1
        if flush_every > 0 and processed % flush_every == 0:
            write_checkpoint()
        if sleep_seconds > 0:
            time.sleep(sleep_seconds)

    write_checkpoint()
    final = pd.read_csv(output) if output.exists() else _empty_frame()
    return FetchResult(normalized_code, market, int(len(final)), output, failed_output if failed_rows else None)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch A-share margin history into Windows data storage.")
    parser.add_argument("--code", required=True)
    parser.add_argument("--start")
    parser.add_argument("--end")
    parser.add_argument("--market", choices=["sh", "sz"])
    parser.add_argument("--price-dir", type=Path, default=TDX_DAILY_DIR)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--sleep", type=float, default=0.25)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--retry-sleep", type=float, default=2.0)
    parser.add_argument("--no-resume", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    code = normalize_code(args.code)
    dates = pd.Series(read_trading_dates_from_price(code, args.price_dir))
    if args.start:
        dates = dates[pd.to_datetime(dates) >= pd.to_datetime(args.start)]
    if args.end:
        dates = dates[pd.to_datetime(dates) <= pd.to_datetime(args.end)]
    output = args.output or (MARGIN_DIR / f"margin_{code}.csv")
    result = fetch_margin_history(
        code=code,
        dates=dates.tolist(),
        output=output,
        market=args.market,
        sleep_seconds=args.sleep,
        retries=args.retries,
        retry_sleep=args.retry_sleep,
        resume=not args.no_resume,
    )
    print(f"code={result.code} market={result.market} rows={result.rows} output={result.output}")
    if result.failed_output:
        print(f"failed_output={result.failed_output}")


if __name__ == "__main__":
    main()
