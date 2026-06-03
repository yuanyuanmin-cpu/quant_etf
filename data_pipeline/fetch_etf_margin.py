from __future__ import annotations

import argparse
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Iterable

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.paths import CACHE_DIR, ETF_MARGIN_DIR, TDX_DAILY_DIR
from data_pipeline.tdx_daily_to_parquet import infer_market, normalize_code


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

OUTPUT_COLUMNS = ["date", "code", "rz_balance", "margin_diff"]
DETAIL_COLUMNS = [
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
    "market",
]


@dataclass(frozen=True)
class EtfMarginResult:
    code: str
    market: str
    rows: int
    output: Path
    status: str


def parse_codes(codes: str | None) -> list[str]:
    if not codes:
        return ETF_LIST.copy()
    return sorted({normalize_code(item.strip()) for item in codes.split(",") if item.strip()})


def first_col(df: pd.DataFrame, aliases: Iterable[str]) -> str | None:
    columns = {str(col).strip(): col for col in df.columns}
    for alias in aliases:
        if alias in columns:
            return columns[alias]
    return None


def normalize_detail_frame(raw: pd.DataFrame | None, market: str, query_date: str) -> pd.DataFrame:
    if raw is None or raw.empty:
        return pd.DataFrame(columns=DETAIL_COLUMNS)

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
    normalized: dict[str, object] = {}
    for target, names in aliases.items():
        source = first_col(raw, names)
        if source is not None:
            normalized[target] = raw[source]

    if "date" not in normalized:
        normalized["date"] = query_date
    if "code" not in normalized:
        raise ValueError(f"margin detail missing code column: {list(raw.columns)}")
    if "name" not in normalized:
        normalized["name"] = ""

    out = pd.DataFrame(normalized)
    out["date"] = pd.to_datetime(out["date"], errors="coerce")
    out["code"] = out["code"].astype(str).map(normalize_code)
    out["market"] = market
    for col in [
        "rz_balance",
        "rz_buy",
        "rz_repay",
        "rq_volume",
        "rq_sell_volume",
        "rq_repay_volume",
        "rq_balance",
        "rzrq_balance",
    ]:
        if col not in out.columns:
            out[col] = pd.NA
        out[col] = pd.to_numeric(out[col], errors="coerce")
    return out[DETAIL_COLUMNS].dropna(subset=["date", "code"]).reset_index(drop=True)


def fetch_market_detail(market: str, yyyymmdd: str) -> pd.DataFrame:
    import akshare as ak

    if market == "sh":
        raw = ak.stock_margin_detail_sse(date=yyyymmdd)
    elif market == "sz":
        raw = ak.stock_margin_detail_szse(date=yyyymmdd)
    else:
        raise ValueError(f"unsupported market: {market}")
    return normalize_detail_frame(raw, market=market, query_date=yyyymmdd)


def load_or_fetch_market_detail(
    market: str,
    yyyymmdd: str,
    cache_dir: Path,
    retries: int,
    retry_sleep: float,
    refresh: bool = False,
) -> pd.DataFrame:
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_path = cache_dir / f"{market}_{yyyymmdd}.parquet"
    if cache_path.exists() and not refresh:
        return pd.read_parquet(cache_path)

    last_error: Exception | None = None
    for attempt in range(1, max(1, retries) + 1):
        try:
            detail = fetch_market_detail(market, yyyymmdd)
            if detail.empty:
                raise ValueError(f"empty margin detail for {market} {yyyymmdd}")
            detail.to_parquet(cache_path, index=False)
            return detail
        except Exception as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(retry_sleep * attempt)
    raise RuntimeError(f"failed to fetch {market} {yyyymmdd}: {last_error}") from last_error


def latest_available_date(market: str, max_lookback: int = 10) -> str:
    today = date.today()
    for offset in range(max_lookback + 1):
        day = today - timedelta(days=offset)
        if day.weekday() >= 5:
            continue
        yyyymmdd = day.strftime("%Y%m%d")
        try:
            detail = fetch_market_detail(market, yyyymmdd)
            if not detail.empty:
                return yyyymmdd
        except Exception:
            continue
    raise ValueError(f"no available margin detail date for {market} within {max_lookback} days")


def price_path_for_code(code: str, price_dir: Path) -> tuple[str, Path]:
    normalized = normalize_code(code)
    market = infer_market(normalized)
    candidates = [
        price_dir / f"{market}_{normalized}.parquet",
        price_dir / f"sh_{normalized}.parquet",
        price_dir / f"sz_{normalized}.parquet",
    ]
    for path in candidates:
        if path.exists():
            if path.name.startswith("sh_"):
                return "sh", path
            if path.name.startswith("sz_"):
                return "sz", path
            return market, path
    raise FileNotFoundError(f"price parquet not found for {normalized}: {candidates}")


def target_price_dates(codes: list[str], price_dir: Path, start: str | None, end: str | None) -> dict[str, pd.DatetimeIndex]:
    out: dict[str, pd.DatetimeIndex] = {}
    for code in codes:
        _, path = price_path_for_code(code, price_dir)
        dates = pd.to_datetime(pd.read_parquet(path, columns=["date"])["date"], errors="coerce").dropna()
        dates = dates.sort_values().drop_duplicates()
        if start:
            dates = dates[dates >= pd.to_datetime(start)]
        if end:
            dates = dates[dates <= pd.to_datetime(end)]
        out[normalize_code(code)] = pd.DatetimeIndex(dates)
    return out


def collect_market_dates(codes: list[str], price_dates: dict[str, pd.DatetimeIndex], price_dir: Path) -> dict[str, list[str]]:
    by_market: dict[str, set[str]] = {"sh": set(), "sz": set()}
    for code in codes:
        market, _ = price_path_for_code(code, price_dir)
        by_market[market].update(price_dates[normalize_code(code)].strftime("%Y%m%d").tolist())
    return {market: sorted(values) for market, values in by_market.items() if values}


def fetch_all_details(
    market_dates: dict[str, list[str]],
    cache_dir: Path,
    retries: int,
    retry_sleep: float,
    max_workers: int,
    refresh: bool = False,
    cache_only: bool = False,
) -> list[pd.DataFrame]:
    tasks: list[tuple[str, str]] = []
    for market, dates in market_dates.items():
        tasks.extend((market, yyyymmdd) for yyyymmdd in dates)

    frames: list[pd.DataFrame] = []
    failures: list[dict[str, str]] = []
    if cache_only:
        frames = []
        missing_rows: list[dict[str, str]] = []
        for idx, (market, yyyymmdd) in enumerate(tasks, start=1):
            cache_path = cache_dir / f"{market}_{yyyymmdd}.parquet"
            if cache_path.exists():
                frames.append(pd.read_parquet(cache_path))
            else:
                missing_rows.append({"market": market, "date": yyyymmdd, "error": "missing_cache"})
            if idx % 500 == 0 or idx == len(tasks):
                print(f"loaded cached market-days {idx}/{len(tasks)} missing={len(missing_rows)}", flush=True)
        if missing_rows:
            miss_path = cache_dir / "missing_cache_market_days.csv"
            pd.DataFrame(missing_rows).to_csv(miss_path, index=False, encoding="utf-8")
            print(f"missing_cache_market_days={miss_path}")
        return frames

    with ThreadPoolExecutor(max_workers=max(1, max_workers)) as executor:
        future_map = {
            executor.submit(
                load_or_fetch_market_detail,
                market,
                yyyymmdd,
                cache_dir,
                retries,
                retry_sleep,
                refresh,
            ): (market, yyyymmdd)
            for market, yyyymmdd in tasks
        }
        for idx, future in enumerate(as_completed(future_map), start=1):
            market, yyyymmdd = future_map[future]
            try:
                frames.append(future.result())
            except Exception as exc:
                failures.append({"market": market, "date": yyyymmdd, "error": str(exc)})
            if idx % 100 == 0 or idx == len(future_map):
                print(f"fetched market-days {idx}/{len(future_map)} failures={len(failures)}", flush=True)

    if failures:
        fail_path = cache_dir / "failed_market_days.csv"
        pd.DataFrame(failures).to_csv(fail_path, index=False, encoding="utf-8")
        print(f"failed_market_days={fail_path}")
    return frames


def write_per_etf_outputs(
    details: pd.DataFrame,
    codes: list[str],
    price_dates: dict[str, pd.DatetimeIndex],
    price_dir: Path,
    output_dir: Path,
) -> list[EtfMarginResult]:
    output_dir.mkdir(parents=True, exist_ok=True)
    results: list[EtfMarginResult] = []
    for code in codes:
        normalized = normalize_code(code)
        market, _ = price_path_for_code(normalized, price_dir)
        target_dates = pd.DataFrame({"date": price_dates[normalized]})
        data = details[(details["market"] == market) & (details["code"] == normalized)].copy()
        if data.empty:
            output = output_dir / f"{market}_{normalized}.parquet"
            results.append(EtfMarginResult(normalized, market, 0, output, "missing"))
            continue
        data = pd.merge(target_dates, data[["date", "code", "rz_balance"]], on="date", how="inner")
        data = data.sort_values("date").drop_duplicates(["date", "code"], keep="last")
        data["rz_balance"] = pd.to_numeric(data["rz_balance"], errors="coerce")
        data["margin_diff"] = data.groupby("code")["rz_balance"].diff()
        out = data[OUTPUT_COLUMNS].dropna(subset=["date", "code", "rz_balance"]).reset_index(drop=True)
        output = output_dir / f"{market}_{normalized}.parquet"
        out.to_parquet(output, index=False)
        results.append(EtfMarginResult(normalized, market, int(len(out)), output, "ok" if len(out) else "empty"))
    return results


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch ETF margin balance history into parquet files.")
    parser.add_argument("--codes", help="Comma-separated ETF codes. Defaults to Phase-1 ETF list.")
    parser.add_argument("--start", help="Start date, e.g. 2019-01-01.")
    parser.add_argument("--end", help="End date. Defaults to latest available exchange margin date.")
    parser.add_argument("--price-dir", type=Path, default=TDX_DAILY_DIR)
    parser.add_argument("--output-dir", type=Path, default=ETF_MARGIN_DIR)
    parser.add_argument("--cache-dir", type=Path, default=CACHE_DIR / "etf_margin_detail")
    parser.add_argument("--max-workers", type=int, default=6)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--retry-sleep", type=float, default=1.5)
    parser.add_argument("--refresh-cache", action="store_true")
    parser.add_argument("--cache-only", action="store_true", help="Only use cached exchange detail files; do not call APIs.")
    parser.add_argument("--latest-lookback", type=int, default=10)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    codes = parse_codes(args.codes)
    markets = sorted({price_path_for_code(code, args.price_dir)[0] for code in codes})
    if args.end:
        end = pd.to_datetime(args.end).strftime("%Y-%m-%d")
    else:
        latest_by_market = {market: latest_available_date(market, args.latest_lookback) for market in markets}
        end = pd.to_datetime(min(latest_by_market.values())).strftime("%Y-%m-%d")
        print(f"latest_available_by_market={latest_by_market} using_end={end}")

    price_dates = target_price_dates(codes, args.price_dir, start=args.start, end=end)
    market_dates = collect_market_dates(codes, price_dates, args.price_dir)
    total_market_days = sum(len(values) for values in market_dates.values())
    print(f"codes={','.join(codes)} start={args.start or 'price_start'} end={end} market_days={total_market_days}")

    frames = fetch_all_details(
        market_dates=market_dates,
        cache_dir=args.cache_dir,
        retries=args.retries,
        retry_sleep=args.retry_sleep,
        max_workers=args.max_workers,
        refresh=args.refresh_cache,
        cache_only=args.cache_only,
    )
    details = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=DETAIL_COLUMNS)
    results = write_per_etf_outputs(details, codes, price_dates, args.price_dir, args.output_dir)

    success = sum(1 for item in results if item.status == "ok")
    failed = len(results) - success
    print(f"处理完成：成功{success}只，失败{failed}只")
    summary = pd.DataFrame([item.__dict__ for item in results])
    print(summary.to_string(index=False))

    sample = next((item for item in results if item.code == "510300" and item.status == "ok"), None)
    if sample:
        df = pd.read_parquet(sample.output)
        print("示例验证（510300）：")
        print(f"  行数：{len(df)}")
        print(f"  date范围：{df['date'].min().date()} ~ {df['date'].max().date()}")
        print(df.tail(3).to_string(index=False))


if __name__ == "__main__":
    main()
