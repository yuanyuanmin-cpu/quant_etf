from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.paths import RESEARCH_OUTPUT_DIR
from strategy.d_baseline_attribution_v1 import END_DATE_FROZEN, VARIANTS, ensure_output_dir


ATTRIBUTION_DIR = RESEARCH_OUTPUT_DIR / "d_baseline_attribution_v1"
DEFAULT_OUTPUT_DIR = RESEARCH_OUTPUT_DIR / "d_baseline_time_robustness_v1"
VARIANT_ORDER = [spec.variant for spec in VARIANTS]
PAIR_ORDER = [
    ("V2_minus_V1", "V2_ma200_plus_stop_minhold", "V1_ma200_switch"),
    ("V3_minus_V2", "V3_bull_momentum", "V2_ma200_plus_stop_minhold"),
    ("V4_minus_V3", "V4_bear_momentum", "V3_bull_momentum"),
    ("V5_minus_V4", "V5_full_D_rulec_clean", "V4_bear_momentum"),
    ("V5_minus_V3", "V5_full_D_rulec_clean", "V3_bull_momentum"),
    ("V5_minus_V1", "V5_full_D_rulec_clean", "V1_ma200_switch"),
]
TIME_SLICES = {
    "full": ("2015-01-01", END_DATE_FROZEN),
    "early_2015_2018": ("2015-01-01", "2018-12-31"),
    "structural_2019_2021": ("2019-01-01", "2021-12-31"),
    "bear_rebound_2022_2024": ("2022-01-01", "2024-12-31"),
    "recent_2025_2026": ("2025-01-01", END_DATE_FROZEN),
    "post_2015": ("2016-01-01", END_DATE_FROZEN),
    "post_2021": ("2022-01-01", END_DATE_FROZEN),
}


def pct(value: float | int | None) -> str:
    if value is None or pd.isna(value):
        return ""
    return f"{float(value) * 100:.2f}%"


def load_nav_series(input_dir: Path) -> pd.DataFrame:
    path = input_dir / "attribution_nav_series.csv"
    if not path.exists():
        raise FileNotFoundError(f"missing attribution NAV series: {path}")
    nav = pd.read_csv(path, parse_dates=["date"])
    missing = set(VARIANT_ORDER) - set(nav.columns)
    if missing:
        raise ValueError(f"attribution NAV missing variant columns: {sorted(missing)}")
    if pd.Timestamp(nav["date"].max()) != pd.Timestamp(END_DATE_FROZEN):
        raise ValueError(f"NAV end date mismatch: {nav['date'].max()} != {END_DATE_FROZEN}")
    if nav[VARIANT_ORDER].isna().any().any():
        raise ValueError("attribution NAV contains missing variant values")
    return nav.sort_values("date").reset_index(drop=True)


def load_annual_marginal(input_dir: Path) -> pd.DataFrame:
    path = input_dir / "attribution_annual_marginal_contribution.csv"
    if not path.exists():
        raise FileNotFoundError(f"missing annual marginal contribution file: {path}")
    return pd.read_csv(path)


def returns_from_nav(nav: pd.DataFrame) -> pd.DataFrame:
    returns = nav[["date", *VARIANT_ORDER]].copy()
    returns[VARIANT_ORDER] = returns[VARIANT_ORDER].pct_change()
    returns = returns.dropna(subset=VARIANT_ORDER).reset_index(drop=True)
    return returns


def metrics_from_returns(
    returns: pd.Series,
    label: str,
    requested_start: pd.Timestamp,
    requested_end: pd.Timestamp,
    annualization_basis: str,
) -> dict[str, object]:
    clean = pd.to_numeric(returns, errors="coerce").dropna()
    if clean.empty:
        return {
            "label": label,
            "requested_start": requested_start.date().isoformat(),
            "requested_end": requested_end.date().isoformat(),
            "effective_start": None,
            "effective_end": None,
            "annualization_basis": annualization_basis,
            "n_trading_days": 0,
            "total_ret": np.nan,
            "annual_ret": np.nan,
            "MDD": np.nan,
            "mdd_start": None,
            "mdd_end": None,
            "sharpe": np.nan,
            "calmar": np.nan,
        }

    nav = (1.0 + clean).cumprod()
    synthetic_nav = pd.concat([pd.Series([1.0], index=[clean.index[0] - pd.Timedelta(days=1)]), nav])
    drawdown = synthetic_nav / synthetic_nav.cummax() - 1.0
    trough = drawdown.idxmin()
    peak = synthetic_nav.loc[:trough].idxmax()

    total_ret = float(nav.iloc[-1] - 1.0)
    if annualization_basis == "calendar":
        years = max((pd.Timestamp(clean.index[-1]) - pd.Timestamp(clean.index[0])).days / 365.25, 1e-9)
    elif annualization_basis == "trading_days":
        years = max(len(clean) / 252.0, 1e-9)
    else:
        raise ValueError(f"unknown annualization basis: {annualization_basis}")

    annual_ret = float((1.0 + total_ret) ** (1.0 / years) - 1.0)
    std = clean.std(ddof=0)
    sharpe = float(clean.mean() / std * math.sqrt(252.0)) if len(clean) > 1 and std > 0 else np.nan
    mdd = float(drawdown.min())
    calmar = float(annual_ret / abs(mdd)) if mdd < 0 else np.nan
    return {
        "label": label,
        "requested_start": requested_start.date().isoformat(),
        "requested_end": requested_end.date().isoformat(),
        "effective_start": pd.Timestamp(clean.index[0]).date().isoformat(),
        "effective_end": pd.Timestamp(clean.index[-1]).date().isoformat(),
        "annualization_basis": annualization_basis,
        "n_trading_days": int(len(clean)),
        "total_ret": total_ret,
        "annual_ret": annual_ret,
        "MDD": mdd,
        "mdd_start": pd.Timestamp(peak).date().isoformat(),
        "mdd_end": pd.Timestamp(trough).date().isoformat(),
        "sharpe": sharpe,
        "calmar": calmar,
    }


def summarize_window(
    returns: pd.DataFrame,
    label: str,
    start: pd.Timestamp,
    end: pd.Timestamp,
    annualization_basis: str,
) -> pd.DataFrame:
    window = returns[(returns["date"] >= start) & (returns["date"] <= end)].copy()
    window = window.set_index("date")
    rows: list[dict[str, object]] = []
    for variant in VARIANT_ORDER:
        row = metrics_from_returns(window[variant], label, start, end, annualization_basis)
        row["variant"] = variant
        rows.append(row)
    return pd.DataFrame(rows)


def time_slice_summary(returns: pd.DataFrame) -> pd.DataFrame:
    frames: list[pd.DataFrame] = []
    for label, (start, end) in TIME_SLICES.items():
        frames.append(
            summarize_window(
                returns,
                label=label,
                start=pd.Timestamp(start),
                end=pd.Timestamp(end),
                annualization_basis="calendar",
            )
        )
    return pd.concat(frames, ignore_index=True)


def rolling_3y_summary(returns: pd.DataFrame) -> pd.DataFrame:
    years = sorted(pd.to_datetime(returns["date"]).dt.year.unique())
    frames: list[pd.DataFrame] = []
    for start_year in years:
        end_year = start_year + 2
        if start_year > 2024:
            continue
        label = f"{start_year}_{min(end_year, 2026)}"
        frames.append(
            summarize_window(
                returns,
                label=label,
                start=pd.Timestamp(f"{start_year}-01-01"),
                end=pd.Timestamp(f"{min(end_year, 2026)}-12-31")
                if end_year < 2026
                else pd.Timestamp(END_DATE_FROZEN),
                annualization_basis="calendar",
            )
        )
    return pd.concat(frames, ignore_index=True)


def leave_one_year_out_summary(returns: pd.DataFrame) -> pd.DataFrame:
    data = returns.copy()
    data["year"] = pd.to_datetime(data["date"]).dt.year
    years = sorted(data["year"].unique())
    rows: list[pd.DataFrame] = []
    for year in years:
        subset = data[data["year"] != year].drop(columns=["year"]).copy()
        subset = subset.set_index("date")
        output_rows: list[dict[str, object]] = []
        for variant in VARIANT_ORDER:
            metrics = metrics_from_returns(
                subset[variant],
                label=f"exclude_{year}",
                requested_start=pd.Timestamp(data["date"].min()),
                requested_end=pd.Timestamp(data["date"].max()),
                annualization_basis="trading_days",
            )
            metrics["excluded_year"] = int(year)
            metrics["variant"] = variant
            output_rows.append(metrics)
        rows.append(pd.DataFrame(output_rows))
    return pd.concat(rows, ignore_index=True)


def spread_table(summary: pd.DataFrame, label_col: str) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for label, group in summary.groupby(label_col, sort=False):
        indexed = group.set_index("variant")
        for spread, current, previous in PAIR_ORDER:
            if current not in indexed.index or previous not in indexed.index:
                continue
            rows.append(
                {
                    label_col: label,
                    "spread": spread,
                    "current_variant": current,
                    "previous_variant": previous,
                    "annual_ret_delta": float(indexed.loc[current, "annual_ret"] - indexed.loc[previous, "annual_ret"]),
                    "total_ret_delta": float(indexed.loc[current, "total_ret"] - indexed.loc[previous, "total_ret"]),
                    "mdd_improvement": float(indexed.loc[current, "MDD"] - indexed.loc[previous, "MDD"]),
                    "sharpe_delta": float(indexed.loc[current, "sharpe"] - indexed.loc[previous, "sharpe"]),
                    "calmar_delta": float(indexed.loc[current, "calmar"] - indexed.loc[previous, "calmar"]),
                }
            )
    return pd.DataFrame(rows)


def annual_marginal_concentration(annual_marginal: pd.DataFrame) -> pd.DataFrame:
    layers = [col for col in annual_marginal.columns if col != "year"]
    rows: list[dict[str, object]] = []
    for layer in layers:
        values = annual_marginal[["year", layer]].copy()
        values[layer] = pd.to_numeric(values[layer], errors="coerce")
        positive = values[values[layer] > 0]
        negative = values[values[layer] < 0]
        abs_sum = float(values[layer].abs().sum())
        pos_sum = float(positive[layer].sum())
        largest_pos = positive.sort_values(layer, ascending=False).head(1)
        largest_abs = values.assign(abs_value=values[layer].abs()).sort_values("abs_value", ascending=False).head(1)
        rows.append(
            {
                "layer": layer,
                "mean_annual_delta": float(values[layer].mean()),
                "median_annual_delta": float(values[layer].median()),
                "positive_years": int(len(positive)),
                "negative_years": int(len(negative)),
                "zero_years": int((values[layer] == 0).sum()),
                "sum_positive_delta": pos_sum,
                "sum_negative_delta": float(negative[layer].sum()),
                "largest_positive_year": int(largest_pos["year"].iloc[0]) if not largest_pos.empty else None,
                "largest_positive_delta": float(largest_pos[layer].iloc[0]) if not largest_pos.empty else np.nan,
                "largest_positive_share_of_positive": float(largest_pos[layer].iloc[0] / pos_sum) if not largest_pos.empty and pos_sum > 0 else np.nan,
                "largest_abs_year": int(largest_abs["year"].iloc[0]) if not largest_abs.empty else None,
                "largest_abs_delta": float(largest_abs[layer].iloc[0]) if not largest_abs.empty else np.nan,
                "largest_abs_share_of_abs_sum": float(largest_abs["abs_value"].iloc[0] / abs_sum) if abs_sum > 0 else np.nan,
            }
        )
    return pd.DataFrame(rows)


def key_values(
    time_spreads: pd.DataFrame,
    loo_spreads: pd.DataFrame,
    concentration: pd.DataFrame,
) -> dict[str, object]:
    full = time_spreads[time_spreads["label"] == "full"].set_index("spread")
    post_2015 = time_spreads[time_spreads["label"] == "post_2015"].set_index("spread")
    post_2021 = time_spreads[time_spreads["label"] == "post_2021"].set_index("spread")
    v5_v4_loo = loo_spreads[loo_spreads["spread"] == "V5_minus_V4"]
    v5_v3_loo = loo_spreads[loo_spreads["spread"] == "V5_minus_V3"]
    v4_v3_loo = loo_spreads[loo_spreads["spread"] == "V4_minus_V3"]
    conc = concentration.set_index("layer")
    return {
        "full_v5_minus_v3_annual_delta": float(full.loc["V5_minus_V3", "annual_ret_delta"]),
        "full_v5_minus_v4_mdd_improvement": float(full.loc["V5_minus_V4", "mdd_improvement"]),
        "post_2015_v5_minus_v4_mdd_improvement": float(post_2015.loc["V5_minus_V4", "mdd_improvement"]),
        "post_2021_v5_minus_v4_mdd_improvement": float(post_2021.loc["V5_minus_V4", "mdd_improvement"]),
        "leave_one_year_v5_minus_v4_mdd_improvement_min": float(v5_v4_loo["mdd_improvement"].min()),
        "leave_one_year_v5_minus_v4_mdd_improvement_max": float(v5_v4_loo["mdd_improvement"].max()),
        "leave_one_year_v5_minus_v3_annual_delta_min": float(v5_v3_loo["annual_ret_delta"].min()),
        "leave_one_year_v4_minus_v3_annual_delta_min": float(v4_v3_loo["annual_ret_delta"].min()),
        "v3_minus_v2_largest_positive_year": int(conc.loc["V3_minus_V2", "largest_positive_year"]),
        "v3_minus_v2_largest_positive_share": float(conc.loc["V3_minus_V2", "largest_positive_share_of_positive"]),
        "v4_minus_v3_largest_positive_year": int(conc.loc["V4_minus_V3", "largest_positive_year"]),
        "v4_minus_v3_largest_positive_share": float(conc.loc["V4_minus_V3", "largest_positive_share_of_positive"]),
        "v5_minus_v4_largest_abs_year": int(conc.loc["V5_minus_V4", "largest_abs_year"]),
        "v5_minus_v4_largest_abs_delta": float(conc.loc["V5_minus_V4", "largest_abs_delta"]),
        "v5_minus_v4_largest_abs_share": float(conc.loc["V5_minus_V4", "largest_abs_share_of_abs_sum"]),
    }


def write_memo(
    output_dir: Path,
    time_summary: pd.DataFrame,
    time_spreads: pd.DataFrame,
    loo_spreads: pd.DataFrame,
    concentration: pd.DataFrame,
) -> None:
    values = key_values(time_spreads, loo_spreads, concentration)
    recent = time_summary[(time_summary["label"] == "recent_2025_2026") & (time_summary["variant"] == "V5_full_D_rulec_clean")].iloc[0]
    text = f"""# D策略基线时间鲁棒性 V1 备忘录

## 目的

本次运行检验 Step 2 归因结论在时间切片、滚动 3 年窗口和 leave-one-year-out 样本下是否稳定。
本分析只使用已冻结 V0-V5 归因的日净值序列，不重新优化参数，也不新增规则。

## 分析性质

探索性辅助分析。该时间鲁棒性检查不是原 Step 2/Step 3 预注册主链的一部分，不作为参数调整、扩池或新增风控机制的依据。
它的用途是帮助解释归因结论的时间集中度和样本依赖性；若未来要把它纳入正式研究链，需要单独预注册判定标准。

## 关键结果

- 全样本 V5 相比 V3 的年化收益增量：{pct(values['full_v5_minus_v3_annual_delta'])}。
- 全样本 V5 相比 V4 的 MDD 改善：{pct(values['full_v5_minus_v4_mdd_improvement'])}。
- 去掉 2015 后，V5 相比 V4 的 MDD 改善：{pct(values['post_2015_v5_minus_v4_mdd_improvement'])}。
- 2022 年以后，V5 相比 V4 的 MDD 改善：{pct(values['post_2021_v5_minus_v4_mdd_improvement'])}。
- leave-one-year-out 下，V5 相比 V4 的 MDD 改善区间：{pct(values['leave_one_year_v5_minus_v4_mdd_improvement_min'])} 至 {pct(values['leave_one_year_v5_minus_v4_mdd_improvement_max'])}。
- leave-one-year-out 下，V5 相比 V3 的年化收益增量最小值：{pct(values['leave_one_year_v5_minus_v3_annual_delta_min'])}。
- recent_2025_2026 切片下，V5 年化收益：{pct(recent['annual_ret'])}；MDD：{pct(recent['MDD'])}；Sharpe：{recent['sharpe']:.2f}。

## 关键口径说明

- `recent_2025_2026` 不是 2025 单年，而是 {recent['effective_start']} 至 {recent['effective_end']} 的区间切片；{pct(recent['annual_ret'])} 是该区间按日净值复合后的年化收益，区间总收益为 {pct(recent['total_ret'])}，交易日数为 {int(recent['n_trading_days'])}。
- `V5_minus_V4` 的 {values['v5_minus_v4_largest_abs_share']:.1%} 是年度收益边际贡献的绝对值集中度，不是 MDD 改善集中度。对应年份是 {values['v5_minus_v4_largest_abs_year']}，年度收益边际为 {pct(values['v5_minus_v4_largest_abs_delta'])}。
- `attribution_stress_windows.csv` 当前没有 `2025_full` 压力窗口；其中 `2026_ytd` 是 2026-01-01 至 2026-06-09，不代表 2025 年。因此，2025 年有收益边际贡献，而已列压力窗口没有显示 2025 全年 MDD 改善，并不矛盾。

## 集中度诊断

- V3-V2 最大正向年度边际来自 {values['v3_minus_v2_largest_positive_year']}，占正向年度边际总和的 {values['v3_minus_v2_largest_positive_share']:.1%}。
- V4-V3 最大正向年度边际来自 {values['v4_minus_v3_largest_positive_year']}，占正向年度边际总和的 {values['v4_minus_v3_largest_positive_share']:.1%}。
- V5-V4 最大绝对年度边际来自 {values['v5_minus_v4_largest_abs_year']}，占绝对年度边际总和的 {values['v5_minus_v4_largest_abs_share']:.1%}。

## 解释规则

如果 V5 在 leave-one-year-out 样本中仍保持 V5-V3 年化收益正差，则完整策略的收益优势不依赖单一日历年。
如果去掉早期暴跌年份或从后续年份开始后 V5-V4 的 MDD 改善消失，则 RuleC_clean 应主要被视为尾部事件修复，而不是广义收益引擎。
如果 V4-V3 在多个窗口转负，说明熊市轮动具有机会型特征，在扩 ETF 池前需要继续监控。

## 输出文件

- `time_slice_summary.csv`
- `time_slice_key_spreads.csv`
- `rolling_3y_summary.csv`
- `rolling_3y_key_spreads.csv`
- `leave_one_year_out_summary.csv`
- `leave_one_year_out_key_spreads.csv`
- `annual_marginal_concentration.csv`
- `time_robustness_check.json`
"""
    (output_dir / "decision_memo.md").write_text(text, encoding="utf-8-sig")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run time robustness checks for D baseline attribution variants.")
    parser.add_argument("--input-dir", type=Path, default=ATTRIBUTION_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    ensure_output_dir(args.output_dir)
    nav = load_nav_series(args.input_dir)
    annual_marginal = load_annual_marginal(args.input_dir)
    returns = returns_from_nav(nav)

    time_summary = time_slice_summary(returns)
    time_spreads = spread_table(time_summary, "label")
    rolling_summary = rolling_3y_summary(returns)
    rolling_spreads = spread_table(rolling_summary, "label")
    loo_summary = leave_one_year_out_summary(returns)
    loo_spreads = spread_table(loo_summary, "label")
    concentration = annual_marginal_concentration(annual_marginal)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    time_summary.to_csv(args.output_dir / "time_slice_summary.csv", index=False, encoding="utf-8")
    time_spreads.to_csv(args.output_dir / "time_slice_key_spreads.csv", index=False, encoding="utf-8")
    rolling_summary.to_csv(args.output_dir / "rolling_3y_summary.csv", index=False, encoding="utf-8")
    rolling_spreads.to_csv(args.output_dir / "rolling_3y_key_spreads.csv", index=False, encoding="utf-8")
    loo_summary.to_csv(args.output_dir / "leave_one_year_out_summary.csv", index=False, encoding="utf-8")
    loo_spreads.to_csv(args.output_dir / "leave_one_year_out_key_spreads.csv", index=False, encoding="utf-8")
    concentration.to_csv(args.output_dir / "annual_marginal_concentration.csv", index=False, encoding="utf-8")

    check = {
        "pass": True,
        "input_dir": str(args.input_dir),
        "output_dir": str(args.output_dir),
        "end_date": END_DATE_FROZEN,
        "nav_rows": int(len(nav)),
        "return_rows": int(len(returns)),
        "variants": VARIANT_ORDER,
        "time_slices": list(TIME_SLICES.keys()),
    }
    with (args.output_dir / "time_robustness_check.json").open("w", encoding="utf-8") as f:
        json.dump(check, f, ensure_ascii=False, indent=2)
    write_memo(args.output_dir, time_summary, time_spreads, loo_spreads, concentration)

    show = time_spreads[
        (time_spreads["label"].isin(["full", "post_2015", "post_2021", "recent_2025_2026"]))
        & (time_spreads["spread"].isin(["V5_minus_V3", "V5_minus_V4", "V4_minus_V3"]))
    ].copy()
    for col in ["annual_ret_delta", "mdd_improvement"]:
        show[col] = show[col].map(pct)
    print("=== Time robustness key spreads ===")
    print(show[["label", "spread", "annual_ret_delta", "mdd_improvement"]].to_string(index=False))
    print(f"\noutputs={args.output_dir}")


if __name__ == "__main__":
    main()
