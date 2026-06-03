from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.paths import SHAREHOLDER_DIR
from data_pipeline.tdx_daily_to_parquet import normalize_code


SHAREHOLDER_COLUMNS = [
    "code",
    "name",
    "report_date",
    "publish_date",
    "holder_count",
    "prev_holder_count",
    "holder_change",
    "holder_change_pct",
    "holder_down",
]


def _first_col(df: pd.DataFrame, aliases: list[str]) -> str | None:
    columns = {str(col).strip(): col for col in df.columns}
    for alias in aliases:
        if alias in columns:
            return columns[alias]
    return None


def _empty_frame() -> pd.DataFrame:
    return pd.DataFrame(columns=SHAREHOLDER_COLUMNS)


def normalize_shareholder_frame(df: pd.DataFrame | None, code: str) -> pd.DataFrame:
    if df is None or df.empty:
        return _empty_frame()

    out = df.copy()
    aliases = {
        "code": ["code", "代码"],
        "name": ["name", "名称"],
        "report_date": ["report_date", "股东户数统计截止日", "截止日期"],
        "publish_date": ["publish_date", "股东户数公告日期", "公告日期"],
        "holder_count": ["holder_count", "股东户数-本次", "本次股东户数", "股东户数"],
        "prev_holder_count": ["prev_holder_count", "股东户数-上次", "上次股东户数"],
        "holder_change": ["holder_change", "股东户数-增减", "增减"],
        "holder_change_pct": ["holder_change_pct", "股东户数-增减比例", "增减比例"],
    }

    normalized: dict[str, pd.Series | str] = {}
    for target, names in aliases.items():
        source = _first_col(out, names)
        if source is not None:
            normalized[target] = out[source]

    normalized.setdefault("code", normalize_code(code))
    normalized.setdefault("name", "")
    if "publish_date" not in normalized:
        raise ValueError(f"shareholder frame missing publish date column: {list(df.columns)}")
    if "holder_count" not in normalized:
        raise ValueError(f"shareholder frame missing holder count column: {list(df.columns)}")

    result = pd.DataFrame(normalized)
    result["code"] = result["code"].astype(str).map(normalize_code)
    result = result[result["code"] == normalize_code(code)].copy()
    for col in ["report_date", "publish_date"]:
        if col not in result.columns:
            result[col] = pd.NaT
        result[col] = pd.to_datetime(result[col], errors="coerce")
    for col in ["holder_count", "prev_holder_count", "holder_change", "holder_change_pct"]:
        if col not in result.columns:
            result[col] = pd.NA
        result[col] = pd.to_numeric(result[col], errors="coerce")

    result = result.sort_values(["report_date", "publish_date"]).reset_index(drop=True)
    result["prev_holder_count"] = result["prev_holder_count"].fillna(result["holder_count"].shift(1))
    result["holder_change"] = result["holder_change"].fillna(result["holder_count"] - result["prev_holder_count"])
    computed_pct = result["holder_change"] / result["prev_holder_count"] * 100.0
    result["holder_change_pct"] = result["holder_change_pct"].fillna(computed_pct)
    result["holder_down"] = result["holder_count"] < result["prev_holder_count"]
    result = result[SHAREHOLDER_COLUMNS]
    result = result.dropna(subset=["publish_date", "holder_count"])
    return result.sort_values("publish_date").drop_duplicates(
        ["code", "publish_date", "report_date"], keep="last"
    ).reset_index(drop=True)


def fetch_shareholder_history(code: str) -> pd.DataFrame:
    import akshare as ak

    normalized_code = normalize_code(code)
    raw = ak.stock_zh_a_gdhs_detail_em(symbol=normalized_code)
    return normalize_shareholder_frame(raw, normalized_code)


def save_shareholder_history(code: str, output: Path) -> pd.DataFrame:
    output.parent.mkdir(parents=True, exist_ok=True)
    data = fetch_shareholder_history(code)
    data.to_csv(output, index=False, encoding="utf-8")
    return data


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch shareholder holder-count history into Windows data storage.")
    parser.add_argument("--code", required=True)
    parser.add_argument("--output", type=Path)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    code = normalize_code(args.code)
    output = args.output or (SHAREHOLDER_DIR / f"holders_{code}.csv")
    data = save_shareholder_history(code, output)
    print(f"code={code} rows={len(data)} output={output}")
    if not data.empty:
        print(data.tail(5).to_string(index=False))


if __name__ == "__main__":
    main()
