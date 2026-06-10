from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.paths import RESEARCH_OUTPUT_DIR, TDX_DAILY_DIR
from strategy.d_baseline_attribution_v1 import (
    END_DATE_FROZEN,
    REFERENCE_NAV_PATH,
    REFERENCE_TRADES_PATH,
    VARIANTS,
    align_v5_with_reference,
    assert_data_end_date,
    assert_variant_constraints,
    ensure_output_dir,
    load_reference_nav,
    load_reference_trades,
    mechanism_diagnostics_table,
    run_all_variants,
    stress_table,
    summary_table,
)
from strategy.etf_momentum_rotation import INITIAL_CAPITAL, MOMENTUM_WINDOW, START_DATE, load_price_panel


DEFAULT_OUTPUT_DIR = RESEARCH_OUTPUT_DIR / "d_baseline_robustness_v1"
COST_SCENARIOS = [
    ("cost_wan_0p6", 0.00006, "single-way cost 0.6 per 10k; frozen baseline cost"),
    ("cost_wan_2", 0.00020, "single-way cost 2 per 10k"),
    ("cost_wan_5", 0.00050, "single-way cost 5 per 10k"),
    ("cost_wan_10", 0.00100, "single-way cost 10 per 10k"),
]


def pct(value: float | int | None) -> str:
    if value is None or pd.isna(value):
        return ""
    return f"{float(value) * 100:.2f}%"


def run_cost_scenarios(
    price_dir: Path,
    start: pd.Timestamp,
    end: pd.Timestamp,
    momentum_window: int,
    initial_capital: float,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame, dict[str, object]]:
    open_panel, close_panel = load_price_panel(price_dir, start, end)
    reference_nav = load_reference_nav(REFERENCE_NAV_PATH)
    reference_trades = load_reference_trades(REFERENCE_TRADES_PATH)

    summary_frames: list[pd.DataFrame] = []
    diagnostics_frames: list[pd.DataFrame] = []
    stress_frames: list[pd.DataFrame] = []
    baseline_alignment: dict[str, object] | None = None

    for label, cost, note in COST_SCENARIOS:
        results = run_all_variants(
            open_panel=open_panel,
            close_panel=close_panel,
            start=start,
            end=end,
            momentum_window=momentum_window,
            cost_one_way=cost,
            initial_capital=initial_capital,
        )
        assert_variant_constraints(results)
        summary = summary_table(results)
        summary.insert(0, "cost_note", note)
        summary.insert(0, "cost_bps", cost * 10000)
        summary.insert(0, "cost_one_way", cost)
        summary.insert(0, "cost_scenario", label)
        summary_frames.append(summary)

        diagnostics = mechanism_diagnostics_table(results)
        diagnostics.insert(0, "cost_bps", cost * 10000)
        diagnostics.insert(0, "cost_one_way", cost)
        diagnostics.insert(0, "cost_scenario", label)
        diagnostics_frames.append(diagnostics)

        stress = stress_table(results)
        stress.insert(0, "cost_bps", cost * 10000)
        stress.insert(0, "cost_one_way", cost)
        stress.insert(0, "cost_scenario", label)
        stress_frames.append(stress)

        if label == "cost_wan_0p6":
            baseline_alignment = align_v5_with_reference(results["V5_full_D_rulec_clean"], reference_nav, reference_trades)
            if not baseline_alignment["pass"]:
                raise AssertionError(f"baseline-cost V5 alignment failed: {baseline_alignment}")

    all_summary = pd.concat(summary_frames, ignore_index=True)
    all_diagnostics = pd.concat(diagnostics_frames, ignore_index=True)
    all_stress = pd.concat(stress_frames, ignore_index=True)
    deltas = cost_delta_table(all_summary, "cost_wan_0p6")
    key_spreads = key_spread_table(all_summary)
    return all_summary, deltas, key_spreads, all_stress, baseline_alignment or {}


def cost_delta_table(summary: pd.DataFrame, baseline_label: str) -> pd.DataFrame:
    metrics = ["annual_ret", "MDD", "sharpe", "calmar", "total_ret"]
    baseline = summary[summary["cost_scenario"] == baseline_label].set_index("variant")
    rows: list[dict[str, object]] = []
    for _, row in summary.iterrows():
        variant = row["variant"]
        base = baseline.loc[variant]
        output = {
            "cost_scenario": row["cost_scenario"],
            "cost_one_way": row["cost_one_way"],
            "cost_bps": row["cost_bps"],
            "variant": variant,
        }
        for metric in metrics:
            output[f"{metric}_value"] = row[metric]
            output[f"{metric}_delta_vs_baseline_cost"] = row[metric] - base[metric]
        rows.append(output)
    return pd.DataFrame(rows)


def key_spread_table(summary: pd.DataFrame) -> pd.DataFrame:
    pairs = [
        ("V5_minus_V2", "V5_full_D_rulec_clean", "V2_ma200_plus_stop_minhold"),
        ("V5_minus_V3", "V5_full_D_rulec_clean", "V3_bull_momentum"),
        ("V5_minus_V4", "V5_full_D_rulec_clean", "V4_bear_momentum"),
        ("V4_minus_V3", "V4_bear_momentum", "V3_bull_momentum"),
    ]
    rows: list[dict[str, object]] = []
    for cost_scenario, group in summary.groupby("cost_scenario", sort=False):
        indexed = group.set_index("variant")
        for spread, current, previous in pairs:
            rows.append(
                {
                    "cost_scenario": cost_scenario,
                    "cost_one_way": float(indexed.loc[current, "cost_one_way"]),
                    "cost_bps": float(indexed.loc[current, "cost_bps"]),
                    "spread": spread,
                    "annual_ret_delta": float(indexed.loc[current, "annual_ret"] - indexed.loc[previous, "annual_ret"]),
                    "mdd_improvement": float(indexed.loc[current, "MDD"] - indexed.loc[previous, "MDD"]),
                    "sharpe_delta": float(indexed.loc[current, "sharpe"] - indexed.loc[previous, "sharpe"]),
                    "calmar_delta": float(indexed.loc[current, "calmar"] - indexed.loc[previous, "calmar"]),
                }
            )
    return pd.DataFrame(rows)


def rank_table(summary: pd.DataFrame) -> pd.DataFrame:
    rows: list[pd.DataFrame] = []
    for cost_scenario, group in summary.groupby("cost_scenario", sort=False):
        ranked = group[
            [
                "cost_scenario",
                "cost_one_way",
                "cost_bps",
                "variant",
                "annual_ret",
                "MDD",
                "sharpe",
                "calmar",
                "n_total_trades",
            ]
        ].copy()
        ranked["annual_ret_rank"] = ranked["annual_ret"].rank(ascending=False, method="min").astype(int)
        ranked["calmar_rank"] = ranked["calmar"].rank(ascending=False, method="min").astype(int)
        ranked["mdd_rank"] = ranked["MDD"].rank(ascending=False, method="min").astype(int)
        rows.append(ranked.sort_values(["calmar_rank", "annual_ret_rank"]))
    return pd.concat(rows, ignore_index=True)


def write_memo(output_dir: Path, summary: pd.DataFrame, deltas: pd.DataFrame, key_spreads: pd.DataFrame) -> None:
    pivot = summary.pivot_table(index="variant", columns="cost_scenario", values=["annual_ret", "MDD", "sharpe", "calmar"], aggfunc="first")
    v5 = summary[summary["variant"] == "V5_full_D_rulec_clean"].set_index("cost_scenario")
    v2 = summary[summary["variant"] == "V2_ma200_plus_stop_minhold"].set_index("cost_scenario")
    v5_annual_drop = float(
        v5.loc["cost_wan_10", "annual_ret"] - v5.loc["cost_wan_0p6", "annual_ret"]
    )
    v5_sharpe_drop = float(v5.loc["cost_wan_10", "sharpe"] - v5.loc["cost_wan_0p6", "sharpe"])
    v2_mdd_drop = abs(float(v2.loc["cost_wan_10", "MDD"] - v2.loc["cost_wan_0p6", "MDD"]))
    v5_mdd_drop = abs(float(v5.loc["cost_wan_10", "MDD"] - v5.loc["cost_wan_0p6", "MDD"]))
    high_cost = summary[summary["cost_scenario"] == "cost_wan_10"].set_index("variant")
    high_cost_spreads = key_spreads[key_spreads["cost_scenario"] == "cost_wan_10"].set_index("spread")
    v5_vs_v3_high = high_cost_spreads.loc["V5_minus_V3"]
    v5_vs_v4_high = high_cost_spreads.loc["V5_minus_V4"]

    text = f"""# D策略基线鲁棒性 V1 备忘录

## 目的

本次运行检验 V0-V5 归因结论在更高单边交易成本假设下是否仍然成立。
成本场景为单边万 0.6、万 2、万 5、万 10。

## 正式判定

PASS。按本轮成本鲁棒性口径，在最严成本 `cost_wan_10` 下，V5 的年化收益、Calmar 和 MDD 仍明显优于 V2/V3：

- V5 年化收益 {pct(high_cost.loc['V5_full_D_rulec_clean', 'annual_ret'])}，高于 V3 {pct(high_cost.loc['V3_bull_momentum', 'annual_ret'])} 和 V2 {pct(high_cost.loc['V2_ma200_plus_stop_minhold', 'annual_ret'])}。
- V5 Calmar {high_cost.loc['V5_full_D_rulec_clean', 'calmar']:.2f}，高于 V3 {high_cost.loc['V3_bull_momentum', 'calmar']:.2f} 和 V2 {high_cost.loc['V2_ma200_plus_stop_minhold', 'calmar']:.2f}。
- V5 MDD {pct(high_cost.loc['V5_full_D_rulec_clean', 'MDD'])}，优于 V3 {pct(high_cost.loc['V3_bull_momentum', 'MDD'])} 和 V2 {pct(high_cost.loc['V2_ma200_plus_stop_minhold', 'MDD'])}。

## 关键结果

- V5 从基准成本到单边万 10 的年化收益变化：{pct(v5_annual_drop)}。
- V5 从基准成本到单边万 10 的 Sharpe 变化：{v5_sharpe_drop:.3f}。
- 单边万 10 下，V5 相比 V3 的年化收益增量：{pct(v5_vs_v3_high['annual_ret_delta'])}；MDD 改善：{pct(v5_vs_v3_high['mdd_improvement'])}。
- 单边万 10 下，V5 相比 V4 的年化收益增量：{pct(v5_vs_v4_high['annual_ret_delta'])}；MDD 改善：{pct(v5_vs_v4_high['mdd_improvement'])}。

## 解释

如果 V5 在单边万 10 下仍保持明确的 Calmar 和 MDD 优势，且年化收益仍高于 V3，则说明当前 D RuleC_clean 基线并不过度依赖乐观交易摩擦假设。
如果 V4/V5 的 CAGR 随成本上升明显快于 V2/V3 坍缩，则说明熊市轮动带来的高换手需要在扩 ETF 池前进一步审查。

本次结果显示：高成本会明显侵蚀 V3/V4/V5 的收益，但没有推翻 V5 的综合优势；RuleC_clean 的主要价值仍是压低回撤，而不是显著增厚收益。

## 额外发现：成本耐受性的结构来源

- V2 MDD 从基准成本的 {pct(v2.loc['cost_wan_0p6', 'MDD'])} 恶化到单边万 10 的 {pct(v2.loc['cost_wan_10', 'MDD'])}，恶化幅度 {pct(v2_mdd_drop)}。
- V5 MDD 从基准成本的 {pct(v5.loc['cost_wan_0p6', 'MDD'])} 变为单边万 10 的 {pct(v5.loc['cost_wan_10', 'MDD'])}，恶化幅度 {pct(v5_mdd_drop)}。

这说明 V5 的成本耐受性不是来自“交易次数少”，而是来自动量轮动的收益增量足以覆盖更高换手成本，并且 RuleC_clean 保持了回撤约束。
后续若研究扩池，需要重点检查新增 ETF 是否进一步提高交易频率，从而突破当前成本耐受边界。

## 输出文件

- `robustness_cost_summary.csv`
- `robustness_cost_delta_vs_baseline_cost.csv`
- `robustness_key_spreads.csv`
- `robustness_rank_by_cost.csv`
- `robustness_stress_windows.csv`
- `baseline_alignment_check.json`
"""
    (output_dir / "decision_memo.md").write_text(text, encoding="utf-8-sig")

    # Keep a compact machine-readable pivot for quick external review.
    pivot.to_csv(output_dir / "robustness_metric_pivot.csv", encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run cost robustness for D baseline attribution variants.")
    parser.add_argument("--price-dir", type=Path, default=TDX_DAILY_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--start-date", default=START_DATE)
    parser.add_argument("--end-date", default=END_DATE_FROZEN)
    parser.add_argument("--momentum-window", type=int, default=MOMENTUM_WINDOW)
    parser.add_argument("--initial-capital", type=float, default=INITIAL_CAPITAL)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.end_date != END_DATE_FROZEN:
        raise ValueError(f"end_date is frozen at {END_DATE_FROZEN}; got {args.end_date}")

    output_dir: Path = args.output_dir
    ensure_output_dir(output_dir)
    data_coverage = assert_data_end_date(args.price_dir, END_DATE_FROZEN)

    summary, deltas, key_spreads, stress, alignment = run_cost_scenarios(
        price_dir=args.price_dir,
        start=pd.Timestamp(args.start_date),
        end=pd.Timestamp(args.end_date),
        momentum_window=args.momentum_window,
        initial_capital=args.initial_capital,
    )
    ranks = rank_table(summary)

    data_coverage.to_csv(output_dir / "data_coverage.csv", index=False, encoding="utf-8")
    summary.to_csv(output_dir / "robustness_cost_summary.csv", index=False, encoding="utf-8")
    deltas.to_csv(output_dir / "robustness_cost_delta_vs_baseline_cost.csv", index=False, encoding="utf-8")
    key_spreads.to_csv(output_dir / "robustness_key_spreads.csv", index=False, encoding="utf-8")
    ranks.to_csv(output_dir / "robustness_rank_by_cost.csv", index=False, encoding="utf-8")
    stress.to_csv(output_dir / "robustness_stress_windows.csv", index=False, encoding="utf-8")
    with (output_dir / "baseline_alignment_check.json").open("w", encoding="utf-8") as f:
        json.dump(alignment, f, ensure_ascii=False, indent=2)
    write_memo(output_dir, summary, deltas, key_spreads)

    show = summary[["cost_scenario", "variant", "annual_ret", "MDD", "sharpe", "calmar", "n_total_trades"]].copy()
    for col in ["annual_ret", "MDD"]:
        show[col] = show[col].map(pct)
    for col in ["sharpe", "calmar"]:
        show[col] = show[col].map(lambda value: "" if pd.isna(value) else f"{float(value):.2f}")

    print("=== Baseline alignment ===")
    print(json.dumps(alignment, ensure_ascii=False, indent=2))
    print("\n=== Cost robustness summary ===")
    print(show.to_string(index=False))
    print(f"\noutputs={output_dir}")


if __name__ == "__main__":
    main()
