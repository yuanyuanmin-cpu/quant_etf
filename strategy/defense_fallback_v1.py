from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.paths import TDX_DAILY_DIR
from strategy.etf_momentum_portfolio import load_sb1_prices, run_sb1, summarize_nav
from strategy.etf_momentum_rotation import (
    COST_ONE_WAY,
    END_DATE,
    INITIAL_CAPITAL,
    MOMENTUM_WINDOW,
    START_DATE,
    annual_returns,
    build_market_mode,
    check_t1_constraint,
    choose_target,
    load_price_panel,
    pct,
    performance_summary,
)
from strategy.etf_momentum_rotation_compare import DAILY_STOP, MIN_HOLD_DAYS, VERSION_D, choose_bear_target
from strategy.etf_momentum_rule_c import (
    AllocationTrade,
    allocation_name,
    allocation_value,
    buy_allocation,
    can_sell_all,
    close_allocation,
    combine_with_sb1,
    end_allocation,
    position_ratio,
    run_variant_c,
)


OUTPUT_DIR = PROJECT_ROOT / "exports" / "research" / "defense_fallback_v1"
OVERHEAT_CHECK_ETFS_CLEAN = {"510300", "159915"}
DEFENSE_ASSETS = ("518880", "511010")
FALLBACK_TARGET = "cash"
BASELINE_DOC = {
    "d_annual_ret": 0.2303,
    "d_mdd": -0.2469,
    "portfolio_annual_ret": 0.1999,
    "portfolio_mdd": -0.2297,
    "portfolio_sharpe": 1.07,
}
PASS_THRESHOLDS = {
    "portfolio_cagr": 0.17,
    "portfolio_mdd": -0.15,
    "mdd_improvement": 0.30,
    "annual_turnover_ratio": 1.50,
    "stress_window_mdd": -0.16,
    "stress_pass_count": 5,
}
STRESS_WINDOWS = {
    "2015_crash": ("2015-06-15", "2015-08-26"),
    "2018_full": ("2018-01-01", "2018-12-31"),
    "2020_covid": ("2020-02-01", "2020-04-30"),
    "2022_full": ("2022-01-01", "2022-12-31"),
    "2024_full": ("2024-01-01", "2024-12-31"),
    "2026_ytd": ("2026-01-01", END_DATE),
}


@dataclass
class PendingDefenseAllocation:
    signal_date: pd.Timestamp
    target_code: str
    bull_or_bear: str
    exit_reason: str
    target_ratio: float
    overheat_distance: float | None


def is_cash_target(code: str) -> bool:
    return code.lower() == FALLBACK_TARGET


def defense_fallback_trigger(date: pd.Timestamp, close: pd.DataFrame, ma20: pd.DataFrame) -> bool:
    for code in DEFENSE_ASSETS:
        price = close.loc[date, code]
        ma_value = ma20.loc[date, code]
        if pd.isna(price) or pd.isna(ma_value) or float(ma_value) <= 0:
            return False
        if not float(price) < float(ma_value):
            return False
    return True


def make_pending(
    date: pd.Timestamp,
    target: str,
    target_mode: str,
    exit_reason: str,
    close: pd.DataFrame,
    ma200: pd.DataFrame,
) -> PendingDefenseAllocation:
    if is_cash_target(target):
        return PendingDefenseAllocation(date, FALLBACK_TARGET, target_mode, exit_reason, 0.0, None)
    ratio, distance = position_ratio(target, date, close, ma200, OVERHEAT_CHECK_ETFS_CLEAN)
    return PendingDefenseAllocation(date, target, target_mode, exit_reason, ratio, distance)


def current_code(open_trade: AllocationTrade | None, fallback_active: bool) -> str | None:
    if open_trade is not None:
        return open_trade.primary_code
    if fallback_active:
        return FALLBACK_TARGET
    return None


def run_defense_fallback_v1(
    open_panel: pd.DataFrame,
    close_panel: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    momentum_window: int,
    cost_one_way: float,
    initial_capital: float,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, dict[str, object], pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    close = close_panel.copy()
    open_ = open_panel.copy()
    trend_ma = close["510300"].rolling(VERSION_D.ma_window).mean()
    market_mode = build_market_mode(close, trend_ma, VERSION_D.buffer)
    momentum = close.pct_change(momentum_window)
    ma200 = close[["510300", "510500", "159915"]].rolling(200).mean()
    defense_ma20 = close[list(DEFENSE_ASSETS)].rolling(20).mean()
    backtest_dates = [date for date in close.index if start <= date <= end]
    all_index = {date: idx for idx, date in enumerate(close.index)}
    benchmark_base = float(close.loc[backtest_dates[0], "510300"])

    cash = float(initial_capital)
    open_trade: AllocationTrade | None = None
    pending: PendingDefenseAllocation | None = None
    fallback_active = False
    fallback_entry_date: pd.Timestamp | None = None
    fallback_entry_idx: int | None = None
    trade_rows: list[dict[str, object]] = []
    leg_rows: list[dict[str, object]] = []
    switch_rows: list[dict[str, object]] = []
    fallback_rows: list[dict[str, object]] = []
    signal_rows: list[dict[str, object]] = []
    nav_rows: list[dict[str, object]] = []
    last_mode: str | None = None
    min_hold_skips = 0
    fallback_min_hold_overrides = 0
    daily_stop_events: list[pd.Timestamp] = []

    for date in backtest_dates:
        idx = all_index[date]

        if pending is not None and pending.target_code != current_code(open_trade, fallback_active):
            if can_sell_all(open_trade, idx):
                from_code = current_code(open_trade, fallback_active) or "none"
                if open_trade is not None:
                    trade_row, cash, rows = close_allocation(
                        open_trade,
                        exit_date=date,
                        exit_idx=idx,
                        open_prices=open_.loc[date],
                        cost_rate=cost_one_way,
                        exit_reason=pending.exit_reason,
                    )
                    trade_rows.append(trade_row)
                    leg_rows.extend(rows)
                    open_trade = None

                if is_cash_target(pending.target_code):
                    if not fallback_active:
                        fallback_entry_date = date
                        fallback_entry_idx = idx
                        fallback_rows.append(
                            {
                                "signal_date": pending.signal_date.date().isoformat(),
                                "entry_date": date.date().isoformat(),
                                "exit_date": "",
                                "hold_days": np.nan,
                                "from_code": from_code,
                                "exit_to_code": "",
                                "exit_reason": pending.exit_reason,
                            }
                        )
                    fallback_active = True
                else:
                    if fallback_active and fallback_rows:
                        fallback_rows[-1]["exit_date"] = date.date().isoformat()
                        fallback_rows[-1]["hold_days"] = int(idx - (fallback_entry_idx or idx))
                        fallback_rows[-1]["exit_to_code"] = pending.target_code
                    fallback_active = False
                    fallback_entry_date = None
                    fallback_entry_idx = None
                    open_trade, cash, rows = buy_allocation(
                        date=date,
                        idx=idx,
                        pending=pending,
                        cash=cash,
                        open_prices=open_.loc[date],
                        cost_rate=cost_one_way,
                    )
                    leg_rows.extend(rows)

                switch_rows.append(
                    {
                        "signal_date": pending.signal_date.date().isoformat(),
                        "execution_date": date.date().isoformat(),
                        "from_code": from_code,
                        "to_code": pending.target_code,
                        "bull_or_bear": pending.bull_or_bear,
                        "exit_reason": pending.exit_reason,
                    }
                )
                pending = None

        portfolio_value = allocation_value(open_trade, cash, close.loc[date])
        fallback_signal = defense_fallback_trigger(date, close, defense_ma20)
        hold_etf = "CASH_FALLBACK" if fallback_active else ("CASH" if open_trade is None else allocation_name(open_trade))
        nav_rows.append(
            {
                "date": date.date().isoformat(),
                "nav": float(portfolio_value / initial_capital),
                "benchmark_nav": float(close.loc[date, "510300"] / benchmark_base),
                "hold_etf": hold_etf,
                "fallback_active": bool(fallback_active),
                "fallback_signal": bool(fallback_signal),
            }
        )

        mode = market_mode.loc[date]
        mode_changed = mode in {"bull", "bear"} and last_mode in {"bull", "bear"} and mode != last_mode
        target, target_mode = choose_target(date, market_mode, momentum)
        signal_rows.append(
            {
                "date": date.date().isoformat(),
                "market_mode": mode,
                "raw_target": target or "",
                "raw_target_mode": target_mode or "",
                "fallback_signal": bool(fallback_signal),
                "fallback_active": bool(fallback_active),
                "hold_etf": hold_etf,
            }
        )

        triggered_stop = False
        if open_trade is not None:
            prev_idx = idx - 1
            if prev_idx >= 0:
                prev_date = close.index[prev_idx]
                primary_ret = float(close.loc[date, open_trade.primary_code] / close.loc[prev_date, open_trade.primary_code] - 1.0)
                if primary_ret <= DAILY_STOP:
                    bear_target = choose_bear_target(date, momentum)
                    if bear_target is not None:
                        daily_stop_events.append(date)
                        pending = make_pending(
                            date=date,
                            target=FALLBACK_TARGET if fallback_signal else bear_target,
                            target_mode="bear",
                            exit_reason="daily_stop_defense_fallback" if fallback_signal else "daily_stop",
                            close=close,
                            ma200=ma200,
                        )
                        triggered_stop = True

        if not triggered_stop and target is not None and target_mode is not None:
            desired_target = FALLBACK_TARGET if target_mode == "bear" and fallback_signal else target
            current = current_code(open_trade, fallback_active)
            if desired_target == current:
                pending = None
            else:
                fallback_override = is_cash_target(desired_target)
                cash_restore = fallback_active and not is_cash_target(desired_target)
                within_min_hold = (
                    open_trade is not None
                    and idx - open_trade.entry_idx < MIN_HOLD_DAYS
                    and not mode_changed
                    and not fallback_override
                    and not cash_restore
                )
                if within_min_hold:
                    min_hold_skips += 1
                else:
                    if fallback_override and open_trade is not None and idx - open_trade.entry_idx < MIN_HOLD_DAYS:
                        fallback_min_hold_overrides += 1
                    pending = make_pending(
                        date=date,
                        target=desired_target,
                        target_mode=target_mode,
                        exit_reason="defense_fallback"
                        if fallback_override
                        else ("defense_fallback_exit" if cash_restore else ("trend_change" if mode_changed else "momentum")),
                        close=close,
                        ma200=ma200,
                    )

        if mode in {"bull", "bear"}:
            last_mode = str(mode)

    nav = pd.DataFrame(nav_rows)
    nav["date"] = pd.to_datetime(nav["date"])
    nav["drawdown"] = nav["nav"] / nav["nav"].cummax() - 1.0
    nav = nav[["date", "nav", "drawdown", "benchmark_nav", "hold_etf", "fallback_active", "fallback_signal"]]

    if open_trade is not None:
        trade_rows.append(
            end_allocation(
                open_trade,
                exit_date=pd.Timestamp(backtest_dates[-1]),
                exit_idx=all_index[backtest_dates[-1]],
                close_prices=close.loc[backtest_dates[-1]],
            )
        )

    if fallback_active and fallback_rows:
        fallback_rows[-1]["exit_date"] = pd.Timestamp(backtest_dates[-1]).date().isoformat()
        fallback_rows[-1]["hold_days"] = int(all_index[backtest_dates[-1]] - (fallback_entry_idx or all_index[backtest_dates[-1]]))
        fallback_rows[-1]["exit_to_code"] = "end_of_backtest"

    trades = pd.DataFrame(
        trade_rows,
        columns=[
            "entry_date",
            "exit_date",
            "code",
            "name",
            "entry_price",
            "exit_price",
            "ret",
            "hold_days",
            "cost",
            "bull_or_bear",
            "exit_reason",
            "target_ratio",
            "overheat_distance",
        ],
    )
    check_t1_constraint(trades[trades["exit_reason"] != "end_of_backtest"].copy())
    summary = performance_summary(nav, trades, initial_capital)
    summary["daily_stop_count"] = int(len(daily_stop_events))
    summary["min_hold_skip_count"] = int(min_hold_skips)
    summary["fallback_min_hold_override_count"] = int(fallback_min_hold_overrides)
    summary["fallback_entry_count"] = int(len(fallback_rows))
    summary["fallback_days"] = int(nav["fallback_active"].sum())
    summary["n_switches"] = int(len(switch_rows))
    annual = annual_returns(nav, trades)
    return nav, trades, annual, summary, pd.DataFrame(fallback_rows), pd.DataFrame(switch_rows), pd.DataFrame(signal_rows)


def years_between(nav: pd.DataFrame) -> float:
    first = pd.Timestamp(nav["date"].iloc[0])
    last = pd.Timestamp(nav["date"].iloc[-1])
    return max((last - first).days / 365.25, 1e-9)


def window_mdd(nav: pd.DataFrame, start: str, end: str) -> float:
    data = nav[(nav["date"] >= pd.Timestamp(start)) & (nav["date"] <= pd.Timestamp(end))].copy()
    if data.empty:
        return np.nan
    rebased = data["nav"] / float(data["nav"].iloc[0])
    return float((rebased / rebased.cummax() - 1.0).min())


def summary_row(version: str, summary: dict[str, object], annual_switch_count: float | None = None) -> dict[str, object]:
    return {
        "version": version,
        "annual_return": summary["annual_ret"],
        "mdd": summary["MDD"],
        "mdd_start": summary.get("mdd_start"),
        "mdd_end": summary.get("mdd_end"),
        "sharpe": summary["sharpe"],
        "calmar": summary["calmar"],
        "n_total_trades": summary["n_total_trades"],
        "n_switches": summary.get("n_switches", summary["n_total_trades"]),
        "annual_switch_count": annual_switch_count,
    }


def build_stress_table(nav_map: dict[str, pd.DataFrame]) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for version, nav in nav_map.items():
        for window, (start, end) in STRESS_WINDOWS.items():
            mdd = window_mdd(nav, start, end)
            rows.append(
                {
                    "version": version,
                    "window": window,
                    "start": start,
                    "end": end,
                    "mdd": mdd,
                    "pass_window": bool(pd.notna(mdd) and mdd >= PASS_THRESHOLDS["stress_window_mdd"]),
                }
            )
    return pd.DataFrame(rows)


def build_pass_criteria(
    portfolio_summary: dict[str, object],
    baseline_mdd: float,
    annual_switch_count: float,
    baseline_annual_switch_count: float,
    candidate_stress: pd.DataFrame,
) -> tuple[pd.DataFrame, dict[str, object]]:
    mdd_improvement = 1.0 - abs(float(portfolio_summary["MDD"])) / abs(float(baseline_mdd))
    annual_switch_ratio = annual_switch_count / baseline_annual_switch_count if baseline_annual_switch_count > 0 else np.nan
    stress_pass_count = int((candidate_stress["mdd"] >= PASS_THRESHOLDS["stress_window_mdd"]).sum())
    rows = [
        {
            "criterion": "D70/SB30 CAGR >= 17.0%",
            "actual": float(portfolio_summary["annual_ret"]),
            "threshold": PASS_THRESHOLDS["portfolio_cagr"],
            "pass": bool(portfolio_summary["annual_ret"] >= PASS_THRESHOLDS["portfolio_cagr"]),
        },
        {
            "criterion": "D70/SB30 MDD >= -15.0%",
            "actual": float(portfolio_summary["MDD"]),
            "threshold": PASS_THRESHOLDS["portfolio_mdd"],
            "pass": bool(portfolio_summary["MDD"] >= PASS_THRESHOLDS["portfolio_mdd"]),
        },
        {
            "criterion": "MDD improvement vs baseline >= 30%",
            "actual": float(mdd_improvement),
            "threshold": PASS_THRESHOLDS["mdd_improvement"],
            "pass": bool(mdd_improvement >= PASS_THRESHOLDS["mdd_improvement"]),
        },
        {
            "criterion": "annual switch count <= baseline D x 1.5",
            "actual": float(annual_switch_ratio),
            "threshold": PASS_THRESHOLDS["annual_turnover_ratio"],
            "pass": bool(annual_switch_ratio <= PASS_THRESHOLDS["annual_turnover_ratio"]),
        },
        {
            "criterion": "stress windows passing >= 5/6",
            "actual": float(stress_pass_count),
            "threshold": PASS_THRESHOLDS["stress_pass_count"],
            "pass": bool(stress_pass_count >= PASS_THRESHOLDS["stress_pass_count"]),
        },
    ]
    table = pd.DataFrame(rows)
    status = {
        "formal_pass": bool(table["pass"].all()),
        "mdd_improvement": float(mdd_improvement),
        "annual_switch_ratio": float(annual_switch_ratio),
        "stress_pass_count": int(stress_pass_count),
    }
    return table, status


def write_decision_memo(output_dir: Path, candidate: pd.DataFrame, criteria: pd.DataFrame, status: dict[str, object]) -> None:
    row = candidate[candidate["version"] == "D70_SB30_defense_fallback_v1"].iloc[0]
    decision = "PASS: research candidate may proceed to next-stage review." if status["formal_pass"] else "NO GO: v1 minimal fallback does not pass locked gates."
    failed = criteria[~criteria["pass"]]["criterion"].tolist()
    failed_text = "None" if not failed else "\n".join(f"- {item}" for item in failed)
    text = f"""# defense_fallback_v1 decision memo

Status: research-only

Decision:
{decision}

Locked rule:
Fallback only applies to the D sleeve when D is in defensive mode. Trigger is 518880 close < MA20 and 511010 close < MA20. Fallback asset is cash with daily return 0. SB1 is unchanged.

Candidate result:
- D70/SB30 annual return: {pct(row['annual_return'])}
- D70/SB30 MDD: {pct(row['mdd'])}
- MDD improvement vs baseline: {pct(status['mdd_improvement'])}
- Annual switch ratio vs baseline D: {status['annual_switch_ratio']:.2f}
- Stress windows passing: {status['stress_pass_count']}/6

Failed criteria:
{failed_text}

Production rule impact:
None. This experiment does not modify D strategy, RuleC_clean, SB1, execution docs, or the HTML execution assistant.

If v1 fails:
Record the closest candidate only. Do not promote to production. The next valid research step is defense_fallback_v2 with pre-locked continuous-day and bond-return filters.
"""
    (output_dir / "decision_memo.md").write_text(text, encoding="utf-8")


def run_experiment(args: argparse.Namespace) -> None:
    output_dir: Path = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    start = pd.Timestamp(args.start_date)
    end = pd.Timestamp(args.end_date)

    open_panel, close_panel = load_price_panel(args.price_dir, start, end)
    nav_base, trades_base, annual_base, summary_base, _overheat, legs_base = run_variant_c(
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=end,
        momentum_window=args.momentum_window,
        cost_one_way=args.cost_one_way,
        initial_capital=args.initial_capital,
        overheat_check_etfs=OVERHEAT_CHECK_ETFS_CLEAN,
    )
    nav_def, trades_def, annual_def, summary_def, fallback_events, switches, signals = run_defense_fallback_v1(
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=end,
        momentum_window=args.momentum_window,
        cost_one_way=args.cost_one_way,
        initial_capital=args.initial_capital,
    )

    calendar = pd.DatetimeIndex(nav_base["date"])
    sb1_open, sb1_close, sb1_coverage = load_sb1_prices(args.price_dir, calendar)
    sb1 = run_sb1(
        open_panel=sb1_open,
        close_panel=sb1_close,
        benchmark_nav=nav_base.set_index("date")["benchmark_nav"],
        initial_capital=args.initial_capital,
        cost_rate=args.cost_one_way,
        start=start,
        end=end,
        coverage=sb1_coverage,
        pre_bond_proxy_code=None,
    )
    portfolio_base = combine_with_sb1(nav_base, sb1.nav)
    portfolio_def = combine_with_sb1(nav_def, sb1.nav)
    summary_portfolio_base = summarize_nav(portfolio_base, n_trades=int(summary_base["n_total_trades"]) + sb1.rebalance_count)
    summary_portfolio_def = summarize_nav(portfolio_def, n_trades=int(summary_def["n_switches"]) + sb1.rebalance_count)

    years = years_between(nav_base)
    baseline_annual_switch_count = float(summary_base["n_total_trades"]) / years
    defense_annual_switch_count = float(summary_def["n_switches"]) / years
    baseline = pd.DataFrame(
        [
            summary_row("D_RuleC_clean_100", summary_base, baseline_annual_switch_count),
            summary_row("D70_SB30_RuleC_clean", summary_portfolio_base, None),
        ]
    )
    baseline["doc_annual_return"] = [BASELINE_DOC["d_annual_ret"], BASELINE_DOC["portfolio_annual_ret"]]
    baseline["doc_mdd"] = [BASELINE_DOC["d_mdd"], BASELINE_DOC["portfolio_mdd"]]
    baseline["annual_rel_diff"] = (baseline["annual_return"] - baseline["doc_annual_return"]).abs() / baseline["doc_annual_return"].abs()
    baseline["mdd_rel_diff"] = (baseline["mdd"] - baseline["doc_mdd"]).abs() / baseline["doc_mdd"].abs()
    baseline["baseline_reproduction_pass"] = (baseline["annual_rel_diff"] <= 0.05) & (baseline["mdd_rel_diff"] <= 0.05)

    stress = build_stress_table(
        {
            "D70_SB30_RuleC_clean": portfolio_base,
            "D70_SB30_defense_fallback_v1": portfolio_def,
        }
    )
    candidate_stress = stress[stress["version"] == "D70_SB30_defense_fallback_v1"].copy()
    criteria, status = build_pass_criteria(
        portfolio_summary=summary_portfolio_def,
        baseline_mdd=BASELINE_DOC["portfolio_mdd"],
        annual_switch_count=defense_annual_switch_count,
        baseline_annual_switch_count=baseline_annual_switch_count,
        candidate_stress=candidate_stress,
    )
    candidate = pd.DataFrame(
        [
            summary_row("D_defense_fallback_v1_100", summary_def, defense_annual_switch_count),
            summary_row("D70_SB30_defense_fallback_v1", summary_portfolio_def, None),
        ]
    )
    candidate["fallback_entry_count"] = summary_def["fallback_entry_count"]
    candidate["fallback_days"] = summary_def["fallback_days"]
    candidate["fallback_min_hold_override_count"] = summary_def["fallback_min_hold_override_count"]
    candidate["formal_pass"] = status["formal_pass"]
    candidate["mdd_improvement_vs_baseline"] = [np.nan, status["mdd_improvement"]]
    candidate["annual_switch_ratio_vs_baseline_d"] = [status["annual_switch_ratio"], np.nan]

    nav_base.to_csv(output_dir / "baseline_d_nav_daily.csv", index=False, encoding="utf-8")
    trades_base.to_csv(output_dir / "baseline_d_trades.csv", index=False, encoding="utf-8")
    legs_base.to_csv(output_dir / "baseline_d_trade_legs.csv", index=False, encoding="utf-8")
    annual_base.to_csv(output_dir / "baseline_d_annual_returns.csv", index=False, encoding="utf-8")
    nav_def.to_csv(output_dir / "defense_fallback_d_nav_daily.csv", index=False, encoding="utf-8")
    trades_def.to_csv(output_dir / "defense_fallback_d_trades.csv", index=False, encoding="utf-8")
    annual_def.to_csv(output_dir / "defense_fallback_d_annual_returns.csv", index=False, encoding="utf-8")
    fallback_events.to_csv(output_dir / "fallback_events.csv", index=False, encoding="utf-8")
    switches.to_csv(output_dir / "switches.csv", index=False, encoding="utf-8")
    signals.to_csv(output_dir / "signals.csv", index=False, encoding="utf-8")
    portfolio_base.to_csv(output_dir / "baseline_portfolio_nav_daily.csv", index=False, encoding="utf-8")
    portfolio_def.to_csv(output_dir / "defense_fallback_portfolio_nav_daily.csv", index=False, encoding="utf-8")
    baseline.to_csv(output_dir / "baseline_summary.csv", index=False, encoding="utf-8")
    candidate.to_csv(output_dir / "candidate_summary.csv", index=False, encoding="utf-8")
    stress.to_csv(output_dir / "stress_window_summary.csv", index=False, encoding="utf-8")
    criteria.to_csv(output_dir / "pass_criteria.csv", index=False, encoding="utf-8")
    with (output_dir / "summary.json").open("w", encoding="utf-8") as f:
        json.dump(
            {
                "status": status,
                "thresholds": PASS_THRESHOLDS,
                "baseline_reproduction_pass": bool(baseline["baseline_reproduction_pass"].all()),
            },
            f,
            ensure_ascii=False,
            indent=2,
        )
    write_decision_memo(output_dir, candidate, criteria, status)

    print("\n=== Baseline ===")
    print(baseline.to_string(index=False))
    print("\n=== Candidate ===")
    print(candidate.to_string(index=False))
    print("\n=== Pass criteria ===")
    print(criteria.to_string(index=False))
    print(f"\noutputs={output_dir}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Research-only defense_fallback_v1 experiment.")
    parser.add_argument("--price-dir", type=Path, default=TDX_DAILY_DIR)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    parser.add_argument("--start-date", default=START_DATE)
    parser.add_argument("--end-date", default=END_DATE)
    parser.add_argument("--momentum-window", type=int, default=MOMENTUM_WINDOW)
    parser.add_argument("--cost-one-way", type=float, default=COST_ONE_WAY)
    parser.add_argument("--initial-capital", type=float, default=INITIAL_CAPITAL)
    return parser.parse_args()


def main() -> None:
    run_experiment(parse_args())


if __name__ == "__main__":
    main()
