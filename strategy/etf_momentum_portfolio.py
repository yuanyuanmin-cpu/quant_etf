from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.paths import RESEARCH_OUTPUT_DIR, TDX_DAILY_DIR
from strategy.etf_momentum_rotation import (
    COST_ONE_WAY,
    END_DATE,
    INITIAL_CAPITAL,
    MOMENTUM_WINDOW,
    START_DATE,
    annual_returns,
    load_price,
    load_price_panel,
    max_drawdown_info,
    pct,
    performance_summary,
    resolve_price_file,
    save_table_png,
)
from strategy.etf_momentum_rotation_compare import VERSION_D, run_variant_d


DEFAULT_OUTPUT_DIR = RESEARCH_OUTPUT_DIR / "etf_momentum_portfolio_v1"
D_WEIGHT = 0.70
SB1_WEIGHT = 0.30
SB1_WEIGHTS = {
    "510300": 0.40,
    "518880": 0.20,
    "511260": 0.40,
}
SB1_NAMES = {
    "510300": "CSI 300 ETF",
    "518880": "Gold ETF",
    "511260": "10Y Treasury ETF",
    "511010": "Treasury ETF Proxy",
}
REBALANCE_MONTHS = {3, 6, 9, 12}
REBALANCE_THRESHOLD = 0.05


@dataclass
class Sb1Result:
    nav: pd.DataFrame
    trades: pd.DataFrame
    summary: dict[str, object]
    annual: pd.DataFrame
    rebalance_count: int
    data_notes: list[str]


def format_number_columns(data: pd.DataFrame) -> pd.DataFrame:
    show = data.copy()
    for col in ["annual_ret", "MDD", "calmar", "sharpe"]:
        if col not in show.columns:
            continue
        if col in {"annual_ret", "MDD"}:
            show[col] = show[col].map(pct)
        else:
            show[col] = show[col].map(lambda x: "" if pd.isna(x) else f"{float(x):.2f}")
    return show


def unique_codes(codes: list[str]) -> list[str]:
    result: list[str] = []
    for code in codes:
        if code and code not in result:
            result.append(code)
    return result


def load_sb1_prices(
    price_dir: Path,
    calendar: pd.DatetimeIndex,
    extra_codes: list[str] | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, dict[str, object]]]:
    frames: dict[str, pd.DataFrame] = {}
    coverage: dict[str, dict[str, object]] = {}
    codes = unique_codes(list(SB1_WEIGHTS) + (extra_codes or []))
    print("\n=== SB1 data coverage ===")
    for code in codes:
        path = resolve_price_file(price_dir, code)
        frame = load_price(path, code)
        if frame.empty:
            raise ValueError(f"empty SB1 price data: {code} {path}")
        first_date = pd.Timestamp(frame["date"].iloc[0])
        last_date = pd.Timestamp(frame["date"].iloc[-1])
        last_close = float(frame["close"].iloc[-1])
        print(f"{code} {SB1_NAMES.get(code, code)} file={path.name} rows={len(frame)} range={first_date.date()}~{last_date.date()} last_close={last_close:.4f}")
        coverage[code] = {
            "file": path.name,
            "rows": int(len(frame)),
            "start": first_date.date().isoformat(),
            "end": last_date.date().isoformat(),
            "last_close": last_close,
        }
        frames[code] = frame.set_index("date")[["open", "close"]]

    open_panel = pd.DataFrame(index=calendar)
    close_panel = pd.DataFrame(index=calendar)
    for code, frame in frames.items():
        aligned = frame.reindex(calendar)
        open_panel[code] = aligned["open"]
        close_panel[code] = aligned["close"]
    return open_panel, close_panel, coverage


def target_weights_for_date(date: pd.Timestamp, open_panel: pd.DataFrame, pre_bond_proxy_code: str | None) -> dict[str, float]:
    targets: dict[str, float] = {}
    unavailable_weight = 0.0
    for code, weight in SB1_WEIGHTS.items():
        if code == "511260" and pd.isna(open_panel.loc[date, code]):
            if pre_bond_proxy_code and pre_bond_proxy_code in open_panel.columns and not pd.isna(open_panel.loc[date, pre_bond_proxy_code]):
                targets[pre_bond_proxy_code] = targets.get(pre_bond_proxy_code, 0.0) + weight
            else:
                unavailable_weight += weight
        elif pd.isna(open_panel.loc[date, code]):
            unavailable_weight += weight
        else:
            targets[code] = weight
    if unavailable_weight > 0:
        targets["CASH"] = unavailable_weight
    return targets


def portfolio_value_at_close(date: pd.Timestamp, shares: dict[str, float], cash: float, close_panel: pd.DataFrame) -> float:
    value = float(cash)
    for code, qty in shares.items():
        price = close_panel.loc[date, code]
        if not pd.isna(price):
            value += float(qty) * float(price)
    return float(value)


def execute_rebalance(
    date: pd.Timestamp,
    event_type: str,
    shares: dict[str, float],
    cash: float,
    open_panel: pd.DataFrame,
    cost_rate: float,
    pre_bond_proxy_code: str | None,
) -> tuple[dict[str, float], float, list[dict[str, object]]]:
    prices = open_panel.loc[date]
    targets = target_weights_for_date(date, open_panel, pre_bond_proxy_code)
    tradable_codes = [
        code
        for code in sorted((set(targets) | set(shares)) - {"CASH"})
        if code in open_panel.columns and not pd.isna(prices[code])
    ]
    total_value = float(cash + sum(shares.get(code, 0.0) * float(prices[code]) for code in tradable_codes))
    target_values = {code: total_value * targets.get(code, 0.0) for code in tradable_codes}
    rows: list[dict[str, object]] = []

    for code in tradable_codes:
        price = float(prices[code])
        current_value = shares.get(code, 0.0) * price
        sell_value = current_value - target_values[code]
        if sell_value <= 1e-8:
            continue
        qty = min(shares.get(code, 0.0), sell_value / price)
        gross = qty * price
        cost = gross * cost_rate
        shares[code] = shares.get(code, 0.0) - qty
        cash += gross - cost
        rows.append(
            {
                "date": date.date().isoformat(),
                "event_type": event_type,
                "code": code,
                "action": "sell",
                "price": price,
                "shares": float(qty),
                "gross_value": float(gross),
                "cost": float(cost),
            }
        )

    for code in tradable_codes:
        price = float(prices[code])
        current_value = shares.get(code, 0.0) * price
        buy_value = target_values[code] - current_value
        if buy_value <= 1e-8:
            continue
        gross = min(buy_value, cash / (1.0 + cost_rate))
        if gross <= 1e-8:
            continue
        cost = gross * cost_rate
        qty = gross / price
        shares[code] = shares.get(code, 0.0) + qty
        cash -= gross + cost
        rows.append(
            {
                "date": date.date().isoformat(),
                "event_type": event_type,
                "code": code,
                "action": "buy",
                "price": price,
                "shares": float(qty),
                "gross_value": float(gross),
                "cost": float(cost),
            }
        )

    return shares, float(cash), rows


def is_quarter_end_signal(idx: int, dates: pd.DatetimeIndex) -> bool:
    date = dates[idx]
    if date.month not in REBALANCE_MONTHS:
        return False
    if idx + 1 >= len(dates):
        return False
    next_date = dates[idx + 1]
    return next_date.month != date.month


def rebalance_needed(
    date: pd.Timestamp,
    shares: dict[str, float],
    cash: float,
    close_panel: pd.DataFrame,
    open_panel: pd.DataFrame,
    pre_bond_proxy_code: str | None,
) -> bool:
    targets = target_weights_for_date(date, open_panel, pre_bond_proxy_code)
    value = portfolio_value_at_close(date, shares, cash, close_panel)
    if value <= 0:
        return False
    current_weights = {"CASH": cash / value}
    for code in sorted((set(shares) | set(targets)) - {"CASH"}):
        if code not in close_panel.columns:
            continue
        price = close_panel.loc[date, code]
        if pd.isna(price):
            continue
        current_weights[code] = shares.get(code, 0.0) * float(price) / value
    all_keys = set(targets) | set(current_weights)
    return any(abs(current_weights.get(key, 0.0) - targets.get(key, 0.0)) > REBALANCE_THRESHOLD for key in all_keys)


def run_sb1(
    open_panel: pd.DataFrame,
    close_panel: pd.DataFrame,
    benchmark_nav: pd.Series,
    initial_capital: float,
    cost_rate: float,
    start: pd.Timestamp,
    end: pd.Timestamp,
    coverage: dict[str, dict[str, object]],
    pre_bond_proxy_code: str | None,
) -> Sb1Result:
    dates = pd.DatetimeIndex([date for date in open_panel.index if start <= date <= end])
    if dates.empty:
        raise ValueError("no SB1 backtest dates")

    data_notes: list[str] = []
    first_date = dates[0]
    bond_start = pd.Timestamp(coverage["511260"]["start"])
    if bond_start > first_date:
        if pre_bond_proxy_code:
            proxy_start = pd.Timestamp(coverage[pre_bond_proxy_code]["start"])
            note = (
                f"511260 starts at {bond_start.date()}, later than {first_date.date()}; "
                f"before it becomes tradable, its 40% target sleeve uses {pre_bond_proxy_code} "
                f"as a sensitivity-test proxy when available. Proxy starts at {proxy_start.date()}."
            )
        else:
            note = (
                f"511260 starts at {bond_start.date()}, later than {first_date.date()}; "
                "before it becomes tradable, its 40% target sleeve is held as cash."
            )
        print(f"NOTE: {note}")
        data_notes.append(note)

    share_codes = unique_codes(list(SB1_WEIGHTS) + ([pre_bond_proxy_code] if pre_bond_proxy_code else []))
    shares = {code: 0.0 for code in share_codes}
    cash = float(initial_capital)
    trade_rows: list[dict[str, object]] = []
    nav_rows: list[dict[str, object]] = []
    pending_rebalance = True
    pending_event_type = "initial"
    rebalance_count = 0

    for idx, date in enumerate(dates):
        if pending_rebalance:
            shares, cash, rows = execute_rebalance(
                date=date,
                event_type=pending_event_type,
                shares=shares,
                cash=cash,
                open_panel=open_panel,
                cost_rate=cost_rate,
                pre_bond_proxy_code=pre_bond_proxy_code,
            )
            trade_rows.extend(rows)
            if pending_event_type == "rebalance" and rows:
                rebalance_count += 1
            pending_rebalance = False
            pending_event_type = "rebalance"

        value = portfolio_value_at_close(date, shares, cash, close_panel)
        nav_rows.append(
            {
                "date": date,
                "nav": float(value / initial_capital),
                "benchmark_nav": float(benchmark_nav.loc[date]),
                "hold_etf": "SB1",
            }
        )

        if is_quarter_end_signal(idx, dates) and rebalance_needed(date, shares, cash, close_panel, open_panel, pre_bond_proxy_code):
            pending_rebalance = True
            pending_event_type = "rebalance"

    nav = pd.DataFrame(nav_rows)
    nav["drawdown"] = nav["nav"] / nav["nav"].cummax() - 1.0
    nav = nav[["date", "nav", "drawdown", "benchmark_nav", "hold_etf"]]
    trades = pd.DataFrame(
        trade_rows,
        columns=["date", "event_type", "code", "action", "price", "shares", "gross_value", "cost"],
    )
    summary = summarize_nav(nav, n_trades=rebalance_count)
    annual = annual_returns(nav, trades.rename(columns={"date": "entry_date"}))
    return Sb1Result(nav, trades, summary, annual, rebalance_count, data_notes)


def summarize_nav(nav: pd.DataFrame, n_trades: int) -> dict[str, object]:
    first_date = pd.Timestamp(nav["date"].iloc[0])
    last_date = pd.Timestamp(nav["date"].iloc[-1])
    total_ret = float(nav["nav"].iloc[-1] - 1.0)
    years = max((last_date - first_date).days / 365.25, 1e-9)
    annual_ret = float(nav["nav"].iloc[-1] ** (1.0 / years) - 1.0)
    daily_ret = nav["nav"].pct_change().dropna()
    std = daily_ret.std(ddof=0)
    sharpe = float(daily_ret.mean() / std * math.sqrt(252.0)) if len(daily_ret) > 1 and std > 0 else np.nan
    mdd = max_drawdown_info(nav)
    calmar = float(annual_ret / abs(mdd["MDD"])) if mdd["MDD"] and not pd.isna(mdd["MDD"]) else np.nan
    return {
        "start_date": first_date.date().isoformat(),
        "end_date": last_date.date().isoformat(),
        "total_ret": total_ret,
        "annual_ret": annual_ret,
        "MDD": mdd["MDD"],
        "mdd_start": mdd["mdd_start"],
        "mdd_end": mdd["mdd_end"],
        "mdd_days": mdd["mdd_days"],
        "sharpe": sharpe,
        "calmar": calmar,
        "n_total_trades": int(n_trades),
    }


def annual_return_table(nav_map: dict[str, pd.DataFrame]) -> pd.DataFrame:
    result: pd.DataFrame | None = None
    for label, nav in nav_map.items():
        data = nav[["date", "nav"]].copy()
        data["year"] = data["date"].dt.year
        rows = []
        prev_nav = 1.0
        for year, group in data.groupby("year", sort=True):
            end_nav = float(group["nav"].iloc[-1])
            rows.append({"year": int(year), label: end_nav / prev_nav - 1.0})
            prev_nav = end_nav
        piece = pd.DataFrame(rows)
        result = piece if result is None else pd.merge(result, piece, on="year", how="outer")
    if result is None:
        return pd.DataFrame(columns=["year"])
    return result.sort_values("year").reset_index(drop=True)


def longest_losing_year_streak(annual: pd.DataFrame, col: str) -> tuple[int, str]:
    longest = 0
    current = 0
    best_start: int | None = None
    best_end: int | None = None
    current_start: int | None = None
    for _, row in annual.sort_values("year").iterrows():
        value = row[col]
        year = int(row["year"])
        if pd.notna(value) and float(value) < 0:
            if current == 0:
                current_start = year
            current += 1
            if current > longest:
                longest = current
                best_start = current_start
                best_end = year
        else:
            current = 0
            current_start = None
    if longest == 0 or best_start is None or best_end is None:
        return 0, ""
    if best_start == best_end:
        return longest, str(best_start)
    return longest, f"{best_start}~{best_end}"


def yearly_mdd(nav: pd.DataFrame, year: int) -> float:
    data = nav[nav["date"].dt.year == year].copy()
    if data.empty:
        return np.nan
    data["year_drawdown"] = data["nav"] / data["nav"].cummax() - 1.0
    return float(data["year_drawdown"].min())


def save_portfolio_chart(nav: pd.DataFrame, output: Path) -> None:
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(2, 1, figsize=(13, 8), sharex=True, gridspec_kw={"height_ratios": [2.2, 1]})
    axes[0].plot(nav["date"], nav["portfolio_nav"], label="D70 + SB1 30", color="#1f77b4", linewidth=1.5)
    axes[0].plot(nav["date"], nav["d_nav"], label="D Strategy", color="#ff7f0e", linewidth=1.15, alpha=0.9)
    axes[0].plot(nav["date"], nav["benchmark_nav"], label="510300 Buy & Hold", color="#2ca02c", linewidth=1.1, alpha=0.85)
    axes[0].set_ylabel("NAV")
    axes[0].grid(alpha=0.25)
    axes[0].legend(loc="upper left")

    axes[1].fill_between(nav["date"], nav["portfolio_drawdown"], 0, color="#d62728", alpha=0.35, label="Portfolio Drawdown")
    axes[1].set_ylabel("Drawdown")
    axes[1].grid(alpha=0.25)
    axes[1].legend(loc="lower left")

    fig.suptitle("ETF Momentum Portfolio v1", fontsize=14, fontweight="bold")
    fig.tight_layout()
    fig.savefig(output, dpi=180, bbox_inches="tight")
    plt.close(fig)


def comparison_table(rows: list[tuple[str, dict[str, object]]]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "version": label,
                "annual_ret": summary["annual_ret"],
                "MDD": summary["MDD"],
                "MDD_period": f"{summary.get('mdd_start')}~{summary.get('mdd_end')}",
                "sharpe": summary["sharpe"],
                "calmar": summary["calmar"],
                "n_total_trades": summary["n_total_trades"],
            }
            for label, summary in rows
        ]
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Combine D strategy and SB1 base allocation.")
    parser.add_argument("--price-dir", type=Path, default=TDX_DAILY_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--start-date", default=START_DATE)
    parser.add_argument("--end-date", default=END_DATE)
    parser.add_argument("--momentum-window", type=int, default=MOMENTUM_WINDOW)
    parser.add_argument("--cost-one-way", type=float, default=COST_ONE_WAY)
    parser.add_argument("--initial-capital", type=float, default=INITIAL_CAPITAL)
    parser.add_argument(
        "--pre-bond-proxy-code",
        default=None,
        help="Optional ETF code used as the 511260 sleeve before 511260 becomes tradable, e.g. 511010.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    output_dir: Path = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    start = pd.Timestamp(args.start_date)
    end = pd.Timestamp(args.end_date)

    open_panel, close_panel = load_price_panel(args.price_dir, start, end)
    nav_d, trades_d, annual_d, summary_d, _key_stats = run_variant_d(
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=end,
        momentum_window=args.momentum_window,
        cost_one_way=args.cost_one_way,
        initial_capital=args.initial_capital,
    )

    calendar = pd.DatetimeIndex(nav_d["date"])
    pre_bond_proxy_code = str(args.pre_bond_proxy_code).strip() if args.pre_bond_proxy_code else None
    sb1_extra_codes = [pre_bond_proxy_code] if pre_bond_proxy_code else []
    sb1_open, sb1_close, sb1_coverage = load_sb1_prices(args.price_dir, calendar, extra_codes=sb1_extra_codes)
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

    nav = pd.DataFrame(
        {
            "date": nav_d["date"],
            "portfolio_nav": D_WEIGHT * nav_d["nav"].to_numpy() + SB1_WEIGHT * sb1.nav["nav"].to_numpy(),
            "d_nav": nav_d["nav"].to_numpy(),
            "sb1_nav": sb1.nav["nav"].to_numpy(),
            "benchmark_nav": nav_d["benchmark_nav"].to_numpy(),
        }
    )
    nav["portfolio_drawdown"] = nav["portfolio_nav"] / nav["portfolio_nav"].cummax() - 1.0
    nav = nav[["date", "portfolio_nav", "d_nav", "sb1_nav", "benchmark_nav", "portfolio_drawdown"]]

    portfolio_for_summary = nav.rename(
        columns={"portfolio_nav": "nav", "portfolio_drawdown": "drawdown"}
    )[["date", "nav", "drawdown", "benchmark_nav"]].copy()
    portfolio_for_summary["hold_etf"] = "D70+SB30"
    summary_portfolio = summarize_nav(portfolio_for_summary, n_trades=int(summary_d["n_total_trades"]) + sb1.rebalance_count)

    benchmark_for_summary = nav.rename(columns={"benchmark_nav": "nav"})[["date", "nav"]].copy()
    benchmark_for_summary["drawdown"] = benchmark_for_summary["nav"] / benchmark_for_summary["nav"].cummax() - 1.0
    benchmark_for_summary["benchmark_nav"] = benchmark_for_summary["nav"]
    benchmark_for_summary["hold_etf"] = "510300"
    summary_benchmark = summarize_nav(benchmark_for_summary, n_trades=0)

    comparison = comparison_table(
        [
            ("D 100%", summary_d),
            ("SB1 100%", sb1.summary),
            ("D 70% + SB1 30%", summary_portfolio),
            ("510300 buy & hold", summary_benchmark),
        ]
    )
    annual = annual_return_table(
        {
            "D 100%": nav_d.rename(columns={"nav": "nav"})[["date", "nav"]],
            "SB1 100%": sb1.nav[["date", "nav"]],
            "D 70% + SB1 30%": nav.rename(columns={"portfolio_nav": "nav"})[["date", "nav"]],
            "510300": benchmark_for_summary[["date", "nav"]],
        }
    )

    worst_row = annual.loc[annual["D 70% + SB1 30%"].idxmin()]
    loss_streak, loss_streak_period = longest_losing_year_streak(annual, "D 70% + SB1 30%")
    portfolio_mdd_2015 = yearly_mdd(portfolio_for_summary, 2015)

    nav.to_csv(output_dir / "portfolio_nav_daily.csv", index=False, encoding="utf-8")
    comparison.to_csv(output_dir / "portfolio_summary.csv", index=False, encoding="utf-8")
    annual.to_csv(output_dir / "annual_returns.csv", index=False, encoding="utf-8")
    sb1.trades.to_csv(output_dir / "sb1_trades.csv", index=False, encoding="utf-8")
    nav_d.to_csv(output_dir / "d_nav_daily.csv", index=False, encoding="utf-8")
    sb1.nav.to_csv(output_dir / "sb1_nav_daily.csv", index=False, encoding="utf-8")
    save_portfolio_chart(nav, output_dir / "portfolio_nav_chart.png")
    save_table_png(format_number_columns(comparison), output_dir / "portfolio_summary_table.png", "Portfolio Summary")

    annual_show = annual.copy()
    for col in annual_show.columns:
        if col != "year":
            annual_show[col] = annual_show[col].map(pct)
    save_table_png(annual_show, output_dir / "annual_returns_table.png", "Annual Returns")

    summary_json = {
        "portfolio_weights": {"strategy_d": D_WEIGHT, "sb1": SB1_WEIGHT},
        "sb1_weights": SB1_WEIGHTS,
        "rebalance_months": sorted(REBALANCE_MONTHS),
        "rebalance_threshold": REBALANCE_THRESHOLD,
        "pre_bond_proxy_code": pre_bond_proxy_code,
        "cost_one_way": args.cost_one_way,
        "d": summary_d,
        "sb1": sb1.summary,
        "portfolio": summary_portfolio,
        "benchmark": summary_benchmark,
        "sb1_rebalance_count": sb1.rebalance_count,
        "sb1_data_coverage": sb1_coverage,
        "data_notes": sb1.data_notes,
        "portfolio_2015_mdd": portfolio_mdd_2015,
        "worst_year": int(worst_row["year"]),
        "worst_year_return": float(worst_row["D 70% + SB1 30%"]),
        "longest_losing_year_streak": loss_streak,
        "longest_losing_year_streak_period": loss_streak_period,
    }
    with (output_dir / "summary.json").open("w", encoding="utf-8") as f:
        json.dump(summary_json, f, ensure_ascii=False, indent=2)

    comparison_show = format_number_columns(comparison)
    print("\n=== Portfolio vs sub-strategy comparison ===")
    print(comparison_show.to_string(index=False))

    print("\n=== Annual return comparison ===")
    print(annual_show.to_string(index=False))

    annual_cost = summary_d["annual_ret"] - summary_portfolio["annual_ret"]
    mdd_improvement = summary_portfolio["MDD"] - summary_d["MDD"]
    print("\n=== Portfolio key checks ===")
    print(f"Portfolio 2015 MDD: {pct(portfolio_mdd_2015)} (D alone: {pct(yearly_mdd(nav_d, 2015))})")
    print(f"Worst portfolio year: {int(worst_row['year'])}, return {pct(float(worst_row['D 70% + SB1 30%']))}")
    if loss_streak == 0:
        print("Longest losing-year streak: 0 years")
    else:
        print(f"Longest losing-year streak: {loss_streak} years ({loss_streak_period})")
    print(f"SB1 rebalance count: {sb1.rebalance_count}")
    print(f"Portfolio annual vs D alone: {pct(summary_portfolio['annual_ret'])} vs {pct(summary_d['annual_ret'])} (cost: -{annual_cost * 100:.2f}%)")
    print(f"Portfolio MDD vs D alone: {pct(summary_portfolio['MDD'])} vs {pct(summary_d['MDD'])} (improvement: +{mdd_improvement * 100:.2f}%)")
    print(f"\noutputs={output_dir}")


if __name__ == "__main__":
    main()
