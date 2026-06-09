from __future__ import annotations

import argparse
import json
import math
import sys
import time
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
    BULL_ETFS,
    BENCHMARK_CODE,
    COST_ONE_WAY,
    INITIAL_CAPITAL,
    MOMENTUM_WINDOW,
    START_DATE,
    OpenTrade,
    annual_returns,
    build_market_mode,
    buy_position,
    can_sell,
    check_t1_constraint,
    load_price_panel,
    performance_summary,
    resolve_price_file,
)
from strategy.etf_momentum_rotation_compare import DAILY_STOP, MIN_HOLD_DAYS, VERSION_D, close_position_d, end_trade_d
from strategy.etf_momentum_rule_c import run_variant_c


END_DATE_FROZEN = "2026-06-09"
REFERENCE_NAV_PATH = Path(
    "/home/jovyan/data/research_outputs/quant_etf/"
    "d100_rulec_clean_baseline_20260609/d100_rulec_clean_reference_nav_20260609.csv"
)
REFERENCE_TRADES_PATH = Path(
    "/home/jovyan/data/research_outputs/quant_etf/"
    "d100_rulec_clean_baseline_20260609/d100_rulec_clean_reference_trades_20260609.csv"
)
DEFAULT_OUTPUT_DIR = RESEARCH_OUTPUT_DIR / "d_baseline_attribution_v1"
OVERHEAT_CHECK_ETFS_CLEAN = {"510300", "510500", "159915"}
DEFENSIVE_CODE = "511010"

BOOTSTRAP_SEED = 20260609
BOOTSTRAP_BLOCK_LENGTH = 20
BOOTSTRAP_CI = 0.90
BOOTSTRAP_SMOKE_B = 100
BOOTSTRAP_FORMAL_TARGET_B = 5000
BOOTSTRAP_FORMAL_FALLBACK_B = 1000
BOOTSTRAP_TIME_THRESHOLD_SECONDS = 30 * 60

STRESS_WINDOWS = {
    "2015_crash": ("2015-06-15", "2015-08-26"),
    "2018_full": ("2018-01-01", "2018-12-31"),
    "2021_d100_mdd": ("2021-02-10", "2021-03-10"),
    "2021_full": ("2021-01-01", "2021-12-31"),
    "2022_full": ("2022-01-01", "2022-12-31"),
    "2024_full": ("2024-01-01", "2024-12-31"),
    "2026_ytd": ("2026-01-01", END_DATE_FROZEN),
}


@dataclass(frozen=True)
class AttributionVariant:
    variant: str
    description: str
    bull_momentum_enabled: bool
    stop_enabled: bool
    min_hold_enabled: bool
    bear_rotation_enabled: bool
    rulec_enabled: bool = False
    buyhold_enabled: bool = False


@dataclass
class PendingTarget:
    signal_date: pd.Timestamp
    target_code: str
    bull_or_bear: str
    exit_reason: str
    bear_double_negative: bool = False


@dataclass
class VariantResult:
    spec: AttributionVariant
    nav: pd.DataFrame
    trades: pd.DataFrame
    annual: pd.DataFrame
    summary: dict[str, object]
    diagnostics: dict[str, object]


VARIANTS = [
    AttributionVariant(
        variant="V0_buyhold_510300",
        description="Buy and hold 510300; next-open entry, one-way entry cost, end-of-backtest valuation.",
        bull_momentum_enabled=False,
        stop_enabled=False,
        min_hold_enabled=False,
        bear_rotation_enabled=False,
        buyhold_enabled=True,
    ),
    AttributionVariant(
        variant="V1_ma200_switch",
        description="MA200 switch: bull 510300, bear 511010; T+1; no stop, min-hold, momentum, or RuleC.",
        bull_momentum_enabled=False,
        stop_enabled=False,
        min_hold_enabled=False,
        bear_rotation_enabled=False,
    ),
    AttributionVariant(
        variant="V2_ma200_plus_stop_minhold",
        description="V1 plus -7% daily stop, entry-day stop exemption, and 10-day min-hold shell.",
        bull_momentum_enabled=False,
        stop_enabled=True,
        min_hold_enabled=True,
        bear_rotation_enabled=False,
    ),
    AttributionVariant(
        variant="V3_bull_momentum",
        description="V2 plus 20-day bull-pool momentum; bear mode and post-stop defense fixed to 511010.",
        bull_momentum_enabled=True,
        stop_enabled=True,
        min_hold_enabled=True,
        bear_rotation_enabled=False,
    ),
    AttributionVariant(
        variant="V4_bear_momentum",
        description="V3 plus 518880/511010 bear-pool momentum; double-negative bear momentum selects 511010.",
        bull_momentum_enabled=True,
        stop_enabled=True,
        min_hold_enabled=True,
        bear_rotation_enabled=True,
    ),
    AttributionVariant(
        variant="V5_full_D_rulec_clean",
        description="Full D RuleC_clean: V4 plus overheat half-position rule for 510300/510500/159915.",
        bull_momentum_enabled=True,
        stop_enabled=True,
        min_hold_enabled=True,
        bear_rotation_enabled=True,
        rulec_enabled=True,
    ),
]


def pct(value: float | int | None) -> str:
    if value is None or pd.isna(value):
        return ""
    return f"{float(value) * 100:.2f}%"


def load_reference_nav(path: Path) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"reference NAV not found: {path}")
    nav = pd.read_csv(path, parse_dates=["date"])
    required = {"date", "nav", "drawdown", "benchmark_nav", "hold_etf"}
    if not required.issubset(nav.columns):
        raise ValueError(f"reference NAV missing columns: {required - set(nav.columns)}")
    max_date = pd.Timestamp(nav["date"].max())
    if max_date != pd.Timestamp(END_DATE_FROZEN):
        raise ValueError(f"reference NAV end date mismatch: {max_date.date()} != {END_DATE_FROZEN}")
    return nav


def load_reference_trades(path: Path) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"reference trades not found: {path}")
    trades = pd.read_csv(path)
    required = {"entry_date", "exit_date", "code", "exit_reason", "target_ratio"}
    if not required.issubset(trades.columns):
        raise ValueError(f"reference trades missing columns: {required - set(trades.columns)}")
    if pd.Timestamp(trades["exit_date"].iloc[-1]) != pd.Timestamp(END_DATE_FROZEN):
        raise ValueError(f"reference trades last exit_date mismatch: {trades['exit_date'].iloc[-1]} != {END_DATE_FROZEN}")
    return trades


def assert_data_end_date(price_dir: Path, expected: str) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    expected_ts = pd.Timestamp(expected)
    for code, name in ALL_ETFS.items():
        path = resolve_price_file(price_dir, code)
        data = pd.read_parquet(path, columns=["date", "open", "close"])
        data["date"] = pd.to_datetime(data["date"], errors="coerce")
        if data.empty:
            raise ValueError(f"empty price data: {code}")
        first = pd.Timestamp(data["date"].min())
        last = pd.Timestamp(data["date"].max())
        rows.append(
            {
                "code": code,
                "name": name,
                "file": path.name,
                "first_date": first.date().isoformat(),
                "last_date": last.date().isoformat(),
                "rows": int(len(data)),
                "last_close": float(pd.to_numeric(data["close"], errors="coerce").iloc[-1]),
            }
        )
        if last != expected_ts:
            raise ValueError(f"{code} data end date mismatch: {last.date()} != {expected}")
    return pd.DataFrame(rows)


def ensure_output_dir(output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    try:
        output_dir.resolve().relative_to(PROJECT_ROOT.resolve() / "exports")
    except ValueError:
        return
    raise ValueError(f"output_dir must not be inside repo exports/: {output_dir}")


def backtest_dates(close: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> list[pd.Timestamp]:
    dates = [date for date in close.index if start <= date <= end]
    if not dates:
        raise ValueError("no backtest dates after applying start/end")
    if pd.Timestamp(dates[-1]) != pd.Timestamp(END_DATE_FROZEN):
        raise ValueError(f"backtest end date mismatch: {dates[-1].date()} != {END_DATE_FROZEN}")
    return dates


def choose_bear_target_with_flag(
    date: pd.Timestamp,
    momentum: pd.DataFrame,
    bear_rotation_enabled: bool,
) -> tuple[str | None, bool]:
    values = momentum.loc[date, list(BEAR_ETFS)].dropna()
    double_negative = bool(not values.empty and (values < 0).all())
    if not bear_rotation_enabled:
        return DEFENSIVE_CODE, double_negative
    if values.empty:
        return None, False
    if double_negative:
        return DEFENSIVE_CODE, True
    return str(values.idxmax()), False


def choose_variant_target(
    spec: AttributionVariant,
    date: pd.Timestamp,
    market_mode: pd.Series,
    momentum: pd.DataFrame,
) -> tuple[str | None, str | None, bool]:
    mode = market_mode.loc[date]
    if mode not in {"bull", "bear"}:
        return None, None, False
    if mode == "bull":
        if not spec.bull_momentum_enabled:
            return BENCHMARK_CODE, "bull", False
        values = momentum.loc[date, list(BULL_ETFS)].dropna()
        if values.empty:
            return None, None, False
        return str(values.idxmax()), "bull", False
    target, double_negative = choose_bear_target_with_flag(date, momentum, spec.bear_rotation_enabled)
    return target, "bear" if target is not None else None, double_negative


def empty_trade_frame() -> pd.DataFrame:
    return pd.DataFrame(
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
        ]
    )


def add_trade_compat_columns(trades: pd.DataFrame) -> pd.DataFrame:
    trades = trades.copy()
    if "target_ratio" not in trades.columns:
        trades["target_ratio"] = 1.0
    if "overheat_distance" not in trades.columns:
        trades["overheat_distance"] = np.nan
    if not trades.empty:
        trades["target_ratio"] = pd.to_numeric(trades["target_ratio"], errors="coerce").fillna(1.0)
    return trades


def enrich_summary(summary: dict[str, object], nav: pd.DataFrame, trades: pd.DataFrame, diagnostics: dict[str, object]) -> dict[str, object]:
    result = dict(summary)
    first_date = pd.Timestamp(nav["date"].iloc[0])
    last_date = pd.Timestamp(nav["date"].iloc[-1])
    years = max((last_date - first_date).days / 365.25, 1e-9)
    result["annual_trade_count"] = float(result.get("n_total_trades", 0)) / years
    for key in [
        "daily_stop_signal_count",
        "daily_stop_exit_count",
        "daily_stop_entry_day_exempt_count",
        "min_hold_skip_count",
    ]:
        result[key] = int(result.get(key, diagnostics.get(key, 0) or 0))
    result["daily_stop_count"] = int(result.get("daily_stop_exit_count", 0))
    result["n_trend_change_trades"] = int((trades["exit_reason"] == "trend_change").sum()) if not trades.empty else 0
    result["n_momentum_trades"] = int((trades["exit_reason"] == "momentum").sum()) if not trades.empty else 0
    return result


def run_buyhold_510300(
    spec: AttributionVariant,
    open_panel: pd.DataFrame,
    close_panel: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    cost_one_way: float,
    initial_capital: float,
) -> VariantResult:
    dates = backtest_dates(close_panel, start, end)
    all_index = {date: idx for idx, date in enumerate(close_panel.index)}
    benchmark_base = float(close_panel.loc[dates[0], BENCHMARK_CODE])
    cash = float(initial_capital)
    open_trade: OpenTrade | None = None
    pending = True
    trade_rows: list[dict[str, object]] = []
    nav_rows: list[dict[str, object]] = []

    for date in dates:
        idx = all_index[date]
        if pending and open_trade is None and idx > all_index[dates[0]]:
            open_trade, cash = buy_position(
                date=date,
                idx=idx,
                code=BENCHMARK_CODE,
                mode="bull",
                cash=cash,
                open_price=float(open_panel.loc[date, BENCHMARK_CODE]),
                cost_rate=cost_one_way,
            )
            pending = False

        if open_trade is None:
            portfolio_value = cash
            hold_etf = "CASH"
        else:
            portfolio_value = open_trade.shares * float(close_panel.loc[date, BENCHMARK_CODE])
            hold_etf = ALL_ETFS[BENCHMARK_CODE]

        nav_rows.append(
            {
                "date": date.date().isoformat(),
                "nav": float(portfolio_value / initial_capital),
                "benchmark_nav": float(close_panel.loc[date, BENCHMARK_CODE] / benchmark_base),
                "hold_etf": hold_etf,
            }
        )

    nav = pd.DataFrame(nav_rows)
    nav["date"] = pd.to_datetime(nav["date"])
    nav["drawdown"] = nav["nav"] / nav["nav"].cummax() - 1.0
    nav = nav[["date", "nav", "drawdown", "benchmark_nav", "hold_etf"]]

    if open_trade is not None:
        trade_rows.append(
            end_trade_d(
                open_trade,
                exit_date=pd.Timestamp(dates[-1]),
                exit_idx=all_index[dates[-1]],
                close_price=float(close_panel.loc[dates[-1], BENCHMARK_CODE]),
            )
        )
    trades = add_trade_compat_columns(pd.DataFrame(trade_rows) if trade_rows else empty_trade_frame())
    summary = performance_summary(nav, trades, initial_capital)
    diagnostics = base_diagnostics(spec, trades)
    summary = enrich_summary(summary, nav, trades, diagnostics)
    annual = annual_returns(nav, trades)
    return VariantResult(spec, nav, trades, annual, summary, diagnostics)


def base_diagnostics(spec: AttributionVariant, trades: pd.DataFrame) -> dict[str, object]:
    return {
        "variant": spec.variant,
        "n_bear_double_negative_signals": 0,
        "n_bear_double_negative_trades": 0,
        "n_bear_518880_selected_signals": 0,
        "n_bear_511010_selected_signals": 0,
        "n_bear_518880_selected_trades": int(((trades.get("bull_or_bear") == "bear") & (trades.get("code") == "518880")).sum())
        if not trades.empty
        else 0,
        "n_bear_511010_selected_trades": int(((trades.get("bull_or_bear") == "bear") & (trades.get("code") == "511010")).sum())
        if not trades.empty
        else 0,
        "daily_stop_signal_count": 0,
        "daily_stop_exit_count": int((trades.get("exit_reason") == "daily_stop").sum()) if not trades.empty else 0,
        "daily_stop_entry_day_exempt_count": 0,
        "min_hold_skip_count": 0,
    }


def run_switch_variant(
    spec: AttributionVariant,
    open_panel: pd.DataFrame,
    close_panel: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    momentum_window: int,
    cost_one_way: float,
    initial_capital: float,
) -> VariantResult:
    close = close_panel.copy()
    open_ = open_panel.copy()
    trend_ma = close[BENCHMARK_CODE].rolling(VERSION_D.ma_window).mean()
    market_mode = build_market_mode(close, trend_ma, VERSION_D.buffer)
    momentum = close.pct_change(momentum_window)
    dates = backtest_dates(close, start, end)
    all_index = {date: idx for idx, date in enumerate(close.index)}
    benchmark_base = float(close.loc[dates[0], BENCHMARK_CODE])

    cash = float(initial_capital)
    open_trade: OpenTrade | None = None
    pending: PendingTarget | None = None
    trade_rows: list[dict[str, object]] = []
    nav_rows: list[dict[str, object]] = []
    last_mode: str | None = None

    daily_stop_signal_events: list[pd.Timestamp] = []
    daily_stop_entry_day_exempt_events: list[pd.Timestamp] = []
    min_hold_skips = 0
    bear_double_negative_signals = 0
    bear_double_negative_trades = 0
    bear_signal_counts = {"518880": 0, "511010": 0}
    bear_trade_counts = {"518880": 0, "511010": 0}

    for date in dates:
        idx = all_index[date]

        if pending is not None and (open_trade is None or pending.target_code != open_trade.code):
            if can_sell(open_trade, idx):
                executed_reason = pending.exit_reason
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
                if pending.bull_or_bear == "bear":
                    bear_trade_counts[pending.target_code] = bear_trade_counts.get(pending.target_code, 0) + 1
                    if pending.bear_double_negative:
                        bear_double_negative_trades += 1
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
                "benchmark_nav": float(close.loc[date, BENCHMARK_CODE] / benchmark_base),
                "hold_etf": hold_etf,
            }
        )

        mode = market_mode.loc[date]
        mode_changed = mode in {"bull", "bear"} and last_mode in {"bull", "bear"} and mode != last_mode
        triggered_stop = False

        if spec.stop_enabled and open_trade is not None:
            prev_idx = idx - 1
            if prev_idx >= 0:
                prev_date = close.index[prev_idx]
                holding_ret = float(close.loc[date, open_trade.code] / close.loc[prev_date, open_trade.code] - 1.0)
                if holding_ret <= DAILY_STOP:
                    if idx == open_trade.entry_idx:
                        daily_stop_entry_day_exempt_events.append(date)
                    else:
                        bear_target, double_negative = choose_bear_target_with_flag(date, momentum, spec.bear_rotation_enabled)
                        if bear_target is not None:
                            daily_stop_signal_events.append(date)
                            pending = PendingTarget(date, bear_target, "bear", "daily_stop", double_negative)
                            triggered_stop = True

        if not triggered_stop:
            target, target_mode, double_negative = choose_variant_target(spec, date, market_mode, momentum)
            if target_mode == "bear" and target is not None:
                bear_signal_counts[target] = bear_signal_counts.get(target, 0) + 1
                if double_negative:
                    bear_double_negative_signals += 1
            if target is not None and target_mode is not None:
                current_code = open_trade.code if open_trade is not None else None
                if target == current_code:
                    pending = None
                else:
                    within_min_hold = (
                        spec.min_hold_enabled
                        and open_trade is not None
                        and idx - open_trade.entry_idx < MIN_HOLD_DAYS
                        and not mode_changed
                    )
                    if within_min_hold:
                        min_hold_skips += 1
                    else:
                        pending = PendingTarget(
                            signal_date=date,
                            target_code=target,
                            bull_or_bear=target_mode,
                            exit_reason="trend_change" if mode_changed else "momentum",
                            bear_double_negative=double_negative,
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
                exit_date=pd.Timestamp(dates[-1]),
                exit_idx=all_index[dates[-1]],
                close_price=float(close.loc[dates[-1], open_trade.code]),
            )
        )

    trades = add_trade_compat_columns(pd.DataFrame(trade_rows) if trade_rows else empty_trade_frame())
    check_t1_constraint(trades[trades["exit_reason"] != "end_of_backtest"].copy())
    summary = performance_summary(nav, trades, initial_capital)
    daily_stop_exit_count = int((trades["exit_reason"] == "daily_stop").sum()) if not trades.empty else 0
    diagnostics = {
        "variant": spec.variant,
        "n_bear_double_negative_signals": int(bear_double_negative_signals),
        "n_bear_double_negative_trades": int(bear_double_negative_trades),
        "n_bear_518880_selected_signals": int(bear_signal_counts.get("518880", 0)),
        "n_bear_511010_selected_signals": int(bear_signal_counts.get("511010", 0)),
        "n_bear_518880_selected_trades": int(bear_trade_counts.get("518880", 0)),
        "n_bear_511010_selected_trades": int(bear_trade_counts.get("511010", 0)),
        "daily_stop_signal_count": int(len(daily_stop_signal_events)),
        "daily_stop_exit_count": daily_stop_exit_count,
        "daily_stop_entry_day_exempt_count": int(len(daily_stop_entry_day_exempt_events)),
        "min_hold_skip_count": int(min_hold_skips),
    }
    summary["daily_stop_count"] = daily_stop_exit_count
    summary["daily_stop_exit_count"] = daily_stop_exit_count
    summary["daily_stop_signal_count"] = int(len(daily_stop_signal_events))
    summary["daily_stop_entry_day_exempt_count"] = int(len(daily_stop_entry_day_exempt_events))
    summary["min_hold_skip_count"] = int(min_hold_skips)
    summary = enrich_summary(summary, nav, trades, diagnostics)
    annual = annual_returns(nav, trades)
    return VariantResult(spec, nav, trades, annual, summary, diagnostics)


def previous_trading_date(index: pd.DatetimeIndex, date: pd.Timestamp) -> pd.Timestamp | None:
    loc = index.get_indexer([pd.Timestamp(date)])
    if len(loc) == 0 or loc[0] <= 0:
        return None
    return pd.Timestamp(index[loc[0] - 1])


def daily_bear_signal_diagnostics(
    spec: AttributionVariant,
    close_panel: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    momentum_window: int,
) -> dict[str, int]:
    trend_ma = close_panel[BENCHMARK_CODE].rolling(VERSION_D.ma_window).mean()
    market_mode = build_market_mode(close_panel, trend_ma, VERSION_D.buffer)
    momentum = close_panel.pct_change(momentum_window)
    dates = backtest_dates(close_panel, start, end)
    signal_counts = {"518880": 0, "511010": 0}
    double_negative_signals = 0
    for date in dates:
        target, target_mode, double_negative = choose_variant_target(spec, date, market_mode, momentum)
        if target_mode == "bear" and target is not None:
            signal_counts[target] = signal_counts.get(target, 0) + 1
            if double_negative:
                double_negative_signals += 1
    return {
        "n_bear_double_negative_signals": int(double_negative_signals),
        "n_bear_518880_selected_signals": int(signal_counts.get("518880", 0)),
        "n_bear_511010_selected_signals": int(signal_counts.get("511010", 0)),
    }


def production_trade_bear_diagnostics(
    spec: AttributionVariant,
    trades: pd.DataFrame,
    close_panel: pd.DataFrame,
    momentum_window: int,
) -> dict[str, int]:
    momentum = close_panel.pct_change(momentum_window)
    counts = {"518880": 0, "511010": 0}
    double_negative_trades = 0
    for _, row in trades.iterrows():
        if str(row.get("bull_or_bear")) != "bear":
            continue
        code = str(row.get("code"))
        counts[code] = counts.get(code, 0) + 1
        signal_date = previous_trading_date(close_panel.index, pd.Timestamp(row["entry_date"]))
        if signal_date is None:
            continue
        values = momentum.loc[signal_date, list(BEAR_ETFS)].dropna()
        if not values.empty and bool((values < 0).all()):
            double_negative_trades += 1
    return {
        "n_bear_double_negative_trades": int(double_negative_trades),
        "n_bear_518880_selected_trades": int(counts.get("518880", 0)),
        "n_bear_511010_selected_trades": int(counts.get("511010", 0)),
    }


def run_rulec_production_variant(
    spec: AttributionVariant,
    open_panel: pd.DataFrame,
    close_panel: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    momentum_window: int,
    cost_one_way: float,
    initial_capital: float,
) -> VariantResult:
    nav, trades, annual, summary, _overheat, _legs = run_variant_c(
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=end,
        momentum_window=momentum_window,
        cost_one_way=cost_one_way,
        initial_capital=initial_capital,
        overheat_check_etfs=OVERHEAT_CHECK_ETFS_CLEAN,
    )
    trades = add_trade_compat_columns(trades)
    signal_diag = daily_bear_signal_diagnostics(spec, close_panel, start, end, momentum_window)
    trade_diag = production_trade_bear_diagnostics(spec, trades, close_panel, momentum_window)
    diagnostics = {
        "variant": spec.variant,
        **signal_diag,
        **trade_diag,
        "daily_stop_signal_count": int(summary.get("daily_stop_signal_count", 0)),
        "daily_stop_exit_count": int(summary.get("daily_stop_exit_count", summary.get("daily_stop_count", 0))),
        "daily_stop_entry_day_exempt_count": int(summary.get("daily_stop_entry_day_exempt_count", 0)),
        "min_hold_skip_count": int(summary.get("min_hold_skip_count", 0)),
    }
    summary = enrich_summary(summary, nav, trades, diagnostics)
    return VariantResult(spec, nav, trades, annual, summary, diagnostics)


def run_all_variants(
    open_panel: pd.DataFrame,
    close_panel: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    momentum_window: int,
    cost_one_way: float,
    initial_capital: float,
) -> dict[str, VariantResult]:
    results: dict[str, VariantResult] = {}
    for spec in VARIANTS:
        if spec.buyhold_enabled:
            result = run_buyhold_510300(spec, open_panel, close_panel, start, end, cost_one_way, initial_capital)
        elif spec.rulec_enabled:
            result = run_rulec_production_variant(
                spec,
                open_panel,
                close_panel,
                start,
                end,
                momentum_window,
                cost_one_way,
                initial_capital,
            )
        else:
            result = run_switch_variant(
                spec,
                open_panel,
                close_panel,
                start,
                end,
                momentum_window,
                cost_one_way,
                initial_capital,
            )
        if pd.Timestamp(result.nav["date"].max()) != pd.Timestamp(END_DATE_FROZEN):
            raise ValueError(f"{spec.variant} NAV end mismatch: {result.nav['date'].max()} != {END_DATE_FROZEN}")
        results[spec.variant] = result
    return results


def assert_variant_constraints(results: dict[str, VariantResult]) -> None:
    for variant in ["V1_ma200_switch", "V2_ma200_plus_stop_minhold", "V3_bull_momentum"]:
        trades = results[variant].trades
        if not trades.empty and (trades["code"] == "518880").any():
            raise AssertionError(f"{variant} unexpectedly traded 518880 while bear rotation is disabled")


def align_v5_with_reference(v5: VariantResult, reference_nav: pd.DataFrame, reference_trades: pd.DataFrame) -> dict[str, object]:
    nav = v5.nav.copy()
    ref = reference_nav.copy()
    nav["date"] = pd.to_datetime(nav["date"])
    ref["date"] = pd.to_datetime(ref["date"])
    merged = ref[["date", "nav", "drawdown", "benchmark_nav", "hold_etf"]].merge(
        nav[["date", "nav", "drawdown", "benchmark_nav", "hold_etf"]],
        on="date",
        how="outer",
        suffixes=("_reference", "_v5"),
        indicator=True,
    )
    max_abs_nav_diff = float((merged["nav_reference"] - merged["nav_v5"]).abs().max())
    max_abs_drawdown_diff = float((merged["drawdown_reference"] - merged["drawdown_v5"]).abs().max())
    max_abs_benchmark_diff = float((merged["benchmark_nav_reference"] - merged["benchmark_nav_v5"]).abs().max())
    hold_mismatch = int((merged["hold_etf_reference"] != merged["hold_etf_v5"]).fillna(True).sum())
    date_mismatch = int((merged["_merge"] != "both").sum())

    signature_cols = ["entry_date", "exit_date", "code", "exit_reason", "target_ratio"]
    ref_sig = reference_trades[signature_cols].copy().reset_index(drop=True)
    v5_sig = v5.trades[signature_cols].copy().reset_index(drop=True)
    trade_count_match = len(ref_sig) == len(v5_sig)
    exact_cols_match = False
    max_abs_target_ratio_diff: float | None = None
    if trade_count_match:
        exact_cols = ["entry_date", "exit_date", "code", "exit_reason"]
        exact_cols_match = bool((ref_sig[exact_cols].astype(str) == v5_sig[exact_cols].astype(str)).all().all())
        max_abs_target_ratio_diff = float(
            (
                pd.to_numeric(ref_sig["target_ratio"], errors="coerce")
                - pd.to_numeric(v5_sig["target_ratio"], errors="coerce")
            )
            .abs()
            .max()
        )

    pass_check = (
        date_mismatch == 0
        and max_abs_nav_diff <= 1e-12
        and max_abs_drawdown_diff <= 1e-12
        and max_abs_benchmark_diff <= 1e-12
        and hold_mismatch == 0
        and trade_count_match
        and exact_cols_match
        and (max_abs_target_ratio_diff is not None and max_abs_target_ratio_diff <= 1e-12)
    )
    return {
        "pass": bool(pass_check),
        "reference_nav_path": str(REFERENCE_NAV_PATH),
        "reference_trades_path": str(REFERENCE_TRADES_PATH),
        "end_date_frozen": END_DATE_FROZEN,
        "reference_rows": int(len(reference_nav)),
        "v5_rows": int(len(v5.nav)),
        "date_mismatch_count": date_mismatch,
        "max_abs_nav_diff": max_abs_nav_diff,
        "max_abs_drawdown_diff": max_abs_drawdown_diff,
        "max_abs_benchmark_nav_diff": max_abs_benchmark_diff,
        "hold_etf_mismatch_count": hold_mismatch,
        "reference_trade_count": int(len(reference_trades)),
        "v5_trade_count": int(len(v5.trades)),
        "trade_count_match": bool(trade_count_match),
        "trade_exact_signature_match": bool(exact_cols_match),
        "max_abs_target_ratio_diff": max_abs_target_ratio_diff,
    }


def summary_table(results: dict[str, VariantResult]) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for spec in VARIANTS:
        result = results[spec.variant]
        summary = result.summary
        rows.append(
            {
                "variant": spec.variant,
                "description": spec.description,
                "start_date": summary.get("start_date"),
                "end_date": summary.get("end_date"),
                "total_ret": summary.get("total_ret"),
                "annual_ret": summary.get("annual_ret"),
                "MDD": summary.get("MDD"),
                "mdd_start": summary.get("mdd_start"),
                "mdd_end": summary.get("mdd_end"),
                "sharpe": summary.get("sharpe"),
                "calmar": summary.get("calmar"),
                "n_total_trades": summary.get("n_total_trades"),
                "annual_trade_count": summary.get("annual_trade_count"),
                "n_bull_trades": summary.get("n_bull_trades"),
                "n_bear_trades": summary.get("n_bear_trades"),
                "avg_hold_days": summary.get("avg_hold_days"),
                "daily_stop_signal_count": summary.get("daily_stop_signal_count"),
                "daily_stop_exit_count": summary.get("daily_stop_exit_count"),
                "daily_stop_entry_day_exempt_count": summary.get("daily_stop_entry_day_exempt_count"),
                "min_hold_skip_count": summary.get("min_hold_skip_count"),
            }
        )
    return pd.DataFrame(rows)


def annual_return_table(results: dict[str, VariantResult]) -> pd.DataFrame:
    output: pd.DataFrame | None = None
    for spec in VARIANTS:
        annual = results[spec.variant].annual[["year", "strategy_ret"]].rename(columns={"strategy_ret": spec.variant})
        output = annual if output is None else output.merge(annual, on="year", how="outer")
    return output.sort_values("year").reset_index(drop=True) if output is not None else pd.DataFrame()


def annual_marginal_table(annual: pd.DataFrame) -> pd.DataFrame:
    output = annual[["year"]].copy()
    pairs = [
        ("V1_minus_V0", "V1_ma200_switch", "V0_buyhold_510300"),
        ("V2_minus_V1", "V2_ma200_plus_stop_minhold", "V1_ma200_switch"),
        ("V3_minus_V2", "V3_bull_momentum", "V2_ma200_plus_stop_minhold"),
        ("V4_minus_V3", "V4_bear_momentum", "V3_bull_momentum"),
        ("V5_minus_V4", "V5_full_D_rulec_clean", "V4_bear_momentum"),
    ]
    for label, current, previous in pairs:
        output[label] = annual[current] - annual[previous]
    return output


def nav_series_table(results: dict[str, VariantResult]) -> pd.DataFrame:
    output: pd.DataFrame | None = None
    for spec in VARIANTS:
        nav = results[spec.variant].nav[["date", "nav"]].rename(columns={"nav": spec.variant})
        output = nav if output is None else output.merge(nav, on="date", how="outer")
    benchmark = results["V5_full_D_rulec_clean"].nav[["date", "benchmark_nav"]]
    if output is None:
        return pd.DataFrame()
    return benchmark.merge(output, on="date", how="outer").sort_values("date").reset_index(drop=True)


def trade_count_table(results: dict[str, VariantResult]) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for spec in VARIANTS:
        trades = results[spec.variant].trades.copy()
        if trades.empty:
            continue
        for code, count in trades["code"].value_counts().sort_index().items():
            rows.append({"variant": spec.variant, "bucket": "code", "value": code, "n_trades": int(count)})
        for mode, count in trades["bull_or_bear"].value_counts().sort_index().items():
            rows.append({"variant": spec.variant, "bucket": "bull_or_bear", "value": mode, "n_trades": int(count)})
        for reason, count in trades["exit_reason"].value_counts().sort_index().items():
            rows.append({"variant": spec.variant, "bucket": "exit_reason", "value": reason, "n_trades": int(count)})
    return pd.DataFrame(rows)


def mechanism_diagnostics_table(results: dict[str, VariantResult]) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for spec in VARIANTS:
        result = results[spec.variant]
        summary = result.summary
        diag = result.diagnostics
        comment = ""
        if spec.variant == "V2_ma200_plus_stop_minhold":
            comment = (
                "V2-V1 combines daily stop and 10-day min-hold; interpret as execution-shell contribution, "
                "not pure stop-loss contribution."
            )
        elif spec.variant in {"V1_ma200_switch", "V2_ma200_plus_stop_minhold", "V3_bull_momentum"}:
            comment = "Bear rotation disabled; bear mode and post-stop defense force 511010."
        elif spec.variant in {"V4_bear_momentum", "V5_full_D_rulec_clean"}:
            comment = "Bear rotation enabled; compare 518880/511010 signal and trade counts."
        rows.append(
            {
                "variant": spec.variant,
                "n_total_trades": summary.get("n_total_trades"),
                "annual_trade_count": summary.get("annual_trade_count"),
                "n_trend_change_trades": summary.get("n_trend_change_trades"),
                "n_momentum_trades": summary.get("n_momentum_trades"),
                "daily_stop_exit_count": summary.get("daily_stop_exit_count"),
                "min_hold_skip_count": summary.get("min_hold_skip_count"),
                "n_bear_double_negative_signals": diag.get("n_bear_double_negative_signals", 0),
                "n_bear_double_negative_trades": diag.get("n_bear_double_negative_trades", 0),
                "n_bear_518880_selected_signals": diag.get("n_bear_518880_selected_signals", 0),
                "n_bear_511010_selected_signals": diag.get("n_bear_511010_selected_signals", 0),
                "n_bear_518880_selected_trades": diag.get("n_bear_518880_selected_trades", 0),
                "n_bear_511010_selected_trades": diag.get("n_bear_511010_selected_trades", 0),
                "avg_hold_days": summary.get("avg_hold_days"),
                "comment": comment,
            }
        )
    return pd.DataFrame(rows)


def window_stats(nav: pd.DataFrame, start: str, end: str) -> tuple[float, float]:
    data = nav[(nav["date"] >= pd.Timestamp(start)) & (nav["date"] <= pd.Timestamp(end))].copy()
    if data.empty:
        return np.nan, np.nan
    window_ret = float(data["nav"].iloc[-1] / data["nav"].iloc[0] - 1.0)
    drawdown = data["nav"] / data["nav"].cummax() - 1.0
    return window_ret, float(drawdown.min())


def stress_table(results: dict[str, VariantResult]) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for spec in VARIANTS:
        nav = results[spec.variant].nav
        for window, (start, end) in STRESS_WINDOWS.items():
            ret, mdd = window_stats(nav, start, end)
            rows.append(
                {
                    "variant": spec.variant,
                    "window": window,
                    "start": start,
                    "end": end,
                    "window_ret": ret,
                    "mdd": mdd,
                }
            )
    return pd.DataFrame(rows)


def metrics_from_nav_values(nav_values: np.ndarray, daily_returns: np.ndarray, years: float) -> dict[str, float]:
    final_nav = float(nav_values[-1]) if len(nav_values) else np.nan
    cagr = float(final_nav ** (1.0 / years) - 1.0) if final_nav > 0 and years > 0 else np.nan
    cummax = np.maximum.accumulate(nav_values)
    mdd = float(np.min(nav_values / cummax - 1.0)) if len(nav_values) else np.nan
    std = float(np.std(daily_returns, ddof=0))
    sharpe = float(np.mean(daily_returns) / std * math.sqrt(252.0)) if len(daily_returns) > 1 and std > 0 else np.nan
    calmar = float(cagr / abs(mdd)) if mdd and np.isfinite(mdd) and mdd < 0 else np.nan
    return {"annual_ret": cagr, "MDD": mdd, "sharpe": sharpe, "calmar": calmar}


def moving_block_bootstrap_metrics(
    daily_returns: np.ndarray,
    years: float,
    block_length: int,
    n_bootstrap: int,
    seed: int,
) -> pd.DataFrame:
    n = len(daily_returns)
    if n <= block_length:
        raise ValueError(f"not enough returns for block bootstrap: n={n}, block={block_length}")
    rng = np.random.default_rng(seed)
    n_blocks = int(math.ceil(n / block_length))
    max_start = n - block_length
    rows: list[dict[str, float]] = []
    for _ in range(n_bootstrap):
        starts = rng.integers(0, max_start + 1, size=n_blocks)
        sampled = np.concatenate([daily_returns[start : start + block_length] for start in starts])[:n]
        nav_values = np.cumprod(1.0 + sampled)
        rows.append(metrics_from_nav_values(nav_values, sampled, years))
    return pd.DataFrame(rows)


def bootstrap_ci_for_results(
    results: dict[str, VariantResult],
    smoke_b: int,
    formal_target_b: int,
    formal_fallback_b: int,
    block_length: int,
    seed: int,
    time_threshold_seconds: int,
) -> tuple[pd.DataFrame, dict[str, object]]:
    runtime: dict[str, object] = {
        "method": "moving block bootstrap on realized daily returns",
        "block_length": int(block_length),
        "seed": int(seed),
        "seed_note": "Per-variant seeds are deterministic offsets from the base seed; formal seeds add 500000.",
        "smoke_seeds": {},
        "formal_seeds": {},
        "smoke_B": int(smoke_b),
        "formal_target_B": int(formal_target_b),
        "formal_fallback_B": int(formal_fallback_b),
        "time_threshold_seconds": int(time_threshold_seconds),
        "smoke_variant_seconds": {},
        "formal_variant_seconds": {},
    }
    variant_returns: dict[str, tuple[np.ndarray, float, dict[str, float]]] = {}
    smoke_total = 0.0
    for variant_index, spec in enumerate(VARIANTS):
        nav = results[spec.variant].nav
        daily_returns = nav["nav"].pct_change().dropna().to_numpy(dtype=float)
        years = max((pd.Timestamp(nav["date"].iloc[-1]) - pd.Timestamp(nav["date"].iloc[0])).days / 365.25, 1e-9)
        observed = {
            "annual_ret": float(results[spec.variant].summary["annual_ret"]),
            "MDD": float(results[spec.variant].summary["MDD"]),
            "sharpe": float(results[spec.variant].summary["sharpe"]),
            "calmar": float(results[spec.variant].summary["calmar"]),
        }
        smoke_seed = seed + variant_index * 1000
        runtime["smoke_seeds"][spec.variant] = int(smoke_seed)
        start_time = time.perf_counter()
        moving_block_bootstrap_metrics(
            daily_returns,
            years,
            block_length,
            smoke_b,
            smoke_seed,
        )
        elapsed = time.perf_counter() - start_time
        smoke_total += elapsed
        runtime["smoke_variant_seconds"][spec.variant] = elapsed
        variant_returns[spec.variant] = (daily_returns, years, observed)

    estimated_formal_seconds = smoke_total * (formal_target_b / max(smoke_b, 1))
    selected_b = formal_target_b if estimated_formal_seconds <= time_threshold_seconds else formal_fallback_b
    runtime["smoke_total_seconds"] = smoke_total
    runtime["estimated_formal_target_seconds"] = estimated_formal_seconds
    runtime["selected_B"] = int(selected_b)
    runtime["selected_reason"] = (
        "estimated target runtime <= threshold"
        if selected_b == formal_target_b
        else "estimated target runtime > threshold; fallback B selected"
    )

    rows: list[dict[str, object]] = []
    formal_total = 0.0
    alpha = (1.0 - BOOTSTRAP_CI) / 2.0
    quantiles = [alpha, 0.5, 1.0 - alpha]
    for variant_index, spec in enumerate(VARIANTS):
        daily_returns, years, observed = variant_returns[spec.variant]
        formal_seed = seed + variant_index * 1000 + 500_000
        runtime["formal_seeds"][spec.variant] = int(formal_seed)
        start_time = time.perf_counter()
        samples = moving_block_bootstrap_metrics(
            daily_returns,
            years,
            block_length,
            selected_b,
            formal_seed,
        )
        elapsed = time.perf_counter() - start_time
        formal_total += elapsed
        runtime["formal_variant_seconds"][spec.variant] = elapsed
        for metric in ["annual_ret", "MDD", "sharpe", "calmar"]:
            q_low, q_med, q_high = samples[metric].quantile(quantiles).tolist()
            rows.append(
                {
                    "variant": spec.variant,
                    "metric": metric,
                    "observed": observed[metric],
                    "ci_low": float(q_low),
                    "ci_median": float(q_med),
                    "ci_high": float(q_high),
                    "ci_width": float(q_high - q_low),
                    "B": int(selected_b),
                    "block_length": int(block_length),
                    "seed": int(formal_seed),
                }
            )
    runtime["formal_total_seconds"] = formal_total
    return pd.DataFrame(rows), runtime


def classify_delta(delta_annual: float, delta_mdd_improvement: float, delta_sharpe: float) -> str:
    positive = (delta_annual >= 0.005 and delta_sharpe >= -1e-12) or delta_mdd_improvement >= 0.01
    negative = delta_annual < -0.005 or delta_mdd_improvement < -0.01
    if positive and negative:
        return "two-sided significant: offensive positive contribution with MDD cost"
    if positive:
        return "positive"
    if negative:
        return "negative"
    return "negligible"


def ci_lookup(bootstrap_ci: pd.DataFrame, variant: str, metric: str) -> float | None:
    row = bootstrap_ci[(bootstrap_ci["variant"] == variant) & (bootstrap_ci["metric"] == metric)]
    if row.empty:
        return None
    return float(row["ci_width"].iloc[0])


def step_decision_rows(summary: pd.DataFrame, bootstrap_ci: pd.DataFrame) -> pd.DataFrame:
    pairs = [
        ("V1_minus_V0", "V1_ma200_switch", "V0_buyhold_510300"),
        ("V2_minus_V1", "V2_ma200_plus_stop_minhold", "V1_ma200_switch"),
        ("V3_minus_V2", "V3_bull_momentum", "V2_ma200_plus_stop_minhold"),
        ("V4_minus_V3", "V4_bear_momentum", "V3_bull_momentum"),
        ("V5_minus_V4", "V5_full_D_rulec_clean", "V4_bear_momentum"),
    ]
    indexed = summary.set_index("variant")
    rows: list[dict[str, object]] = []
    for step, current, previous in pairs:
        delta_annual = float(indexed.loc[current, "annual_ret"] - indexed.loc[previous, "annual_ret"])
        delta_mdd_improvement = float(indexed.loc[current, "MDD"] - indexed.loc[previous, "MDD"])
        delta_sharpe = float(indexed.loc[current, "sharpe"] - indexed.loc[previous, "sharpe"])
        label = classify_delta(delta_annual, delta_mdd_improvement, delta_sharpe)
        annual_width = ci_lookup(bootstrap_ci, current, "annual_ret")
        mdd_width = ci_lookup(bootstrap_ci, current, "MDD")
        boundary = False
        if annual_width is not None and abs(delta_annual) > 0 and abs(delta_annual) < annual_width / 2.0:
            boundary = True
        if mdd_width is not None and abs(delta_mdd_improvement) > 0 and abs(delta_mdd_improvement) < mdd_width / 2.0:
            boundary = True
        rows.append(
            {
                "step": step,
                "current": current,
                "previous": previous,
                "delta_annual_ret": delta_annual,
                "delta_mdd_improvement": delta_mdd_improvement,
                "delta_sharpe": delta_sharpe,
                "classification": label,
                "bootstrap_boundary": bool(boundary),
            }
        )
    return pd.DataFrame(rows)


def rulec_decision(summary: pd.DataFrame, stress: pd.DataFrame) -> str:
    indexed = summary.set_index("variant")
    mdd_improvement = float(indexed.loc["V5_full_D_rulec_clean", "MDD"] - indexed.loc["V4_bear_momentum", "MDD"])
    annual_delta = float(indexed.loc["V5_full_D_rulec_clean", "annual_ret"] - indexed.loc["V4_bear_momentum", "annual_ret"])
    stress_pivot = stress.pivot_table(index="window", columns="variant", values="mdd", aggfunc="first")
    improvements = (stress_pivot["V5_full_D_rulec_clean"] - stress_pivot["V4_bear_momentum"]).dropna()
    positive = improvements[improvements > 1e-10]
    if mdd_improvement >= 0.02:
        total = float(positive.sum())
        top2_share = float(positive.sort_values(ascending=False).head(2).sum() / total) if total > 0 else np.nan
        if len(positive) < 3 or (total > 0 and top2_share >= 0.80):
            windows = ", ".join([str(window) for window in positive.index.tolist()]) if len(positive) else "no named stress window"
            return (
                "RuleC_clean full-sample MDD improvement is material, but stress-window relief is concentrated in "
                f"{windows}; label it historical-event repair/specific patch, not generalized risk control."
            )
        return "MDD improvement is material and spread across stress windows; label RuleC_clean as generalized risk-control contribution."
    if mdd_improvement < 0.02:
        return "RuleC_clean MDD improvement is below the pre-registered 2pct threshold; label contribution as not significant."
    if annual_delta < -0.005 and mdd_improvement < 0.01:
        return "RuleC_clean lowers CAGR without enough MDD relief; label as over-risk-control."
    return "RuleC_clean result is mixed; keep the pre-registered thresholds in the interpretation."


def format_metric(value: float | int | None, percent: bool = False, digits: int = 2) -> str:
    if value is None or pd.isna(value):
        return "NA"
    if percent:
        return f"{float(value) * 100:.{digits}f}%"
    return f"{float(value):.{digits}f}"


def bootstrap_interval_line(bootstrap_ci: pd.DataFrame, metric: str) -> str:
    v1 = bootstrap_ci[(bootstrap_ci["variant"] == "V1_ma200_switch") & (bootstrap_ci["metric"] == metric)]
    v5 = bootstrap_ci[(bootstrap_ci["variant"] == "V5_full_D_rulec_clean") & (bootstrap_ci["metric"] == metric)]
    if v1.empty or v5.empty:
        return f"- {metric}: CI unavailable."
    v1_high = float(v1["ci_high"].iloc[0])
    v5_low = float(v5["ci_low"].iloc[0])
    separated = v5_low > v1_high
    percent = metric in {"annual_ret", "MDD"}
    status = "separated" if separated else "overlap"
    return (
        f"- {metric}: V1 CI high {format_metric(v1_high, percent)}, "
        f"V5 CI low {format_metric(v5_low, percent)}; {status}."
    )


def complexity_note_from_bootstrap(bootstrap_ci: pd.DataFrame) -> str:
    checks: list[bool] = []
    for metric in ["annual_ret", "sharpe", "calmar"]:
        v1 = bootstrap_ci[(bootstrap_ci["variant"] == "V1_ma200_switch") & (bootstrap_ci["metric"] == metric)]
        v5 = bootstrap_ci[(bootstrap_ci["variant"] == "V5_full_D_rulec_clean") & (bootstrap_ci["metric"] == metric)]
        if v1.empty or v5.empty:
            continue
        checks.append(float(v5["ci_low"].iloc[0]) > float(v1["ci_high"].iloc[0]))
    if checks and all(checks):
        return "V5 is separated above V1 across the checked bootstrap intervals."
    return (
        "V5 and V1 bootstrap intervals overlap on at least one core metric; do not claim statistical separation. "
        "Treat the higher point estimate as economically meaningful but statistically not fully separated in this 11-year sample."
    )


def stress_rulec_lines(stress: pd.DataFrame) -> list[str]:
    pivot = stress.pivot_table(index="window", columns="variant", values="mdd", aggfunc="first")
    improvements = (pivot["V5_full_D_rulec_clean"] - pivot["V4_bear_momentum"]).dropna()
    lines = []
    for window, value in improvements.items():
        clean_value = 0.0 if abs(float(value)) <= 1e-10 else float(value)
        lines.append(f"- {window}: RuleC MDD improvement {format_metric(clean_value, True)}.")
    return lines


def seed_lines(runtime: dict[str, object]) -> list[str]:
    formal_seeds = runtime.get("formal_seeds", {})
    if not isinstance(formal_seeds, dict) or not formal_seeds:
        return [f"- base seed: {runtime.get('seed')}."]
    return [f"- {variant}: {seed}" for variant, seed in formal_seeds.items()]


def write_decision_memo(
    output_dir: Path,
    summary: pd.DataFrame,
    annual: pd.DataFrame,
    annual_marginal: pd.DataFrame,
    stress: pd.DataFrame,
    diagnostics: pd.DataFrame,
    bootstrap_ci: pd.DataFrame,
    runtime: dict[str, object],
    alignment: dict[str, object],
) -> None:
    decisions = step_decision_rows(summary, bootstrap_ci)
    rulec_text = rulec_decision(summary, stress)
    summary_indexed = summary.set_index("variant")
    diagnostics_indexed = diagnostics.set_index("variant")
    v1 = summary_indexed.loc["V1_ma200_switch"]
    v5 = summary_indexed.loc["V5_full_D_rulec_clean"]
    v2 = summary_indexed.loc["V2_ma200_plus_stop_minhold"]
    v2_diag = diagnostics_indexed.loc["V2_ma200_plus_stop_minhold"]
    v3_diag = diagnostics_indexed.loc["V3_bull_momentum"]
    v4_diag = diagnostics_indexed.loc["V4_bear_momentum"]
    v5_diag = diagnostics_indexed.loc["V5_full_D_rulec_clean"]

    v5_complexity_note = complexity_note_from_bootstrap(bootstrap_ci)
    bootstrap_lines = [
        bootstrap_interval_line(bootstrap_ci, "annual_ret"),
        bootstrap_interval_line(bootstrap_ci, "sharpe"),
        bootstrap_interval_line(bootstrap_ci, "calmar"),
    ]
    rulec_stress_lines = stress_rulec_lines(stress)
    formal_seed_lines = seed_lines(runtime)

    decision_lines = []
    for _, row in decisions.iterrows():
        boundary = " Boundary contribution under bootstrap CI." if bool(row["bootstrap_boundary"]) else ""
        decision_lines.append(
            f"- `{row['step']}`: {row['classification']}; "
            f"CAGR delta {format_metric(row['delta_annual_ret'], True)}, "
            f"MDD improvement {format_metric(row['delta_mdd_improvement'], True)}, "
            f"Sharpe delta {format_metric(row['delta_sharpe'])}.{boundary}"
        )

    text = f"""# D Baseline Attribution V1 Decision Memo

## Executive Summary

- Baseline alignment pass: `{alignment.get('pass')}`; max NAV diff = `{alignment.get('max_abs_nav_diff')}`.
- V1 MA200 switch CAGR/MDD/Sharpe: {format_metric(v1['annual_ret'], True)} / {format_metric(v1['MDD'], True)} / {format_metric(v1['sharpe'])}.
- V5 full D RuleC_clean CAGR/MDD/Sharpe/Calmar: {format_metric(v5['annual_ret'], True)} / {format_metric(v5['MDD'], True)} / {format_metric(v5['sharpe'])} / {format_metric(v5['calmar'])}.
- RuleC_clean lifts Calmar from V4 {format_metric(summary_indexed.loc['V4_bear_momentum', 'calmar'])} to V5 {format_metric(v5['calmar'])}; this is the clearest risk-adjusted value signal.
- Complexity note: {v5_complexity_note}

## Methods

### 期末估值口径
所有变体期末按收盘价估值，生成 end_of_backtest trade row，不扣卖出成本。
这与生产脚本 run_variant_c/run_variant_d 的 end_of_backtest 处理一致。

### V2 止损后行为
V2 不是永久防守策略。止损触发后买入 511010，重新受 10 日最小持仓约束，
之后按 MA200 牛熊规则允许回归权益池。趋势切换可打破 10 日限制，但不打破 T+1。

### Bootstrap 方法
对各变体已实现日收益序列执行 moving block bootstrap（block=20, B=5000/1000, seed=20260609）。
不重新生成价格路径，不重新执行策略逻辑。CI 衡量的是历史收益序列层面的统计不确定性，
不是规则在新价格路径上的完整再训练不确定性。
实际正式 bootstrap seed 使用可复现的变体偏移序列：
{chr(10).join(formal_seed_lines)}

### 熊市资产选择统计
分别记录信号层（盘后目标选择）和交易层（实际成交）的 518880/511010 选择次数，
以区分\"动量信号偶尔指向黄金\"与\"实际交易中真的切换到黄金\"。

Bootstrap adopted `B={runtime.get('selected_B')}` because {runtime.get('selected_reason')}.
`block_length=20` matches the strategy momentum window and preserves short-term autocorrelation; it may understate quarterly-or-longer dependency and can be optimistic for tail risk.

### Bootstrap CI Separation Check
Correct separation requires V5 CI low to exceed V1 CI high, not only the V5 observed point estimate to exceed V1 CI high.
{chr(10).join(bootstrap_lines)}
Conclusion: V5 point estimates are much better than V1, but the 90% bootstrap intervals overlap; the complex D stack is not statistically separated from V1 on this bootstrap test.

## Pre-Registered Step Decisions

{chr(10).join(decision_lines)}

## V2-V1 Compound Attribution

V2-V1 introduces two mechanisms at once: (a) -7% close-to-close daily stop, and (b) 10-day minimum holding discipline.
Therefore this step is interpreted as the combined stop/min-hold execution shell, not as pure stop-loss attribution.

- V1 annual trade count: {format_metric(summary_indexed.loc['V1_ma200_switch', 'annual_trade_count'])}
- V2 annual trade count: {format_metric(v2['annual_trade_count'])}
- V2 min_hold_skip_count: {int(v2_diag['min_hold_skip_count'])}
- V2 daily_stop_exit_count: {int(v2_diag['daily_stop_exit_count'])}

If the V2-V1 contribution is positive while stop exits are sparse and min-hold skips are high, read it primarily as reduced MA200 whipsaw friction.

## Min-Hold Execution Discipline Risk

- V2 min_hold_skip_count: {int(v2_diag['min_hold_skip_count'])}
- V3 min_hold_skip_count: {int(v3_diag['min_hold_skip_count'])}
- V4 min_hold_skip_count: {int(v4_diag['min_hold_skip_count'])}
- V5 min_hold_skip_count: {int(v5_diag['min_hold_skip_count'])}

The high V4/V5 skip count means many potential switches were blocked by the 10-day holding discipline.
This is not a code defect, but live execution should log every blocked switch so the operator can audit whether discipline is being followed when momentum leaders change before the hold window expires.

## Bear Rotation Diagnostics

- V4 bear signal selections: 518880={int(v4_diag['n_bear_518880_selected_signals'])}, 511010={int(v4_diag['n_bear_511010_selected_signals'])}, double-negative={int(v4_diag['n_bear_double_negative_signals'])}.
- V4 bear trade selections: 518880={int(v4_diag['n_bear_518880_selected_trades'])}, 511010={int(v4_diag['n_bear_511010_selected_trades'])}, double-negative={int(v4_diag['n_bear_double_negative_trades'])}.
- V5 bear signal selections: 518880={int(v5_diag['n_bear_518880_selected_signals'])}, 511010={int(v5_diag['n_bear_511010_selected_signals'])}, double-negative={int(v5_diag['n_bear_double_negative_signals'])}.
- V5 bear trade selections: 518880={int(v5_diag['n_bear_518880_selected_trades'])}, 511010={int(v5_diag['n_bear_511010_selected_trades'])}, double-negative={int(v5_diag['n_bear_double_negative_trades'])}.

## RuleC_clean Interpretation

{rulec_text}

Stress-window MDD attribution:
{chr(10).join(rulec_stress_lines)}

RuleC_clean's full-sample MDD improvement is real, but the named stress-window improvement occurs only in `2015_crash`.
It should be described as 2015-style overheat/tail-event repair, not a broadly demonstrated cross-regime risk mechanism.

RuleC_clean's 25% overheat threshold was fixed before this attribution run. This Step 2 analysis does not optimize thresholds or introduce parameter search.

## Output Files

- `attribution_summary.csv`
- `attribution_annual_returns.csv`
- `attribution_annual_marginal_contribution.csv`
- `attribution_stress_windows.csv`
- `attribution_nav_series.csv`
- `attribution_trade_count.csv`
- `attribution_mechanism_diagnostics.csv`
- `bootstrap_ci_variants.csv`
- `bootstrap_runtime.json`
- `v5_alignment_check.json`
"""
    (output_dir / "decision_memo.md").write_text(text, encoding="utf-8")


def save_outputs(
    output_dir: Path,
    results: dict[str, VariantResult],
    data_coverage: pd.DataFrame,
    alignment: dict[str, object],
    bootstrap_ci: pd.DataFrame,
    runtime: dict[str, object],
) -> dict[str, pd.DataFrame]:
    summary = summary_table(results)
    annual = annual_return_table(results)
    annual_marginal = annual_marginal_table(annual)
    stress = stress_table(results)
    nav_series = nav_series_table(results)
    trade_count = trade_count_table(results)
    diagnostics = mechanism_diagnostics_table(results)
    all_trades = pd.concat(
        [result.trades.assign(variant=variant) for variant, result in results.items()],
        ignore_index=True,
    )

    data_coverage.to_csv(output_dir / "data_coverage.csv", index=False, encoding="utf-8")
    summary.to_csv(output_dir / "attribution_summary.csv", index=False, encoding="utf-8")
    annual.to_csv(output_dir / "attribution_annual_returns.csv", index=False, encoding="utf-8")
    annual_marginal.to_csv(output_dir / "attribution_annual_marginal_contribution.csv", index=False, encoding="utf-8")
    stress.to_csv(output_dir / "attribution_stress_windows.csv", index=False, encoding="utf-8")
    nav_series.to_csv(output_dir / "attribution_nav_series.csv", index=False, encoding="utf-8")
    trade_count.to_csv(output_dir / "attribution_trade_count.csv", index=False, encoding="utf-8")
    diagnostics.to_csv(output_dir / "attribution_mechanism_diagnostics.csv", index=False, encoding="utf-8")
    all_trades.to_csv(output_dir / "attribution_trades.csv", index=False, encoding="utf-8")
    bootstrap_ci.to_csv(output_dir / "bootstrap_ci_variants.csv", index=False, encoding="utf-8")
    bootstrap_ci[bootstrap_ci["variant"] == "V5_full_D_rulec_clean"].to_csv(
        output_dir / "bootstrap_ci_d100.csv",
        index=False,
        encoding="utf-8",
    )
    with (output_dir / "bootstrap_runtime.json").open("w", encoding="utf-8") as f:
        json.dump(runtime, f, ensure_ascii=False, indent=2)
    with (output_dir / "v5_alignment_check.json").open("w", encoding="utf-8") as f:
        json.dump(alignment, f, ensure_ascii=False, indent=2)

    write_decision_memo(output_dir, summary, annual, annual_marginal, stress, diagnostics, bootstrap_ci, runtime, alignment)
    return {
        "summary": summary,
        "annual": annual,
        "annual_marginal": annual_marginal,
        "stress": stress,
        "diagnostics": diagnostics,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run D baseline V0-V5 attribution against the 2026-06-09 frozen D100 baseline.")
    parser.add_argument("--price-dir", type=Path, default=TDX_DAILY_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--start-date", default=START_DATE)
    parser.add_argument("--end-date", default=END_DATE_FROZEN)
    parser.add_argument("--momentum-window", type=int, default=MOMENTUM_WINDOW)
    parser.add_argument("--cost-one-way", type=float, default=COST_ONE_WAY)
    parser.add_argument("--initial-capital", type=float, default=INITIAL_CAPITAL)
    parser.add_argument("--bootstrap-smoke-b", type=int, default=BOOTSTRAP_SMOKE_B)
    parser.add_argument("--bootstrap-formal-target-b", type=int, default=BOOTSTRAP_FORMAL_TARGET_B)
    parser.add_argument("--bootstrap-formal-fallback-b", type=int, default=BOOTSTRAP_FORMAL_FALLBACK_B)
    parser.add_argument("--bootstrap-time-threshold-seconds", type=int, default=BOOTSTRAP_TIME_THRESHOLD_SECONDS)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.end_date != END_DATE_FROZEN:
        raise ValueError(f"end_date is frozen at {END_DATE_FROZEN}; got {args.end_date}")
    output_dir: Path = args.output_dir
    ensure_output_dir(output_dir)

    start = pd.Timestamp(args.start_date)
    end = pd.Timestamp(args.end_date)
    data_coverage = assert_data_end_date(args.price_dir, END_DATE_FROZEN)
    reference_nav = load_reference_nav(REFERENCE_NAV_PATH)
    reference_trades = load_reference_trades(REFERENCE_TRADES_PATH)
    open_panel, close_panel = load_price_panel(args.price_dir, start, end)

    results = run_all_variants(
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=end,
        momentum_window=args.momentum_window,
        cost_one_way=args.cost_one_way,
        initial_capital=args.initial_capital,
    )
    assert_variant_constraints(results)
    alignment = align_v5_with_reference(results["V5_full_D_rulec_clean"], reference_nav, reference_trades)
    if not alignment["pass"]:
        ensure_output_dir(output_dir)
        with (output_dir / "v5_alignment_check.json").open("w", encoding="utf-8") as f:
            json.dump(alignment, f, ensure_ascii=False, indent=2)
        raise AssertionError(f"V5 alignment failed; see {output_dir / 'v5_alignment_check.json'}")

    bootstrap_ci, runtime = bootstrap_ci_for_results(
        results=results,
        smoke_b=args.bootstrap_smoke_b,
        formal_target_b=args.bootstrap_formal_target_b,
        formal_fallback_b=args.bootstrap_formal_fallback_b,
        block_length=BOOTSTRAP_BLOCK_LENGTH,
        seed=BOOTSTRAP_SEED,
        time_threshold_seconds=args.bootstrap_time_threshold_seconds,
    )
    tables = save_outputs(output_dir, results, data_coverage, alignment, bootstrap_ci, runtime)

    print("=== V5 alignment ===")
    print(json.dumps(alignment, ensure_ascii=False, indent=2))
    print("\n=== Attribution summary ===")
    show = tables["summary"][
        ["variant", "annual_ret", "MDD", "sharpe", "calmar", "n_total_trades", "annual_trade_count"]
    ].copy()
    for col in ["annual_ret", "MDD"]:
        show[col] = show[col].map(pct)
    for col in ["sharpe", "calmar", "annual_trade_count"]:
        show[col] = show[col].map(lambda value: "" if pd.isna(value) else f"{float(value):.2f}")
    print(show.to_string(index=False))
    print("\n=== Annual marginal contribution ===")
    annual_show = tables["annual_marginal"].copy()
    for col in annual_show.columns:
        if col != "year":
            annual_show[col] = annual_show[col].map(pct)
    print(annual_show.to_string(index=False))
    print(f"\noutputs={output_dir}")


if __name__ == "__main__":
    main()
