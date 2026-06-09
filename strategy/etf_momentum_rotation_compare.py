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
    ALL_ETFS,
    BEAR_ETFS,
    COST_ONE_WAY,
    END_DATE,
    INITIAL_CAPITAL,
    MOMENTUM_WINDOW,
    START_DATE,
    OpenTrade,
    annual_returns,
    build_market_mode,
    buy_position,
    can_sell,
    check_t1_constraint,
    choose_target,
    load_price_panel,
    performance_summary,
    pct,
    run_backtest,
    save_nav_chart,
    save_table_png,
)


DEFAULT_OUTPUT_DIR = RESEARCH_OUTPUT_DIR / "etf_momentum_rotation_compare_v1"


@dataclass(frozen=True)
class Variant:
    version: str
    label: str
    ma_window: int
    buffer: float


VARIANTS = [
    Variant("A_MA200", "A: MA200", 200, 0.00),
    Variant("B_MA60", "B: MA60", 60, 0.00),
    Variant("C_MA200_BUF2", "C: MA200+2%buf", 200, 0.02),
]
VERSION_D = Variant("D_MA200_STOP_MINHOLD", "D: MA200+stop+minhold", 200, 0.00)
VERSION_F = Variant("F_REENTRY", "F", 200, 0.00)
DAILY_STOP = -0.07
MIN_HOLD_DAYS = 10
COOLDOWN_DAYS = [10, 15, 20]
FOCUS_YEARS = [2015, 2018, 2022, 2023, 2024, 2025]


@dataclass
class PendingOrderD:
    signal_date: pd.Timestamp
    target_code: str
    bull_or_bear: str
    exit_reason: str


def dump_variant_outputs(
    output_dir: Path,
    variant: Variant,
    nav: pd.DataFrame,
    trades: pd.DataFrame,
    annual: pd.DataFrame,
    summary: dict[str, object],
) -> None:
    variant_dir = output_dir / variant.version
    variant_dir.mkdir(parents=True, exist_ok=True)
    nav.to_csv(variant_dir / "nav_daily.csv", index=False, encoding="utf-8")
    trades.to_csv(variant_dir / "trades.csv", index=False, encoding="utf-8")
    annual.to_csv(variant_dir / "annual_returns.csv", index=False, encoding="utf-8")
    with (variant_dir / "summary.json").open("w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    save_nav_chart(nav, variant_dir / "nav_chart.png")


def run_variant(
    variant: Variant,
    open_panel: pd.DataFrame,
    close_panel: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    momentum_window: int,
    cost_one_way: float,
    initial_capital: float,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, dict[str, object]]:
    nav, trades, _signals = run_backtest(
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=end,
        ma_window=variant.ma_window,
        momentum_window=momentum_window,
        trend_buffer=variant.buffer,
        cost_rate=cost_one_way,
        initial_capital=initial_capital,
    )
    check_t1_constraint(trades)
    summary = performance_summary(nav, trades, initial_capital)
    annual = annual_returns(nav, trades)
    return nav, trades, annual, summary


def choose_bear_target(date: pd.Timestamp, momentum: pd.DataFrame) -> str | None:
    values = momentum.loc[date, list(BEAR_ETFS)].dropna()
    if values.empty:
        return None
    if (values < 0).all():
        return "511010"
    return str(values.idxmax())


def close_position_d(
    trade: OpenTrade,
    exit_date: pd.Timestamp,
    exit_idx: int,
    exit_price: float,
    cost_rate: float,
    exit_reason: str,
) -> tuple[dict[str, object], float]:
    gross_cash = trade.shares * exit_price
    exit_cost = gross_cash * cost_rate
    cash_after_exit = gross_cash - exit_cost
    total_cost = trade.entry_cost + exit_cost
    ret = cash_after_exit / trade.entry_cash - 1.0
    row = {
        "entry_date": trade.entry_date.date().isoformat(),
        "exit_date": exit_date.date().isoformat(),
        "code": trade.code,
        "name": trade.name,
        "entry_price": trade.entry_price,
        "exit_price": float(exit_price),
        "ret": float(ret),
        "hold_days": int(exit_idx - trade.entry_idx),
        "cost": float(total_cost / trade.entry_cash),
        "bull_or_bear": trade.bull_or_bear,
        "exit_reason": exit_reason,
    }
    return row, float(cash_after_exit)


def end_trade_d(trade: OpenTrade, exit_date: pd.Timestamp, exit_idx: int, close_price: float) -> dict[str, object]:
    ret = trade.shares * close_price / trade.entry_cash - 1.0
    return {
        "entry_date": trade.entry_date.date().isoformat(),
        "exit_date": exit_date.date().isoformat(),
        "code": trade.code,
        "name": trade.name,
        "entry_price": trade.entry_price,
        "exit_price": float(close_price),
        "ret": float(ret),
        "hold_days": int(exit_idx - trade.entry_idx),
        "cost": float(trade.entry_cost / trade.entry_cash),
        "bull_or_bear": trade.bull_or_bear,
        "exit_reason": "end_of_backtest",
    }


def run_variant_d(
    open_panel: pd.DataFrame,
    close_panel: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    momentum_window: int,
    cost_one_way: float,
    initial_capital: float,
    cooldown_days: int = 0,
    reentry_condition: bool = False,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, dict[str, object], dict[str, object]]:
    close = close_panel.copy()
    open_ = open_panel.copy()
    trend_ma = close["510300"].rolling(VERSION_D.ma_window).mean()
    market_mode = build_market_mode(close, trend_ma, VERSION_D.buffer)
    momentum = close.pct_change(momentum_window)
    backtest_dates = [date for date in close.index if start <= date <= end]
    all_index = {date: idx for idx, date in enumerate(close.index)}
    benchmark_base = float(close.loc[backtest_dates[0], "510300"])

    cash = float(initial_capital)
    open_trade: OpenTrade | None = None
    pending: PendingOrderD | None = None
    trade_rows: list[dict[str, object]] = []
    nav_rows: list[dict[str, object]] = []
    last_mode: str | None = None
    daily_stop_signal_events: list[pd.Timestamp] = []
    daily_stop_entry_day_exempt_events: list[pd.Timestamp] = []
    min_hold_skips = 0
    cooldown_until_idx: int | None = None
    cooldown_entry_count = 0
    reentry_lock_active = False
    reentry_cooldown_end_idx: int | None = None
    reentry_wait_records: list[dict[str, object]] = []

    for date in backtest_dates:
        idx = all_index[date]

        if pending is not None and (open_trade is None or pending.target_code != open_trade.code):
            if can_sell(open_trade, idx):
                executed_reason = pending.exit_reason
                executed_target = pending.target_code
                if open_trade is not None:
                    trade_row, cash = close_position_d(
                        open_trade,
                        exit_date=date,
                        exit_idx=idx,
                        exit_price=float(open_.loc[date, open_trade.code]),
                        cost_rate=cost_one_way,
                        exit_reason=executed_reason,
                    )
                    trade_rows.append(trade_row)
                    open_trade = None
                open_trade, cash = buy_position(
                    date=date,
                    idx=idx,
                    code=pending.target_code,
                    mode=pending.bull_or_bear,
                    cash=cash,
                    open_price=float(open_.loc[date, pending.target_code]),
                    cost_rate=cost_one_way,
                )
                if cooldown_days > 0 and executed_reason == "daily_stop" and executed_target in BEAR_ETFS:
                    cooldown_until_idx = idx + cooldown_days
                    cooldown_entry_count += 1
                    if reentry_condition:
                        reentry_lock_active = True
                        reentry_cooldown_end_idx = cooldown_until_idx
                if executed_reason == "reentry":
                    if reentry_cooldown_end_idx is not None:
                        reentry_wait_records.append(
                            {
                                "entry_date": date,
                                "wait_days": int(idx - reentry_cooldown_end_idx),
                            }
                        )
                    reentry_lock_active = False
                    reentry_cooldown_end_idx = None
                pending = None

        if open_trade is None:
            portfolio_value = cash
            hold_etf = "CASH"
        else:
            portfolio_value = open_trade.shares * float(close.loc[date, open_trade.code])
            hold_etf = ALL_ETFS[open_trade.code]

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
        in_cooldown = cooldown_until_idx is not None and idx <= cooldown_until_idx
        if in_cooldown:
            bear_target = choose_bear_target(date, momentum)
            if bear_target is not None:
                current_code = open_trade.code if open_trade is not None else None
                if bear_target == current_code:
                    pending = None
                else:
                    pending = PendingOrderD(date, bear_target, "bear", "cooldown")
            if mode in {"bull", "bear"}:
                last_mode = str(mode)
            continue

        post_cooldown = (
            reentry_condition
            and reentry_lock_active
            and reentry_cooldown_end_idx is not None
            and idx > reentry_cooldown_end_idx
        )
        if post_cooldown:
            bull_values = momentum.loc[date, ["510300", "510500", "159915"]].dropna()
            best_bull = str(bull_values.idxmax()) if not bull_values.empty else None
            bull_trend = bool(close.loc[date, "510300"] > trend_ma.loc[date]) if not pd.isna(trend_ma.loc[date]) else False
            momentum_positive = best_bull is not None and float(momentum.loc[date, best_bull]) > 0
            if bull_trend and momentum_positive and best_bull is not None:
                current_code = open_trade.code if open_trade is not None else None
                if best_bull == current_code:
                    pending = None
                    reentry_lock_active = False
                    reentry_cooldown_end_idx = None
                else:
                    pending = PendingOrderD(date, best_bull, "bull", "reentry")
            else:
                bear_target = choose_bear_target(date, momentum)
                if bear_target is not None:
                    current_code = open_trade.code if open_trade is not None else None
                    if bear_target == current_code:
                        pending = None
                    else:
                        pending = PendingOrderD(date, bear_target, "bear", "cooldown")
            if mode in {"bull", "bear"}:
                last_mode = str(mode)
            continue

        triggered_stop = False
        if open_trade is not None:
            prev_idx = idx - 1
            if prev_idx >= 0:
                prev_date = close.index[prev_idx]
                holding_ret = float(close.loc[date, open_trade.code] / close.loc[prev_date, open_trade.code] - 1.0)
                if holding_ret <= DAILY_STOP:
                    if idx == open_trade.entry_idx:
                        daily_stop_entry_day_exempt_events.append(date)
                    else:
                        bear_target = choose_bear_target(date, momentum)
                        if bear_target is not None:
                            daily_stop_signal_events.append(date)
                            pending = PendingOrderD(date, bear_target, "bear", "daily_stop")
                            triggered_stop = True

        if not triggered_stop:
            target, target_mode = choose_target(date, market_mode, momentum)
            if target is not None and target_mode is not None:
                current_code = open_trade.code if open_trade is not None else None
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
                        pending = PendingOrderD(
                            signal_date=date,
                            target_code=target,
                            bull_or_bear=target_mode,
                            exit_reason="trend_change" if mode_changed else "momentum",
                        )

        if mode in {"bull", "bear"}:
            last_mode = str(mode)

    nav = pd.DataFrame(nav_rows)
    nav["date"] = pd.to_datetime(nav["date"])
    nav["drawdown"] = nav["nav"] / nav["nav"].cummax() - 1.0
    nav = nav[["date", "nav", "drawdown", "benchmark_nav", "hold_etf"]]

    if open_trade is not None:
        trade_rows.append(
            end_trade_d(
                open_trade,
                exit_date=pd.Timestamp(backtest_dates[-1]),
                exit_idx=all_index[backtest_dates[-1]],
                close_price=float(close.loc[backtest_dates[-1], open_trade.code]),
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
        ],
    )
    check_t1_constraint(trades[trades["exit_reason"] != "end_of_backtest"].copy())
    summary = performance_summary(nav, trades, initial_capital)
    annual = annual_returns(nav, trades)
    daily_stop_mask = trades["exit_reason"] == "daily_stop"
    daily_stop_exit_dates = pd.to_datetime(trades.loc[daily_stop_mask, "exit_date"], errors="coerce")
    daily_stop_exit_count = int(daily_stop_mask.sum())
    key_stats = {
        "daily_stop_count": daily_stop_exit_count,
        "daily_stop_count_2015": int((daily_stop_exit_dates.dt.year == 2015).sum()),
        "daily_stop_exit_count": daily_stop_exit_count,
        "daily_stop_exit_count_2015": int((daily_stop_exit_dates.dt.year == 2015).sum()),
        "daily_stop_signal_count": int(len(daily_stop_signal_events)),
        "daily_stop_signal_count_2015": int(sum(pd.Timestamp(value).year == 2015 for value in daily_stop_signal_events)),
        "daily_stop_entry_day_exempt_count": int(len(daily_stop_entry_day_exempt_events)),
        "daily_stop_entry_day_exempt_count_2015": int(sum(pd.Timestamp(value).year == 2015 for value in daily_stop_entry_day_exempt_events)),
        "min_hold_skip_count": int(min_hold_skips),
        "cooldown_days": int(cooldown_days),
        "cooldown_entry_count": int(cooldown_entry_count),
        "reentry_wait_count": int(len(reentry_wait_records)),
        "avg_reentry_wait_days": float(np.mean([row["wait_days"] for row in reentry_wait_records])) if reentry_wait_records else np.nan,
        "max_reentry_wait_days": int(max([row["wait_days"] for row in reentry_wait_records])) if reentry_wait_records else 0,
        "max_reentry_wait_year": int(
            pd.Timestamp(
                max(reentry_wait_records, key=lambda row: row["wait_days"])["entry_date"]
            ).year
        )
        if reentry_wait_records
        else None,
    }
    return nav, trades, annual, summary, key_stats


def comparison_row(variant: Variant, summary: dict[str, object]) -> dict[str, object]:
    return {
        "version": variant.label,
        "ma_window": variant.ma_window,
        "buffer": variant.buffer,
        "total_ret": summary["total_ret"],
        "annual_ret": summary["annual_ret"],
        "MDD": summary["MDD"],
        "MDD_period": f"{summary['mdd_start']}~{summary['mdd_end']}",
        "sharpe": summary["sharpe"],
        "calmar": summary["calmar"],
        "n_total_trades": summary["n_total_trades"],
        "win_rate_by_trade": summary["win_rate_by_trade"],
    }


def build_annual_comparison(annual_by_variant: dict[str, pd.DataFrame]) -> pd.DataFrame:
    result: pd.DataFrame | None = None
    for label, annual in annual_by_variant.items():
        piece = annual[["year", "strategy_ret"]].rename(columns={"strategy_ret": label})
        result = piece if result is None else pd.merge(result, piece, on="year", how="outer")
    if result is None:
        return pd.DataFrame(columns=["year"])
    return result.sort_values("year").reset_index(drop=True)


def format_percent_columns(data: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    show = data.copy()
    for col in columns:
        if col in show.columns:
            show[col] = show[col].map(pct)
    for col in ["sharpe", "calmar"]:
        if col in show.columns:
            show[col] = show[col].map(lambda x: "" if pd.isna(x) else f"{float(x):.2f}")
    return show


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Compare ETF momentum rotation trend filters.")
    parser.add_argument("--price-dir", type=Path, default=TDX_DAILY_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--start-date", default=START_DATE)
    parser.add_argument("--end-date", default=END_DATE)
    parser.add_argument("--momentum-window", type=int, default=MOMENTUM_WINDOW)
    parser.add_argument("--cost-one-way", type=float, default=COST_ONE_WAY)
    parser.add_argument("--initial-capital", type=float, default=INITIAL_CAPITAL)
    parser.add_argument("--version-d-only", action="store_true")
    parser.add_argument("--cooldown-scan", action="store_true")
    parser.add_argument("--reentry-compare", action="store_true")
    return parser.parse_args()


def yearly_mdd(nav: pd.DataFrame, year: int) -> float:
    data = nav[nav["date"].dt.year == year].copy()
    if data.empty:
        return np.nan
    rebased = data["nav"] / float(data["nav"].iloc[0])
    return float((rebased / rebased.cummax() - 1.0).min())


def subperiod_annual_ret(nav: pd.DataFrame, start_date: str, end_date: str) -> float:
    data = nav[(nav["date"] >= pd.Timestamp(start_date)) & (nav["date"] <= pd.Timestamp(end_date))].copy()
    if len(data) < 2:
        return np.nan
    first = pd.Timestamp(data["date"].iloc[0])
    last = pd.Timestamp(data["date"].iloc[-1])
    years = max((last - first).days / 365.25, 1e-9)
    rebased = data["nav"] / float(data["nav"].iloc[0])
    return float(rebased.iloc[-1] ** (1.0 / years) - 1.0)


def run_version_d_only(args: argparse.Namespace, open_panel: pd.DataFrame, close_panel: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> None:
    nav_a, trades_a, annual_a, summary_a = run_variant(
        VARIANTS[0],
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=end,
        momentum_window=args.momentum_window,
        cost_one_way=args.cost_one_way,
        initial_capital=args.initial_capital,
    )
    nav_d, trades_d, annual_d, summary_d, key_stats = run_variant_d(
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=end,
        momentum_window=args.momentum_window,
        cost_one_way=args.cost_one_way,
        initial_capital=args.initial_capital,
    )

    variant_dir = args.output_dir / VERSION_D.version
    variant_dir.mkdir(parents=True, exist_ok=True)
    nav_d.to_csv(variant_dir / "nav_daily.csv", index=False, encoding="utf-8")
    annual_d.to_csv(variant_dir / "annual_returns.csv", index=False, encoding="utf-8")
    trades_d.to_csv(variant_dir / "trades_full.csv", index=False, encoding="utf-8")
    with (variant_dir / "summary.json").open("w", encoding="utf-8") as f:
        json.dump(summary_d, f, ensure_ascii=False, indent=2)
    save_nav_chart(nav_d, variant_dir / "nav_chart.png")

    version_d_trades = trades_d[
        ["entry_date", "exit_date", "code", "entry_price", "exit_price", "ret", "hold_days", "exit_reason"]
    ].copy()
    version_d_trades.to_csv(args.output_dir / "version_d_trades.csv", index=False, encoding="utf-8")

    comparison = pd.DataFrame(
        [
            comparison_row(VARIANTS[0], summary_a),
            comparison_row(VERSION_D, summary_d),
        ]
    )
    annual_comparison = pd.merge(
        annual_a[["year", "strategy_ret"]].rename(columns={"strategy_ret": VARIANTS[0].label}),
        annual_d[["year", "strategy_ret"]].rename(columns={"strategy_ret": VERSION_D.label}),
        on="year",
        how="outer",
    ).sort_values("year")

    d_entry_dates = pd.to_datetime(trades_d["entry_date"], errors="coerce")
    d_exit_dates = pd.to_datetime(trades_d["exit_date"], errors="coerce")
    daily_stop_mask = trades_d["exit_reason"] == "daily_stop"
    d_2023_trades = int((d_entry_dates.dt.year == 2023).sum())
    key_stats.update(
        {
            "daily_stop_count": int(daily_stop_mask.sum()),
            "daily_stop_count_2015": int((d_exit_dates[daily_stop_mask].dt.year == 2015).sum()),
            "daily_stop_exit_count": int(daily_stop_mask.sum()),
            "daily_stop_exit_count_2015": int((d_exit_dates[daily_stop_mask].dt.year == 2015).sum()),
            "trades_2023": d_2023_trades,
            "mdd_2015": yearly_mdd(nav_d, 2015),
            "version_a_trades_2023": int((pd.to_datetime(trades_a["entry_date"], errors="coerce").dt.year == 2023).sum()),
            "version_a_mdd_2015": yearly_mdd(nav_a, 2015),
        }
    )
    with (args.output_dir / "version_d_key_stats.json").open("w", encoding="utf-8") as f:
        json.dump(key_stats, f, ensure_ascii=False, indent=2)

    comparison.to_csv(args.output_dir / "version_a_d_comparison.csv", index=False, encoding="utf-8")
    annual_comparison.to_csv(args.output_dir / "annual_returns_a_d_comparison.csv", index=False, encoding="utf-8")
    comparison_show = format_percent_columns(comparison, ["total_ret", "annual_ret", "MDD", "win_rate_by_trade"])
    annual_show = format_percent_columns(annual_comparison, [VARIANTS[0].label, VERSION_D.label])
    save_table_png(comparison_show, args.output_dir / "version_a_d_comparison_table.png", "A vs D Comparison")
    save_table_png(annual_show, args.output_dir / "annual_returns_a_d_comparison_table.png", "A vs D Annual Returns")

    print("\n=== 版本A vs 版本D核心对比 ===")
    print(comparison_show.to_string(index=False))
    print("\n=== 年度收益对比 ===")
    print(annual_show.to_string(index=False))
    print("\n=== 版本D关键统计 ===")
    print(f"单日止损退出次数：{key_stats['daily_stop_exit_count']}次（其中2015年{key_stats['daily_stop_exit_count_2015']}次）")
    print(f"单日止损信号次数：{key_stats['daily_stop_signal_count']}次（其中2015年{key_stats['daily_stop_signal_count_2015']}次）")
    print(f"建仓日止损豁免次数：{key_stats['daily_stop_entry_day_exempt_count']}次（其中2015年{key_stats['daily_stop_entry_day_exempt_count_2015']}次）")
    print(f"因min_hold_days跳过的信号次数：{key_stats['min_hold_skip_count']}次")
    print(f"2023年交易次数：{key_stats['trades_2023']}（版本A是{key_stats['version_a_trades_2023']}次）")
    print(f"2015年最大回撤：{pct(key_stats['mdd_2015'])}（版本A是{pct(key_stats['version_a_mdd_2015'])}）")
    print(f"\noutputs={args.output_dir}")


def variant_e(cooldown_days: int) -> Variant:
    return Variant(f"E{cooldown_days}_COOLDOWN", f"E{cooldown_days}", 200, 0.00)


def dump_stop_variant_outputs(
    output_dir: Path,
    variant: Variant,
    nav: pd.DataFrame,
    trades: pd.DataFrame,
    annual: pd.DataFrame,
    summary: dict[str, object],
) -> None:
    variant_dir = output_dir / variant.version
    variant_dir.mkdir(parents=True, exist_ok=True)
    nav.to_csv(variant_dir / "nav_daily.csv", index=False, encoding="utf-8")
    trades.to_csv(variant_dir / "trades_full.csv", index=False, encoding="utf-8")
    annual.to_csv(variant_dir / "annual_returns.csv", index=False, encoding="utf-8")
    with (variant_dir / "summary.json").open("w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    save_nav_chart(nav, variant_dir / "nav_chart.png")


def enriched_key_stats(
    label: str,
    nav: pd.DataFrame,
    trades: pd.DataFrame,
    key_stats: dict[str, object],
) -> dict[str, object]:
    entry_dates = pd.to_datetime(trades["entry_date"], errors="coerce")
    exit_dates = pd.to_datetime(trades["exit_date"], errors="coerce")
    daily_stop_mask = trades["exit_reason"] == "daily_stop"
    return {
        "version": label,
        "cooldown_days": int(key_stats.get("cooldown_days", 0)),
        "daily_stop_count": int(daily_stop_mask.sum()),
        "daily_stop_count_2015": int((exit_dates[daily_stop_mask].dt.year == 2015).sum()),
        "daily_stop_exit_count": int(daily_stop_mask.sum()),
        "daily_stop_exit_count_2015": int((exit_dates[daily_stop_mask].dt.year == 2015).sum()),
        "daily_stop_signal_count": int(key_stats.get("daily_stop_signal_count", 0)),
        "daily_stop_signal_count_2015": int(key_stats.get("daily_stop_signal_count_2015", 0)),
        "daily_stop_entry_day_exempt_count": int(key_stats.get("daily_stop_entry_day_exempt_count", 0)),
        "daily_stop_entry_day_exempt_count_2015": int(key_stats.get("daily_stop_entry_day_exempt_count_2015", 0)),
        "cooldown_entry_count": int(key_stats.get("cooldown_entry_count", 0)),
        "min_hold_skip_count": int(key_stats.get("min_hold_skip_count", 0)),
        "trades_2023": int((entry_dates.dt.year == 2023).sum()),
        "mdd_2015": yearly_mdd(nav, 2015),
        "annual_2016_2026": subperiod_annual_ret(nav, "2016-01-01", "2026-06-02"),
        "reentry_wait_count": int(key_stats.get("reentry_wait_count", 0)),
        "avg_reentry_wait_days": key_stats.get("avg_reentry_wait_days", np.nan),
        "max_reentry_wait_days": int(key_stats.get("max_reentry_wait_days", 0)),
        "max_reentry_wait_year": key_stats.get("max_reentry_wait_year"),
    }


def run_cooldown_scan(args: argparse.Namespace, open_panel: pd.DataFrame, close_panel: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> None:
    run_specs = [(VERSION_D, 0)] + [(variant_e(days), days) for days in COOLDOWN_DAYS]
    comparison_rows: list[dict[str, object]] = []
    annual_by_variant: dict[str, pd.DataFrame] = {}
    key_rows: list[dict[str, object]] = []

    for variant, cooldown_days in run_specs:
        nav, trades, annual, summary, key_stats = run_variant_d(
            open_panel=open_panel,
            close_panel=close_panel,
            start=start,
            end=end,
            momentum_window=args.momentum_window,
            cost_one_way=args.cost_one_way,
            initial_capital=args.initial_capital,
            cooldown_days=cooldown_days,
        )
        dump_stop_variant_outputs(args.output_dir, variant, nav, trades, annual, summary)
        comparison_rows.append(comparison_row(variant, summary))
        annual_by_variant[variant.label] = annual
        key_rows.append(enriched_key_stats(variant.label, nav, trades, key_stats))

    comparison = pd.DataFrame(comparison_rows)
    annual_comparison = build_annual_comparison(annual_by_variant)
    annual_focus = annual_comparison[annual_comparison["year"].isin(FOCUS_YEARS)].copy()
    key_stats_df = pd.DataFrame(key_rows)

    comparison.to_csv(args.output_dir / "version_d_e_cooldown_comparison.csv", index=False, encoding="utf-8")
    annual_comparison.to_csv(args.output_dir / "annual_returns_d_e_comparison.csv", index=False, encoding="utf-8")
    annual_focus.to_csv(args.output_dir / "annual_returns_d_e_focus.csv", index=False, encoding="utf-8")
    key_stats_df.to_csv(args.output_dir / "cooldown_key_stats.csv", index=False, encoding="utf-8")

    comparison_show = format_percent_columns(
        comparison,
        ["total_ret", "annual_ret", "MDD", "win_rate_by_trade"],
    )
    annual_focus_show = format_percent_columns(
        annual_focus,
        [variant.label for variant, _days in run_specs],
    )
    key_stats_show = format_percent_columns(key_stats_df, ["mdd_2015", "annual_2016_2026"])
    save_table_png(comparison_show, args.output_dir / "version_d_e_cooldown_comparison_table.png", "D vs E Cooldown Comparison")
    save_table_png(annual_focus_show, args.output_dir / "annual_returns_d_e_focus_table.png", "D vs E Focus Annual Returns")
    save_table_png(key_stats_show, args.output_dir / "cooldown_key_stats_table.png", "Cooldown Key Stats")

    print("\n=== D vs E冷却期核心对比 ===")
    print(comparison_show.to_string(index=False))
    print("\n=== 重点年度收益对比 ===")
    print(annual_focus_show.to_string(index=False))
    print("\n=== 冷却期效果验证 ===")
    print("2015年各版本MDD：")
    for row in key_rows:
        print(f"  {row['version']}: {pct(row['mdd_2015'])}")
    print("\n冷却期触发次数（全回测期）：")
    for row in key_rows:
        if row["version"] != VERSION_D.label:
            print(f"  {row['version']}: {row['cooldown_entry_count']}次")
    print("\n关键统计：")
    print(key_stats_show.to_string(index=False))
    print(f"\noutputs={args.output_dir}")


def run_reentry_compare(args: argparse.Namespace, open_panel: pd.DataFrame, close_panel: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> None:
    run_specs = [
        (VERSION_D, 0, False),
        (variant_e(20), 20, False),
        (VERSION_F, 20, True),
    ]
    comparison_rows: list[dict[str, object]] = []
    annual_by_variant: dict[str, pd.DataFrame] = {}
    key_rows: list[dict[str, object]] = []
    payloads: dict[str, tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, dict[str, object], dict[str, object]]] = {}

    for variant, cooldown_days, reentry_condition in run_specs:
        nav, trades, annual, summary, key_stats = run_variant_d(
            open_panel=open_panel,
            close_panel=close_panel,
            start=start,
            end=end,
            momentum_window=args.momentum_window,
            cost_one_way=args.cost_one_way,
            initial_capital=args.initial_capital,
            cooldown_days=cooldown_days,
            reentry_condition=reentry_condition,
        )
        dump_stop_variant_outputs(args.output_dir, variant, nav, trades, annual, summary)
        comparison_rows.append(comparison_row(variant, summary))
        annual_by_variant[variant.label] = annual
        key_rows.append(enriched_key_stats(variant.label, nav, trades, key_stats))
        payloads[variant.label] = (nav, trades, annual, summary, key_stats)

    comparison = pd.DataFrame(comparison_rows)
    annual_comparison = build_annual_comparison(annual_by_variant)
    focus_years = [2015, 2016, 2018, 2022, 2023, 2024, 2025]
    annual_focus = annual_comparison[annual_comparison["year"].isin(focus_years)].copy()
    key_stats_df = pd.DataFrame(key_rows)

    nav_f = payloads[VERSION_F.label][0]
    f_2015 = nav_f[nav_f["date"].dt.year == 2015][["date", "nav", "drawdown", "hold_etf"]].copy()
    f_transitions = f_2015.copy()
    f_transitions["prev"] = f_transitions["hold_etf"].shift()
    f_transitions = f_transitions[f_transitions["hold_etf"] != f_transitions["prev"]].drop(columns=["prev"])
    f_transitions.to_csv(args.output_dir / "version_f_transitions_2015.csv", index=False, encoding="utf-8")

    comparison.to_csv(args.output_dir / "version_d_e20_f_comparison.csv", index=False, encoding="utf-8")
    annual_focus.to_csv(args.output_dir / "annual_returns_d_e20_f_focus.csv", index=False, encoding="utf-8")
    key_stats_df.to_csv(args.output_dir / "version_f_key_stats.csv", index=False, encoding="utf-8")

    comparison_show = format_percent_columns(
        comparison,
        ["total_ret", "annual_ret", "MDD", "win_rate_by_trade"],
    )
    annual_focus_show = format_percent_columns(
        annual_focus,
        [variant.label for variant, _cooldown, _reentry in run_specs],
    )
    key_stats_show = format_percent_columns(key_stats_df, ["mdd_2015", "annual_2016_2026"])
    save_table_png(comparison_show, args.output_dir / "version_d_e20_f_comparison_table.png", "D vs E20 vs F Comparison")
    save_table_png(annual_focus_show, args.output_dir / "annual_returns_d_e20_f_focus_table.png", "D vs E20 vs F Focus Annual Returns")
    save_table_png(key_stats_show, args.output_dir / "version_f_key_stats_table.png", "F Key Stats")

    f_key = key_stats_df[key_stats_df["version"] == VERSION_F.label].iloc[0].to_dict()
    print("\n=== D vs E20 vs F core comparison ===")
    print(comparison_show.to_string(index=False))
    print("\n=== Focus annual return comparison ===")
    print(annual_focus_show.to_string(index=False))
    print("\n=== F 2015 transition points ===")
    print(f_transitions.to_string(index=False))
    print("\n=== Version F key stats ===")
    print(f"2015 MDD: {pct(f_key['mdd_2015'])} (target: better than -20%)")
    print(f"2016-2026 annual return: {pct(f_key['annual_2016_2026'])} (target: >= 18%)")
    print("Reentry wait days after cooldown:")
    print(f"  average: {float(f_key['avg_reentry_wait_days']):.2f} trading days")
    print(f"  longest: {int(f_key['max_reentry_wait_days'])} trading days (year {f_key['max_reentry_wait_year']})")
    print(f"Daily stop exits: {int(f_key['daily_stop_count'])}")
    print(f"\noutputs={args.output_dir}")


def main() -> None:
    args = parse_args()
    start = pd.Timestamp(args.start_date)
    end = pd.Timestamp(args.end_date)
    args.output_dir.mkdir(parents=True, exist_ok=True)

    open_panel, close_panel = load_price_panel(args.price_dir, start, end)
    if args.reentry_compare:
        run_reentry_compare(args, open_panel, close_panel, start, end)
        return
    if args.cooldown_scan:
        run_cooldown_scan(args, open_panel, close_panel, start, end)
        return
    if args.version_d_only:
        run_version_d_only(args, open_panel, close_panel, start, end)
        return

    rows: list[dict[str, object]] = []
    annual_by_variant: dict[str, pd.DataFrame] = {}

    for variant in VARIANTS:
        nav, trades, annual, summary = run_variant(
            variant,
            open_panel=open_panel,
            close_panel=close_panel,
            start=start,
            end=end,
            momentum_window=args.momentum_window,
            cost_one_way=args.cost_one_way,
            initial_capital=args.initial_capital,
        )
        dump_variant_outputs(args.output_dir, variant, nav, trades, annual, summary)
        rows.append(comparison_row(variant, summary))
        annual_by_variant[variant.label] = annual

    comparison = pd.DataFrame(rows)
    annual_comparison = build_annual_comparison(annual_by_variant)
    comparison.to_csv(args.output_dir / "version_comparison.csv", index=False, encoding="utf-8")
    annual_comparison.to_csv(args.output_dir / "annual_returns_comparison.csv", index=False, encoding="utf-8")

    comparison_show = format_percent_columns(
        comparison,
        ["total_ret", "annual_ret", "MDD", "win_rate_by_trade"],
    )
    annual_show = format_percent_columns(
        annual_comparison,
        [variant.label for variant in VARIANTS],
    )
    save_table_png(comparison_show, args.output_dir / "version_comparison_table.png", "Version Comparison")
    save_table_png(annual_show, args.output_dir / "annual_returns_comparison_table.png", "Annual Return Comparison")

    print("\n=== 三版本绩效对比 ===")
    print(comparison_show.to_string(index=False))
    print("\n=== 年度收益对比 ===")
    print(annual_show.to_string(index=False))
    print(f"\noutputs={args.output_dir}")


if __name__ == "__main__":
    main()
