from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pandas as pd
import requests
import urllib3

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.paths import CACHE_DIR, METADATA_DIR
from data_pipeline.tdx_daily_to_parquet import normalize_code


METADATA_COLUMNS = ["code", "name", "industry", "industry_code", "source", "asof_date"]
SW_STOCK_CLASSIFY_URL = "https://www.swsresearch.com/swindex/pdf/SwClass2021/StockClassifyUse_stock.xls"


@dataclass(frozen=True)
class IndustryFetchResult:
    rows: int
    output: Path
    missing_codes: int
    missing_output: Path | None


def read_codes(codes: str | None = None, codes_file: Path | None = None) -> list[str]:
    items: list[str] = []
    if codes:
        items.extend(part.strip() for part in codes.split(",") if part.strip())
    if codes_file:
        for line in codes_file.read_text(encoding="utf-8-sig").splitlines():
            item = line.strip()
            if not item or item.startswith("#") or item.lower() in {"code", "symbol", "ticker"}:
                continue
            items.append(item.split(",")[0].strip())
    normalized: list[str] = []
    for item in items:
        try:
            normalized.append(normalize_code(item))
        except ValueError:
            continue
    return sorted(set(normalized))


def call_with_retry(func, *args, retries: int = 3, retry_sleep: float = 2.0, **kwargs):
    last_error: Exception | None = None
    for attempt in range(1, max(1, retries) + 1):
        try:
            return func(*args, **kwargs)
        except Exception as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(retry_sleep * attempt)
    raise RuntimeError(f"{func.__name__} failed after {retries} attempts: {last_error}") from last_error


def fetch_em_industry_map(
    target_codes: list[str] | None = None,
    retries: int = 3,
    retry_sleep: float = 2.0,
    sleep_seconds: float = 0.2,
) -> pd.DataFrame:
    import akshare as ak

    target_set = set(target_codes or [])
    industries = call_with_retry(
        ak.stock_board_industry_name_em,
        retries=retries,
        retry_sleep=retry_sleep,
    )
    required_cols = {"板块名称", "板块代码"}
    if not required_cols.issubset(set(industries.columns)):
        raise ValueError(f"unexpected industry columns: {list(industries.columns)}")

    frames: list[pd.DataFrame] = []
    for _, industry_row in industries.iterrows():
        industry = str(industry_row["板块名称"]).strip()
        industry_code = str(industry_row["板块代码"]).strip()
        if not industry or not industry_code:
            continue

        cons = call_with_retry(
            ak.stock_board_industry_cons_em,
            industry_code,
            retries=retries,
            retry_sleep=retry_sleep,
        )
        if cons is None or cons.empty:
            continue
        if not {"代码", "名称"}.issubset(set(cons.columns)):
            raise ValueError(f"unexpected constituent columns for {industry}: {list(cons.columns)}")
        temp = cons[["代码", "名称"]].copy()
        temp["code"] = temp["代码"].astype(str).map(normalize_code)
        temp["name"] = temp["名称"].astype(str)
        temp["industry"] = industry
        temp["industry_code"] = industry_code
        temp["source"] = "eastmoney_industry_current"
        temp["asof_date"] = date.today().isoformat()
        temp = temp[METADATA_COLUMNS]
        if target_set:
            temp = temp[temp["code"].isin(target_set)].copy()
        if not temp.empty:
            frames.append(temp)
        if sleep_seconds > 0:
            time.sleep(sleep_seconds)

    data = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=METADATA_COLUMNS)
    data = data.sort_values(["code", "industry"]).drop_duplicates("code", keep="first")
    return data.reset_index(drop=True)


def fetch_individual_industry_map(
    target_codes: list[str],
    retries: int = 3,
    retry_sleep: float = 2.0,
    sleep_seconds: float = 0.2,
) -> pd.DataFrame:
    if not target_codes:
        raise ValueError("individual metadata method requires explicit target codes")

    import akshare as ak

    rows: list[dict[str, str]] = []
    for code in target_codes:
        info = call_with_retry(
            ak.stock_individual_info_em,
            code,
            retries=retries,
            retry_sleep=retry_sleep,
        )
        if info is None or info.empty or not {"item", "value"}.issubset(set(info.columns)):
            continue
        mapping = dict(zip(info["item"].astype(str), info["value"].astype(str)))
        industry = str(mapping.get("行业", "")).strip()
        name = str(mapping.get("股票简称", "")).strip()
        if industry:
            rows.append(
                {
                    "code": code,
                    "name": name,
                    "industry": industry,
                    "industry_code": "",
                    "source": "eastmoney_individual_current",
                    "asof_date": date.today().isoformat(),
                }
            )
        if sleep_seconds > 0:
            time.sleep(sleep_seconds)
    return pd.DataFrame(rows, columns=METADATA_COLUMNS)


def load_names_from_batch_features(batch_dir: Path | None) -> dict[str, str]:
    if not batch_dir:
        return {}
    names: dict[str, str] = {}
    for path in sorted(batch_dir.glob("*/features.csv")):
        try:
            sample = pd.read_csv(path, usecols=["code", "name"], nrows=1)
        except Exception:
            continue
        if sample.empty:
            continue
        try:
            code = normalize_code(str(sample.loc[0, "code"]))
        except ValueError:
            continue
        name = str(sample.loc[0, "name"]).strip()
        if name:
            names[code] = name
    return names


def read_sw_stock_classification(cache_path: Path | None = None, refresh: bool = False) -> pd.DataFrame:
    cache_path = cache_path or (CACHE_DIR / "metadata" / "StockClassifyUse_stock.xls")
    cache_path.parent.mkdir(parents=True, exist_ok=True)

    if refresh or not cache_path.exists():
        from akshare.utils.cons import headers

        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        response = requests.get(
            SW_STOCK_CLASSIFY_URL,
            headers=headers,
            timeout=120,
            verify=False,
        )
        response.raise_for_status()
        cache_path.write_bytes(response.content)

    data = pd.read_excel(cache_path, dtype={"股票代码": "str", "行业代码": "str"})
    required_cols = {"股票代码", "计入日期", "行业代码", "更新日期"}
    if not required_cols.issubset(set(data.columns)):
        raise ValueError(f"unexpected SW classification columns: {list(data.columns)}")
    data = data.rename(
        columns={
            "股票代码": "code",
            "计入日期": "start_date",
            "行业代码": "sw_raw_industry_code",
            "更新日期": "update_time",
        }
    )
    data["code"] = data["code"].astype(str).str.extract(r"(\d{6})", expand=False)
    data["sw_raw_industry_code"] = (
        data["sw_raw_industry_code"].astype(str).str.extract(r"(\d+)", expand=False).str.zfill(6)
    )
    data["start_date"] = pd.to_datetime(data["start_date"], errors="coerce")
    data["update_time"] = pd.to_datetime(data["update_time"], errors="coerce")
    return data.dropna(subset=["code", "sw_raw_industry_code", "start_date"]).copy()


def fetch_sw_industry_map(
    target_codes: list[str],
    names_by_code: dict[str, str] | None = None,
    refresh: bool = False,
) -> pd.DataFrame:
    if not target_codes:
        raise ValueError("SW metadata method requires explicit target codes")

    import akshare as ak

    names_by_code = names_by_code or {}
    target_set = set(target_codes)

    stock_map = read_sw_stock_classification(refresh=refresh)
    stock_map = stock_map[stock_map["code"].isin(target_set)].copy()
    stock_map = stock_map.sort_values(["code", "start_date", "update_time"])
    stock_map = stock_map.drop_duplicates("code", keep="last")

    categories = ak.stock_industry_category_cninfo(symbol="申银万国行业分类标准")
    category_name = dict(zip(categories["类目编码"].astype(str), categories["类目名称"].astype(str)))

    realtime = ak.index_realtime_sw(symbol="一级行业")
    index_code_by_name = dict(zip(realtime["指数名称"].astype(str).str.strip(), realtime["指数代码"].astype(str)))

    rows: list[dict[str, str]] = []
    for _, row in stock_map.iterrows():
        code = str(row["code"])
        raw_code = str(row["sw_raw_industry_code"])
        sw1_category_code = f"S{raw_code[:2]}"
        sw2_category_code = f"S{raw_code[:4]}"
        sw3_category_code = f"S{raw_code[:6]}"
        sw1_name = category_name.get(sw1_category_code, "")
        sw2_name = category_name.get(sw2_category_code, "")
        sw3_name = category_name.get(sw3_category_code, "")
        rows.append(
            {
                "code": code,
                "name": names_by_code.get(code, ""),
                "industry": sw1_name,
                "industry_code": index_code_by_name.get(sw1_name.strip(), ""),
                "source": "swsresearch_stock_classify_2021_current",
                "asof_date": date.today().isoformat(),
                "sw1_category_code": sw1_category_code,
                "sw1_name": sw1_name,
                "sw1_index_code": index_code_by_name.get(sw1_name.strip(), ""),
                "sw2_category_code": sw2_category_code,
                "sw2_name": sw2_name,
                "sw3_category_code": sw3_category_code,
                "sw3_name": sw3_name,
                "sw_raw_industry_code": raw_code,
                "sw_start_date": row["start_date"].date().isoformat(),
                "sw_update_time": "" if pd.isna(row["update_time"]) else row["update_time"].isoformat(),
            }
        )

    data = pd.DataFrame(rows)
    if data.empty:
        return pd.DataFrame(columns=METADATA_COLUMNS)
    return data.sort_values("code").reset_index(drop=True)


def save_industry_metadata(
    output: Path,
    codes: list[str] | None = None,
    method: str = "board",
    retries: int = 3,
    retry_sleep: float = 2.0,
    sleep_seconds: float = 0.2,
    names_by_code: dict[str, str] | None = None,
    refresh: bool = False,
) -> IndustryFetchResult:
    output.parent.mkdir(parents=True, exist_ok=True)
    if method == "board":
        data = fetch_em_industry_map(
            target_codes=codes,
            retries=retries,
            retry_sleep=retry_sleep,
            sleep_seconds=sleep_seconds,
        )
    elif method == "individual":
        data = fetch_individual_industry_map(
            target_codes=codes or [],
            retries=retries,
            retry_sleep=retry_sleep,
            sleep_seconds=sleep_seconds,
        )
    elif method == "sw":
        data = fetch_sw_industry_map(
            target_codes=codes or [],
            names_by_code=names_by_code,
            refresh=refresh,
        )
    else:
        raise ValueError(f"unsupported metadata method: {method}")
    data.to_csv(output, index=False, encoding="utf-8")

    missing_output: Path | None = None
    missing_count = 0
    if codes:
        found = set(data["code"].astype(str))
        missing = sorted(set(codes) - found)
        missing_count = len(missing)
        if missing:
            missing_output = output.with_suffix(".missing.csv")
            pd.DataFrame({"code": missing}).to_csv(missing_output, index=False, encoding="utf-8")
    return IndustryFetchResult(int(len(data)), output, missing_count, missing_output)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch current stock industry metadata into Windows data storage.")
    parser.add_argument("--codes")
    parser.add_argument("--codes-file", type=Path)
    parser.add_argument("--output", type=Path, default=METADATA_DIR / "stock_industry_current_em.csv")
    parser.add_argument("--method", choices=["board", "individual", "sw"], default="board")
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--retry-sleep", type=float, default=2.0)
    parser.add_argument("--sleep", type=float, default=0.2)
    parser.add_argument("--names-from-batch-dir", type=Path)
    parser.add_argument("--refresh", action="store_true", help="Refresh cached source files where supported.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    codes = read_codes(args.codes, args.codes_file)
    result = save_industry_metadata(
        output=args.output,
        codes=codes or None,
        method=args.method,
        retries=args.retries,
        retry_sleep=args.retry_sleep,
        sleep_seconds=args.sleep,
        names_by_code=load_names_from_batch_features(args.names_from_batch_dir),
        refresh=args.refresh,
    )
    print(f"rows={result.rows} output={result.output}")
    if result.missing_output:
        print(f"missing_codes={result.missing_codes} missing_output={result.missing_output}")


if __name__ == "__main__":
    main()
