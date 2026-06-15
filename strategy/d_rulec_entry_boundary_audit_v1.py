from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.paths import RESEARCH_OUTPUT_DIR, TDX_DAILY_DIR
from strategy.d_baseline_attribution_v1 import END_DATE_FROZEN, REFERENCE_TRADES_PATH, STRESS_WINDOWS
from strategy.etf_momentum_rotation import (
    ALL_ETFS,
    BEAR_ETFS,
    BULL_ETFS,
    COST_ONE_WAY,
    INITIAL_CAPITAL,
    MOMENTUM_WINDOW,
    START_DATE,
    build_market_mode,
    choose_target,
    load_price_panel,
)
from strategy.etf_momentum_rotation_compare import DAILY_STOP, MIN_HOLD_DAYS, VERSION_D, choose_bear_target
from strategy.etf_momentum_rule_c import (
    OVERHEAT_THRESHOLD,
    PendingAllocation,
    allocation_value,
    buy_allocation,
    can_sell_all,
    close_allocation,
    position_ratio,
    run_variant_c,
)


RESEARCH_NAME = "d_rulec_entry_boundary_audit_v1"
DEFAULT_OUTPUT_DIR = RESEARCH_OUTPUT_DIR / RESEARCH_NAME
RULEC_CHECK_ETFS = {"510300", "510500", "159915"}
STRESS_WINDOW_NAMES = [
    "2015_crash",
    "2018_full",
    "2021_d100_mdd",
    "2021_full",
    "2022_full",
    "2024_full",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Audit RuleC entry boundary density without changing production rules.")
    parser.add_argument("--price-dir", type=Path, default=TDX_DAILY_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--start-date", default=START_DATE)
    parser.add_argument("--end-date", default=END_DATE_FROZEN)
    parser.add_argument("--momentum-window", type=int, default=MOMENTUM_WINDOW)
    parser.add_argument("--cost-one-way", type=float, default=COST_ONE_WAY)
    parser.add_argument("--initial-capital", type=float, default=INITIAL_CAPITAL)
    return parser.parse_args()


def iso_date(value: pd.Timestamp) -> str:
    return pd.Timestamp(value).date().isoformat()


def pct_text(value: object) -> str:
    if value is None or pd.isna(value):
        return ""
    return f"{float(value) * 100:.2f}%"


def bool_int(value: bool) -> int:
    return int(bool(value))


def expand_stress_windows(calendar: pd.DatetimeIndex) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for name in STRESS_WINDOW_NAMES:
        raw_start, raw_end = STRESS_WINDOWS[name]
        start = pd.Timestamp(raw_start)
        end = pd.Timestamp(raw_end)
        start_idx = int(calendar.searchsorted(start, side="left"))
        end_idx = int(calendar.searchsorted(end, side="right")) - 1
        if start_idx >= len(calendar) or end_idx < 0 or start_idx > end_idx:
            raise ValueError(f"stress window has no trading dates: {name} {raw_start}~{raw_end}")
        expanded_start_idx = max(0, start_idx - 20)
        expanded_end_idx = min(len(calendar) - 1, end_idx + 20)
        rows.append(
            {
                "window": name,
                "raw_start": raw_start,
                "raw_end": raw_end,
                "trading_start": iso_date(calendar[start_idx]),
                "trading_end": iso_date(calendar[end_idx]),
                "expanded_start": iso_date(calendar[expanded_start_idx]),
                "expanded_end": iso_date(calendar[expanded_end_idx]),
                "pre_extension_trading_days": int(start_idx - expanded_start_idx),
                "post_extension_trading_days": int(expanded_end_idx - end_idx),
            }
        )
    return pd.DataFrame(rows)


def tag_stress_windows(signal_date: pd.Timestamp, stress_windows: pd.DataFrame) -> list[str]:
    tags: list[str] = []
    date = pd.Timestamp(signal_date)
    for _, row in stress_windows.iterrows():
        if pd.Timestamp(row["expanded_start"]) <= date <= pd.Timestamp(row["expanded_end"]):
            tags.append(str(row["window"]))
    return tags


def event_row(
    *,
    event_id: str,
    pending: PendingAllocation,
    entry_date: pd.Timestamp,
    stress_windows: pd.DataFrame,
) -> dict[str, object]:
    distance = pending.overheat_distance
    if distance is None or pd.isna(distance):
        in_20_30 = in_23_27 = in_24_26 = False
        flip_vs_24 = flip_vs_26 = False
    else:
        d = float(distance)
        actual_ratio = 0.5 if d > OVERHEAT_THRESHOLD else 1.0
        ratio_24 = 0.5 if d > 0.24 else 1.0
        ratio_26 = 0.5 if d > 0.26 else 1.0
        in_20_30 = 0.20 <= d <= 0.30
        in_23_27 = 0.23 <= d <= 0.27
        in_24_26 = 0.24 <= d <= 0.26
        flip_vs_24 = ratio_24 != actual_ratio
        flip_vs_26 = ratio_26 != actual_ratio

    tags = tag_stress_windows(pending.signal_date, stress_windows)
    return {
        "event_id": event_id,
        "signal_date": iso_date(pending.signal_date),
        "entry_date": iso_date(entry_date),
        "target_code": pending.target_code,
        "target_ratio": float(pending.target_ratio),
        "distance_to_own_ma200": np.nan if distance is None else float(distance),
        "exit_reason": pending.exit_reason,
        "in_20_30": bool_int(in_20_30),
        "in_23_27": bool_int(in_23_27),
        "in_24_26": bool_int(in_24_26),
        "flip_vs_24": bool_int(flip_vs_24),
        "flip_vs_26": bool_int(flip_vs_26),
        "stress_window_tags": "|".join(tags),
        "stress_expanded_hit": bool_int(bool(tags)),
    }


def trace_rulec_entry_events(
    open_panel: pd.DataFrame,
    close_panel: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    momentum_window: int,
    cost_one_way: float,
    initial_capital: float,
    stress_windows: pd.DataFrame,
) -> dict[str, pd.DataFrame]:
    close = close_panel.copy()
    open_ = open_panel.copy()
    trend_ma = close["510300"].rolling(VERSION_D.ma_window).mean()
    market_mode = build_market_mode(close, trend_ma, VERSION_D.buffer)
    momentum = close.pct_change(momentum_window)
    ma200 = close[list(BULL_ETFS)].rolling(200).mean()
    backtest_dates = [date for date in close.index if start <= date <= end]
    all_index = {date: idx for idx, date in enumerate(close.index)}

    cash = float(initial_capital)
    open_trade = None
    pending: PendingAllocation | None = None
    last_mode: str | None = None
    event_seq = 0

    event_rows: list[dict[str, object]] = []
    same_target_rows: list[dict[str, object]] = []
    min_hold_rows: list[dict[str, object]] = []

    for date in backtest_dates:
        idx = all_index[date]

        if pending is not None and (open_trade is None or pending.target_code != open_trade.primary_code):
            if can_sell_all(open_trade, idx):
                executed_reason = pending.exit_reason
                if open_trade is not None:
                    _trade_row, cash, _rows = close_allocation(
                        open_trade,
                        exit_date=date,
                        exit_idx=idx,
                        open_prices=open_.loc[date],
                        cost_rate=cost_one_way,
                        exit_reason=executed_reason,
                    )
                    open_trade = None
                open_trade, cash, _rows = buy_allocation(
                    date=date,
                    idx=idx,
                    pending=pending,
                    cash=cash,
                    open_prices=open_.loc[date],
                    cost_rate=cost_one_way,
                )
                if pending.target_code in RULEC_CHECK_ETFS:
                    event_seq += 1
                    event_rows.append(
                        event_row(
                            event_id=f"E{event_seq:04d}",
                            pending=pending,
                            entry_date=date,
                            stress_windows=stress_windows,
                        )
                    )
                pending = None

        # Keep valuation side effects aligned with production state progression.
        _ = allocation_value(open_trade, cash, close.loc[date])

        mode = market_mode.loc[date]
        mode_changed = mode in {"bull", "bear"} and last_mode in {"bull", "bear"} and mode != last_mode
        triggered_stop = False

        if open_trade is not None:
            prev_idx = idx - 1
            if prev_idx >= 0:
                prev_date = close.index[prev_idx]
                primary_ret = float(close.loc[date, open_trade.primary_code] / close.loc[prev_date, open_trade.primary_code] - 1.0)
                if primary_ret <= DAILY_STOP:
                    if idx != open_trade.entry_idx:
                        bear_target = choose_bear_target(date, momentum)
                        if bear_target is not None:
                            pending = PendingAllocation(date, bear_target, "bear", "daily_stop", 1.0, None)
                            triggered_stop = True

        if not triggered_stop:
            target, target_mode = choose_target(date, market_mode, momentum)
            if target is not None and target_mode is not None:
                current_code = open_trade.primary_code if open_trade is not None else None
                if target == current_code:
                    if target in RULEC_CHECK_ETFS:
                        ratio, distance = position_ratio(target, date, close, ma200, RULEC_CHECK_ETFS)
                        same_target_rows.append(
                            {
                                "signal_date": iso_date(date),
                                "target_code": target,
                                "current_code": current_code,
                                "active_entry_date": iso_date(open_trade.entry_date) if open_trade is not None else "",
                                "active_target_ratio": float(open_trade.target_ratio) if open_trade is not None else np.nan,
                                "active_entry_distance_to_own_ma200": float(open_trade.overheat_distance)
                                if open_trade is not None and open_trade.overheat_distance is not None
                                else np.nan,
                                "current_distance_to_own_ma200": np.nan if distance is None else float(distance),
                                "would_reentry_target_ratio": float(ratio),
                                "would_change_ratio_if_reentry": bool_int(open_trade is not None and float(open_trade.target_ratio) != float(ratio)),
                            }
                        )
                    pending = None
                else:
                    within_min_hold = (
                        open_trade is not None
                        and idx - open_trade.entry_idx < MIN_HOLD_DAYS
                        and not mode_changed
                    )
                    if within_min_hold:
                        ratio, distance = position_ratio(target, date, close, ma200, RULEC_CHECK_ETFS)
                        min_hold_rows.append(
                            {
                                "signal_date": iso_date(date),
                                "current_code": current_code,
                                "wanted_target_code": target,
                                "wanted_target_mode": target_mode,
                                "active_entry_date": iso_date(open_trade.entry_date) if open_trade is not None else "",
                                "hold_days": int(idx - open_trade.entry_idx) if open_trade is not None else 0,
                                "exit_reason": "trend_change" if mode_changed else "momentum",
                                "wanted_target_ratio_if_allowed": float(ratio),
                                "wanted_distance_to_own_ma200": np.nan if distance is None else float(distance),
                                "bear_pool_excluded_from_rulec": bool_int(target in BEAR_ETFS),
                            }
                        )
                    else:
                        ratio, distance = position_ratio(target, date, close, ma200, RULEC_CHECK_ETFS)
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

    current_rows = current_holding_rulec_freshness(open_trade, close, ma200, pd.Timestamp(backtest_dates[-1]))
    daily_boundary = daily_rulec_boundary_days(close, ma200, market_mode, momentum, start, end)

    return {
        "event_table": pd.DataFrame(event_rows),
        "same_target_confirmation_days": pd.DataFrame(same_target_rows),
        "min_hold_blocked_wanted_entries": pd.DataFrame(min_hold_rows),
        "daily_rulec_boundary_days": daily_boundary,
        "current_holding_rulec_freshness": pd.DataFrame(current_rows),
    }


def daily_rulec_boundary_days(
    close: pd.DataFrame,
    ma200: pd.DataFrame,
    market_mode: pd.Series,
    momentum: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    dates = [date for date in close.index if start <= date <= end]
    for date in dates:
        selected_target, selected_mode = choose_target(date, market_mode, momentum)
        for code in sorted(RULEC_CHECK_ETFS):
            ma = float(ma200.loc[date, code])
            price = float(close.loc[date, code])
            if not np.isfinite(ma) or ma <= 0 or not np.isfinite(price):
                continue
            distance = price / ma - 1.0
            if 0.23 <= distance <= 0.27:
                rows.append(
                    {
                        "signal_date": iso_date(date),
                        "code": code,
                        "close": price,
                        "ma200": ma,
                        "distance_to_own_ma200": float(distance),
                        "market_mode": market_mode.loc[date],
                        "selected_target": selected_target or "",
                        "selected_mode": selected_mode or "",
                        "is_selected_target": bool_int(selected_target == code),
                        "would_rulec_trigger": bool_int(distance > OVERHEAT_THRESHOLD),
                    }
                )
    return pd.DataFrame(rows)


def current_holding_rulec_freshness(open_trade: object, close: pd.DataFrame, ma200: pd.DataFrame, as_of_date: pd.Timestamp) -> list[dict[str, object]]:
    if open_trade is None:
        return [
            {
                "as_of_date": iso_date(as_of_date),
                "scope": "simulated_frozen_baseline_holding",
                "current_holding": "CASH",
                "note": "No active simulated holding at audit end date.",
            }
        ]
    code = str(open_trade.primary_code)
    row: dict[str, object] = {
        "as_of_date": iso_date(as_of_date),
        "scope": "simulated_frozen_baseline_holding",
        "current_holding": code,
        "current_holding_name": ALL_ETFS.get(code, code),
        "entry_date": iso_date(open_trade.entry_date),
        "entry_target_ratio": float(open_trade.target_ratio),
        "entry_distance_to_own_ma200": np.nan if open_trade.overheat_distance is None else float(open_trade.overheat_distance),
    }
    if code in RULEC_CHECK_ETFS:
        ma = float(ma200.loc[as_of_date, code])
        price = float(close.loc[as_of_date, code])
        current_distance = price / ma - 1.0 if np.isfinite(ma) and ma > 0 and np.isfinite(price) else np.nan
        current_reentry_ratio = 0.5 if np.isfinite(current_distance) and current_distance > OVERHEAT_THRESHOLD else 1.0
        row.update(
            {
                "as_of_close": price,
                "as_of_ma200": ma,
                "current_distance_to_own_ma200": float(current_distance) if np.isfinite(current_distance) else np.nan,
                "would_reentry_target_ratio": float(current_reentry_ratio),
                "would_change_ratio_if_reentry": bool_int(float(open_trade.target_ratio) != float(current_reentry_ratio)),
                "note": "Observation only; entry-only RuleC does not rebalance an existing same-target holding.",
            }
        )
    else:
        row.update(
            {
                "as_of_close": np.nan,
                "as_of_ma200": np.nan,
                "current_distance_to_own_ma200": np.nan,
                "would_reentry_target_ratio": np.nan,
                "would_change_ratio_if_reentry": 0,
                "note": "Bear-pool holding is excluded because RuleC is a bull-stock ETF overheat rule.",
            }
        )
    return [row]


def load_reference_trades() -> pd.DataFrame:
    if not REFERENCE_TRADES_PATH.exists():
        return pd.DataFrame()
    return pd.read_csv(REFERENCE_TRADES_PATH)


def price_adjustment_status(price_dir: Path) -> dict[str, object]:
    path = price_dir / "tdx_price_adjustments.csv"
    result: dict[str, object] = {
        "adjustment_file": str(path),
        "adjustment_file_exists": path.exists(),
        "code_510500_status": "",
        "code_510500_back_adjust_factor": np.nan,
    }
    if not path.exists():
        return result
    data = pd.read_csv(path)
    rows = data[data["code"].astype(str) == "510500"] if "code" in data.columns else pd.DataFrame()
    if rows.empty:
        return result
    row = rows.iloc[-1]
    result["code_510500_status"] = str(row.get("status", ""))
    result["code_510500_back_adjust_factor"] = float(row.get("back_adjust_factor", np.nan))
    result["code_510500_resume_date"] = str(row.get("resume_date", ""))
    return result


def rulec_alignment_exceptions(event_table: pd.DataFrame) -> pd.DataFrame:
    if event_table.empty:
        return event_table.copy()
    data = event_table.copy()
    distance = pd.to_numeric(data["distance_to_own_ma200"], errors="coerce")
    expected = np.where(distance > OVERHEAT_THRESHOLD, 0.5, 1.0)
    actual = pd.to_numeric(data["target_ratio"], errors="coerce")
    return data[np.abs(actual - expected) > 1e-12].copy()


def reference_trade_mismatch_count(generated_trades: pd.DataFrame, reference_trades: pd.DataFrame) -> int | None:
    if reference_trades.empty:
        return None
    compare_cols = ["entry_date", "exit_date", "code", "exit_reason", "target_ratio", "overheat_distance"]
    missing = [col for col in compare_cols if col not in generated_trades.columns or col not in reference_trades.columns]
    if missing:
        raise ValueError(f"cannot compare reference trades; missing columns: {missing}")
    if len(generated_trades) != len(reference_trades):
        return max(len(generated_trades), len(reference_trades))
    left = generated_trades[compare_cols].reset_index(drop=True).copy()
    right = reference_trades[compare_cols].reset_index(drop=True).copy()
    mismatches = 0
    for idx in range(len(left)):
        row_mismatch = False
        for col in compare_cols:
            if col in {"target_ratio", "overheat_distance"}:
                a = pd.to_numeric(pd.Series([left.loc[idx, col]]), errors="coerce").iloc[0]
                b = pd.to_numeric(pd.Series([right.loc[idx, col]]), errors="coerce").iloc[0]
                if pd.isna(a) and pd.isna(b):
                    continue
                if pd.isna(a) != pd.isna(b) or abs(float(a) - float(b)) > 1e-10:
                    row_mismatch = True
                    break
            elif str(left.loc[idx, col]) != str(right.loc[idx, col]):
                row_mismatch = True
                break
        if row_mismatch:
            mismatches += 1
    return mismatches


def build_summary(
    event_table: pd.DataFrame,
    diagnostics: dict[str, pd.DataFrame],
    generated_trades: pd.DataFrame,
    reference_trades: pd.DataFrame,
    alignment_exceptions: pd.DataFrame,
    adjustment_status: dict[str, object],
) -> pd.DataFrame:
    boundary_count = int(event_table["in_23_27"].sum()) if not event_table.empty else 0
    stress_count = int(event_table.loc[event_table["stress_expanded_hit"] == 1, "event_id"].nunique()) if not event_table.empty else 0
    flip_24 = int(event_table["flip_vs_24"].sum()) if not event_table.empty else 0
    flip_26 = int(event_table["flip_vs_26"].sum()) if not event_table.empty else 0
    flip_total = flip_24 + flip_26
    go = boundary_count >= 8 and stress_count >= 3 and flip_total >= 5
    generated_count = int(len(generated_trades))
    reference_count = int(len(reference_trades)) if not reference_trades.empty else 0
    trade_count_match = bool(reference_count == 0 or reference_count == generated_count)
    reference_mismatches = reference_trade_mismatch_count(generated_trades, reference_trades)
    bull_trade_count = int(generated_trades[generated_trades["code"].isin(RULEC_CHECK_ETFS)].shape[0]) if not generated_trades.empty else 0
    event_count_matches_bull_trades = bull_trade_count == int(len(event_table))

    rows = [
        {
            "metric": "rulec_entry_event_count",
            "value": int(len(event_table)),
            "threshold": "",
            "pass": "",
            "note": "Actual executed bull ETF entry events where RuleC denominator applies.",
        },
        {
            "metric": "boundary_23_27_entry_count",
            "value": boundary_count,
            "threshold": ">=8",
            "pass": bool_int(boundary_count >= 8),
            "note": "Primary RuleC boundary-density gate.",
        },
        {
            "metric": "stress_expanded_unique_entry_count",
            "value": stress_count,
            "threshold": ">=3",
            "pass": bool_int(stress_count >= 3),
            "note": "Unique entry events in fixed stress windows expanded by 20 trading days.",
        },
        {
            "metric": "flip_vs_24_count",
            "value": flip_24,
            "threshold": "",
            "pass": "",
            "note": "Events that would flip versus a fixed 24% diagnostic threshold.",
        },
        {
            "metric": "flip_vs_26_count",
            "value": flip_26,
            "threshold": "",
            "pass": "",
            "note": "Events that would flip versus a fixed 26% diagnostic threshold.",
        },
        {
            "metric": "flip_vs_24_plus_26_count",
            "value": flip_total,
            "threshold": ">=5",
            "pass": bool_int(flip_total >= 5),
            "note": "Plan uses combined sensitivity count, not per-side count.",
        },
        {
            "metric": "decision_continue_prereg",
            "value": "go" if go else "no-go/observe",
            "threshold": "all three gates pass",
            "pass": bool_int(go),
            "note": "Gate for RuleC hysteresis or entry-state memory preregistration.",
        },
        {
            "metric": "rulec_alignment_exception_count",
            "value": int(len(alignment_exceptions)),
            "threshold": "0",
            "pass": bool_int(len(alignment_exceptions) == 0),
            "note": "distance > 25% must align with target_ratio 0.5.",
        },
        {
            "metric": "same_target_confirmation_day_count",
            "value": int(len(diagnostics["same_target_confirmation_days"])),
            "threshold": "observation only",
            "pass": "",
            "note": "Same-target days are excluded from go/no-go because RuleC is entry-only.",
        },
        {
            "metric": "min_hold_blocked_wanted_entry_count",
            "value": int(len(diagnostics["min_hold_blocked_wanted_entries"])),
            "threshold": "observation only",
            "pass": "",
            "note": "Blocked events are excluded from RuleC denominator.",
        },
        {
            "metric": "daily_rulec_23_27_boundary_day_count",
            "value": int(len(diagnostics["daily_rulec_boundary_days"])),
            "threshold": "observation only",
            "pass": "",
            "note": "Daily ETF boundary rows, not actual entry events.",
        },
        {
            "metric": "generated_trade_count",
            "value": generated_count,
            "threshold": "",
            "pass": "",
            "note": "RuleC_clean trades generated by production run_variant_c logic.",
        },
        {
            "metric": "generated_bull_trade_count",
            "value": bull_trade_count,
            "threshold": "= rulec_entry_event_count",
            "pass": bool_int(event_count_matches_bull_trades),
            "note": "Bull ETF trade rows should be explained by RuleC entry events.",
        },
        {
            "metric": "reference_trade_count",
            "value": reference_count if reference_count else "",
            "threshold": "",
            "pass": bool_int(trade_count_match),
            "note": "Frozen reference trade count if artifact exists.",
        },
        {
            "metric": "reference_trade_row_mismatch_count",
            "value": "" if reference_mismatches is None else int(reference_mismatches),
            "threshold": "0 if reference exists",
            "pass": "" if reference_mismatches is None else bool_int(reference_mismatches == 0),
            "note": "Row-level comparison on entry/exit dates, code, reason, target ratio, and RuleC distance.",
        },
        {
            "metric": "price_adjustment_510500_status",
            "value": adjustment_status.get("code_510500_status", ""),
            "threshold": "applied",
            "pass": bool_int(adjustment_status.get("code_510500_status") == "applied"),
            "note": "Formal TDX parquet adjustment audit status.",
        },
    ]
    return pd.DataFrame(rows)


def write_decision_memo(output_dir: Path, summary: pd.DataFrame, stress_windows: pd.DataFrame) -> None:
    indexed = summary.set_index("metric")
    decision = str(indexed.loc["decision_continue_prereg", "value"])
    lines = [
        "# RuleC Entry Boundary Audit Decision Memo",
        "",
        f"Research name: `{RESEARCH_NAME}`",
        f"Decision: **{decision}**",
        "",
        "This is an independent diagnostic. It does not change production RuleC, shadow state, ETF pools, MA200, the 20-day momentum window, stop rules, min-hold, or T+1 execution.",
        "",
        "## Gate Results",
        "",
        "| Gate | Value | Threshold | Pass |",
        "|---|---:|---:|---:|",
    ]
    for metric in [
        "boundary_23_27_entry_count",
        "stress_expanded_unique_entry_count",
        "flip_vs_24_plus_26_count",
    ]:
        row = indexed.loc[metric]
        lines.append(f"| `{metric}` | {row['value']} | {row['threshold']} | {row['pass']} |")
    lines.extend(
        [
            "",
            "## Scope Notes",
            "",
            "- Main denominator: actual executed bull ETF entry events where `target != current_code`, min-hold did not block, and target is one of `510300/510500/159915`.",
            "- `518880/511010` are excluded because RuleC is a bull-stock ETF overheat sizing rule; bear-pool selection is outside the RuleC denominator.",
            "- Same-target confirmation days and min-hold blocked wanted entries are emitted as observations only.",
            "- Stress tags use signal dates because RuleC distance is computed on the signal close; entry dates are retained in the event table for T+1 audit.",
            "",
            "## Fixed Stress Windows",
            "",
            "| Window | Raw Start | Raw End | Expanded Start | Expanded End |",
            "|---|---:|---:|---:|---:|",
        ]
    )
    for _, row in stress_windows.iterrows():
        lines.append(
            f"| `{row['window']}` | {row['raw_start']} | {row['raw_end']} | {row['expanded_start']} | {row['expanded_end']} |"
        )
    lines.append("")
    (output_dir / "decision_memo.md").write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    args = parse_args()
    output_dir: Path = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    start = pd.Timestamp(args.start_date)
    end = pd.Timestamp(args.end_date)

    open_panel, close_panel = load_price_panel(args.price_dir, start, end)
    stress_windows = expand_stress_windows(pd.DatetimeIndex(close_panel.index))

    nav, generated_trades, annual, run_summary, _overheat, _legs = run_variant_c(
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=end,
        momentum_window=args.momentum_window,
        cost_one_way=args.cost_one_way,
        initial_capital=args.initial_capital,
        overheat_check_etfs=RULEC_CHECK_ETFS,
    )
    diagnostics = trace_rulec_entry_events(
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=end,
        momentum_window=args.momentum_window,
        cost_one_way=args.cost_one_way,
        initial_capital=args.initial_capital,
        stress_windows=stress_windows,
    )
    event_table = diagnostics["event_table"]
    alignment_exceptions = rulec_alignment_exceptions(event_table)
    reference_trades = load_reference_trades()
    adjustment_status = price_adjustment_status(args.price_dir)
    summary = build_summary(
        event_table=event_table,
        diagnostics=diagnostics,
        generated_trades=generated_trades,
        reference_trades=reference_trades,
        alignment_exceptions=alignment_exceptions,
        adjustment_status=adjustment_status,
    )

    event_table.to_csv(output_dir / "event_table.csv", index=False, encoding="utf-8")
    summary.to_csv(output_dir / "summary.csv", index=False, encoding="utf-8")
    stress_windows.to_csv(output_dir / "stress_windows_expanded.csv", index=False, encoding="utf-8")
    alignment_exceptions.to_csv(output_dir / "rulec_alignment_exceptions.csv", index=False, encoding="utf-8")
    for name, frame in diagnostics.items():
        frame.to_csv(output_dir / f"{name}.csv", index=False, encoding="utf-8")
    generated_trades.to_csv(output_dir / "generated_rulec_clean_trades.csv", index=False, encoding="utf-8")
    annual.to_csv(output_dir / "generated_rulec_clean_annual_returns.csv", index=False, encoding="utf-8")
    nav.to_csv(output_dir / "generated_rulec_clean_nav.csv", index=False, encoding="utf-8")
    with (output_dir / "audit_metadata.json").open("w", encoding="utf-8") as f:
        json.dump(
            {
                "research_name": RESEARCH_NAME,
                "start_date": iso_date(start),
                "end_date": iso_date(end),
                "baseline": "D100 RuleC_clean @ 2026-06-09",
                "rulec_check_etfs": sorted(RULEC_CHECK_ETFS),
                "excluded_bear_pool": sorted(BEAR_ETFS),
                "overheat_threshold": OVERHEAT_THRESHOLD,
                "momentum_window": args.momentum_window,
                "price_adjustment_status": adjustment_status,
                "production_rules_changed": False,
                "shadow_outputs_changed": False,
                "run_summary": run_summary,
            },
            f,
            ensure_ascii=False,
            indent=2,
        )
    write_decision_memo(output_dir, summary, stress_windows)

    print("\n=== RuleC Entry Boundary Audit ===")
    print(summary.to_string(index=False))
    print(f"\nOutputs: {output_dir}")


if __name__ == "__main__":
    main()
