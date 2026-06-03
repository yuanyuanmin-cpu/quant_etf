from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.paths import CACHE_DIR, RESEARCH_OUTPUT_DIR


def pct(value: float | int | None) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "nan"
    return f"{float(value) * 100:.2f}%"


def load_breadth(path: Path, min_valid_count: int) -> pd.DataFrame:
    data = pd.read_csv(path, parse_dates=["date"])
    required_cols = {"date", "industry", "valid_count", "signal_count", "breadth"}
    if not required_cols.issubset(set(data.columns)):
        raise ValueError(f"breadth file missing columns: {required_cols - set(data.columns)}")
    data["industry"] = data["industry"].astype(str).str.strip()
    data["breadth"] = pd.to_numeric(data["breadth"], errors="coerce")
    data["valid_count"] = pd.to_numeric(data["valid_count"], errors="coerce")
    data["signal_count"] = pd.to_numeric(data["signal_count"], errors="coerce")
    data = data.dropna(subset=["date", "industry", "breadth", "valid_count"])
    data = data[data["valid_count"] >= int(min_valid_count)].copy()
    return data.sort_values(["industry", "date"]).reset_index(drop=True)


def load_industry_index_map(path: Path) -> pd.DataFrame:
    metadata = pd.read_csv(path, dtype=str)
    if "industry" not in metadata.columns:
        raise ValueError("metadata must contain industry column")
    index_col = "sw1_index_code" if "sw1_index_code" in metadata.columns else "industry_code"
    if index_col not in metadata.columns:
        raise ValueError("metadata must contain sw1_index_code or industry_code")
    data = metadata[["industry", index_col]].copy()
    data = data.rename(columns={index_col: "index_code"})
    data["industry"] = data["industry"].astype(str).str.strip()
    data["index_code"] = data["index_code"].astype(str).str.extract(r"(\d+)", expand=False)
    data = data.dropna(subset=["industry", "index_code"])
    data = data[(data["industry"] != "") & (data["index_code"] != "")]
    return data.drop_duplicates("industry", keep="last").sort_values("industry").reset_index(drop=True)


def fetch_sw_index_history(index_code: str, cache_dir: Path, refresh: bool = False) -> pd.DataFrame:
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_path = cache_dir / f"{index_code}.csv"
    if cache_path.exists() and not refresh:
        data = pd.read_csv(cache_path, parse_dates=["date"])
    else:
        import akshare as ak

        raw = ak.index_hist_sw(symbol=str(index_code), period="day")
        required_cols = {"日期", "收盘"}
        if not required_cols.issubset(set(raw.columns)):
            raise ValueError(f"unexpected SW index columns for {index_code}: {list(raw.columns)}")
        data = raw.rename(
            columns={
                "代码": "index_code",
                "日期": "date",
                "收盘": "close",
                "开盘": "open",
                "最高": "high",
                "最低": "low",
                "成交量": "volume",
                "成交额": "amount",
            }
        )
        data["date"] = pd.to_datetime(data["date"], errors="coerce")
        data["index_code"] = str(index_code)
        data.to_csv(cache_path, index=False, encoding="utf-8")
    data["date"] = pd.to_datetime(data["date"], errors="coerce")
    data["close"] = pd.to_numeric(data["close"], errors="coerce")
    data["index_code"] = str(index_code)
    return data.dropna(subset=["date", "close"]).sort_values("date").reset_index(drop=True)


def build_index_returns(
    index_map: pd.DataFrame,
    horizon: int,
    cache_dir: Path,
    refresh: bool = False,
) -> pd.DataFrame:
    frames: list[pd.DataFrame] = []
    for _, row in index_map.iterrows():
        history = fetch_sw_index_history(str(row["index_code"]), cache_dir=cache_dir, refresh=refresh)
        history["industry"] = row["industry"]
        history["fwd_ret"] = history["close"].shift(-int(horizon)) / history["close"] - 1.0
        frames.append(history[["date", "industry", "index_code", "close", "fwd_ret"]])
    if not frames:
        raise ValueError("no index histories fetched")
    return pd.concat(frames, ignore_index=True)


def assign_positive_breadth_buckets(data: pd.DataFrame, positive_bucket_count: int = 3) -> pd.DataFrame:
    out = data.copy()
    out["bucket"] = "zero"
    positive_mask = out["breadth"] > 0
    positive_count = int(positive_mask.sum())
    if positive_count == 0:
        return out

    bucket_count = max(1, min(int(positive_bucket_count), positive_count))
    if bucket_count == 1:
        out.loc[positive_mask, "bucket"] = "positive"
        return out

    labels_by_count = {
        2: ["positive_low", "positive_high"],
        3: ["positive_low", "positive_mid", "positive_high"],
        4: ["positive_q1", "positive_q2", "positive_q3", "positive_q4"],
        5: ["positive_q1", "positive_q2", "positive_q3", "positive_q4", "positive_q5"],
    }
    labels = labels_by_count.get(bucket_count, [f"positive_q{i}" for i in range(1, bucket_count + 1)])
    ranks = out.loc[positive_mask, "breadth"].rank(method="first")
    out.loc[positive_mask, "bucket"] = pd.qcut(ranks, q=bucket_count, labels=labels).astype(str)
    return out


def summarize_bucket(data: pd.DataFrame) -> pd.DataFrame:
    summary = data.groupby("bucket", as_index=False).agg(
        n_obs=("fwd_ret", "count"),
        n_dates=("date", "nunique"),
        n_industries=("industry", "nunique"),
        mean_breadth=("breadth", "mean"),
        median_breadth=("breadth", "median"),
        mean_signal_count=("signal_count", "mean"),
        mean_fwd_ret=("fwd_ret", "mean"),
        median_fwd_ret=("fwd_ret", "median"),
        win_rate=("fwd_ret", lambda x: float((x > 0).mean())),
        mean_xs_excess_ret=("xs_excess_ret", "mean"),
        median_xs_excess_ret=("xs_excess_ret", "median"),
    )
    order = {
        "zero": 0,
        "positive_low": 1,
        "positive_mid": 2,
        "positive_high": 3,
        "positive": 1,
    }
    summary["_order"] = summary["bucket"].map(lambda x: order.get(str(x), 10))
    return summary.sort_values(["_order", "bucket"]).drop(columns="_order").reset_index(drop=True)


def summarize_spread(data: pd.DataFrame, high_bucket: str) -> dict[str, float | int | str | None]:
    daily = data.groupby(["date", "bucket"], as_index=False).agg(
        fwd_ret=("fwd_ret", "mean"),
        xs_excess_ret=("xs_excess_ret", "mean"),
    )
    raw_wide = daily.pivot(index="date", columns="bucket", values="fwd_ret")
    excess_wide = daily.pivot(index="date", columns="bucket", values="xs_excess_ret")
    if high_bucket not in raw_wide.columns or "zero" not in raw_wide.columns:
        return {
            "high_bucket": high_bucket,
            "paired_dates": 0,
            "mean_high_minus_zero": None,
            "median_high_minus_zero": None,
            "spread_win_rate": None,
            "mean_high_minus_zero_xs_excess": None,
        }
    spread = (raw_wide[high_bucket] - raw_wide["zero"]).dropna()
    excess_spread = (excess_wide[high_bucket] - excess_wide["zero"]).dropna()
    return {
        "high_bucket": high_bucket,
        "paired_dates": int(len(spread)),
        "mean_high_minus_zero": float(spread.mean()) if not spread.empty else None,
        "median_high_minus_zero": float(spread.median()) if not spread.empty else None,
        "spread_win_rate": float((spread > 0).mean()) if not spread.empty else None,
        "mean_high_minus_zero_xs_excess": float(excess_spread.mean()) if not excess_spread.empty else None,
    }


def summarize_signal_thresholds(data: pd.DataFrame) -> pd.DataFrame:
    zero = data[data["signal_count"] == 0]["fwd_ret"]
    thresholds = [
        ("signal_count_eq_0", data["signal_count"] == 0),
        ("signal_count_ge_1", data["signal_count"] >= 1),
        ("signal_count_ge_2", data["signal_count"] >= 2),
        ("signal_count_ge_3", data["signal_count"] >= 3),
    ]
    rows: list[dict[str, float | int | str | None]] = []
    for label, mask in thresholds:
        group = data[mask]
        rows.append(
            {
                "threshold": label,
                "n_obs": int(len(group)),
                "n_dates": int(group["date"].nunique()),
                "n_industries": int(group["industry"].nunique()),
                "mean_signal_count": float(group["signal_count"].mean()) if not group.empty else None,
                "mean_breadth": float(group["breadth"].mean()) if not group.empty else None,
                "mean_fwd_ret": float(group["fwd_ret"].mean()) if not group.empty else None,
                "median_fwd_ret": float(group["fwd_ret"].median()) if not group.empty else None,
                "win_rate": float((group["fwd_ret"] > 0).mean()) if not group.empty else None,
                "mean_xs_excess_ret": float(group["xs_excess_ret"].mean()) if not group.empty else None,
                "mean_minus_zero": (
                    float(group["fwd_ret"].mean() - zero.mean()) if not group.empty and not zero.empty else None
                ),
            }
        )
    return pd.DataFrame(rows)


def summarize_industry(data: pd.DataFrame, high_bucket: str) -> pd.DataFrame:
    rows: list[dict[str, float | int | str | None]] = []
    for industry, group in data.groupby("industry"):
        zero = group[group["bucket"] == "zero"]["fwd_ret"]
        positive = group[group["breadth"] > 0]["fwd_ret"]
        high = group[group["bucket"] == high_bucket]["fwd_ret"]
        rows.append(
            {
                "industry": industry,
                "index_code": group["index_code"].iloc[0],
                "n_obs": int(len(group)),
                "positive_obs": int((group["breadth"] > 0).sum()),
                "high_obs": int((group["bucket"] == high_bucket).sum()),
                "mean_breadth": float(group["breadth"].mean()),
                "mean_fwd_ret_zero": float(zero.mean()) if not zero.empty else None,
                "mean_fwd_ret_positive": float(positive.mean()) if not positive.empty else None,
                "mean_fwd_ret_high": float(high.mean()) if not high.empty else None,
                "positive_minus_zero": (
                    float(positive.mean() - zero.mean()) if not positive.empty and not zero.empty else None
                ),
                "high_minus_zero": float(high.mean() - zero.mean()) if not high.empty and not zero.empty else None,
            }
        )
    return pd.DataFrame(rows).sort_values("positive_minus_zero", ascending=False, na_position="last")


def write_report(
    output_path: Path,
    joined: pd.DataFrame,
    bucket_summary: pd.DataFrame,
    signal_threshold_summary: pd.DataFrame,
    spread_summary: dict[str, float | int | str | None],
    horizon: int,
    source_note: str,
) -> None:
    lines = [
        "# selected-100 行业资金扩散原型",
        "",
        f"- 生成时间: {datetime.now().isoformat(timespec='seconds')}",
        f"- 检验对象: selected-100 股票信号聚合后的申万一级行业 breadth",
        f"- 收益对象: {source_note}",
        f"- 前瞻周期: {horizon} 个交易日",
        f"- 有效样本: {len(joined)} 行, {joined['industry'].nunique()} 个行业, {joined['date'].min().date()} 至 {joined['date'].max().date()}",
        "",
        "## Breadth 分桶",
        "",
        bucket_summary.to_markdown(index=False),
        "",
        "## 同步触发数量阈值",
        "",
        signal_threshold_summary.to_markdown(index=False),
        "",
        "## 高低组配对差",
        "",
        f"- 高组: {spread_summary['high_bucket']}",
        f"- 配对交易日: {spread_summary['paired_dates']}",
        f"- 高组 - 零信号组平均差: {pct(spread_summary['mean_high_minus_zero'])}",
        f"- 高组 - 零信号组中位差: {pct(spread_summary['median_high_minus_zero'])}",
        f"- 高组跑赢零信号组比例: {pct(spread_summary['spread_win_rate'])}",
        f"- 横截面超额口径平均差: {pct(spread_summary['mean_high_minus_zero_xs_excess'])}",
        "",
        "注: 20 日前瞻收益样本天然重叠，本报告只用于 Phase 1 因子方向验证，不等同于可执行组合回测。",
    ]
    output_path.write_text("\n".join(lines), encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Test industry breadth against forward SW industry index returns.")
    parser.add_argument("--breadth", type=Path, required=True)
    parser.add_argument("--metadata", type=Path, required=True)
    parser.add_argument("--horizon", type=int, default=20)
    parser.add_argument("--min-valid-count", type=int, default=3)
    parser.add_argument("--positive-buckets", type=int, default=3)
    parser.add_argument("--output-dir", type=Path, default=RESEARCH_OUTPUT_DIR / "industry_breadth_prototype")
    parser.add_argument("--index-cache-dir", type=Path, default=CACHE_DIR / "industry_index_sw")
    parser.add_argument("--refresh-index", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    breadth = load_breadth(args.breadth, min_valid_count=args.min_valid_count)
    index_map = load_industry_index_map(args.metadata)
    returns = build_index_returns(
        index_map=index_map,
        horizon=args.horizon,
        cache_dir=args.index_cache_dir,
        refresh=args.refresh_index,
    )
    joined = pd.merge(breadth, returns, on=["date", "industry"], how="inner")
    joined = joined.dropna(subset=["fwd_ret"]).copy()
    if joined.empty:
        raise ValueError("no breadth rows overlap with index returns after forward-return calculation")

    joined["xs_mean_fwd_ret"] = joined.groupby("date")["fwd_ret"].transform("mean")
    joined["xs_excess_ret"] = joined["fwd_ret"] - joined["xs_mean_fwd_ret"]
    joined = assign_positive_breadth_buckets(joined, positive_bucket_count=args.positive_buckets)

    high_candidates = [bucket for bucket in ["positive_high", "positive_q5", "positive_q4", "positive"] if bucket in set(joined["bucket"])]
    high_bucket = high_candidates[0] if high_candidates else str(joined["bucket"].iloc[-1])

    bucket_summary = summarize_bucket(joined)
    signal_threshold_summary = summarize_signal_thresholds(joined)
    spread_summary = summarize_spread(joined, high_bucket=high_bucket)
    industry_summary = summarize_industry(joined, high_bucket=high_bucket)

    joined_output = args.output_dir / f"selected100_sw1_breadth_joined_h{args.horizon}.csv"
    bucket_output = args.output_dir / f"selected100_sw1_breadth_bucket_summary_h{args.horizon}.csv"
    signal_threshold_output = args.output_dir / f"selected100_sw1_breadth_signal_threshold_summary_h{args.horizon}.csv"
    spread_output = args.output_dir / f"selected100_sw1_breadth_spread_summary_h{args.horizon}.json"
    industry_output = args.output_dir / f"selected100_sw1_breadth_industry_summary_h{args.horizon}.csv"
    report_output = args.output_dir / f"selected100_sw1_breadth_report_h{args.horizon}.md"

    joined.to_csv(joined_output, index=False, encoding="utf-8")
    bucket_summary.to_csv(bucket_output, index=False, encoding="utf-8")
    signal_threshold_summary.to_csv(signal_threshold_output, index=False, encoding="utf-8")
    industry_summary.to_csv(industry_output, index=False, encoding="utf-8")
    summary_payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "horizon": int(args.horizon),
        "source": "SW level-1 industry index via ak.index_hist_sw",
        "rows": int(len(joined)),
        "date_start": joined["date"].min().date().isoformat(),
        "date_end": joined["date"].max().date().isoformat(),
        "industries": int(joined["industry"].nunique()),
        "bucket_summary": bucket_summary.to_dict(orient="records"),
        "signal_threshold_summary": signal_threshold_summary.to_dict(orient="records"),
        "spread_summary": spread_summary,
        "outputs": {
            "joined": str(joined_output),
            "bucket_summary": str(bucket_output),
            "signal_threshold_summary": str(signal_threshold_output),
            "industry_summary": str(industry_output),
            "report": str(report_output),
        },
    }
    spread_output.write_text(json.dumps(summary_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    write_report(
        output_path=report_output,
        joined=joined,
        bucket_summary=bucket_summary,
        signal_threshold_summary=signal_threshold_summary,
        spread_summary=spread_summary,
        horizon=args.horizon,
        source_note="申万一级行业指数历史行情",
    )

    print(f"rows={len(joined)} industries={joined['industry'].nunique()} date_start={summary_payload['date_start']} date_end={summary_payload['date_end']}")
    print(f"joined={joined_output}")
    print(f"bucket_summary={bucket_output}")
    print(f"signal_threshold_summary={signal_threshold_output}")
    print(f"spread_summary={spread_output}")
    print(f"report={report_output}")
    print(bucket_summary.to_string(index=False))
    print(signal_threshold_summary.to_string(index=False))
    print(json.dumps(spread_summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
