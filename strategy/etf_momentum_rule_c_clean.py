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
from strategy.etf_momentum_portfolio import D_WEIGHT, SB1_WEIGHT, load_sb1_prices, run_sb1, summarize_nav
from strategy.etf_momentum_rotation import (
    COST_ONE_WAY,
    END_DATE,
    INITIAL_CAPITAL,
    MOMENTUM_WINDOW,
    START_DATE,
    annual_returns,
    load_price_panel,
    pct,
    save_table_png,
)
from strategy.etf_momentum_rotation_compare import run_variant_d
from strategy.etf_momentum_rule_c import (
    OVERHEAT_THRESHOLD,
    combine_with_sb1,
    current_overheat_status,
    format_summary_table,
    overheat_forward_stats,
    run_variant_c,
    summary_row,
)


DEFAULT_OUTPUT_DIR = RESEARCH_OUTPUT_DIR / "etf_momentum_rule_c_v1"
OVERHEAT_CHECK_ETFS_CLEAN = {"510300", "510500", "159915"}


def annual_three_way(
    annual_d: pd.DataFrame,
    annual_c: pd.DataFrame,
    annual_clean: pd.DataFrame,
) -> pd.DataFrame:
    result = annual_d[["year", "strategy_ret"]].rename(columns={"strategy_ret": "D原版"})
    result = result.merge(
        annual_c[["year", "strategy_ret"]].rename(columns={"strategy_ret": "规则C"}),
        on="year",
        how="outer",
    )
    result = result.merge(
        annual_clean[["year", "strategy_ret"]].rename(columns={"strategy_ret": "规则C_clean"}),
        on="year",
        how="outer",
    )
    result = result.sort_values("year").reset_index(drop=True)
    result["clean_vs_d"] = result["规则C_clean"] - result["D原版"]
    return result


def format_annual(data: pd.DataFrame) -> pd.DataFrame:
    show = data.copy()
    for col in show.columns:
        if col != "year":
            show[col] = show[col].map(pct)
    return show


def difference_sources(annual: pd.DataFrame, overheat_full: pd.DataFrame) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    frame = annual.copy()
    frame["c_minus_clean"] = frame["规则C"] - frame["规则C_clean"]
    if overheat_full.empty:
        trigger_years = pd.DataFrame(columns=["year", "count_510500"])
    else:
        temp = overheat_full.copy()
        temp["year"] = pd.to_datetime(temp["signal_date"]).dt.year
        trigger_years = (
            temp[temp["code"] == "510500"]
            .groupby("year")
            .size()
            .rename("count_510500")
            .reset_index()
        )
    count_map = dict(zip(trigger_years["year"], trigger_years["count_510500"])) if not trigger_years.empty else {}
    changed = frame[frame["c_minus_clean"].abs() > 1e-12]
    for _, row in changed.iterrows():
        year = int(row["year"])
        count = int(count_map.get(year, 0))
        if count > 0:
            reason = f"规则C与clean均包含510500过热检查；年度差异需检查交易路径/浮点误差，510500触发{count}次"
        else:
            reason = "无510500过热触发；差异需检查交易路径/浮点误差"
        rows.append(
            {
                "year": year,
                "rule_c": float(row["规则C"]),
                "rule_c_clean": float(row["规则C_clean"]),
                "diff_c_minus_clean": float(row["c_minus_clean"]),
                "count_510500_overheat_full": count,
                "reason": reason,
            }
        )
    return pd.DataFrame(rows)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Compare D, full Rule C, and Rule C clean with governed 510500 overheat checks.")
    parser.add_argument("--price-dir", type=Path, default=TDX_DAILY_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--start-date", default=START_DATE)
    parser.add_argument("--end-date", default=END_DATE)
    parser.add_argument("--momentum-window", type=int, default=MOMENTUM_WINDOW)
    parser.add_argument("--cost-one-way", type=float, default=COST_ONE_WAY)
    parser.add_argument("--initial-capital", type=float, default=INITIAL_CAPITAL)
    parser.add_argument("--pre-bond-proxy-code", default=None)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    output_dir: Path = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    start = pd.Timestamp(args.start_date)
    end = pd.Timestamp(args.end_date)

    open_panel, close_panel = load_price_panel(args.price_dir, start, end)
    nav_d, trades_d, annual_d, summary_d, key_stats_d = run_variant_d(
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=end,
        momentum_window=args.momentum_window,
        cost_one_way=args.cost_one_way,
        initial_capital=args.initial_capital,
    )
    nav_c, trades_c, annual_c, summary_c, overheat_c, _legs_c = run_variant_c(
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=end,
        momentum_window=args.momentum_window,
        cost_one_way=args.cost_one_way,
        initial_capital=args.initial_capital,
    )
    nav_clean, trades_clean, annual_clean, summary_clean, overheat_clean, legs_clean = run_variant_c(
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=end,
        momentum_window=args.momentum_window,
        cost_one_way=args.cost_one_way,
        initial_capital=args.initial_capital,
        overheat_check_etfs=OVERHEAT_CHECK_ETFS_CLEAN,
    )

    calendar = pd.DatetimeIndex(nav_d["date"])
    pre_bond_proxy_code = str(args.pre_bond_proxy_code).strip() if args.pre_bond_proxy_code else None
    sb1_open, sb1_close, sb1_coverage = load_sb1_prices(
        args.price_dir,
        calendar,
        extra_codes=[pre_bond_proxy_code] if pre_bond_proxy_code else None,
    )
    benchmark_nav = nav_d.set_index("date")["benchmark_nav"]
    sb1 = run_sb1(
        open_panel=sb1_open,
        close_panel=sb1_close,
        benchmark_nav=benchmark_nav,
        initial_capital=args.initial_capital,
        cost_rate=args.cost_one_way,
        start=start,
        end=end,
        coverage=sb1_coverage,
        pre_bond_proxy_code=pre_bond_proxy_code,
    )
    portfolio_d = combine_with_sb1(nav_d, sb1.nav)
    portfolio_clean = combine_with_sb1(nav_clean, sb1.nav)
    summary_portfolio_d = summarize_nav(portfolio_d, n_trades=int(summary_d["n_total_trades"]) + sb1.rebalance_count)
    summary_portfolio_clean = summarize_nav(portfolio_clean, n_trades=int(summary_clean["n_total_trades"]) + sb1.rebalance_count)

    three_way = pd.DataFrame(
        [
            summary_row("D原版", summary_d),
            summary_row("规则C（含510500）", summary_c),
            summary_row("规则C_clean", summary_clean),
        ]
    )
    annual = annual_three_way(annual_d, annual_c, annual_clean)
    diff_sources = difference_sources(annual, overheat_c)
    portfolio_compare = pd.DataFrame(
        [
            summary_row("D70+SB30原版", summary_portfolio_d),
            summary_row("规则C_clean_70+SB30", summary_portfolio_clean),
        ]
    )
    current = current_overheat_status(close_panel)
    current_clean = current[current["code"].isin(sorted(OVERHEAT_CHECK_ETFS_CLEAN))].copy()
    fwd_clean = overheat_forward_stats(overheat_clean, open_panel)

    nav_clean.to_csv(output_dir / "rule_c_clean_nav_daily.csv", index=False, encoding="utf-8")
    trades_clean.to_csv(output_dir / "rule_c_clean_trades.csv", index=False, encoding="utf-8")
    legs_clean.to_csv(output_dir / "rule_c_clean_trade_legs.csv", index=False, encoding="utf-8")
    annual_clean.to_csv(output_dir / "rule_c_clean_annual_returns.csv", index=False, encoding="utf-8")
    overheat_clean.to_csv(output_dir / "rule_c_clean_overheat_triggers.csv", index=False, encoding="utf-8")
    three_way.to_csv(output_dir / "d_rule_c_clean_three_way_summary.csv", index=False, encoding="utf-8")
    annual.to_csv(output_dir / "d_rule_c_clean_three_way_annual_returns.csv", index=False, encoding="utf-8")
    diff_sources.to_csv(output_dir / "rule_c_vs_clean_difference_sources.csv", index=False, encoding="utf-8")
    portfolio_compare.to_csv(output_dir / "portfolio_rule_c_clean_summary.csv", index=False, encoding="utf-8")
    current_clean.to_csv(output_dir / "current_overheat_status_clean.csv", index=False, encoding="utf-8")
    fwd_clean.to_csv(output_dir / "rule_c_clean_overheat_forward20_stats.csv", index=False, encoding="utf-8")
    save_table_png(format_summary_table(three_way), output_dir / "d_rule_c_clean_three_way_summary_table.png", "D vs Rule C vs Clean")
    save_table_png(format_annual(annual), output_dir / "d_rule_c_clean_three_way_annual_table.png", "Annual Returns")

    summary_json = {
        "clean_definition": {
            "overheat_threshold": OVERHEAT_THRESHOLD,
            "overheat_check_etfs": sorted(OVERHEAT_CHECK_ETFS_CLEAN),
            "excluded_from_overheat_check": [],
            "note": "510500 is included after official 2015 split adjustment is governed in the TDX daily parquet writer.",
        },
        "d_original": {**summary_d, **key_stats_d},
        "rule_c_full": summary_c,
        "rule_c_clean": summary_clean,
        "portfolio_d_original": summary_portfolio_d,
        "portfolio_rule_c_clean": summary_portfolio_clean,
        "sb1_coverage": sb1_coverage,
    }
    with (output_dir / "rule_c_clean_summary.json").open("w", encoding="utf-8") as f:
        json.dump(summary_json, f, ensure_ascii=False, indent=2)

    print("\n=== D原版 vs 规则C vs 规则C_clean ===")
    print(format_summary_table(three_way).to_string(index=False))

    print("\n=== 年度收益三方对比 ===")
    print(format_annual(annual).to_string(index=False))

    print("\n=== 规则C_clean过热触发统计 ===")
    counts = overheat_clean["code"].value_counts().sort_index() if not overheat_clean.empty else pd.Series(dtype="int64")
    print(f"总触发次数：{int(counts.sum())}次")
    for code in ["510300", "510500", "159915"]:
        print(f"  {code}触发：{int(counts.get(code, 0))}次")

    print("\n当前状态（按本地最新交易日）：")
    current_show = current_clean.copy()
    current_show["close"] = current_show["close"].map(lambda x: f"{x:.3f}")
    current_show["ma200"] = current_show["ma200"].map(lambda x: f"{x:.3f}")
    current_show["distance_to_ma200"] = current_show["distance_to_ma200"].map(pct)
    print(current_show.to_string(index=False))

    print("\n=== 规则C vs 规则C_clean的差异来源 ===")
    if diff_sources.empty:
        print("两版本年度收益无差异。")
    else:
        diff_show = diff_sources.copy()
        for col in ["rule_c", "rule_c_clean", "diff_c_minus_clean"]:
            diff_show[col] = diff_show[col].map(pct)
        print(diff_show.to_string(index=False))

    print("\n=== 组合层面 ===")
    print(format_summary_table(portfolio_compare).to_string(index=False))

    mdd_improvement = summary_clean["MDD"] - summary_d["MDD"]
    annual_cost = summary_clean["annual_ret"] - summary_d["annual_ret"]
    print("\n=== 关键结论 ===")
    print(f"规则C_clean年化差异 vs D：{annual_cost * 100:+.2f}%")
    print(f"规则C_clean MDD改善 vs D：{mdd_improvement * 100:+.2f}%")
    triggered_codes = current_clean[current_clean["overheat"]]["code"].astype(str).tolist()
    print(f"当前过热触发ETF：{', '.join(triggered_codes) if triggered_codes else '无'}")
    print(f"\noutputs={output_dir}")


if __name__ == "__main__":
    main()
