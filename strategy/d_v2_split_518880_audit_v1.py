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

from config.paths import RESEARCH_OUTPUT_DIR, TDX_DAILY_DIR
from strategy.d_baseline_attribution_v1 import (
    DEFENSIVE_CODE,
    END_DATE_FROZEN,
    OVERHEAT_CHECK_ETFS_CLEAN,
    REFERENCE_NAV_PATH,
    REFERENCE_TRADES_PATH,
    STRESS_WINDOWS,
    AttributionVariant,
    PendingTarget,
    VariantResult,
    align_v5_with_reference,
    assert_data_end_date,
    backtest_dates,
    choose_bear_target_with_flag,
    ensure_output_dir,
    load_reference_nav,
    load_reference_trades,
    run_rulec_production_variant,
    run_switch_variant,
    window_stats,
)
from strategy.etf_momentum_rotation import (
    ALL_ETFS,
    BEAR_ETFS,
    BENCHMARK_CODE,
    BULL_ETFS,
    COST_ONE_WAY,
    INITIAL_CAPITAL,
    MOMENTUM_WINDOW,
    START_DATE,
    annual_returns,
    build_market_mode,
    check_t1_constraint,
    load_price_panel,
    performance_summary,
)
from strategy.etf_momentum_rotation_compare import DAILY_STOP, MIN_HOLD_DAYS, VERSION_D, choose_bear_target
from strategy.etf_momentum_rule_c import (
    PendingAllocation,
    allocation_name,
    allocation_value,
    buy_allocation,
    can_sell_all,
    close_allocation,
    end_allocation,
    position_ratio,
)


DEFAULT_OUTPUT_DIR = RESEARCH_OUTPUT_DIR / "d_v2_split_518880_audit_v1"
V2_REFERENCE_NAV_PATH = RESEARCH_OUTPUT_DIR / "d_baseline_attribution_v1/attribution_nav_series.csv"
PRE_REG_DOC = PROJECT_ROOT / "docs/research_d_v2_split_518880_audit_v1.md"

V2_ANCHORS = {
    "annual_ret": 0.059865,
    "MDD": -0.248086,
    "sharpe": 0.459242,
    "calmar": 0.241309,
    "n_total_trades": 71,
    "daily_stop_exit_count": 5,
    "min_hold_skip_count": 45,
}

V1_SPEC = AttributionVariant(
    variant="V1_ma200_switch",
    description="MA200 switch: bull fixed 510300, bear fixed 511010; T+1; no stop/min-hold/momentum/RuleC.",
    bull_momentum_enabled=False,
    stop_enabled=False,
    min_hold_enabled=False,
    bear_rotation_enabled=False,
)
V2A_SPEC = AttributionVariant(
    variant="V2a_stop_only",
    description="V1 plus current -7% daily stop and entry-day exemption; no post-stop min-hold/cooling.",
    bull_momentum_enabled=False,
    stop_enabled=True,
    min_hold_enabled=False,
    bear_rotation_enabled=False,
)
V2B_SPEC = AttributionVariant(
    variant="V2b_stop_plus_minhold_current",
    description="Current V2: V1 plus -7% daily stop, entry-day exemption, and 10-day min-hold shell.",
    bull_momentum_enabled=False,
    stop_enabled=True,
    min_hold_enabled=True,
    bear_rotation_enabled=False,
)
V5_SPEC = AttributionVariant(
    variant="V5_full_D_rulec_clean",
    description="Full D RuleC_clean: V4 plus overheat half-position rule for 510300/510500/159915.",
    bull_momentum_enabled=True,
    stop_enabled=True,
    min_hold_enabled=True,
    bear_rotation_enabled=True,
    rulec_enabled=True,
)


@dataclass
class AuditReplay:
    nav: pd.DataFrame
    trades: pd.DataFrame
    annual: pd.DataFrame
    summary: dict[str, object]
    daily: pd.DataFrame


def pct(value: float | int | None, digits: int = 2) -> str:
    if value is None or pd.isna(value):
        return "N/A"
    return f"{float(value) * 100:.{digits}f}%"


def signed_pp(value: float | int | None, digits: int = 2) -> str:
    if value is None or pd.isna(value):
        return "N/A"
    return f"{float(value) * 100:+.{digits}f}pp"


def run_v2_variants(
    open_panel: pd.DataFrame,
    close_panel: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    momentum_window: int,
    cost_one_way: float,
    initial_capital: float,
) -> dict[str, VariantResult]:
    return {
        spec.variant: run_switch_variant(
            spec,
            open_panel=open_panel,
            close_panel=close_panel,
            start=start,
            end=end,
            momentum_window=momentum_window,
            cost_one_way=cost_one_way,
            initial_capital=initial_capital,
        )
        for spec in [V1_SPEC, V2A_SPEC, V2B_SPEC]
    }


def summary_table(results: dict[str, VariantResult]) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for variant, result in results.items():
        summary = result.summary
        rows.append(
            {
                "variant": variant,
                "description": result.spec.description,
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
                "daily_stop_signal_count": summary.get("daily_stop_signal_count"),
                "daily_stop_exit_count": summary.get("daily_stop_exit_count"),
                "daily_stop_entry_day_exempt_count": summary.get("daily_stop_entry_day_exempt_count"),
                "min_hold_skip_count": summary.get("min_hold_skip_count"),
            }
        )
    return pd.DataFrame(rows)


def mechanism_diagnostics_table(results: dict[str, VariantResult]) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for variant, result in results.items():
        summary = result.summary
        diagnostics = result.diagnostics
        rows.append(
            {
                "variant": variant,
                "n_total_trades": summary.get("n_total_trades"),
                "daily_stop_signal_count": summary.get("daily_stop_signal_count"),
                "daily_stop_exit_count": summary.get("daily_stop_exit_count"),
                "daily_stop_entry_day_exempt_count": summary.get("daily_stop_entry_day_exempt_count"),
                "min_hold_skip_count": summary.get("min_hold_skip_count"),
                "n_trend_change_trades": summary.get("n_trend_change_trades"),
                "n_momentum_trades": summary.get("n_momentum_trades"),
                "n_bear_518880_selected_signals": diagnostics.get("n_bear_518880_selected_signals", 0),
                "n_bear_511010_selected_signals": diagnostics.get("n_bear_511010_selected_signals", 0),
                "n_bear_518880_selected_trades": diagnostics.get("n_bear_518880_selected_trades", 0),
                "n_bear_511010_selected_trades": diagnostics.get("n_bear_511010_selected_trades", 0),
                "avg_hold_days": summary.get("avg_hold_days"),
            }
        )
    return pd.DataFrame(rows)


def stress_table(results: dict[str, VariantResult]) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for variant, result in results.items():
        for window, (start, end) in STRESS_WINDOWS.items():
            ret, mdd = window_stats(result.nav, start, end)
            rows.append(
                {
                    "variant": variant,
                    "window": window,
                    "start": start,
                    "end": end,
                    "window_ret": ret,
                    "mdd": mdd,
                }
            )
    return pd.DataFrame(rows)


def trade_count_table(results: dict[str, VariantResult]) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for variant, result in results.items():
        trades = result.trades.copy()
        if trades.empty:
            continue
        for code, count in trades["code"].value_counts().sort_index().items():
            rows.append({"variant": variant, "bucket": "code", "value": code, "n_trades": int(count)})
        for mode, count in trades["bull_or_bear"].value_counts().sort_index().items():
            rows.append({"variant": variant, "bucket": "bull_or_bear", "value": mode, "n_trades": int(count)})
        for reason, count in trades["exit_reason"].value_counts().sort_index().items():
            rows.append({"variant": variant, "bucket": "exit_reason", "value": reason, "n_trades": int(count)})
    return pd.DataFrame(rows)


def key_spreads(summary: pd.DataFrame) -> pd.DataFrame:
    indexed = summary.set_index("variant")
    pairs = [
        ("V2a_minus_V1", "V2a_stop_only", "V1_ma200_switch"),
        ("V2b_minus_V2a", "V2b_stop_plus_minhold_current", "V2a_stop_only"),
        ("V2b_minus_V1", "V2b_stop_plus_minhold_current", "V1_ma200_switch"),
    ]
    rows: list[dict[str, object]] = []
    for label, current, previous in pairs:
        cur = indexed.loc[current]
        prev = indexed.loc[previous]
        rows.append(
            {
                "spread": label,
                "current": current,
                "previous": previous,
                "annual_ret_delta": float(cur["annual_ret"] - prev["annual_ret"]),
                "mdd_improvement": float(cur["MDD"] - prev["MDD"]),
                "sharpe_delta": float(cur["sharpe"] - prev["sharpe"]),
                "calmar_delta": float(cur["calmar"] - prev["calmar"]),
                "trade_count_delta": int(cur["n_total_trades"] - prev["n_total_trades"]),
                "daily_stop_exit_count_current": int(cur.get("daily_stop_exit_count", 0) or 0),
                "min_hold_skip_count_current": int(cur.get("min_hold_skip_count", 0) or 0),
            }
        )
    return pd.DataFrame(rows)


def check_v2b_alignment(v2b: VariantResult) -> dict[str, object]:
    summary = v2b.summary
    rounded_match = (
        round(float(summary["annual_ret"]), 6) == round(V2_ANCHORS["annual_ret"], 6)
        and round(float(summary["MDD"]), 6) == round(V2_ANCHORS["MDD"], 6)
        and round(float(summary["sharpe"]), 6) == round(V2_ANCHORS["sharpe"], 6)
        and round(float(summary["calmar"]), 6) == round(V2_ANCHORS["calmar"], 6)
    )
    hard_counts_match = (
        int(summary["n_total_trades"]) == V2_ANCHORS["n_total_trades"]
        and int(summary["daily_stop_exit_count"]) == V2_ANCHORS["daily_stop_exit_count"]
        and int(summary["min_hold_skip_count"]) == V2_ANCHORS["min_hold_skip_count"]
    )

    max_abs_nav_diff: float | None = None
    reference_nav_present = V2_REFERENCE_NAV_PATH.exists()
    if reference_nav_present:
        reference = pd.read_csv(V2_REFERENCE_NAV_PATH, parse_dates=["date"])
        if "V2_ma200_plus_stop_minhold" not in reference.columns:
            raise ValueError(f"missing V2 column in reference nav: {V2_REFERENCE_NAV_PATH}")
        merged = reference[["date", "V2_ma200_plus_stop_minhold"]].merge(
            v2b.nav[["date", "nav"]],
            on="date",
            how="outer",
            indicator=True,
        )
        if (merged["_merge"] != "both").any():
            raise AssertionError("V2b reference NAV date mismatch")
        max_abs_nav_diff = float((merged["V2_ma200_plus_stop_minhold"] - merged["nav"]).abs().max())

    pass_check = bool(
        rounded_match
        and hard_counts_match
        and (not reference_nav_present or (max_abs_nav_diff is not None and max_abs_nav_diff <= 1e-10))
    )
    return {
        "pass": pass_check,
        "reference_nav_path": str(V2_REFERENCE_NAV_PATH),
        "reference_nav_present": bool(reference_nav_present),
        "max_abs_nav_diff": max_abs_nav_diff,
        "rounded_metrics_match": bool(rounded_match),
        "hard_counts_match": bool(hard_counts_match),
        "actual": {
            "annual_ret": float(summary["annual_ret"]),
            "MDD": float(summary["MDD"]),
            "sharpe": float(summary["sharpe"]),
            "calmar": float(summary["calmar"]),
            "n_total_trades": int(summary["n_total_trades"]),
            "daily_stop_exit_count": int(summary["daily_stop_exit_count"]),
            "min_hold_skip_count": int(summary["min_hold_skip_count"]),
        },
        "anchors": V2_ANCHORS,
    }


def evaluate_v2_triggers(summary: pd.DataFrame, spreads: pd.DataFrame) -> pd.DataFrame:
    spread_index = spreads.set_index("spread")
    summary_index = summary.set_index("variant")

    v2a_v1_mdd = float(spread_index.loc["V2a_minus_V1", "mdd_improvement"])
    v2b_v2a_mdd = float(spread_index.loc["V2b_minus_V2a", "mdd_improvement"])
    v2b_v1_mdd = float(spread_index.loc["V2b_minus_V1", "mdd_improvement"])
    v2a_stop_exits = int(summary_index.loc["V2a_stop_only", "daily_stop_exit_count"])
    v2b_min_hold_skips = int(summary_index.loc["V2b_stop_plus_minhold_current", "min_hold_skip_count"])

    rows = [
        {
            "trigger": "stop_independent_contribution",
            "passed": bool(v2a_v1_mdd >= 0.05 and v2a_stop_exits >= 3),
            "criterion": "V2a-V1 MDD improvement >= +5.00pp and V2a daily_stop_exit_count >= 3",
            "observed": f"mdd_improvement={signed_pp(v2a_v1_mdd)}, daily_stop_exit_count={v2a_stop_exits}",
            "action": "Trigger follow-up stop-mechanism research if true; no production change.",
        },
        {
            "trigger": "stop_weak_contribution",
            "passed": bool(v2a_v1_mdd < 0.02 or v2a_stop_exits <= 2),
            "criterion": "V2a-V1 MDD improvement < +2.00pp or V2a daily_stop_exit_count <= 2",
            "observed": f"mdd_improvement={signed_pp(v2a_v1_mdd)}, daily_stop_exit_count={v2a_stop_exits}",
            "action": "Do not open stop-only optimization research if true.",
        },
        {
            "trigger": "min_hold_cooling_main_driver",
            "passed": bool(v2b_v2a_mdd >= 0.08 and v2b_min_hold_skips >= 30),
            "criterion": "V2b-V2a MDD improvement >= +8.00pp and V2b min_hold_skip_count >= 30",
            "observed": f"mdd_improvement={signed_pp(v2b_v2a_mdd)}, min_hold_skip_count={v2b_min_hold_skips}",
            "action": "Focus any future execution-shell research on min_hold/cooling if true.",
        },
        {
            "trigger": "v2_layer_abnormal",
            "passed": bool(v2b_v1_mdd < 0.10),
            "criterion": "V2b-V1 MDD improvement < +10.00pp",
            "observed": f"mdd_improvement={signed_pp(v2b_v1_mdd)}",
            "action": "Re-check V2 attribution layer if true.",
        },
    ]
    return pd.DataFrame(rows)


def run_v5_audit_replay(
    open_panel: pd.DataFrame,
    close_panel: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    momentum_window: int,
    cost_one_way: float,
    initial_capital: float,
) -> AuditReplay:
    close = close_panel.copy()
    open_ = open_panel.copy()
    trend_ma = close[BENCHMARK_CODE].rolling(VERSION_D.ma_window).mean()
    market_mode = build_market_mode(close, trend_ma, VERSION_D.buffer)
    momentum = close.pct_change(momentum_window)
    ma200 = close[list(BULL_ETFS)].rolling(200).mean()
    dates = backtest_dates(close, start, end)
    all_index = {date: idx for idx, date in enumerate(close.index)}
    benchmark_base = float(close.loc[dates[0], BENCHMARK_CODE])

    cash = float(initial_capital)
    open_trade = None
    pending: PendingAllocation | None = None
    trade_rows: list[dict[str, object]] = []
    leg_rows: list[dict[str, object]] = []
    nav_rows: list[dict[str, object]] = []
    daily_rows: list[dict[str, object]] = []
    last_mode: str | None = None
    min_hold_skips = 0
    daily_stop_signal_events: list[pd.Timestamp] = []
    daily_stop_entry_day_exempt_events: list[pd.Timestamp] = []

    for date in dates:
        idx = all_index[date]
        pending_before = pending
        current_code_before_open = None if open_trade is None else open_trade.primary_code
        executed_target = None
        execution_blocked_by_t1 = False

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
                executed_target = pending.target_code
                pending = None
            else:
                execution_blocked_by_t1 = True

        current_code_after_open = None if open_trade is None else open_trade.primary_code
        portfolio_value = allocation_value(open_trade, cash, close.loc[date])
        hold_etf = "CASH" if open_trade is None else allocation_name(open_trade)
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
        raw_bear_target = None
        raw_bear_double_negative = False
        raw_518880_signal = False
        bear_values = momentum.loc[date, list(BEAR_ETFS)].dropna()
        data_ready = not bear_values.empty and not pd.isna(mode)
        if mode == "bear":
            raw_bear_target, raw_bear_double_negative = choose_bear_target_with_flag(date, momentum, True)
            raw_518880_signal = bool(raw_bear_target == "518880" and not raw_bear_double_negative)

        triggered_stop = False
        stop_entry_day_exempt = False
        stop_target = None
        normal_target = None
        normal_target_mode = None
        min_hold_blocked = False

        if open_trade is not None:
            prev_idx = idx - 1
            if prev_idx >= 0:
                prev_date = close.index[prev_idx]
                primary_ret = float(close.loc[date, open_trade.primary_code] / close.loc[prev_date, open_trade.primary_code] - 1.0)
                if primary_ret <= DAILY_STOP:
                    if idx == open_trade.entry_idx:
                        daily_stop_entry_day_exempt_events.append(date)
                        stop_entry_day_exempt = True
                    else:
                        bear_target = choose_bear_target(date, momentum)
                        if bear_target is not None:
                            daily_stop_signal_events.append(date)
                            pending = PendingAllocation(date, bear_target, "bear", "daily_stop", 1.0, None)
                            stop_target = bear_target
                            triggered_stop = True

        if not triggered_stop:
            from strategy.etf_momentum_rotation import choose_target

            target, target_mode = choose_target(date, market_mode, momentum)
            normal_target = target
            normal_target_mode = target_mode
            if target is not None and target_mode is not None:
                current_code = open_trade.primary_code if open_trade is not None else None
                if target == current_code:
                    pending = None
                else:
                    within_min_hold = open_trade is not None and idx - open_trade.entry_idx < MIN_HOLD_DAYS and not mode_changed
                    if within_min_hold:
                        min_hold_skips += 1
                        min_hold_blocked = True
                    else:
                        ratio, distance = position_ratio(target, date, close, ma200, OVERHEAT_CHECK_ETFS_CLEAN)
                        pending = PendingAllocation(
                            signal_date=date,
                            target_code=target,
                            bull_or_bear=target_mode,
                            exit_reason="trend_change" if mode_changed else "momentum",
                            target_ratio=ratio,
                            overheat_distance=distance,
                        )

        pending_after = pending
        if raw_518880_signal:
            if executed_target == "518880":
                reason = "executed_to_518880"
            elif current_code_after_open == "518880":
                reason = "already_holding_518880"
            elif not data_ready:
                reason = "data_not_ready"
            elif min_hold_blocked:
                reason = "min_hold_skip"
            elif pending_after is not None and pending_after.target_code == "518880":
                reason = "pending_order_t1"
            elif execution_blocked_by_t1 and pending_before is not None and pending_before.target_code == "518880":
                reason = "pending_order_t1"
            elif mode_changed and normal_target != "518880":
                reason = "trend_switch_overrode"
            elif triggered_stop or stop_entry_day_exempt:
                reason = "stop_or_reentry_state"
            elif normal_target is not None and normal_target != "518880":
                reason = "target_changed_before_execution"
            else:
                reason = "other"
        else:
            reason = ""

        daily_rows.append(
            {
                "date": date.date().isoformat(),
                "idx": int(idx),
                "market_mode": mode,
                "mode_changed": bool(mode_changed),
                "current_code_before_open": current_code_before_open,
                "current_code_after_open": current_code_after_open,
                "executed_target": executed_target,
                "execution_blocked_by_t1": bool(execution_blocked_by_t1),
                "pending_before_target": None if pending_before is None else pending_before.target_code,
                "pending_after_target": None if pending_after is None else pending_after.target_code,
                "mom20_518880": float(momentum.loc[date, "518880"]) if pd.notna(momentum.loc[date, "518880"]) else np.nan,
                "mom20_511010": float(momentum.loc[date, "511010"]) if pd.notna(momentum.loc[date, "511010"]) else np.nan,
                "raw_bear_target": raw_bear_target,
                "raw_bear_double_negative": bool(raw_bear_double_negative),
                "raw_518880_signal_day": bool(raw_518880_signal),
                "normal_target": normal_target,
                "normal_target_mode": normal_target_mode,
                "triggered_stop": bool(triggered_stop),
                "stop_target": stop_target,
                "stop_entry_day_exempt": bool(stop_entry_day_exempt),
                "min_hold_blocked": bool(min_hold_blocked),
                "filter_reason": reason,
            }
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
                exit_date=pd.Timestamp(dates[-1]),
                exit_idx=all_index[dates[-1]],
                close_prices=close.loc[dates[-1]],
            )
        )

    trades = pd.DataFrame(trade_rows)
    if not trades.empty:
        check_t1_constraint(trades[trades["exit_reason"] != "end_of_backtest"].copy())
    summary = performance_summary(nav, trades, initial_capital)
    daily_stop_exit_count = int((trades["exit_reason"] == "daily_stop").sum()) if not trades.empty else 0
    summary["daily_stop_count"] = daily_stop_exit_count
    summary["daily_stop_exit_count"] = daily_stop_exit_count
    summary["daily_stop_signal_count"] = int(len(daily_stop_signal_events))
    summary["daily_stop_entry_day_exempt_count"] = int(len(daily_stop_entry_day_exempt_events))
    summary["min_hold_skip_count"] = int(min_hold_skips)
    annual = annual_returns(nav, trades)
    daily = pd.DataFrame(daily_rows)
    return AuditReplay(nav=nav, trades=trades, annual=annual, summary=summary, daily=daily)


def compare_audit_replay_to_v5(audit: AuditReplay, v5: VariantResult) -> dict[str, object]:
    merged = v5.nav[["date", "nav", "drawdown", "benchmark_nav", "hold_etf"]].merge(
        audit.nav[["date", "nav", "drawdown", "benchmark_nav", "hold_etf"]],
        on="date",
        how="outer",
        suffixes=("_v5", "_audit"),
        indicator=True,
    )
    date_mismatch = int((merged["_merge"] != "both").sum())
    max_abs_nav_diff = float((merged["nav_v5"] - merged["nav_audit"]).abs().max())
    hold_mismatch = int((merged["hold_etf_v5"] != merged["hold_etf_audit"]).fillna(True).sum())
    pass_check = date_mismatch == 0 and max_abs_nav_diff <= 1e-12 and hold_mismatch == 0
    return {
        "pass": bool(pass_check),
        "date_mismatch_count": date_mismatch,
        "max_abs_nav_diff": max_abs_nav_diff,
        "hold_etf_mismatch_count": hold_mismatch,
        "v5_trade_count": int(len(v5.trades)),
        "audit_trade_count": int(len(audit.trades)),
    }


def build_518880_episodes(daily: pd.DataFrame, v5_nav: pd.DataFrame, close_panel: pd.DataFrame) -> pd.DataFrame:
    raw = daily[daily["raw_518880_signal_day"]].copy()
    if raw.empty:
        return pd.DataFrame()

    nav = v5_nav.set_index("date")["nav"]
    close_518880 = close_panel["518880"]
    rows: list[dict[str, object]] = []
    current_rows: list[pd.Series] = []

    def flush_episode(items: list[pd.Series]) -> None:
        if not items:
            return
        start = items[0]
        end = items[-1]
        reasons = [str(item["filter_reason"]) for item in items]
        executed = any(reason == "executed_to_518880" for reason in reasons)
        already = any(reason == "already_holding_518880" for reason in reasons)
        non_terminal = [reason for reason in reasons if reason not in {"executed_to_518880", "already_holding_518880", ""}]
        primary_reason = "executed_to_518880" if executed else ("already_holding_518880" if already and not non_terminal else (non_terminal[0] if non_terminal else "other"))
        filtered = not executed and not already

        start_date = pd.Timestamp(start["date"])
        end_date = pd.Timestamp(end["date"])
        start_idx = int(start["idx"])
        horizon_idx = start_idx + 20
        insufficient = bool(horizon_idx >= len(close_panel.index))
        fwd_518880 = np.nan
        fwd_v5_nav = np.nan
        excess = np.nan
        horizon_date = pd.NaT
        if not insufficient:
            horizon_date = pd.Timestamp(close_panel.index[horizon_idx])
            fwd_518880 = float(close_518880.loc[horizon_date] / close_518880.loc[start_date] - 1.0)
            fwd_v5_nav = float(nav.loc[horizon_date] / nav.loc[start_date] - 1.0)
            excess = float(fwd_518880 - fwd_v5_nav)

        rows.append(
            {
                "episode_id": len(rows) + 1,
                "start_date": start_date.date().isoformat(),
                "end_date": end_date.date().isoformat(),
                "n_signal_days": int(len(items)),
                "primary_reason": primary_reason,
                "executed_to_518880": bool(executed),
                "already_holding_518880": bool(already),
                "filtered_episode": bool(filtered),
                "horizon_date": "" if pd.isna(horizon_date) else horizon_date.date().isoformat(),
                "insufficient_forward_window": insufficient,
                "fwd20_518880": fwd_518880,
                "fwd20_v5_nav": fwd_v5_nav,
                "excess_20d": excess,
                "positive_excess_20d": bool(excess > 0) if np.isfinite(excess) else False,
            }
        )

    previous_idx: int | None = None
    previous_reason: str | None = None
    for _, row in raw.iterrows():
        idx = int(row["idx"])
        reason = str(row["filter_reason"])
        break_episode = (
            previous_idx is None
            or idx != previous_idx + 1
            or reason == "executed_to_518880"
            or previous_reason == "executed_to_518880"
            or (reason not in {"already_holding_518880", "executed_to_518880"} and previous_reason != reason)
        )
        if break_episode:
            flush_episode(current_rows)
            current_rows = []
        current_rows.append(row)
        previous_idx = idx
        previous_reason = reason
    flush_episode(current_rows)
    return pd.DataFrame(rows)


def summarize_518880_audit(daily: pd.DataFrame, episodes: pd.DataFrame, v5_trade_count: int) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    raw = daily[daily["raw_518880_signal_day"]].copy()
    reason_summary = (
        raw["filter_reason"].value_counts(dropna=False).rename_axis("filter_reason").reset_index(name="n_days")
        if not raw.empty
        else pd.DataFrame(columns=["filter_reason", "n_days"])
    )
    total_raw = int(len(raw))
    reason_summary["share_of_raw_signal_days"] = reason_summary["n_days"] / max(total_raw, 1)

    if episodes.empty:
        episode_summary = pd.DataFrame(
            [
                {
                    "raw_518880_signal_days": total_raw,
                    "n_episodes": 0,
                    "filtered_episodes": 0,
                    "eligible_forward_episodes": 0,
                    "positive_rate_20d": np.nan,
                    "mean_excess_20d": np.nan,
                    "estimated_trade_increase": np.nan,
                    "data_or_other_episode_share": np.nan,
                }
            ]
        )
    else:
        filtered = episodes[episodes["filtered_episode"]].copy()
        eligible = filtered[~filtered["insufficient_forward_window"]].copy()
        positive_rate = float((eligible["excess_20d"] > 0).mean()) if not eligible.empty else np.nan
        mean_excess = float(eligible["excess_20d"].mean()) if not eligible.empty else np.nan
        additional = int((filtered["primary_reason"].isin(["data_not_ready", "other"]) == False).sum())
        estimated_trade_increase = float(additional / max(v5_trade_count, 1))
        data_or_other = int(filtered["primary_reason"].isin(["data_not_ready", "other"]).sum())
        data_or_other_share = float(data_or_other / max(len(filtered), 1)) if len(filtered) else 0.0
        episode_summary = pd.DataFrame(
            [
                {
                    "raw_518880_signal_days": total_raw,
                    "n_episodes": int(len(episodes)),
                    "filtered_episodes": int(len(filtered)),
                    "eligible_forward_episodes": int(len(eligible)),
                    "additional_518880_entry_episodes": additional,
                    "v5_actual_trade_count": int(v5_trade_count),
                    "positive_rate_20d": positive_rate,
                    "mean_excess_20d": mean_excess,
                    "estimated_trade_increase": estimated_trade_increase,
                    "data_or_other_episodes": data_or_other,
                    "data_or_other_episode_share": data_or_other_share,
                    "insufficient_forward_window": int(filtered["insufficient_forward_window"].sum()),
                }
            ]
        )

    trigger_rows = evaluate_518880_triggers(episode_summary, episodes)
    return reason_summary, episode_summary, trigger_rows


def evaluate_518880_triggers(episode_summary: pd.DataFrame, episodes: pd.DataFrame) -> pd.DataFrame:
    values = episode_summary.iloc[0].to_dict()
    filtered_count = int(values.get("filtered_episodes", 0) or 0)
    positive_rate = values.get("positive_rate_20d", np.nan)
    mean_excess = values.get("mean_excess_20d", np.nan)
    estimated_trade_increase = values.get("estimated_trade_increase", np.nan)
    data_share = values.get("data_or_other_episode_share", np.nan)
    data_or_other = int(values.get("data_or_other_episodes", 0) or 0)

    positive_rate_value = float(positive_rate) if pd.notna(positive_rate) else np.nan
    mean_excess_value = float(mean_excess) if pd.notna(mean_excess) else np.nan
    trade_increase_value = float(estimated_trade_increase) if pd.notna(estimated_trade_increase) else np.nan
    data_share_value = float(data_share) if pd.notna(data_share) else np.nan

    rows = [
        {
            "trigger": "reasonable_noise_reduction",
            "passed": bool(
                pd.notna(positive_rate_value)
                and pd.notna(mean_excess_value)
                and (positive_rate_value < 0.50 or mean_excess_value <= 0)
            ),
            "criterion": "positive_rate_20d < 50% or mean_excess_20d <= 0",
            "observed": f"positive_rate_20d={pct(positive_rate_value)}, mean_excess_20d={signed_pp(mean_excess_value)}",
            "action": "No filter optimization research if true.",
        },
        {
            "trigger": "opportunity_loss_high_cost_pressure",
            "passed": bool(
                pd.notna(positive_rate_value)
                and pd.notna(mean_excess_value)
                and pd.notna(trade_increase_value)
                and positive_rate_value >= 0.50
                and mean_excess_value > 0
                and trade_increase_value > 0.50
            ),
            "criterion": "positive_rate_20d >= 50%, mean_excess_20d > 0, estimated_trade_increase > 50%",
            "observed": (
                f"positive_rate_20d={pct(positive_rate_value)}, "
                f"mean_excess_20d={signed_pp(mean_excess_value)}, "
                f"estimated_trade_increase={pct(trade_increase_value)}"
            ),
            "action": "Observe; do not open immediate optimization if true.",
        },
        {
            "trigger": "execution_shell_over_suppression",
            "passed": bool(
                filtered_count >= 20
                and pd.notna(positive_rate_value)
                and pd.notna(mean_excess_value)
                and pd.notna(trade_increase_value)
                and positive_rate_value >= 0.60
                and mean_excess_value >= 0.005
                and trade_increase_value < 0.30
            ),
            "criterion": "filtered episodes >= 20, positive_rate_20d >= 60%, mean_excess_20d >= +0.50pp, estimated_trade_increase < 30%",
            "observed": (
                f"filtered_episodes={filtered_count}, positive_rate_20d={pct(positive_rate_value)}, "
                f"mean_excess_20d={signed_pp(mean_excess_value)}, "
                f"estimated_trade_increase={pct(trade_increase_value)}"
            ),
            "action": "Trigger follow-up filter-condition optimization research if true.",
        },
        {
            "trigger": "data_or_classification_issue",
            "passed": bool(
                (pd.notna(data_share_value) and data_share_value >= 0.10)
                or data_or_other >= 5
            ),
            "criterion": "data_not_ready + other share >= 10% of filtered episodes or other/data episodes >= 5",
            "observed": f"data_or_other_share={pct(data_share_value)}, data_or_other_episodes={data_or_other}",
            "action": "Fix data/classification and re-run audit if true.",
        },
    ]
    return pd.DataFrame(rows)


def validate_518880_reconciliation(daily: pd.DataFrame, episodes: pd.DataFrame) -> dict[str, object]:
    raw = daily[daily["raw_518880_signal_day"]].copy()
    allowed = {
        "already_holding_518880",
        "executed_to_518880",
        "min_hold_skip",
        "pending_order_t1",
        "trend_switch_overrode",
        "stop_or_reentry_state",
        "target_changed_before_execution",
        "data_not_ready",
        "other",
    }
    invalid = sorted(set(raw["filter_reason"].dropna().astype(str)) - allowed)
    blank = int((raw["filter_reason"].fillna("") == "").sum())
    episode_primary_blank = int((episodes.get("primary_reason", pd.Series(dtype=str)).fillna("") == "").sum()) if not episodes.empty else 0
    pass_check = len(invalid) == 0 and blank == 0 and episode_primary_blank == 0
    return {
        "pass": bool(pass_check),
        "raw_518880_signal_days": int(len(raw)),
        "invalid_filter_reasons": invalid,
        "blank_filter_reason_count": blank,
        "episodes": int(len(episodes)),
        "blank_episode_primary_reason_count": episode_primary_blank,
    }


def write_v2_memo(output_dir: Path, summary: pd.DataFrame, spreads: pd.DataFrame, triggers: pd.DataFrame, alignment: dict[str, object]) -> None:
    lines = [
        "# V2拆分机制审计备忘",
        "",
        "本分析是机制审计，不是参数优化；结果只触发后续研究，不改变生产规则。",
        "",
        "## 复现检查",
        "",
        f"- V2b 复现当前 V2：{'PASS' if alignment['pass'] else 'FAIL'}。",
        f"- V2b max_abs_nav_diff：{alignment.get('max_abs_nav_diff')}",
        f"- hard counts match：{alignment.get('hard_counts_match')}",
        "",
        "## 核心指标",
        "",
        "| 变体 | CAGR | MDD | Sharpe | Calmar | trades | stop exits | min_hold_skip |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for _, row in summary.iterrows():
        lines.append(
            f"| {row['variant']} | {pct(row['annual_ret'])} | {pct(row['MDD'])} | "
            f"{row['sharpe']:.2f} | {row['calmar']:.2f} | {int(row['n_total_trades'])} | "
            f"{int(row['daily_stop_exit_count'])} | {int(row['min_hold_skip_count'])} |"
        )
    lines.extend(["", "## 立项触发结果", ""])
    for _, row in triggers.iterrows():
        lines.append(f"- {row['trigger']}: {'TRIGGERED' if row['passed'] else 'not triggered'}；{row['observed']}。")
    lines.extend(["", "## 输出文件", "", "- `v2_split_summary.csv`", "- `v2_split_key_spreads.csv`", "- `v2_split_trigger_eval.csv`"])
    (output_dir / "v2_split_decision_memo.md").write_text("\n".join(lines) + "\n", encoding="utf-8-sig")


def write_518880_memo(
    output_dir: Path,
    reason_summary: pd.DataFrame,
    episode_summary: pd.DataFrame,
    triggers: pd.DataFrame,
    reconciliation: dict[str, object],
) -> None:
    values = episode_summary.iloc[0].to_dict()
    lines = [
        "# 518880过滤历史审计备忘",
        "",
        "本分析是机制审计，不是参数优化；结果只触发后续研究，不改变生产规则。",
        "",
        "## 审计摘要",
        "",
        f"- raw 518880 signal days：{int(values.get('raw_518880_signal_days', 0) or 0)}",
        f"- episodes：{int(values.get('n_episodes', 0) or 0)}",
        f"- filtered episodes：{int(values.get('filtered_episodes', 0) or 0)}",
        f"- eligible forward episodes：{int(values.get('eligible_forward_episodes', 0) or 0)}",
        f"- positive_rate_20d：{pct(values.get('positive_rate_20d'))}",
        f"- mean_excess_20d：{signed_pp(values.get('mean_excess_20d'))}",
        f"- estimated_trade_increase：{pct(values.get('estimated_trade_increase'))}",
        f"- reconciliation：{'PASS' if reconciliation['pass'] else 'FAIL'}",
        "",
        "## day-level过滤原因",
        "",
    ]
    if reason_summary.empty:
        lines.append("- 无 518880 raw signal day。")
    else:
        for _, row in reason_summary.iterrows():
            lines.append(f"- {row['filter_reason']}: {int(row['n_days'])} days ({pct(row['share_of_raw_signal_days'])})")
    lines.extend(["", "## 立项触发结果", ""])
    for _, row in triggers.iterrows():
        lines.append(f"- {row['trigger']}: {'TRIGGERED' if row['passed'] else 'not triggered'}；{row['observed']}。")
    lines.extend(["", "## 输出文件", "", "- `bear_518880_signal_daily.csv`", "- `bear_518880_opportunity_episodes.csv`", "- `bear_518880_trigger_eval.csv`"])
    (output_dir / "bear_518880_filter_audit_memo.md").write_text("\n".join(lines) + "\n", encoding="utf-8-sig")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run V2 split and 518880 filter audit for frozen D RuleC baseline.")
    parser.add_argument("--price-dir", type=Path, default=TDX_DAILY_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--start-date", default=START_DATE)
    parser.add_argument("--end-date", default=END_DATE_FROZEN)
    parser.add_argument("--momentum-window", type=int, default=MOMENTUM_WINDOW)
    parser.add_argument("--cost-one-way", type=float, default=COST_ONE_WAY)
    parser.add_argument("--initial-capital", type=float, default=INITIAL_CAPITAL)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.end_date != END_DATE_FROZEN:
        raise ValueError(f"end_date is frozen at {END_DATE_FROZEN}; got {args.end_date}")
    if not PRE_REG_DOC.exists():
        raise FileNotFoundError(f"pre-registration doc missing: {PRE_REG_DOC}")

    output_dir: Path = args.output_dir
    ensure_output_dir(output_dir)

    start = pd.Timestamp(args.start_date)
    end = pd.Timestamp(args.end_date)
    data_coverage = assert_data_end_date(args.price_dir, END_DATE_FROZEN)
    open_panel, close_panel = load_price_panel(args.price_dir, start, end)

    v2_results = run_v2_variants(
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=end,
        momentum_window=args.momentum_window,
        cost_one_way=args.cost_one_way,
        initial_capital=args.initial_capital,
    )
    v2_summary = summary_table(v2_results)
    v2_diagnostics = mechanism_diagnostics_table(v2_results)
    v2_stress = stress_table(v2_results)
    v2_trades = trade_count_table(v2_results)
    v2_spreads = key_spreads(v2_summary)
    v2_alignment = check_v2b_alignment(v2_results["V2b_stop_plus_minhold_current"])
    v2_triggers = evaluate_v2_triggers(v2_summary, v2_spreads)
    if not v2_alignment["pass"]:
        with (output_dir / "v2b_alignment_check.json").open("w", encoding="utf-8") as f:
            json.dump(v2_alignment, f, ensure_ascii=False, indent=2)
        raise AssertionError(f"V2b alignment failed; see {output_dir / 'v2b_alignment_check.json'}")

    reference_nav = load_reference_nav(REFERENCE_NAV_PATH)
    reference_trades = load_reference_trades(REFERENCE_TRADES_PATH)
    v5 = run_rulec_production_variant(
        V5_SPEC,
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=end,
        momentum_window=args.momentum_window,
        cost_one_way=args.cost_one_way,
        initial_capital=args.initial_capital,
    )
    v5_alignment = align_v5_with_reference(v5, reference_nav, reference_trades)
    if not v5_alignment["pass"]:
        with (output_dir / "v5_alignment_check.json").open("w", encoding="utf-8") as f:
            json.dump(v5_alignment, f, ensure_ascii=False, indent=2)
        raise AssertionError(f"V5 alignment failed; see {output_dir / 'v5_alignment_check.json'}")

    audit = run_v5_audit_replay(
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=end,
        momentum_window=args.momentum_window,
        cost_one_way=args.cost_one_way,
        initial_capital=args.initial_capital,
    )
    audit_alignment = compare_audit_replay_to_v5(audit, v5)
    if not audit_alignment["pass"]:
        with (output_dir / "v5_audit_replay_alignment_check.json").open("w", encoding="utf-8") as f:
            json.dump(audit_alignment, f, ensure_ascii=False, indent=2)
        raise AssertionError(f"V5 audit replay alignment failed; see {output_dir / 'v5_audit_replay_alignment_check.json'}")

    episodes = build_518880_episodes(audit.daily, v5.nav, close_panel)
    reason_summary, episode_summary, trigger_518880 = summarize_518880_audit(audit.daily, episodes, int(len(v5.trades)))
    reconciliation = validate_518880_reconciliation(audit.daily, episodes)
    if not reconciliation["pass"]:
        with (output_dir / "bear_518880_reconciliation_check.json").open("w", encoding="utf-8") as f:
            json.dump(reconciliation, f, ensure_ascii=False, indent=2)
        raise AssertionError(f"518880 reconciliation failed; see {output_dir / 'bear_518880_reconciliation_check.json'}")

    data_coverage.to_csv(output_dir / "data_coverage.csv", index=False, encoding="utf-8")
    v2_summary.to_csv(output_dir / "v2_split_summary.csv", index=False, encoding="utf-8")
    v2_diagnostics.to_csv(output_dir / "v2_split_mechanism_diagnostics.csv", index=False, encoding="utf-8")
    v2_stress.to_csv(output_dir / "v2_split_stress_windows.csv", index=False, encoding="utf-8")
    v2_trades.to_csv(output_dir / "v2_split_trade_count.csv", index=False, encoding="utf-8")
    v2_spreads.to_csv(output_dir / "v2_split_key_spreads.csv", index=False, encoding="utf-8")
    v2_triggers.to_csv(output_dir / "v2_split_trigger_eval.csv", index=False, encoding="utf-8")
    audit.daily.to_csv(output_dir / "bear_518880_signal_daily.csv", index=False, encoding="utf-8")
    reason_summary.to_csv(output_dir / "bear_518880_filter_reason_summary.csv", index=False, encoding="utf-8")
    episodes.to_csv(output_dir / "bear_518880_opportunity_episodes.csv", index=False, encoding="utf-8")
    episode_summary.to_csv(output_dir / "bear_518880_episode_summary.csv", index=False, encoding="utf-8")
    trigger_518880.to_csv(output_dir / "bear_518880_trigger_eval.csv", index=False, encoding="utf-8")
    with (output_dir / "v2b_alignment_check.json").open("w", encoding="utf-8") as f:
        json.dump(v2_alignment, f, ensure_ascii=False, indent=2)
    with (output_dir / "v5_alignment_check.json").open("w", encoding="utf-8") as f:
        json.dump(v5_alignment, f, ensure_ascii=False, indent=2)
    with (output_dir / "v5_audit_replay_alignment_check.json").open("w", encoding="utf-8") as f:
        json.dump(audit_alignment, f, ensure_ascii=False, indent=2)
    with (output_dir / "bear_518880_reconciliation_check.json").open("w", encoding="utf-8") as f:
        json.dump(reconciliation, f, ensure_ascii=False, indent=2)

    write_v2_memo(output_dir, v2_summary, v2_spreads, v2_triggers, v2_alignment)
    write_518880_memo(output_dir, reason_summary, episode_summary, trigger_518880, reconciliation)

    print("=== V2 split summary ===")
    print(v2_summary[["variant", "annual_ret", "MDD", "sharpe", "calmar", "n_total_trades", "daily_stop_exit_count", "min_hold_skip_count"]].to_string(index=False))
    print("\n=== V2 triggers ===")
    print(v2_triggers[["trigger", "passed", "observed"]].to_string(index=False))
    print("\n=== 518880 episode summary ===")
    print(episode_summary.to_string(index=False))
    print("\n=== 518880 triggers ===")
    print(trigger_518880[["trigger", "passed", "observed"]].to_string(index=False))


if __name__ == "__main__":
    main()
