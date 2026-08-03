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
from strategy.etf_momentum_portfolio import D_WEIGHT, SB1_WEIGHT, load_sb1_prices, run_sb1, summarize_nav
from strategy.etf_momentum_rotation import (
    ALL_ETFS,
    BEAR_ETFS,
    BULL_ETFS,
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
    max_drawdown_info,
    pct,
    performance_summary,
    save_nav_chart,
    save_table_png,
)
from strategy.etf_momentum_rotation_compare import (
    DAILY_STOP,
    MIN_HOLD_DAYS,
    VERSION_D,
    choose_bear_target,
    run_variant_d,
)


DEFAULT_OUTPUT_DIR = RESEARCH_OUTPUT_DIR / "etf_momentum_rule_c_v1"
OVERHEAT_THRESHOLD = 0.25
DEFENSIVE_CODE = "511010"


@dataclass
class PendingAllocation:
    signal_date: pd.Timestamp
    target_code: str
    bull_or_bear: str
    exit_reason: str
    target_ratio: float
    overheat_distance: float | None


@dataclass
class AllocationTrade:
    entry_date: pd.Timestamp
    entry_idx: int
    primary_code: str
    bull_or_bear: str
    target_ratio: float
    overheat_distance: float | None
    entry_cash: float
    entry_cost: float
    entry_prices: dict[str, float]
    shares: dict[str, float]


def position_ratio(
    target_code: str,
    date: pd.Timestamp,
    close: pd.DataFrame,
    ma200: pd.DataFrame,
    overheat_check_etfs: set[str] | None = None,
) -> tuple[float, float | None]:
    check_etfs = set(BULL_ETFS) if overheat_check_etfs is None else overheat_check_etfs
    if target_code not in BULL_ETFS:
        return 1.0, None
    if target_code not in check_etfs:
        return 1.0, None
    ma = float(ma200.loc[date, target_code])
    price = float(close.loc[date, target_code])
    if not np.isfinite(ma) or ma <= 0 or not np.isfinite(price):
        return 1.0, None
    distance = price / ma - 1.0
    if distance > OVERHEAT_THRESHOLD:
        return 0.5, float(distance)
    return 1.0, float(distance)


def allocation_weights(target_code: str, target_ratio: float) -> dict[str, float]:
    if target_code in BULL_ETFS and target_ratio < 1.0:
        return {target_code: target_ratio, DEFENSIVE_CODE: 1.0 - target_ratio}
    return {target_code: 1.0}


def can_sell_all(open_trade: AllocationTrade | None, current_idx: int) -> bool:
    if open_trade is None:
        return True
    # A position opened on T can be exited at the next trading day's open (T+1).
    return current_idx - open_trade.entry_idx >= 1


def buy_allocation(
    date: pd.Timestamp,
    idx: int,
    pending: PendingAllocation,
    cash: float,
    open_prices: pd.Series,
    cost_rate: float,
) -> tuple[AllocationTrade, float, list[dict[str, object]]]:
    weights = allocation_weights(pending.target_code, pending.target_ratio)
    entry_cost = cash * cost_rate
    invest_cash = cash - entry_cost
    shares: dict[str, float] = {}
    entry_prices: dict[str, float] = {}
    leg_rows: list[dict[str, object]] = []
    for code, weight in weights.items():
        price = float(open_prices[code])
        gross = invest_cash * weight
        qty = gross / price
        shares[code] = float(qty)
        entry_prices[code] = price
        leg_rows.append(
            {
                "date": date.date().isoformat(),
                "event": "entry",
                "primary_code": pending.target_code,
                "leg_code": code,
                "weight": float(weight),
                "price": price,
                "shares": float(qty),
                "gross_value": float(gross),
                "cost_allocated": float(entry_cost * weight),
                "exit_reason": pending.exit_reason,
            }
        )
    trade = AllocationTrade(
        entry_date=date,
        entry_idx=idx,
        primary_code=pending.target_code,
        bull_or_bear=pending.bull_or_bear,
        target_ratio=pending.target_ratio,
        overheat_distance=pending.overheat_distance,
        entry_cash=float(cash),
        entry_cost=float(entry_cost),
        entry_prices=entry_prices,
        shares=shares,
    )
    return trade, 0.0, leg_rows


def close_allocation(
    trade: AllocationTrade,
    exit_date: pd.Timestamp,
    exit_idx: int,
    open_prices: pd.Series,
    cost_rate: float,
    exit_reason: str,
) -> tuple[dict[str, object], float, list[dict[str, object]]]:
    gross_cash = 0.0
    leg_rows: list[dict[str, object]] = []
    for code, qty in trade.shares.items():
        price = float(open_prices[code])
        gross = float(qty) * price
        gross_cash += gross
        leg_rows.append(
            {
                "date": exit_date.date().isoformat(),
                "event": "exit",
                "primary_code": trade.primary_code,
                "leg_code": code,
                "weight": np.nan,
                "price": price,
                "shares": float(qty),
                "gross_value": float(gross),
                "cost_allocated": np.nan,
                "exit_reason": exit_reason,
            }
        )
    exit_cost = gross_cash * cost_rate
    cash_after_exit = gross_cash - exit_cost
    total_cost = trade.entry_cost + exit_cost
    ret = cash_after_exit / trade.entry_cash - 1.0
    primary_exit = float(open_prices[trade.primary_code])
    row = {
        "entry_date": trade.entry_date.date().isoformat(),
        "exit_date": exit_date.date().isoformat(),
        "code": trade.primary_code,
        "name": allocation_name(trade),
        "entry_price": trade.entry_prices[trade.primary_code],
        "exit_price": primary_exit,
        "ret": float(ret),
        "hold_days": int(exit_idx - trade.entry_idx),
        "cost": float(total_cost / trade.entry_cash),
        "bull_or_bear": trade.bull_or_bear,
        "exit_reason": exit_reason,
        "target_ratio": float(trade.target_ratio),
        "overheat_distance": trade.overheat_distance,
    }
    return row, float(cash_after_exit), leg_rows


def end_allocation(trade: AllocationTrade, exit_date: pd.Timestamp, exit_idx: int, close_prices: pd.Series) -> dict[str, object]:
    value = sum(qty * float(close_prices[code]) for code, qty in trade.shares.items())
    ret = value / trade.entry_cash - 1.0
    return {
        "entry_date": trade.entry_date.date().isoformat(),
        "exit_date": exit_date.date().isoformat(),
        "code": trade.primary_code,
        "name": allocation_name(trade),
        "entry_price": trade.entry_prices[trade.primary_code],
        "exit_price": float(close_prices[trade.primary_code]),
        "ret": float(ret),
        "hold_days": int(exit_idx - trade.entry_idx),
        "cost": float(trade.entry_cost / trade.entry_cash),
        "bull_or_bear": trade.bull_or_bear,
        "exit_reason": "end_of_backtest",
        "target_ratio": float(trade.target_ratio),
        "overheat_distance": trade.overheat_distance,
    }


def allocation_name(trade: AllocationTrade) -> str:
    if trade.target_ratio >= 1.0 or trade.primary_code not in BULL_ETFS:
        return ALL_ETFS[trade.primary_code]
    return f"{ALL_ETFS[trade.primary_code]} {trade.target_ratio:.0%} + {ALL_ETFS[DEFENSIVE_CODE]} {1.0 - trade.target_ratio:.0%}"


def allocation_value(trade: AllocationTrade | None, cash: float, close_prices: pd.Series) -> float:
    if trade is None:
        return float(cash)
    return float(sum(qty * float(close_prices[code]) for code, qty in trade.shares.items()))


def run_variant_c(
    open_panel: pd.DataFrame,
    close_panel: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    momentum_window: int,
    cost_one_way: float,
    initial_capital: float,
    overheat_check_etfs: set[str] | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, dict[str, object], pd.DataFrame, pd.DataFrame]:
    close = close_panel.copy()
    open_ = open_panel.copy()
    trend_ma = close["510300"].rolling(VERSION_D.ma_window).mean()
    market_mode = build_market_mode(close, trend_ma, VERSION_D.buffer)
    momentum = close.pct_change(momentum_window)
    ma200 = close[list(BULL_ETFS)].rolling(200).mean()
    backtest_dates = [date for date in close.index if start <= date <= end]
    all_index = {date: idx for idx, date in enumerate(close.index)}
    benchmark_base = float(close.loc[backtest_dates[0], "510300"])

    cash = float(initial_capital)
    open_trade: AllocationTrade | None = None
    pending: PendingAllocation | None = None
    trade_rows: list[dict[str, object]] = []
    leg_rows: list[dict[str, object]] = []
    nav_rows: list[dict[str, object]] = []
    overheat_rows: list[dict[str, object]] = []
    last_mode: str | None = None
    min_hold_skips = 0
    daily_stop_signal_events: list[pd.Timestamp] = []
    daily_stop_entry_day_exempt_events: list[pd.Timestamp] = []

    for date in backtest_dates:
        idx = all_index[date]

        if pending is not None and (open_trade is None or pending.target_code != open_trade.primary_code):
            if can_sell_all(open_trade, idx):
                executed_reason = pending.exit_reason
                if open_trade is not None:
                    trade_row, cash, rows = close_allocation(
                        open_trade,
                        exit_date=date,
                        exit_idx=idx,
                        open_prices=open_.loc[date],
                        cost_rate=cost_one_way,
                        exit_reason=executed_reason,
                    )
                    trade_rows.append(trade_row)
                    leg_rows.extend(rows)
                    open_trade = None
                open_trade, cash, rows = buy_allocation(
                    date=date,
                    idx=idx,
                    pending=pending,
                    cash=cash,
                    open_prices=open_.loc[date],
                    cost_rate=cost_one_way,
                )
                leg_rows.extend(rows)
                if pending.overheat_distance is not None and pending.target_ratio < 1.0:
                    overheat_rows.append(
                        {
                            "signal_date": pending.signal_date.date().isoformat(),
                            "entry_date": date.date().isoformat(),
                            "code": pending.target_code,
                            "distance_to_ma200": float(pending.overheat_distance),
                            "exit_reason": pending.exit_reason,
                        }
                    )
                pending = None

        portfolio_value = allocation_value(open_trade, cash, close.loc[date])
        hold_etf = "CASH" if open_trade is None else allocation_name(open_trade)
        nav_rows.append(
            {
                "date": date.date().isoformat(),
                "nav": float(portfolio_value / initial_capital),
                "benchmark_nav": float(close.loc[date, "510300"] / benchmark_base),
                "hold_etf": hold_etf,
            }
        )

        mode = market_mode.loc[date]
        mode_changed = mode in {"bull", "bear"} and last_mode in {"bull", "bear"} and mode != last_mode
        triggered_stop = False
        if open_trade is not None:
            prev_idx = idx - 1
            if prev_idx >= 0:
                prev_date = close.index[prev_idx]
                primary_ret = float(close.loc[date, open_trade.primary_code] / close.loc[prev_date, open_trade.primary_code] - 1.0)
                if primary_ret <= DAILY_STOP:
                    if idx == open_trade.entry_idx:
                        daily_stop_entry_day_exempt_events.append(date)
                    else:
                        bear_target = choose_bear_target(date, momentum)
                        if bear_target is not None:
                            daily_stop_signal_events.append(date)
                            pending = PendingAllocation(date, bear_target, "bear", "daily_stop", 1.0, None)
                            triggered_stop = True

        if not triggered_stop:
            target, target_mode = choose_target(date, market_mode, momentum)
            if target is not None and target_mode is not None:
                current_code = open_trade.primary_code if open_trade is not None else None
                if target == current_code:
                    pending = None
                else:
                    within_min_hold = (
                        open_trade is not None
                        and idx - open_trade.entry_idx < MIN_HOLD_DAYS
                        and not mode_changed
                    )
                    if within_min_hold:
                        min_hold_skips += 1
                    else:
                        ratio, distance = position_ratio(target, date, close, ma200, overheat_check_etfs)
                        pending = PendingAllocation(
                            signal_date=date,
                            target_code=target,
                            bull_or_bear=target_mode,
                            exit_reason="trend_change" if mode_changed else "momentum",
                            target_ratio=ratio,
                            overheat_distance=distance,
                        )

        if mode in {"bull", "bear"}:
            last_mode = str(mode)

    nav = pd.DataFrame(nav_rows)
    nav["date"] = pd.to_datetime(nav["date"])
    nav["drawdown"] = nav["nav"] / nav["nav"].cummax() - 1.0
    nav = nav[["date", "nav", "drawdown", "benchmark_nav", "hold_etf"]]

    if open_trade is not None:
        trade_rows.append(
            end_allocation(
                open_trade,
                exit_date=pd.Timestamp(backtest_dates[-1]),
                exit_idx=all_index[backtest_dates[-1]],
                close_prices=close.loc[backtest_dates[-1]],
            )
        )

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
    daily_stop_mask = trades["exit_reason"] == "daily_stop"
    daily_stop_exit_count = int(daily_stop_mask.sum())
    summary["daily_stop_count"] = daily_stop_exit_count
    summary["daily_stop_exit_count"] = daily_stop_exit_count
    summary["daily_stop_signal_count"] = int(len(daily_stop_signal_events))
    summary["daily_stop_entry_day_exempt_count"] = int(len(daily_stop_entry_day_exempt_events))
    summary["min_hold_skip_count"] = int(min_hold_skips)
    annual = annual_returns(nav, trades)
    overheat = pd.DataFrame(overheat_rows)
    legs = pd.DataFrame(leg_rows)
    return nav, trades, annual, summary, overheat, legs


def format_summary_table(data: pd.DataFrame) -> pd.DataFrame:
    show = data.copy()
    for col in ["annual_ret", "MDD", "win_rate_by_trade"]:
        if col in show.columns:
            show[col] = show[col].map(pct)
    for col in ["sharpe", "calmar"]:
        if col in show.columns:
            show[col] = show[col].map(lambda x: "" if pd.isna(x) else f"{float(x):.2f}")
    return show


def summary_row(label: str, summary: dict[str, object]) -> dict[str, object]:
    return {
        "version": label,
        "annual_ret": summary["annual_ret"],
        "MDD": summary["MDD"],
        "MDD_period": f"{summary.get('mdd_start')}~{summary.get('mdd_end')}",
        "sharpe": summary["sharpe"],
        "calmar": summary["calmar"],
        "n_total_trades": summary["n_total_trades"],
        "win_rate_by_trade": summary.get("win_rate_by_trade"),
    }


def annual_compare(annual_map: dict[str, pd.DataFrame]) -> pd.DataFrame:
    result: pd.DataFrame | None = None
    for label, annual in annual_map.items():
        piece = annual[["year", "strategy_ret"]].rename(columns={"strategy_ret": label})
        result = piece if result is None else pd.merge(result, piece, on="year", how="outer")
    return result.sort_values("year").reset_index(drop=True) if result is not None else pd.DataFrame(columns=["year"])


def combine_with_sb1(d_nav: pd.DataFrame, sb1_nav: pd.DataFrame) -> pd.DataFrame:
    nav = pd.DataFrame(
        {
            "date": d_nav["date"],
            "nav": D_WEIGHT * d_nav["nav"].to_numpy() + SB1_WEIGHT * sb1_nav["nav"].to_numpy(),
            "benchmark_nav": d_nav["benchmark_nav"].to_numpy(),
        }
    )
    nav["drawdown"] = nav["nav"] / nav["nav"].cummax() - 1.0
    nav["hold_etf"] = "D70+SB30"
    return nav[["date", "nav", "drawdown", "benchmark_nav", "hold_etf"]]


def overheat_forward_stats(overheat: pd.DataFrame, open_panel: pd.DataFrame) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    if overheat.empty:
        return pd.DataFrame(columns=["code", "trigger_count", "full_position_fwd20", "half_position_fwd20", "difference"])
    dates = pd.DatetimeIndex(open_panel.index)
    pos = {date: idx for idx, date in enumerate(dates)}
    enriched = []
    for _, row in overheat.iterrows():
        entry_date = pd.Timestamp(row["entry_date"])
        code = str(row["code"])
        if entry_date not in pos:
            continue
        entry_idx = pos[entry_date]
        exit_idx = entry_idx + 20
        if exit_idx >= len(dates):
            continue
        exit_date = dates[exit_idx]
        target_ret = float(open_panel.loc[exit_date, code] / open_panel.loc[entry_date, code] - 1.0)
        bond_ret = float(open_panel.loc[exit_date, DEFENSIVE_CODE] / open_panel.loc[entry_date, DEFENSIVE_CODE] - 1.0)
        half_ret = 0.5 * target_ret + 0.5 * bond_ret
        enriched.append({"code": code, "full": target_ret, "half": half_ret})
    frame = pd.DataFrame(enriched)
    if frame.empty:
        return pd.DataFrame(columns=["code", "trigger_count", "full_position_fwd20", "half_position_fwd20", "difference"])
    for code, group in frame.groupby("code", sort=True):
        full = float(group["full"].mean())
        half = float(group["half"].mean())
        rows.append(
            {
                "code": code,
                "trigger_count": int(len(group)),
                "full_position_fwd20": full,
                "half_position_fwd20": half,
                "difference": half - full,
            }
        )
    rows.append(
        {
            "code": "ALL",
            "trigger_count": int(len(frame)),
            "full_position_fwd20": float(frame["full"].mean()),
            "half_position_fwd20": float(frame["half"].mean()),
            "difference": float((frame["half"] - frame["full"]).mean()),
        }
    )
    return pd.DataFrame(rows)


def current_overheat_status(close_panel: pd.DataFrame) -> pd.DataFrame:
    ma200 = close_panel[list(BULL_ETFS)].rolling(200).mean()
    latest = close_panel.index[-1]
    rows = []
    for code in BULL_ETFS:
        price = float(close_panel.loc[latest, code])
        ma = float(ma200.loc[latest, code])
        distance = price / ma - 1.0 if ma > 0 else np.nan
        rows.append(
            {
                "date": latest.date().isoformat(),
                "code": code,
                "close": price,
                "ma200": ma,
                "distance_to_ma200": distance,
                "overheat": bool(distance > OVERHEAT_THRESHOLD) if np.isfinite(distance) else False,
            }
        )
    return pd.DataFrame(rows)


def data_quality_flags(close_panel: pd.DataFrame, threshold: float = 0.30) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for code in BULL_ETFS:
        ret = close_panel[code].pct_change()
        flags = ret[ret.abs() > threshold]
        for date, value in flags.items():
            prev_idx = close_panel.index.get_loc(date) - 1
            prev_date = close_panel.index[prev_idx] if prev_idx >= 0 else pd.NaT
            rows.append(
                {
                    "code": code,
                    "date": pd.Timestamp(date).date().isoformat(),
                    "prev_date": pd.Timestamp(prev_date).date().isoformat() if not pd.isna(prev_date) else "",
                    "prev_close": float(close_panel.loc[prev_date, code]) if not pd.isna(prev_date) else np.nan,
                    "close": float(close_panel.loc[date, code]),
                    "daily_ret": float(value),
                    "note": "abs daily return > 30%; check split/adjustment/data discontinuity before relying on MA200-distance rules",
                }
            )
    return pd.DataFrame(rows)


def ma200_distance_window(close_panel: pd.DataFrame, code: str, center_date: str, before: int = 5, after: int = 5) -> pd.DataFrame:
    data = pd.DataFrame(
        {
            "date": close_panel.index,
            "close": close_panel[code].to_numpy(),
        }
    )
    data["ma200"] = data["close"].rolling(200).mean()
    data["distance_to_ma200"] = data["close"] / data["ma200"] - 1.0
    center = pd.Timestamp(center_date)
    matches = data.index[data["date"].eq(center)]
    if len(matches) == 0:
        return pd.DataFrame(columns=["date", "close", "ma200", "distance_to_ma200"])
    idx = int(matches[0])
    result = data.iloc[max(0, idx - before) : idx + after + 1].copy()
    result["date"] = result["date"].dt.date.astype(str)
    return result


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Compare D strategy with Rule C overheat position sizing.")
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
    nav_c, trades_c, annual_c, summary_c, overheat, legs_c = run_variant_c(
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
    portfolio_c = combine_with_sb1(nav_c, sb1.nav)
    summary_portfolio_d = summarize_nav(portfolio_d, n_trades=int(summary_d["n_total_trades"]) + sb1.rebalance_count)
    summary_portfolio_c = summarize_nav(portfolio_c, n_trades=int(summary_c["n_total_trades"]) + sb1.rebalance_count)
    annual_portfolio_d = annual_returns(portfolio_d, trades_d)
    annual_portfolio_c = annual_returns(portfolio_c, trades_c)

    comparison = pd.DataFrame(
        [
            summary_row("D原版", summary_d),
            summary_row("规则C", summary_c),
        ]
    )
    annual = annual_compare({"D原版": annual_d, "规则C": annual_c})
    annual_with_diff = annual.copy()
    annual_with_diff["diff_rule_c_minus_d"] = annual_with_diff["规则C"] - annual_with_diff["D原版"]
    portfolio_comparison = pd.DataFrame(
        [
            summary_row("D70+SB30（原版）", summary_portfolio_d),
            summary_row("规则C_70+SB30", summary_portfolio_c),
        ]
    )
    portfolio_annual = annual_compare({"D70+SB30（原版）": annual_portfolio_d, "规则C_70+SB30": annual_portfolio_c})
    fwd_stats = overheat_forward_stats(overheat, open_panel)
    current_status = current_overheat_status(close_panel)
    quality_flags = data_quality_flags(close_panel)
    diagnostic_510500 = ma200_distance_window(close_panel, "510500", "2015-04-15", before=5, after=5)

    nav_d.to_csv(output_dir / "d_original_nav_daily.csv", index=False, encoding="utf-8")
    trades_d.to_csv(output_dir / "d_original_trades.csv", index=False, encoding="utf-8")
    annual_d.to_csv(output_dir / "d_original_annual_returns.csv", index=False, encoding="utf-8")
    nav_c.to_csv(output_dir / "rule_c_nav_daily.csv", index=False, encoding="utf-8")
    trades_c.to_csv(output_dir / "rule_c_trades.csv", index=False, encoding="utf-8")
    legs_c.to_csv(output_dir / "rule_c_trade_legs.csv", index=False, encoding="utf-8")
    annual_c.to_csv(output_dir / "rule_c_annual_returns.csv", index=False, encoding="utf-8")
    overheat.to_csv(output_dir / "rule_c_overheat_triggers.csv", index=False, encoding="utf-8")
    comparison.to_csv(output_dir / "d_vs_rule_c_summary.csv", index=False, encoding="utf-8")
    annual.to_csv(output_dir / "d_vs_rule_c_annual_returns.csv", index=False, encoding="utf-8")
    annual_with_diff.to_csv(output_dir / "d_vs_rule_c_annual_returns_with_diff.csv", index=False, encoding="utf-8")
    portfolio_comparison.to_csv(output_dir / "portfolio_d_vs_rule_c_summary.csv", index=False, encoding="utf-8")
    portfolio_annual.to_csv(output_dir / "portfolio_d_vs_rule_c_annual_returns.csv", index=False, encoding="utf-8")
    fwd_stats.to_csv(output_dir / "rule_c_overheat_forward20_stats.csv", index=False, encoding="utf-8")
    current_status.to_csv(output_dir / "current_overheat_status.csv", index=False, encoding="utf-8")
    quality_flags.to_csv(output_dir / "data_quality_flags.csv", index=False, encoding="utf-8")
    diagnostic_510500.to_csv(output_dir / "diagnostic_510500_ma200_20150415_window.csv", index=False, encoding="utf-8")
    save_nav_chart(nav_c, output_dir / "rule_c_nav_chart.png")
    save_table_png(format_summary_table(comparison), output_dir / "d_vs_rule_c_summary_table.png", "D vs Rule C")
    save_table_png(format_summary_table(portfolio_comparison), output_dir / "portfolio_d_vs_rule_c_summary_table.png", "Portfolio D vs Rule C")

    summary_json = {
        "rule_c": {
            "overheat_threshold": OVERHEAT_THRESHOLD,
            "defensive_code": DEFENSIVE_CODE,
            "description": "When a bull ETF target is >25% above its own MA200, allocate 50% to target ETF and 50% to 511010 at the next entry. No intra-holding rebalance.",
        },
        "d_original": summary_d,
        "d_original_key_stats": key_stats_d,
        "rule_c_summary": summary_c,
        "portfolio_d_original": summary_portfolio_d,
        "portfolio_rule_c": summary_portfolio_c,
        "sb1_coverage": sb1_coverage,
        "pre_bond_proxy_code": pre_bond_proxy_code,
        "data_quality_flag_count": int(len(quality_flags)),
    }
    with (output_dir / "summary.json").open("w", encoding="utf-8") as f:
        json.dump(summary_json, f, ensure_ascii=False, indent=2)

    annual_show = annual_with_diff.copy()
    for col in annual_show.columns:
        if col != "year":
            annual_show[col] = annual_show[col].map(pct)
    portfolio_annual_show = portfolio_annual.copy()
    for col in portfolio_annual_show.columns:
        if col != "year":
            portfolio_annual_show[col] = portfolio_annual_show[col].map(pct)
    current_show = current_status.copy()
    current_show["close"] = current_show["close"].map(lambda x: f"{x:.3f}")
    current_show["ma200"] = current_show["ma200"].map(lambda x: f"{x:.3f}")
    current_show["distance_to_ma200"] = current_show["distance_to_ma200"].map(pct)

    print("\n=== D原版 vs 规则C核心对比 ===")
    print(format_summary_table(comparison).to_string(index=False))
    print("\n=== 年度收益对比 ===")
    print(annual_show.to_string(index=False))
    print("\n=== 规则C过热触发统计 ===")
    trigger_counts = overheat["code"].value_counts().sort_index() if not overheat.empty else pd.Series(dtype="int64")
    print(f"总触发次数：{int(trigger_counts.sum())}次")
    for code in BULL_ETFS:
        print(f"  {code}触发：{int(trigger_counts.get(code, 0))}次")
    print("\n触发时的平均后续20日收益：")
    if fwd_stats.empty:
        print("  无可计算触发样本")
    else:
        show_fwd = fwd_stats.copy()
        for col in ["full_position_fwd20", "half_position_fwd20", "difference"]:
            show_fwd[col] = show_fwd[col].map(pct)
        print(show_fwd.to_string(index=False))
    print("\n当前状态：")
    print(current_show.to_string(index=False))
    print("\n=== 数据质量提示 ===")
    if quality_flags.empty:
        print("未发现股票ETF单日涨跌幅绝对值超过30%的价格断点。")
    else:
        print(f"发现 {len(quality_flags)} 条股票ETF单日涨跌幅绝对值超过30%的价格断点，已输出 data_quality_flags.csv。")
        print(quality_flags.head(10).to_string(index=False))
        print("\n510500 2015-04-15前后MA200距离诊断：")
        diagnostic_show = diagnostic_510500.copy()
        diagnostic_show["close"] = diagnostic_show["close"].map(lambda x: f"{x:.3f}")
        diagnostic_show["ma200"] = diagnostic_show["ma200"].map(lambda x: f"{x:.3f}")
        diagnostic_show["distance_to_ma200"] = diagnostic_show["distance_to_ma200"].map(pct)
        print(diagnostic_show.to_string(index=False))
    print("\n=== 组合层面对比（D70+SB30） ===")
    print(format_summary_table(portfolio_comparison).to_string(index=False))
    print("\n=== 组合年度收益对比 ===")
    print(portfolio_annual_show.to_string(index=False))

    annual_cost = summary_c["annual_ret"] - summary_d["annual_ret"]
    mdd_improvement = summary_c["MDD"] - summary_d["MDD"]
    annual_diff = annual.copy()
    annual_diff["diff"] = annual_diff["规则C"] - annual_diff["D原版"]
    worst_cost_row = annual_diff.loc[annual_diff["diff"].idxmin()]
    current_159915 = current_status[current_status["code"] == "159915"].iloc[0]
    print("\n=== 关键结论 ===")
    print("规则C vs D原版：")
    print(f"  年化代价：{annual_cost * 100:+.2f}%")
    print(f"  MDD改善：{mdd_improvement * 100:+.2f}%")
    print(f"  强趋势年最大代价：{int(worst_cost_row['year'])}年 {float(worst_cost_row['diff']) * 100:+.2f}%")
    print(f"  2020年代价：{float(annual_diff.loc[annual_diff['year'] == 2020, 'diff'].iloc[0]) * 100:+.2f}%")
    print(
        "  当前是否触发规则C："
        f"{'是' if bool(current_159915['overheat']) else '否'}"
        f"（今天159915距MA200 {pct(float(current_159915['distance_to_ma200']))}）"
    )
    print(f"\noutputs={output_dir}")


if __name__ == "__main__":
    main()
