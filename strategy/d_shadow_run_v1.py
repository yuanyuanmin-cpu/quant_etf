from __future__ import annotations

import argparse
import csv
import hashlib
import json
import subprocess
import sys
from dataclasses import dataclass
from datetime import date as dt_date
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.paths import RESEARCH_OUTPUT_DIR, TDX_DAILY_DIR
from strategy.etf_momentum_rotation import (
    ALL_ETFS,
    BEAR_ETFS,
    BENCHMARK_CODE,
    BULL_ETFS,
    COST_ONE_WAY,
    INITIAL_CAPITAL,
    MOMENTUM_WINDOW,
    START_DATE,
    build_market_mode,
    check_t1_constraint,
    choose_target,
    load_price,
    load_price_panel,
    performance_summary,
    resolve_price_file,
)
from strategy.etf_momentum_rotation_compare import DAILY_STOP, MIN_HOLD_DAYS, VERSION_D, choose_bear_target
from strategy.etf_momentum_rule_c import (
    DEFENSIVE_CODE,
    OVERHEAT_THRESHOLD,
    PendingAllocation,
    allocation_name,
    allocation_value,
    allocation_weights,
    buy_allocation,
    can_sell_all,
    close_allocation,
    end_allocation,
    position_ratio,
    run_variant_c,
)


STRATEGY_ID = "D100_RULEC_CLEAN_SHADOW_V1"
BASELINE_ID = "D100 RuleC_clean @ 2026-06-09 / T1-corrected-v1"
FROZEN_END_DATE = "2026-06-09"
OVERHEAT_CHECK_ETFS_CLEAN = {"510300", "510500", "159915"}
DEFAULT_OUTPUT_DIR = RESEARCH_OUTPUT_DIR / "d_shadow_run_v1"
REFERENCE_ROOT = RESEARCH_OUTPUT_DIR / "d100_rulec_clean_baseline_20260609_t1_corrected_v1"
REFERENCE_NAV_PATH = REFERENCE_ROOT / "d100_rulec_clean_reference_nav_20260609.csv"
REFERENCE_TRADES_PATH = REFERENCE_ROOT / "d100_rulec_clean_reference_trades_20260609.csv"
DATA_SOURCE_LABEL = "tdx_processed_parquet"
TRADE_CALENDAR_PATH = PROJECT_ROOT / "config" / "a_share_trade_calendar.csv"
RULEC_BOUNDARY_LOW = 0.23
RULEC_BOUNDARY_HIGH = 0.27
PRODUCTION_REQUIRED_CONSECUTIVE_PASS_DAYS = 3
GENESIS_HASH = "genesis"
WEIGHT_TOLERANCE = 0.01
APPROVAL_VALID_DAYS = 7
CHANGE_LOG_MAX_ENTRIES = 5
PENDING_DEFER_ALERT_THRESHOLD = 2
SLIPPAGE_ALERT_THRESHOLD_BPS = 5.0
OPERATOR_STATE_FILE = "operator_state.json"
OPERATOR_STATE_HISTORY_FILE = "operator_state_history.jsonl"
MAX_NEXT_TRADING_DATE_LOOKAHEAD_DAYS = 30
VALID_ASOF_TYPES = {"market_close", "post_execution", "pre_open"}
VALID_PENDING_STATUSES = {"open", "executed", "not_executed", "deferred", "cancelled"}
VALID_PENDING_RESOLUTIONS = {None, "executed", "override_hold", "defer_to_next_day", "manual_decision"}

FILTER_REASONS_518880 = {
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


@dataclass
class ShadowReplay:
    nav: pd.DataFrame
    trades: pd.DataFrame
    daily: pd.DataFrame
    summary: dict[str, Any]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate D100 RuleC_clean shadow-run audit logs.")
    parser.add_argument("--price-dir", type=Path, default=TDX_DAILY_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--state-json", "--input-state", dest="state_json", type=Path, default=None)
    parser.add_argument("--bootstrap-from-reference", action="store_true")
    parser.add_argument("--accept-state", default=None, help="Promote suggested_operator_state_YYYY-MM-DD.json to operator_state.json.")
    parser.add_argument("--init-state", default=None, help="Promote a genesis suggested state as the first operator_state.json.")
    parser.add_argument(
        "--record-execution-state",
        default=None,
        help="Record an executed pre-open plan as operator_state.json for YYYY-MM-DD.",
    )
    parser.add_argument("--run-date", default=dt_date.today().isoformat())
    parser.add_argument("--market-data-date", default=None)
    parser.add_argument("--replay-days", type=int, default=20)
    return parser.parse_args()


def finite_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(result):
        return None
    return result


def date_text(value: Any) -> str | None:
    if value is None or pd.isna(value):
        return None
    return pd.Timestamp(value).date().isoformat()


def json_ready(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): json_ready(val) for key, val in value.items()}
    if isinstance(value, list):
        return [json_ready(item) for item in value]
    if isinstance(value, tuple):
        return [json_ready(item) for item in value]
    if isinstance(value, (pd.Timestamp, np.datetime64)):
        return pd.Timestamp(value).date().isoformat()
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return finite_float(value)
    if isinstance(value, float):
        return finite_float(value)
    if pd.isna(value) if not isinstance(value, (str, bytes, bool)) else False:
        return None
    return value


def now_china_iso() -> str:
    return pd.Timestamp.now(tz="Asia/Shanghai").isoformat()


def parse_iso_date(value: Any) -> dt_date | None:
    if value in (None, ""):
        return None
    try:
        return pd.Timestamp(value).date()
    except Exception:
        return None


def normalize_date(value: str | pd.Timestamp | dt_date) -> dt_date:
    if isinstance(value, pd.Timestamp):
        return value.date()
    if isinstance(value, dt_date):
        return value
    return pd.Timestamp(value).date()


def load_a_share_trade_calendar(path: Path = TRADE_CALENDAR_PATH) -> list[dt_date]:
    if not path.exists():
        raise FileNotFoundError(f"A-share trade calendar not found: {path}")
    data = pd.read_csv(path)
    if "trade_date" not in data.columns:
        raise ValueError(f"A-share trade calendar must contain trade_date column: {path}")
    dates = sorted({pd.Timestamp(item).date() for item in data["trade_date"].dropna()})
    if not dates:
        raise ValueError(f"A-share trade calendar is empty: {path}")
    return dates


def next_trade_date_from_calendar(
    value: str | pd.Timestamp | dt_date,
    calendar_dates: list[dt_date],
    source_label: str,
    max_lookahead_days: int = MAX_NEXT_TRADING_DATE_LOOKAHEAD_DAYS,
) -> str | None:
    current = normalize_date(value)
    deadline = current + timedelta(days=max_lookahead_days)
    for candidate in calendar_dates:
        if current < candidate <= deadline:
            return candidate.isoformat()
    if calendar_dates and calendar_dates[-1] <= current:
        return None
    if calendar_dates and calendar_dates[-1] > deadline:
        return None
    raise ValueError(
        f"{source_label} calendar does not cover the next {max_lookahead_days} days after {current.isoformat()}"
    )


def next_business_date(
    value: str | pd.Timestamp | dt_date,
    price_calendar: pd.DatetimeIndex | None = None,
    trade_calendar_path: Path = TRADE_CALENDAR_PATH,
) -> str:
    if price_calendar is not None and len(price_calendar) > 0:
        price_dates = sorted({pd.Timestamp(item).date() for item in price_calendar})
        next_from_prices = next_trade_date_from_calendar(value, price_dates, "ETF parquet", max_lookahead_days=MAX_NEXT_TRADING_DATE_LOOKAHEAD_DAYS)
        if next_from_prices is not None:
            return next_from_prices
    calendar_dates = load_a_share_trade_calendar(trade_calendar_path)
    next_from_calendar = next_trade_date_from_calendar(value, calendar_dates, "A-share trade")
    if next_from_calendar is None:
        current = normalize_date(value).isoformat()
        raise ValueError(
            f"A-share trade calendar has no trading date within {MAX_NEXT_TRADING_DATE_LOOKAHEAD_DAYS} days after {current}; "
            f"update {trade_calendar_path}"
        )
    return next_from_calendar


def strip_state_hash_fields(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(key): strip_state_hash_fields(val)
            for key, val in value.items()
            if str(key) != "state_hash"
        }
    if isinstance(value, list):
        return [strip_state_hash_fields(item) for item in value]
    return json_ready(value)


def canonical_json(value: Any) -> str:
    return json.dumps(
        strip_state_hash_fields(value),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def operator_state_hash(state: dict[str, Any]) -> str:
    digest = hashlib.sha256(canonical_json(state).encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def refresh_operator_state_hash(state: dict[str, Any]) -> dict[str, Any]:
    state = json_ready(state)
    computed = operator_state_hash(state)
    state["state_hash"] = computed
    for item in state.get("change_log", []) or []:
        if isinstance(item, dict):
            item["state_hash"] = computed
            item.setdefault("previous_state_hash", state.get("previous_state_hash"))
    return state


def weights_match(actual: dict[str, Any] | None, expected: dict[str, Any] | None, tolerance: float = WEIGHT_TOLERANCE) -> bool:
    actual = actual or {}
    expected = expected or {}
    keys = set(actual) | set(expected)
    for key in keys:
        if abs(float(actual.get(key, 0.0) or 0.0) - float(expected.get(key, 0.0) or 0.0)) > tolerance:
            return False
    return True


def normalize_pending_order(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict) or not value:
        return None
    signal_date = value.get("original_signal_date") or value.get("signal_date")
    status = value.get("status") or "open"
    resolution = value.get("resolution")
    return {
        "original_signal_date": signal_date,
        "planned_execution_date": value.get("planned_execution_date"),
        "target_code": value.get("target_code"),
        "target_weights": value.get("target_weights") or {},
        "status": status,
        "pending_deferred_count": int(value.get("pending_deferred_count") or 0),
        "not_executed_reason": value.get("not_executed_reason"),
        "resolution": resolution,
    }


def build_pending_order_after(daily_row: dict[str, Any], planned_execution_date: str) -> dict[str, Any] | None:
    pending = daily_row.get("pending_order_after")
    if not isinstance(pending, dict):
        return None
    return {
        "original_signal_date": pending.get("signal_date"),
        "planned_execution_date": planned_execution_date,
        "target_code": pending.get("target_code"),
        "target_weights": pending.get("target_weights") or {},
        "status": "open",
        "pending_deferred_count": 0,
        "not_executed_reason": None,
        "resolution": None,
    }


def read_json_file(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def read_operator_state_history(output_dir: Path) -> list[dict[str, Any]]:
    path = output_dir / OPERATOR_STATE_HISTORY_FILE
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def write_operator_state_history(output_dir: Path, event: dict[str, Any]) -> None:
    path = output_dir / OPERATOR_STATE_HISTORY_FILE
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(json_ready(event), ensure_ascii=False) + "\n")


def pending_to_dict(pending: PendingAllocation | None) -> dict[str, Any] | None:
    if pending is None:
        return None
    return {
        "signal_date": date_text(pending.signal_date),
        "target_code": pending.target_code,
        "target_name": ALL_ETFS.get(pending.target_code, pending.target_code),
        "bull_or_bear": pending.bull_or_bear,
        "exit_reason": pending.exit_reason,
        "target_ratio": float(pending.target_ratio),
        "overheat_distance": finite_float(pending.overheat_distance),
        "target_weights": allocation_weights(pending.target_code, pending.target_ratio),
    }


def choose_bear_target_with_flag(date: pd.Timestamp, momentum: pd.DataFrame) -> tuple[str | None, bool]:
    values = momentum.loc[date, list(BEAR_ETFS)].dropna()
    if values.empty:
        return None, False
    double_negative = bool((values < 0).all())
    if double_negative:
        return DEFENSIVE_CODE, True
    return str(values.idxmax()), False


def rank_pool(momentum: pd.DataFrame, date: pd.Timestamp, pool: dict[str, str]) -> list[dict[str, Any]]:
    values = momentum.loc[date, list(pool)].copy()
    rows = []
    for code, value in values.items():
        rows.append(
            {
                "code": str(code),
                "name": ALL_ETFS.get(str(code), str(code)),
                "mom20": finite_float(value),
            }
        )
    return sorted(rows, key=lambda row: (float("inf") if row["mom20"] is None else -float(row["mom20"]), row["code"]))


def current_weights(open_trade: Any | None) -> dict[str, float]:
    if open_trade is None:
        return {}
    return allocation_weights(open_trade.primary_code, open_trade.target_ratio)


def target_name(code: str | None) -> str | None:
    if code is None:
        return None
    return ALL_ETFS.get(code, code)


def shadow_dates(close: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> list[pd.Timestamp]:
    dates = [pd.Timestamp(item) for item in close.index if start <= item <= end]
    if not dates:
        raise ValueError("no shadow dates after applying start/end")
    if dates[-1] != end:
        raise ValueError(f"market_data_date is not in common ETF calendar: {end.date()}")
    return dates


def run_shadow_replay(
    open_panel: pd.DataFrame,
    close_panel: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    momentum_window: int,
    cost_one_way: float,
    initial_capital: float,
) -> ShadowReplay:
    close = close_panel.copy()
    open_ = open_panel.copy()
    trend_ma = close[BENCHMARK_CODE].rolling(VERSION_D.ma_window).mean()
    market_mode = build_market_mode(close, trend_ma, VERSION_D.buffer)
    momentum = close.pct_change(momentum_window)
    bull_ma200 = close[list(BULL_ETFS)].rolling(200).mean()
    dates = shadow_dates(close, start, end)
    all_index = {date: idx for idx, date in enumerate(close.index)}
    benchmark_base = float(close.loc[dates[0], BENCHMARK_CODE])

    cash = float(initial_capital)
    open_trade = None
    pending: PendingAllocation | None = None
    trade_rows: list[dict[str, Any]] = []
    leg_rows: list[dict[str, Any]] = []
    nav_rows: list[dict[str, Any]] = []
    daily_rows: list[dict[str, Any]] = []
    last_mode: str | None = None
    min_hold_skips = 0
    daily_stop_signal_events: list[pd.Timestamp] = []
    daily_stop_entry_day_exempt_events: list[pd.Timestamp] = []

    for current_date in dates:
        idx = all_index[current_date]
        pending_before = pending
        current_code_before_open = None if open_trade is None else open_trade.primary_code
        executed_target = None
        executed_reason = None
        execution_blocked_by_t1 = False

        if pending is not None and (open_trade is None or pending.target_code != open_trade.primary_code):
            if can_sell_all(open_trade, idx):
                executed_reason = pending.exit_reason
                if open_trade is not None:
                    trade_row, cash, rows = close_allocation(
                        open_trade,
                        exit_date=current_date,
                        exit_idx=idx,
                        open_prices=open_.loc[current_date],
                        cost_rate=cost_one_way,
                        exit_reason=executed_reason,
                    )
                    trade_rows.append(trade_row)
                    leg_rows.extend(rows)
                    open_trade = None
                open_trade, cash, rows = buy_allocation(
                    date=current_date,
                    idx=idx,
                    pending=pending,
                    cash=cash,
                    open_prices=open_.loc[current_date],
                    cost_rate=cost_one_way,
                )
                leg_rows.extend(rows)
                executed_target = pending.target_code
                pending = None
            else:
                execution_blocked_by_t1 = True

        current_code_after_open = None if open_trade is None else open_trade.primary_code
        current_entry_date = None if open_trade is None else date_text(open_trade.entry_date)
        current_hold_days = None if open_trade is None else int(idx - open_trade.entry_idx)
        portfolio_value = allocation_value(open_trade, cash, close.loc[current_date])
        hold_etf = "CASH" if open_trade is None else allocation_name(open_trade)
        nav_rows.append(
            {
                "date": current_date.date().isoformat(),
                "nav": float(portfolio_value / initial_capital),
                "benchmark_nav": float(close.loc[current_date, BENCHMARK_CODE] / benchmark_base),
                "hold_etf": hold_etf,
            }
        )

        mode = market_mode.loc[current_date]
        mode_changed = mode in {"bull", "bear"} and last_mode in {"bull", "bear"} and mode != last_mode
        raw_bear_target = None
        raw_bear_double_negative = False
        raw_518880_signal = False
        bear_values = momentum.loc[current_date, list(BEAR_ETFS)].dropna()
        data_ready = mode in {"bull", "bear"} and not bear_values.empty
        if mode == "bear":
            raw_bear_target, raw_bear_double_negative = choose_bear_target_with_flag(current_date, momentum)
            raw_518880_signal = bool(raw_bear_target == "518880" and not raw_bear_double_negative)

        normal_target, normal_target_mode = choose_target(current_date, market_mode, momentum)
        normal_ratio = 1.0
        normal_distance = None
        if normal_target is not None:
            normal_ratio, normal_distance = position_ratio(
                normal_target,
                current_date,
                close,
                bull_ma200,
                OVERHEAT_CHECK_ETFS_CLEAN,
            )
        rulec_boundary_alert = bool(
            normal_target in BULL_ETFS
            and normal_distance is not None
            and RULEC_BOUNDARY_LOW <= float(normal_distance) <= RULEC_BOUNDARY_HIGH
        )

        triggered_stop = False
        stop_entry_day_exempt = False
        stop_target = None
        primary_ret = None
        min_hold_blocked = False
        min_hold_detail = None

        if open_trade is not None:
            prev_idx = idx - 1
            if prev_idx >= 0:
                prev_date = close.index[prev_idx]
                primary_ret = float(close.loc[current_date, open_trade.primary_code] / close.loc[prev_date, open_trade.primary_code] - 1.0)
                if primary_ret <= DAILY_STOP:
                    if idx == open_trade.entry_idx:
                        daily_stop_entry_day_exempt_events.append(current_date)
                        stop_entry_day_exempt = True
                    else:
                        bear_target = choose_bear_target(current_date, momentum)
                        if bear_target is not None:
                            daily_stop_signal_events.append(current_date)
                            pending = PendingAllocation(current_date, bear_target, "bear", "daily_stop", 1.0, None)
                            stop_target = bear_target
                            triggered_stop = True

        if not triggered_stop:
            target = normal_target
            target_mode = normal_target_mode
            if target is not None and target_mode is not None:
                current_code = open_trade.primary_code if open_trade is not None else None
                if target == current_code:
                    pending = None
                else:
                    within_min_hold = open_trade is not None and idx - open_trade.entry_idx < MIN_HOLD_DAYS and not mode_changed
                    if within_min_hold:
                        min_hold_skips += 1
                        min_hold_blocked = True
                        remaining = int(MIN_HOLD_DAYS - (idx - open_trade.entry_idx))
                        min_hold_detail = {
                            "wanted_target": target,
                            "wanted_target_name": target_name(target),
                            "current_holding": current_code,
                            "current_holding_name": target_name(current_code),
                            "days_since_last_trade": int(idx - open_trade.entry_idx),
                            "min_hold_required_days": MIN_HOLD_DAYS,
                            "min_hold_remaining_days": remaining,
                            "break_exception_available": bool(mode_changed or triggered_stop),
                            "block_reason": "within_10_trade_day_min_hold_without_stop_or_trend_change",
                        }
                    else:
                        pending = PendingAllocation(
                            signal_date=current_date,
                            target_code=target,
                            bull_or_bear=target_mode,
                            exit_reason="trend_change" if mode_changed else "momentum",
                            target_ratio=normal_ratio,
                            overheat_distance=normal_distance,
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
            reason = "not_raw_518880_signal"

        if pending_after is not None:
            final_target = pending_after.target_code
            final_weights = allocation_weights(pending_after.target_code, pending_after.target_ratio)
            action_required = True
        else:
            final_target = current_code_after_open
            final_weights = current_weights(open_trade)
            action_required = False

        if normal_target is None:
            raw_signal_reason = "data_not_ready"
        elif normal_target_mode == "bear" and bool(raw_bear_double_negative):
            raw_signal_reason = "bear_double_negative_fallback_to_511010"
        elif bool(normal_target in BULL_ETFS and normal_ratio < 1.0):
            raw_signal_reason = "momentum_target_with_rulec_clean"
        else:
            raw_signal_reason = "momentum_target"

        hold_days = current_hold_days
        min_hold_remaining = None
        if hold_days is not None:
            min_hold_remaining = max(MIN_HOLD_DAYS - int(hold_days), 0)
        if min_hold_detail is None:
            if open_trade is None:
                block_reason = "not_blocked_no_position"
            elif min_hold_remaining == 0:
                block_reason = f"hold_sufficient({int(hold_days)}d)"
            elif normal_target == current_code_after_open:
                block_reason = "not_blocked_same_target"
            elif mode_changed:
                block_reason = "not_blocked_trend_switch_exception"
            elif triggered_stop:
                block_reason = "not_blocked_daily_stop_exception"
            else:
                block_reason = "not_blocked"
            min_hold_detail = {
                "status": "not_blocked",
                "wanted_target": normal_target,
                "wanted_target_name": target_name(normal_target),
                "current_holding": current_code_after_open,
                "current_holding_name": target_name(current_code_after_open),
                "days_since_last_trade": hold_days,
                "min_hold_required_days": MIN_HOLD_DAYS,
                "min_hold_remaining_days": min_hold_remaining,
                "break_exception_available": bool(mode_changed or triggered_stop),
                "block_reason": block_reason,
            }

        next_open_t1_sell_allowed = can_sell_all(open_trade, idx + 1)
        daily_rows.append(
            {
                "date": current_date.date().isoformat(),
                "idx": int(idx),
                "strategy_id": STRATEGY_ID,
                "baseline_id": BASELINE_ID,
                "market_mode": mode,
                "mode_changed": bool(mode_changed),
                "ma200_close": finite_float(close.loc[current_date, BENCHMARK_CODE]),
                "ma200_value": finite_float(trend_ma.loc[current_date]),
                "ma200_status": mode if mode in {"bull", "bear"} else "not_ready",
                "bull_pool_mom20_rank": rank_pool(momentum, current_date, BULL_ETFS),
                "bear_pool_mom20_rank": rank_pool(momentum, current_date, BEAR_ETFS),
                "raw_signal_target": normal_target,
                "raw_signal_target_name": target_name(normal_target),
                "raw_signal_weights": allocation_weights(normal_target, normal_ratio) if normal_target else {},
                "raw_signal_reason": raw_signal_reason,
                "raw_momentum_target": normal_target,
                "raw_momentum_target_name": target_name(normal_target),
                "raw_target_mode": normal_target_mode,
                "raw_bear_target": raw_bear_target,
                "raw_bear_double_negative": bool(raw_bear_double_negative),
                "raw_518880_signal_day": bool(raw_518880_signal),
                "rulec_triggered": bool(normal_target in BULL_ETFS and normal_ratio < 1.0),
                "rulec_distance_to_ma200": finite_float(normal_distance),
                "rulec_target_weights": allocation_weights(normal_target, normal_ratio) if normal_target else {},
                "rulec_boundary_alert": bool(rulec_boundary_alert),
                "rulec_boundary_band": {"low": RULEC_BOUNDARY_LOW, "high": RULEC_BOUNDARY_HIGH},
                "overheat_threshold": OVERHEAT_THRESHOLD,
                "daily_stop_signal": bool(triggered_stop),
                "daily_stop_entry_day_exempt": bool(stop_entry_day_exempt),
                "daily_stop_exit_candidate": stop_target,
                "daily_stop_primary_ret": finite_float(primary_ret),
                "min_hold_blocked": bool(min_hold_blocked),
                "min_hold_remaining_days": min_hold_remaining,
                "min_hold_skip_detail": min_hold_detail,
                "filter_reason": reason,
                "current_code_before_open": current_code_before_open,
                "current_code_after_open": current_code_after_open,
                "current_holding_name": target_name(current_code_after_open),
                "current_weights_after_open": current_weights(open_trade),
                "current_entry_date": current_entry_date,
                "current_hold_days": current_hold_days,
                "executed_target": executed_target,
                "executed_reason": executed_reason,
                "execution_blocked_by_t1": bool(execution_blocked_by_t1),
                "pending_order_before": pending_to_dict(pending_before),
                "pending_order_after": pending_to_dict(pending_after),
                "final_executable_target": final_target,
                "final_executable_target_name": target_name(final_target),
                "final_executable_weights": final_weights,
                "action_required": bool(action_required),
                "next_open_t1_sell_allowed": bool(next_open_t1_sell_allowed),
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
    summary["daily_stop_exit_count"] = int((trades["exit_reason"] == "daily_stop").sum()) if not trades.empty else 0
    summary["daily_stop_signal_count"] = int(len(daily_stop_signal_events))
    summary["daily_stop_entry_day_exempt_count"] = int(len(daily_stop_entry_day_exempt_events))
    summary["min_hold_skip_count"] = int(min_hold_skips)
    daily = pd.DataFrame(daily_rows)
    return ShadowReplay(nav=nav, trades=trades, daily=daily, summary=summary)


def inspect_price_data(price_dir: Path) -> tuple[pd.DataFrame, dict[str, Any], pd.DatetimeIndex]:
    rows = []
    date_sets: list[set[pd.Timestamp]] = []
    for code, name in ALL_ETFS.items():
        path = resolve_price_file(price_dir, code)
        frame = load_price(path, code)
        date_sets.append(set(pd.to_datetime(frame["date"]).dt.normalize()))
        rows.append(
            {
                "code": code,
                "name": name,
                "path": str(path),
                "rows": int(len(frame)),
                "first_date": date_text(frame["date"].iloc[0]) if not frame.empty else None,
                "last_date": date_text(frame["date"].iloc[-1]) if not frame.empty else None,
                "last_close": finite_float(frame["close"].iloc[-1]) if not frame.empty else None,
                "missing": bool(frame.empty),
            }
        )
    coverage = pd.DataFrame(rows)
    latest_dates = sorted(set(coverage["last_date"].dropna().astype(str)))
    common_dates = sorted(set.intersection(*date_sets)) if date_sets and all(date_sets) else []
    checks = {
        "required_codes": sorted(ALL_ETFS),
        "all_files_present": bool(not coverage["missing"].any()),
        "latest_dates": latest_dates,
        "latest_dates_aligned": bool(len(latest_dates) == 1),
        "latest_common_date": latest_dates[0] if len(latest_dates) == 1 else None,
    }
    return coverage, checks, pd.DatetimeIndex(common_dates)


def check_price_adjustments(price_dir: Path) -> dict[str, Any]:
    path = price_dir / "tdx_price_adjustments.csv"
    result: dict[str, Any] = {"path": str(path), "exists": path.exists(), "pass": False, "rows_510500": []}
    if not path.exists():
        result["reason"] = "tdx_price_adjustments.csv missing"
        return result
    data = pd.read_csv(path, dtype={"code": str})
    rows = data[data["code"].astype(str).str.zfill(6) == "510500"].copy()
    result["rows_510500"] = json_ready(rows.to_dict(orient="records"))
    statuses = set(rows["status"].dropna().astype(str))
    result["statuses_510500"] = sorted(statuses)
    result["pass"] = bool("applied" in statuses or "skipped_no_large_jump" in statuses)
    if not result["pass"]:
        result["reason"] = "510500 adjustment status is not applied/skipped_no_large_jump"
    return result


def git_commit() -> str:
    try:
        result = subprocess.run(
            ["git", "-c", f"safe.directory={PROJECT_ROOT}", "rev-parse", "--short", "HEAD"],
            cwd=PROJECT_ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
    except Exception:
        return "UNKNOWN"
    return result.stdout.strip() or "UNKNOWN"


def git_tree_clean() -> bool | None:
    try:
        result = subprocess.run(
            ["git", "-c", f"safe.directory={PROJECT_ROOT}", "status", "--porcelain"],
            cwd=PROJECT_ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
    except Exception:
        return None
    return not bool(result.stdout.strip())


def compare_replay_to_production(
    replay: ShadowReplay,
    open_panel: pd.DataFrame,
    close_panel: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    momentum_window: int,
    cost_one_way: float,
    initial_capital: float,
) -> dict[str, Any]:
    prod_nav, prod_trades, _annual, _summary, _overheat, _legs = run_variant_c(
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=end,
        momentum_window=momentum_window,
        cost_one_way=cost_one_way,
        initial_capital=initial_capital,
        overheat_check_etfs=OVERHEAT_CHECK_ETFS_CLEAN,
    )
    merged = prod_nav[["date", "nav", "drawdown", "benchmark_nav", "hold_etf"]].merge(
        replay.nav[["date", "nav", "drawdown", "benchmark_nav", "hold_etf"]],
        on="date",
        how="outer",
        suffixes=("_production", "_shadow"),
        indicator=True,
    )
    max_abs_nav_diff = float((merged["nav_production"] - merged["nav_shadow"]).abs().max())
    hold_mismatch = int((merged["hold_etf_production"] != merged["hold_etf_shadow"]).fillna(True).sum())
    date_mismatch = int((merged["_merge"] != "both").sum())
    signature_cols = ["entry_date", "exit_date", "code", "exit_reason", "target_ratio"]
    prod_sig = prod_trades.reindex(columns=signature_cols).copy().reset_index(drop=True)
    replay_sig = replay.trades.reindex(columns=signature_cols).copy().reset_index(drop=True)
    trade_count_match = len(prod_sig) == len(replay_sig)
    trade_signature_match = False
    if trade_count_match:
        trade_signature_match = bool((prod_sig.astype(str) == replay_sig.astype(str)).all().all())
    pass_check = date_mismatch == 0 and max_abs_nav_diff <= 1e-12 and hold_mismatch == 0 and trade_signature_match
    return {
        "pass": bool(pass_check),
        "date_mismatch_count": date_mismatch,
        "max_abs_nav_diff": max_abs_nav_diff,
        "hold_etf_mismatch_count": hold_mismatch,
        "production_trade_count": int(len(prod_trades)),
        "shadow_trade_count": int(len(replay.trades)),
        "trade_signature_match": bool(trade_signature_match),
    }


def compare_to_reference(replay: ShadowReplay, end: pd.Timestamp) -> dict[str, Any]:
    if end.date().isoformat() != FROZEN_END_DATE:
        return {"available": False, "reason": f"reference only applies to {FROZEN_END_DATE}"}
    if not REFERENCE_NAV_PATH.exists() or not REFERENCE_TRADES_PATH.exists():
        return {"available": False, "reason": "reference files missing"}
    reference_nav = pd.read_csv(REFERENCE_NAV_PATH, parse_dates=["date"])
    reference_trades = pd.read_csv(REFERENCE_TRADES_PATH)
    merged = reference_nav[["date", "nav", "drawdown", "benchmark_nav", "hold_etf"]].merge(
        replay.nav[["date", "nav", "drawdown", "benchmark_nav", "hold_etf"]],
        on="date",
        how="outer",
        suffixes=("_reference", "_shadow"),
        indicator=True,
    )
    max_abs_nav_diff = float((merged["nav_reference"] - merged["nav_shadow"]).abs().max())
    hold_mismatch = int((merged["hold_etf_reference"] != merged["hold_etf_shadow"]).fillna(True).sum())
    date_mismatch = int((merged["_merge"] != "both").sum())
    signature_cols = ["entry_date", "exit_date", "code", "exit_reason", "target_ratio"]
    ref_sig = reference_trades.reindex(columns=signature_cols).copy().reset_index(drop=True)
    shadow_sig = replay.trades.reindex(columns=signature_cols).copy().reset_index(drop=True)
    trade_count_match = len(ref_sig) == len(shadow_sig)
    trade_signature_match = False
    max_abs_target_ratio_diff = None
    if trade_count_match:
        exact_cols = ["entry_date", "exit_date", "code", "exit_reason"]
        exact_match = (ref_sig[exact_cols].astype(str) == shadow_sig[exact_cols].astype(str)).all().all()
        max_abs_target_ratio_diff = float(
            (
                pd.to_numeric(ref_sig["target_ratio"], errors="coerce")
                - pd.to_numeric(shadow_sig["target_ratio"], errors="coerce")
            )
            .abs()
            .max()
        )
        trade_signature_match = bool(exact_match and max_abs_target_ratio_diff <= 1e-12)
    pass_check = date_mismatch == 0 and max_abs_nav_diff <= 1e-12 and hold_mismatch == 0 and trade_signature_match
    return {
        "available": True,
        "pass": bool(pass_check),
        "date_mismatch_count": date_mismatch,
        "max_abs_nav_diff": max_abs_nav_diff,
        "hold_etf_mismatch_count": hold_mismatch,
        "reference_trade_count": int(len(reference_trades)),
        "shadow_trade_count": int(len(replay.trades)),
        "trade_signature_match": bool(trade_signature_match),
        "max_abs_target_ratio_diff": max_abs_target_ratio_diff,
    }


def latest_trade_state_from_replay(
    replay: ShadowReplay,
    daily_row: dict[str, Any],
    market_data_date: str,
    next_shadow_date: str,
) -> dict[str, Any]:
    trades = replay.trades.copy()
    if trades.empty:
        state = {
            "asof_date": market_data_date,
            "asof_type": "market_close",
            "valid_for_shadow_date": market_data_date,
            "valid_for_pre_open_date": next_shadow_date,
            "current_holding": daily_row.get("current_code_after_open"),
            "current_weights": daily_row.get("current_weights_after_open") or {},
            "last_trade_date": daily_row.get("current_entry_date"),
            "pending_order_before": daily_row.get("pending_order_before"),
            "manual_override": False,
            "manual_approval": None,
            "operator_state_version": 1,
            "previous_state_hash": GENESIS_HASH,
            "state_hash": None,
            "change_log": [],
            "manual_state_source": "reference_replay_bootstrap",
            "operator_note": "从冻结回放 bootstrap 生成；仅供审计，不是券商或操作员确认的正式状态。",
        }
        return refresh_operator_state_hash(state)
    last = trades.iloc[-1]
    state = {
        "asof_date": market_data_date,
        "asof_type": "market_close",
        "valid_for_shadow_date": market_data_date,
        "valid_for_pre_open_date": next_shadow_date,
        "current_holding": str(last.get("code")) if pd.notna(last.get("code")) else daily_row.get("current_code_after_open"),
        "current_weights": daily_row.get("current_weights_after_open") or {},
        "last_trade_date": str(last.get("entry_date")) if pd.notna(last.get("entry_date")) else daily_row.get("current_entry_date"),
        "pending_order_before": daily_row.get("pending_order_before"),
        "manual_override": False,
        "manual_approval": None,
        "operator_state_version": 1,
        "previous_state_hash": GENESIS_HASH,
        "state_hash": None,
        "change_log": [],
        "manual_state_source": "reference_replay_bootstrap",
        "operator_note": "从冻结回放 bootstrap 生成；仅供审计，不是券商或操作员确认的正式状态。",
    }
    return refresh_operator_state_hash(state)


def load_shadow_state(
    args: argparse.Namespace,
    daily_row: dict[str, Any],
    replay: ShadowReplay,
    market_data_date: str,
    next_shadow_date: str,
) -> tuple[dict[str, Any], list[str]]:
    warnings: list[str] = []
    if args.state_json is not None:
        if not args.state_json.exists():
            raise FileNotFoundError(f"state JSON not found: {args.state_json}")
        state = json.loads(args.state_json.read_text(encoding="utf-8"))
        state.setdefault("manual_state_source", str(args.state_json))
        return state, warnings
    default_state = args.output_dir / OPERATOR_STATE_FILE
    if default_state.exists():
        state = json.loads(default_state.read_text(encoding="utf-8"))
        state.setdefault("manual_state_source", str(default_state))
        return state, warnings
    if args.bootstrap_from_reference:
        warnings.append("state_bootstrapped_from_reference_not_operator_state")
        return latest_trade_state_from_replay(replay, daily_row, market_data_date, next_shadow_date), warnings
    warnings.append("state_json_missing")
    return {
        "asof_date": None,
        "asof_type": None,
        "valid_for_shadow_date": None,
        "valid_for_pre_open_date": None,
        "current_holding": None,
        "current_weights": {},
        "last_trade_date": None,
        "pending_order_before": None,
        "manual_override": False,
        "manual_approval": None,
        "operator_state_version": None,
        "previous_state_hash": None,
        "state_hash": None,
        "change_log": [],
        "manual_state_source": None,
        "operator_note": "",
    }, warnings


def state_checks(
    state: dict[str, Any],
    daily_row: dict[str, Any],
    close_index: pd.DatetimeIndex,
    market_date: pd.Timestamp,
    next_shadow_date: str,
    output_dir: Path,
) -> dict[str, Any]:
    market_date_text = market_date.date().isoformat()
    required_present = [
        "asof_date",
        "asof_type",
        "valid_for_shadow_date",
        "valid_for_pre_open_date",
        "current_holding",
        "current_weights",
        "last_trade_date",
        "pending_order_before",
        "manual_override",
        "manual_approval",
        "operator_state_version",
        "previous_state_hash",
        "state_hash",
        "change_log",
    ]
    missing = [key for key in required_present if key not in state]
    holding = None if state.get("current_holding") in (None, "") else str(state.get("current_holding"))
    expected_holding = daily_row.get("current_code_after_open")
    state_weights = state.get("current_weights") if isinstance(state.get("current_weights"), dict) else {}
    expected_weights = daily_row.get("current_weights_after_open") or {}
    pending_state = normalize_pending_order(state.get("pending_order_before"))
    pending_target = pending_state.get("target_code") if pending_state else None
    expected_pending = normalize_pending_order(daily_row.get("pending_order_before"))
    expected_pending_target = expected_pending.get("target_code") if expected_pending else None
    expected_last_trade_date = daily_row.get("current_entry_date")
    days_since_last_trade = None
    if state.get("last_trade_date") not in (None, ""):
        last_trade_date = pd.Timestamp(state["last_trade_date"])
        if last_trade_date in close_index and market_date in close_index:
            days_since_last_trade = int(close_index.get_loc(market_date) - close_index.get_loc(last_trade_date))
    state_hash_value = state.get("state_hash")
    computed_hash = operator_state_hash(state) if isinstance(state, dict) else None
    state_hash_valid = bool(state_hash_value and state_hash_value == computed_hash)
    history = read_operator_state_history(output_dir)
    history_exists = bool(history)
    history_last = history[-1] if history else {}
    history_last_state = history_last.get("operator_state") if isinstance(history_last.get("operator_state"), dict) else None
    history_last_hash = history_last.get("state_hash") or (history_last_state or {}).get("state_hash")
    history_state_matches_current = bool(history_last_hash and history_last_hash == state_hash_value)
    previous_hash = state.get("previous_state_hash")
    version_valid = False
    previous_hash_valid = False
    try:
        version = int(state.get("operator_state_version") or 0)
    except (TypeError, ValueError):
        version = 0
    if version == 1:
        previous_hash_valid = previous_hash == GENESIS_HASH
    elif len(history) >= 2:
        prior = history[-2]
        prior_state = prior.get("operator_state") if isinstance(prior.get("operator_state"), dict) else None
        prior_hash = prior.get("state_hash") or (prior_state or {}).get("state_hash")
        previous_hash_valid = bool(prior_hash and previous_hash == prior_hash)
    if history_last:
        try:
            history_version = int(history_last.get("operator_state_version") or (history_last_state or {}).get("operator_state_version") or 0)
        except (TypeError, ValueError):
            history_version = 0
        version_valid = version == history_version and version > 0
    asof_type_valid = state.get("asof_type") in VALID_ASOF_TYPES
    valid_for_shadow_date_matches = state.get("valid_for_shadow_date") == market_date_text
    valid_for_pre_open_date_matches = state.get("valid_for_pre_open_date") == market_date_text
    manual_override_active = bool(state.get("manual_override"))
    pending_status_valid = pending_state is None or pending_state.get("status") in VALID_PENDING_STATUSES
    pending_resolution_valid = pending_state is None or pending_state.get("resolution") in VALID_PENDING_RESOLUTIONS
    if holding is None:
        holding_weight_consistent = not bool(state_weights)
    else:
        holding_weight_consistent = float(state_weights.get(holding, 0.0) or 0.0) > 0.0
    field_consistent = bool(
        asof_type_valid
        and isinstance(state.get("current_weights"), dict)
        and pending_status_valid
        and pending_resolution_valid
        and holding_weight_consistent
    )
    current_holding_matches = bool(holding == expected_holding)
    current_weights_matches = weights_match(state_weights, expected_weights)
    last_trade_date_matches = bool((state.get("last_trade_date") or None) == (expected_last_trade_date or None))
    pending_before_matches = bool(pending_target == expected_pending_target)
    state_complete = bool(len(missing) == 0)
    state_match = bool(
        state_complete
        and current_holding_matches
        and current_weights_matches
        and last_trade_date_matches
        and pending_before_matches
        and valid_for_shadow_date_matches
    )
    hash_chain_valid = bool(
        state_hash_valid
        and history_exists
        and history_state_matches_current
        and previous_hash_valid
        and version_valid
        and field_consistent
    )
    return {
        "state_complete": state_complete,
        "missing_fields": missing,
        "current_holding_matches_replay": current_holding_matches,
        "expected_current_holding": expected_holding,
        "state_current_holding": holding,
        "current_weights_matches_replay": current_weights_matches,
        "expected_current_weights": expected_weights,
        "state_current_weights": state_weights,
        "last_trade_date_matches_replay": last_trade_date_matches,
        "expected_last_trade_date": expected_last_trade_date,
        "state_last_trade_date": state.get("last_trade_date"),
        "pending_before_matches_replay": pending_before_matches,
        "expected_pending_before_target": expected_pending_target,
        "state_pending_before_target": pending_target,
        "valid_for_shadow_date_matches": valid_for_shadow_date_matches,
        "state_valid_for_shadow_date": state.get("valid_for_shadow_date"),
        "expected_valid_for_shadow_date": market_date_text,
        "valid_for_pre_open_date_matches": valid_for_pre_open_date_matches,
        "state_valid_for_pre_open_date": state.get("valid_for_pre_open_date"),
        "expected_valid_for_pre_open_date": market_date_text,
        "asof_type_valid": asof_type_valid,
        "manual_override_active": manual_override_active,
        "operator_state_hash_valid": state_hash_valid,
        "computed_state_hash": computed_hash,
        "state_hash": state_hash_value,
        "operator_state_history_exists": history_exists,
        "operator_state_history_last_hash": history_last_hash,
        "operator_state_history_matches_current": history_state_matches_current,
        "operator_state_previous_hash_valid": previous_hash_valid,
        "operator_state_version_valid": version_valid,
        "operator_state_field_consistent": field_consistent,
        "operator_state_hash_chain_valid": hash_chain_valid,
        "state_match": state_match,
        "days_since_last_trade": days_since_last_trade,
    }


def parse_non_negative_int(value: Any) -> int | None:
    try:
        result = int(value)
    except (TypeError, ValueError):
        return None
    return result if result >= 0 else None


def history_row_embedded_pass_streak(row: dict[str, Any]) -> int | None:
    state = row.get("operator_state") if isinstance(row.get("operator_state"), dict) else None
    if not state:
        return None
    change_log = state.get("change_log") if isinstance(state.get("change_log"), list) else []
    if not change_log:
        return None
    last_change = change_log[-1] if isinstance(change_log[-1], dict) else {}
    return parse_non_negative_int(last_change.get("pass_streak"))


def history_pass_streak_check(output_dir: Path, market_data_date: str) -> dict[str, Any]:
    rows = read_operator_state_history(output_dir)
    eligible = [
        row
        for row in rows
        if str(row.get("valid_for_shadow_date") or (row.get("operator_state") or {}).get("valid_for_shadow_date") or "") <= market_data_date
    ]
    if not eligible:
        return {
            "prior_pass_streak": 0,
            "pass_streak_history_valid": True,
            "pass_streak_history_warning": None,
        }
    last = eligible[-1]
    embedded_state = last.get("operator_state") if isinstance(last.get("operator_state"), dict) else None
    embedded_hash = embedded_state.get("state_hash") if embedded_state else None
    embedded_hash_valid = bool(embedded_state and embedded_hash == operator_state_hash(embedded_state))
    embedded_streak = history_row_embedded_pass_streak(last)
    top_level_streak = parse_non_negative_int(last.get("pass_streak"))
    valid = bool(
        embedded_hash_valid
        and embedded_streak is not None
        and top_level_streak is not None
        and embedded_streak == top_level_streak
    )
    warning = None
    if not valid:
        warning = "pass_streak_history_inconsistent"
    return {
        "prior_pass_streak": int(embedded_streak or 0) if valid else 0,
        "pass_streak_history_valid": valid,
        "pass_streak_history_warning": warning,
        "history_top_level_pass_streak": top_level_streak,
        "history_embedded_pass_streak": embedded_streak,
        "history_embedded_state_hash_valid": embedded_hash_valid,
    }


def approval_status(state: dict[str, Any], market_data_date: str, reset_reasons: list[str]) -> dict[str, Any]:
    approval = state.get("manual_approval")
    if not isinstance(approval, dict):
        return {
            "approval_present": False,
            "approval_valid": False,
            "approval_expired": False,
            "approval_invalidated_by": "manual_approval_missing",
            "valid_until_date": None,
        }
    valid_until = parse_iso_date(approval.get("valid_until_date"))
    market_date = parse_iso_date(market_data_date)
    expired = bool(valid_until is None or market_date is None or market_date > valid_until)
    existing_invalidation = approval.get("invalidated_by")
    invalidated_by = existing_invalidation or (reset_reasons[0] if reset_reasons else None)
    valid = bool(not expired and invalidated_by in (None, ""))
    return {
        "approval_present": True,
        "approval_valid": valid,
        "approval_expired": expired,
        "approval_invalidated_by": invalidated_by,
        "valid_until_date": approval.get("valid_until_date"),
        "approved_by": approval.get("approved_by"),
        "approved_at": approval.get("approved_at"),
    }


def streak_reset_reasons(
    acceptance: dict[str, Any],
    state_warnings: list[str],
    state_check: dict[str, Any],
    streak_history_check: dict[str, Any],
    daily_row: dict[str, Any],
) -> list[str]:
    reasons: list[str] = []
    if acceptance["shadow_status"] != "PASS":
        reasons.append(f"shadow_status_{acceptance['shadow_status'].lower()}")
    if "state_bootstrapped_from_reference_not_operator_state" in state_warnings:
        reasons.append("bootstrap")
    if bool(daily_row.get("action_required")):
        reasons.append("action_required")
    if daily_row.get("pending_order_after") is not None:
        reasons.append("pending_order_after")
    if bool(state_check.get("manual_override_active")):
        reasons.append("manual_override")
    if not bool(state_check.get("state_match")):
        reasons.append("state_mismatch")
    if not bool(state_check.get("operator_state_hash_chain_valid")):
        reasons.append("state_hash_chain_invalid")
    if not bool(streak_history_check.get("pass_streak_history_valid")):
        reasons.append("pass_streak_history_invalid")
    return reasons


def production_governance(
    output_dir: Path,
    market_data_date: str,
    acceptance: dict[str, Any],
    state: dict[str, Any],
    state_check: dict[str, Any],
    streak_history_check: dict[str, Any],
    daily_row: dict[str, Any],
    state_warnings: list[str],
) -> dict[str, Any]:
    reset_reasons = streak_reset_reasons(acceptance, state_warnings, state_check, streak_history_check, daily_row)
    prior_pass_streak = int(streak_history_check.get("prior_pass_streak") or 0)
    pass_streak = 0 if reset_reasons else prior_pass_streak + 1
    approval = approval_status(state, market_data_date, reset_reasons)
    base_conditions = {
        "shadow_status_pass": acceptance["shadow_status"] == "PASS",
        "state_match": bool(state_check.get("state_match")),
        "operator_state_hash_chain_valid": bool(state_check.get("operator_state_hash_chain_valid")),
        "not_blocked_by_t1": not bool(daily_row.get("execution_blocked_by_t1")),
        "no_pending_order_after": daily_row.get("pending_order_after") is None,
        "no_manual_override": not bool(state_check.get("manual_override_active")),
        "pass_streak_met": pass_streak >= PRODUCTION_REQUIRED_CONSECUTIVE_PASS_DAYS,
        "manual_approval_valid": bool(approval["approval_valid"]),
    }
    allowed = bool(all(base_conditions.values()))
    return {
        "production_action_allowed": allowed,
        "required_consecutive_pass_days": PRODUCTION_REQUIRED_CONSECUTIVE_PASS_DAYS,
        "pass_streak": int(pass_streak),
        "prior_pass_streak": int(prior_pass_streak),
        "pass_streak_history": streak_history_check,
        "streak_reset_reasons": reset_reasons,
        "manual_approval": approval,
        "conditions": base_conditions,
        "blocking_reasons": [key for key, value in base_conditions.items() if not value],
    }


def load_actual_execution(output_dir: Path, plan_date: str) -> dict[str, Any]:
    path = output_dir / f"actual_execution_{plan_date}.json"
    if not path.exists():
        return {
            "available": False,
            "path": str(path),
            "slippage_alert_threshold_bps": SLIPPAGE_ALERT_THRESHOLD_BPS,
            "slippage_alert_triggered": False,
        }
    data = json.loads(path.read_text(encoding="utf-8"))
    slippage = data.get("slippage_vs_plan_bps", data.get("slippage_bps"))
    alert = bool(slippage is not None and abs(float(slippage)) > SLIPPAGE_ALERT_THRESHOLD_BPS)
    data.setdefault("planned_price_basis", "signal_trigger_close")
    data.setdefault("slippage_alert_threshold_bps", SLIPPAGE_ALERT_THRESHOLD_BPS)
    data["slippage_alert_triggered"] = alert
    data["available"] = True
    data["path"] = str(path)
    return json_ready(data)


def pending_defer_state(state: dict[str, Any], actual_execution: dict[str, Any]) -> dict[str, Any] | None:
    if not actual_execution.get("available"):
        return None
    pending_status = actual_execution.get("pending_status")
    resolution = actual_execution.get("resolution")
    if pending_status not in {"deferred", "not_executed"} or resolution != "defer_to_next_day":
        return None
    pending = normalize_pending_order(state.get("pending_order_before"))
    if pending is None:
        return None
    pending["status"] = "deferred"
    pending["resolution"] = "defer_to_next_day"
    pending["not_executed_reason"] = actual_execution.get("not_executed_reason")
    pending["pending_deferred_count"] = int(pending.get("pending_deferred_count") or 0) + 1
    return pending


def build_pre_open_plan(
    market_data_date: str,
    plan_date: str,
    daily_row: dict[str, Any],
    state: dict[str, Any],
    actual_execution: dict[str, Any],
) -> dict[str, Any]:
    deferred_pending = pending_defer_state(state, actual_execution)
    pending_after = deferred_pending or build_pending_order_after(daily_row, plan_date)
    action_required = bool(pending_after is not None)
    pending_count = int((pending_after or {}).get("pending_deferred_count") or 0)
    pending_alert = bool(pending_count >= PENDING_DEFER_ALERT_THRESHOLD)
    checklist = [
        "确认持仓与 shadow 一致",
        "确认无人工 override",
        "若执行交易，收盘后回填 actual_execution",
        "若今日未执行 pending order，说明原因并记录 override 或 defer",
        "若 pending 已连续 defer，确认是否改为 override_hold 或 manual_decision",
        "若滑点告警触发，人工复核但不反向改策略参数",
    ]
    if pending_alert:
        checklist.append(f"pending 已连续 defer {pending_count} 天，必须人工复核")
    sell = daily_row.get("current_code_after_open") if action_required else None
    buy = (pending_after or {}).get("target_code")
    return {
        "plan_date": plan_date,
        "based_on_shadow_date": market_data_date,
        "action_required": action_required,
        "sell": sell if buy != sell else None,
        "buy": buy,
        "target_weights": (pending_after or {}).get("target_weights") or daily_row.get("final_executable_weights") or {},
        "pending_deferred_count": pending_count,
        "pending_max_defer_alert": pending_alert,
        "pending_order": pending_after,
        "slippage_alert_triggered": bool(actual_execution.get("slippage_alert_triggered")),
        "operator_checklist": checklist,
    }


def auto_inherit_conditions(
    acceptance: dict[str, Any],
    state_warnings: list[str],
    state_check: dict[str, Any],
    daily_row: dict[str, Any],
) -> dict[str, Any]:
    conditions = {
        "shadow_status_pass": acceptance["shadow_status"] == "PASS",
        "not_bootstrap": "state_bootstrapped_from_reference_not_operator_state" not in state_warnings,
        "action_required_false": not bool(daily_row.get("action_required")),
        "pending_order_after_null": daily_row.get("pending_order_after") is None,
        "manual_override_absent": not bool(state_check.get("manual_override_active")),
        "state_match": bool(state_check.get("state_match")),
        "state_hash_chain_valid": bool(state_check.get("operator_state_hash_chain_valid")),
    }
    return {
        "auto_inherit_conditions_met": bool(all(conditions.values())),
        "conditions": conditions,
        "blocking_reasons": [key for key, value in conditions.items() if not value],
    }


def next_operator_state_version(state: dict[str, Any], state_check: dict[str, Any]) -> tuple[int, str]:
    if bool(state_check.get("operator_state_hash_chain_valid")) and bool(state.get("state_hash")):
        try:
            version = int(state.get("operator_state_version") or 0) + 1
        except (TypeError, ValueError):
            version = 1
        return version, str(state.get("state_hash"))
    return 1, GENESIS_HASH


def carry_manual_approval(state: dict[str, Any], production_gate: dict[str, Any]) -> dict[str, Any] | None:
    approval = state.get("manual_approval")
    if not isinstance(approval, dict):
        return None
    approval = json_ready(approval)
    reset_reasons = production_gate.get("streak_reset_reasons") or []
    if reset_reasons:
        approval["invalidated_by"] = reset_reasons[0]
    else:
        approval.setdefault("invalidated_by", None)
    if "valid_until_date" not in approval and approval.get("approved_at"):
        approved = parse_iso_date(approval.get("approved_at"))
        if approved:
            approval["valid_until_date"] = (approved + timedelta(days=APPROVAL_VALID_DAYS)).isoformat()
    return approval


def build_suggested_operator_state(
    run_date: str,
    market_data_date: str,
    next_shadow_date: str,
    state: dict[str, Any],
    state_check: dict[str, Any],
    daily_row: dict[str, Any],
    acceptance: dict[str, Any],
    production_gate: dict[str, Any],
    auto_inherit: dict[str, Any],
    output_dir: Path,
) -> dict[str, Any] | None:
    if bool(daily_row.get("action_required")) or daily_row.get("pending_order_after") is not None:
        return None
    version, previous_hash = next_operator_state_version(state, state_check)
    change_log = list(state.get("change_log") or [])[-(CHANGE_LOG_MAX_ENTRIES - 1) :]
    change_log.append(
        {
            "changed_at": now_china_iso(),
            "changed_by": "script_suggested_operator_state",
            "reason": "no_trade_pass_state_match"
            if auto_inherit["auto_inherit_conditions_met"]
            else "manual_review_required",
            "shadow_status": acceptance["shadow_status"],
            "pass_streak": production_gate.get("pass_streak"),
            "production_action_allowed": production_gate.get("production_action_allowed"),
            "state_hash": None,
            "previous_state_hash": previous_hash,
        }
    )
    operator_state = {
        "asof_date": market_data_date,
        "asof_type": "market_close",
        "valid_for_shadow_date": next_shadow_date,
        "valid_for_pre_open_date": next_shadow_date,
        "current_holding": daily_row.get("current_code_after_open"),
        "current_weights": daily_row.get("current_weights_after_open") or {},
        "last_trade_date": daily_row.get("current_entry_date"),
        "pending_order_before": None,
        "manual_override": False,
        "manual_approval": carry_manual_approval(state, production_gate),
        "operator_state_version": version,
        "previous_state_hash": previous_hash,
        "state_hash": None,
        "change_log": change_log[-CHANGE_LOG_MAX_ENTRIES:],
        "manual_state_source": "suggested_operator_state_pending_acceptance",
        "operator_note": "由 shadow run 生成的建议状态；需用 --accept-state 或 --init-state 显式提升为正式状态。",
    }
    operator_state = refresh_operator_state_hash(operator_state)
    return {
        "suggestion_metadata": {
            "run_date": run_date,
            "based_on_shadow_date": market_data_date,
            "suggested_for_shadow_date": next_shadow_date,
            "suggested_for_pre_open_date": next_shadow_date,
            "shadow_status": acceptance["shadow_status"],
            "pass_streak": production_gate.get("pass_streak"),
            "production_action_allowed": production_gate.get("production_action_allowed"),
            "auto_inherit_conditions_met": auto_inherit["auto_inherit_conditions_met"],
            "auto_inherit_conditions": auto_inherit["conditions"],
            "blocking_reasons": auto_inherit["blocking_reasons"],
            "operator_intervention_required": not auto_inherit["auto_inherit_conditions_met"],
            "accept_command": f"python3 strategy/d_shadow_run_v1.py --accept-state {next_shadow_date}",
            "init_command": f"python3 strategy/d_shadow_run_v1.py --init-state {next_shadow_date}",
            "suggestion_expires_after_shadow_date": next_shadow_date,
            "full_history_in": str(output_dir / OPERATOR_STATE_HISTORY_FILE),
        },
        "operator_state": operator_state,
    }


def suggested_state_path(output_dir: Path, valid_for_shadow_date: str) -> Path:
    return output_dir / f"suggested_operator_state_{valid_for_shadow_date}.json"


def promote_suggested_state(output_dir: Path, valid_for_shadow_date: str, init: bool = False) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = suggested_state_path(output_dir, valid_for_shadow_date)
    if not path.exists():
        raise FileNotFoundError(f"suggested state not found: {path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    metadata = payload.get("suggestion_metadata") or {}
    suggested_state = payload.get("operator_state")
    if not isinstance(suggested_state, dict):
        raise ValueError(f"invalid suggested state payload: {path}")
    state = json_ready(suggested_state)
    if state.get("valid_for_shadow_date") != valid_for_shadow_date:
        raise ValueError("suggested state valid_for_shadow_date does not match requested date")
    if state.get("state_hash") != operator_state_hash(state):
        raise ValueError("suggested state hash validation failed")
    state_path = output_dir / OPERATOR_STATE_FILE
    history_path = output_dir / OPERATOR_STATE_HISTORY_FILE
    if init:
        if state_path.exists() or history_path.exists():
            raise ValueError("--init-state requires no existing operator_state.json or operator_state_history.jsonl")
        if state.get("previous_state_hash") != GENESIS_HASH or int(state.get("operator_state_version") or 0) != 1:
            raise ValueError("--init-state requires a genesis suggested state")
        event_type = "init_state"
    else:
        if not metadata.get("auto_inherit_conditions_met"):
            raise ValueError("--accept-state requires auto_inherit_conditions_met=true")
        current = read_json_file(state_path)
        if not current:
            raise ValueError("--accept-state requires an existing operator_state.json; use --init-state for genesis")
        if current.get("state_hash") != state.get("previous_state_hash"):
            raise ValueError("current operator_state hash does not match suggested previous_state_hash")
        newer = sorted(
            item
            for item in output_dir.glob("suggested_operator_state_*.json")
            if item.stem.replace("suggested_operator_state_", "") > valid_for_shadow_date
        )
        if newer:
            raise ValueError(f"suggested state is stale; newer suggestion exists: {newer[-1].name}")
        event_type = "accept_state"
    state["manual_state_source"] = f"{event_type}:{path.name}"
    state = refresh_operator_state_hash(state)
    state_path.write_text(json.dumps(json_ready(state), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    accepted_at = now_china_iso()
    history_event = {
        "history_event": event_type,
        "accepted_at": accepted_at,
        "source_suggestion": str(path),
        "valid_for_shadow_date": state.get("valid_for_shadow_date"),
        "valid_for_pre_open_date": state.get("valid_for_pre_open_date"),
        "operator_state_version": state.get("operator_state_version"),
        "state_hash": state.get("state_hash"),
        "previous_state_hash": state.get("previous_state_hash"),
        "shadow_status": metadata.get("shadow_status"),
        "pass_streak": metadata.get("pass_streak"),
        "production_action_allowed": metadata.get("production_action_allowed"),
        "operator_state": state,
    }
    write_operator_state_history(output_dir, history_event)
    payload["_accepted_as"] = {
        "accepted_at": accepted_at,
        "operator_state_version": state.get("operator_state_version"),
        "operator_state_hash": state.get("state_hash"),
        "operator_state_path": str(state_path),
        "history_event": event_type,
    }
    path.write_text(json.dumps(json_ready(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"operator_state": str(state_path), "history": str(history_path), "state_hash": state.get("state_hash")}


def record_execution_state(output_dir: Path, execution_date: str) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    plan_path = output_dir / f"pre_open_plan_{execution_date}.json"
    actual_path = output_dir / f"actual_execution_{execution_date}.json"
    state_path = output_dir / OPERATOR_STATE_FILE
    history_path = output_dir / OPERATOR_STATE_HISTORY_FILE
    if not plan_path.exists():
        raise FileNotFoundError(f"pre-open plan not found: {plan_path}")
    if not actual_path.exists():
        raise FileNotFoundError(f"actual execution not found: {actual_path}")
    if not state_path.exists():
        raise FileNotFoundError(f"operator state not found: {state_path}")
    if not history_path.exists():
        raise FileNotFoundError(f"operator state history not found: {history_path}")

    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    actual = json.loads(actual_path.read_text(encoding="utf-8"))
    current = json.loads(state_path.read_text(encoding="utf-8"))
    history = read_operator_state_history(output_dir)
    if not history:
        raise ValueError("operator_state_history.jsonl is empty")

    current_hash = operator_state_hash(current)
    if current.get("state_hash") != current_hash:
        raise ValueError("current operator_state hash validation failed")
    if history[-1].get("state_hash") != current.get("state_hash"):
        raise ValueError("operator_state_history.jsonl does not match current operator_state.json")

    pending_plan = normalize_pending_order(plan.get("pending_order"))
    if pending_plan is None:
        raise ValueError(f"pre-open plan has no pending order: {plan_path}")
    if not bool(plan.get("action_required")):
        raise ValueError("pre-open plan does not require action")

    pending_status = str(actual.get("pending_status") or "").strip().lower()
    resolution = str(actual.get("resolution") or "").strip().lower()
    if pending_status != "executed" or resolution != "executed":
        raise ValueError("actual_execution must mark pending_status=executed and resolution=executed")

    plan_target = str(pending_plan.get("target_code") or "")
    actual_buy = str(actual.get("buy") or actual.get("target_code") or "")
    if actual_buy and actual_buy != plan_target:
        raise ValueError(f"actual execution buy target {actual_buy} does not match plan target {plan_target}")

    target_weights = actual.get("broker_position_after") or actual.get("target_weights") or plan.get("target_weights") or {}
    if not isinstance(target_weights, dict) or not target_weights:
        target_weights = {plan_target: 1.0}
    current_weights = {str(key): float(value) for key, value in target_weights.items() if float(value) != 0.0}
    if not current_weights:
        current_weights = {plan_target: 1.0}

    current_holding = str(actual.get("current_holding") or plan_target)
    if current_holding not in current_weights:
        current_weights[current_holding] = max(current_weights.values()) if current_weights else 1.0
        total = float(sum(current_weights.values()))
        if total > 0:
            current_weights = {key: float(value) / total for key, value in current_weights.items()}

    pending_before = normalize_pending_order(plan.get("pending_order"))
    if pending_before is None:
        raise ValueError("plan.pending_order is missing")
    pending_before["status"] = "executed"
    pending_before["resolution"] = "executed"
    pending_before["not_executed_reason"] = None

    version, previous_hash = next_operator_state_version(current, {"operator_state_hash_chain_valid": True})
    if previous_hash != current.get("state_hash"):
        raise ValueError("operator state previous hash could not be derived from current state")

    changed_at = now_china_iso()
    change_log = list(current.get("change_log") or [])[-(CHANGE_LOG_MAX_ENTRIES - 1) :]
    change_log.append(
        {
            "changed_at": changed_at,
            "changed_by": "script_record_execution_state",
            "reason": "actual_execution_executed",
            "pending_status": pending_status,
            "resolution": resolution,
            "pass_streak": 0,
            "production_action_allowed": False,
            "source_plan": str(plan_path),
            "source_actual_execution": str(actual_path),
            "state_hash": None,
            "previous_state_hash": previous_hash,
        }
    )
    state = {
        "asof_date": execution_date,
        "asof_type": "post_execution",
        "valid_for_shadow_date": execution_date,
        "valid_for_pre_open_date": execution_date,
        "current_holding": current_holding,
        "current_weights": current_weights,
        "last_trade_date": execution_date,
        "pending_order_before": pending_before,
        "manual_override": False,
        "manual_approval": None,
        "operator_state_version": version,
        "previous_state_hash": previous_hash,
        "state_hash": None,
        "change_log": change_log[-CHANGE_LOG_MAX_ENTRIES:],
        "manual_state_source": f"actual_execution:{actual_path.name}",
        "operator_note": "由实际成交回填推进的正式状态；仅用于审计和后续 shadow，不是手工改账本。",
    }
    state = refresh_operator_state_hash(state)
    state_path.write_text(json.dumps(json_ready(state), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    history_event = {
        "history_event": "record_execution_state",
        "accepted_at": changed_at,
        "source_plan": str(plan_path),
        "source_actual_execution": str(actual_path),
        "valid_for_shadow_date": state.get("valid_for_shadow_date"),
        "valid_for_pre_open_date": state.get("valid_for_pre_open_date"),
        "operator_state_version": state.get("operator_state_version"),
        "state_hash": state.get("state_hash"),
        "previous_state_hash": state.get("previous_state_hash"),
        "shadow_status": "POST_EXECUTION_RECORDED",
        "pass_streak": 0,
        "production_action_allowed": False,
        "operator_state": state,
    }
    write_operator_state_history(output_dir, history_event)
    return {
        "operator_state": str(state_path),
        "history": str(history_path),
        "state_hash": state.get("state_hash"),
        "operator_state_version": state.get("operator_state_version"),
        "execution_date": execution_date,
        "current_holding": current_holding,
    }


def build_acceptance(
    data_checks: dict[str, Any],
    adjustment_check: dict[str, Any],
    production_alignment: dict[str, Any],
    reference_alignment: dict[str, Any],
    state_check: dict[str, Any],
    streak_history_check: dict[str, Any],
    state_warnings: list[str],
    daily_row: dict[str, Any],
    market_data_date: str,
) -> dict[str, Any]:
    filter_reason = str(daily_row.get("filter_reason") or "")
    filter_reason_ok = filter_reason == "not_raw_518880_signal" or filter_reason in FILTER_REASONS_518880
    checks = {
        "data_latest_dates_aligned": bool(data_checks["latest_dates_aligned"]),
        "market_data_is_latest": bool(data_checks["latest_common_date"] == market_data_date),
        "required_etfs_complete": bool(data_checks["all_files_present"]),
        "price_adjustment_510500_checked": bool(adjustment_check.get("pass")),
        "rule_path_explainable": bool(filter_reason_ok),
        "production_replay_alignment": bool(production_alignment.get("pass")),
        "reference_alignment": bool(reference_alignment.get("pass")) if reference_alignment.get("available") else True,
        "state_complete": bool(state_check["state_complete"]),
        "state_not_bootstrapped": "state_bootstrapped_from_reference_not_operator_state" not in state_warnings,
        "state_match": bool(state_check.get("state_match")),
        "state_valid_for_shadow_date": bool(state_check.get("valid_for_shadow_date_matches")),
        "operator_state_hash_chain_valid": bool(state_check.get("operator_state_hash_chain_valid")),
        "pass_streak_history_valid": bool(streak_history_check.get("pass_streak_history_valid")),
    }
    hard_fail_keys = [
        "data_latest_dates_aligned",
        "required_etfs_complete",
        "price_adjustment_510500_checked",
        "rule_path_explainable",
        "production_replay_alignment",
        "reference_alignment",
    ]
    hard_fail = [key for key in hard_fail_keys if not checks[key]]
    warn = [
        key
        for key in [
            "market_data_is_latest",
            "state_complete",
            "state_not_bootstrapped",
            "state_match",
            "state_valid_for_shadow_date",
            "operator_state_hash_chain_valid",
            "pass_streak_history_valid",
        ]
        if not checks[key]
    ]
    if hard_fail:
        status = "FAIL"
    elif warn:
        status = "WARN"
    else:
        status = "PASS"
    extra_warnings = list(state_warnings)
    if streak_history_check.get("pass_streak_history_warning"):
        extra_warnings.append(str(streak_history_check["pass_streak_history_warning"]))
    return {"shadow_status": status, "checks": checks, "hard_failures": hard_fail, "warnings": warn + extra_warnings}


def ledger_row(record: dict[str, Any]) -> dict[str, Any]:
    rule = record["rule_log"]
    state = record["input_state"]
    acceptance = record["acceptance"]
    row = {
        "run_date": record["run_date"],
        "market_data_date": record["market_data_date"],
        "strategy_id": record["strategy_id"],
        "git_commit": record["git_commit"],
        "git_tree_clean": record.get("git_tree_clean"),
        "shadow_status": acceptance["shadow_status"],
        "current_holding": state.get("current_holding"),
        "last_trade_date": state.get("last_trade_date"),
        "days_since_last_trade": record["state_check"].get("days_since_last_trade"),
        "ma200_status": rule.get("ma200_status"),
        "raw_momentum_target": rule.get("raw_momentum_target"),
        "raw_target_mode": rule.get("raw_target_mode"),
        "rulec_triggered": rule.get("rulec_triggered"),
        "rulec_distance_to_ma200": rule.get("rulec_distance_to_ma200"),
        "rulec_boundary_alert": rule.get("rulec_boundary_alert"),
        "daily_stop_signal": rule.get("daily_stop_signal"),
        "min_hold_blocked": rule.get("min_hold_blocked"),
        "min_hold_remaining_days": rule.get("min_hold_remaining_days"),
        "min_hold_skip_detail": rule.get("min_hold_skip_detail"),
        "filter_reason": rule.get("filter_reason"),
        "pending_order_after": json_ready(rule.get("pending_order_after")),
        "final_executable_target": rule.get("final_executable_target"),
        "final_executable_weights": json_ready(rule.get("final_executable_weights")),
        "action_required": rule.get("action_required"),
        "production_action_allowed": record["production_action_allowed"],
        "pass_streak": record["production_governance"].get("pass_streak"),
        "pass_streak_history_valid": record["pass_streak_history_check"].get("pass_streak_history_valid"),
        "streak_reset_reasons": json_ready(record["production_governance"].get("streak_reset_reasons")),
        "state_match": record["state_check"].get("state_match"),
        "current_weights_matches_replay": record["state_check"].get("current_weights_matches_replay"),
        "last_trade_date_matches_replay": record["state_check"].get("last_trade_date_matches_replay"),
        "valid_for_shadow_date_matches": record["state_check"].get("valid_for_shadow_date_matches"),
        "operator_state_hash_valid": record["state_check"].get("operator_state_hash_valid"),
        "operator_state_hash_chain_valid": record["state_check"].get("operator_state_hash_chain_valid"),
        "operator_state_version_valid": record["state_check"].get("operator_state_version_valid"),
        "manual_approval": json_ready(record["production_governance"].get("manual_approval")),
        "auto_inherit_conditions_met": record["operator_workflow"].get("auto_inherit", {}).get(
            "auto_inherit_conditions_met"
        ),
        "pending_max_defer_alert": record["pre_open_plan"].get("pending_max_defer_alert"),
        "pending_deferred_count": record["pre_open_plan"].get("pending_deferred_count"),
        "suggested_operator_state_path": record["operator_workflow"].get("suggested_operator_state_path"),
        "data_source": rule.get("data_source"),
        "price_adjustment_verified": rule.get("price_adjustment_verified"),
    }
    return json_ready(row)


def csv_cell(value: Any) -> Any:
    value = json_ready(value)
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    if value is None:
        return ""
    return value


def upsert_ledgers(output_dir: Path, record: dict[str, Any]) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = output_dir / "shadow_ledger.jsonl"
    rows: dict[tuple[str, str], dict[str, Any]] = {}
    if jsonl_path.exists():
        for line in jsonl_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            item = json.loads(line)
            rows[(str(item.get("market_data_date")), str(item.get("run_date")))] = item
    key = (record["market_data_date"], record["run_date"])
    rows[key] = ledger_row(record)
    ordered = [rows[key_] for key_ in sorted(rows)]
    with jsonl_path.open("w", encoding="utf-8") as f:
        for item in ordered:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")

    csv_path = output_dir / "shadow_ledger.csv"
    fieldnames = sorted({key for item in ordered for key in item.keys()})
    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for item in ordered:
            writer.writerow({key: csv_cell(item.get(key)) for key in fieldnames})


def format_pct(value: Any) -> str:
    num = finite_float(value)
    return "" if num is None else f"{num * 100:.2f}%"


ACCEPTANCE_LABELS = {
    "data_latest_dates_aligned": "ETF 最新日期一致",
    "market_data_is_latest": "本次 market_data_date 为最新共同日期",
    "required_etfs_complete": "必需 ETF 数据完整",
    "price_adjustment_510500_checked": "510500 复权治理已核对",
    "rule_path_explainable": "规则路径可解释",
    "production_replay_alignment": "生产回放对齐",
    "reference_alignment": "冻结基线对齐",
    "state_complete": "operator_state 字段完整",
    "state_not_bootstrapped": "未使用 bootstrap 状态",
    "state_match": "operator_state 与 replay 状态匹配",
    "state_valid_for_shadow_date": "operator_state 日期适用于本次 shadow",
    "operator_state_hash_chain_valid": "operator_state hash/history 链有效",
    "pass_streak_history_valid": "pass_streak 历史快照一致",
}

PRODUCTION_CONDITION_LABELS = {
    "shadow_status_pass": "shadow 状态为 PASS",
    "state_match": "状态匹配",
    "operator_state_hash_chain_valid": "状态 hash/history 链有效",
    "not_blocked_by_t1": "无 T+1 阻断",
    "no_pending_order_after": "无待执行 pending",
    "no_manual_override": "无人工 override",
    "pass_streak_met": "连续 PASS 天数达到门槛",
    "manual_approval_valid": "人工授权有效",
}


def bool_text(value: Any) -> str:
    return "是" if bool(value) else "否"


def labeled_checks(checks: dict[str, Any], labels: dict[str, str]) -> list[str]:
    return [f"- {labels.get(key, key)} (`{key}`): `{str(value).lower()}`" for key, value in checks.items()]


def display_operator_note(value: Any) -> str:
    note = "" if value is None else str(value)
    translations = {
        "Bootstrap from frozen replay; audit-only, not a broker/operator state record.": "从冻结回放 bootstrap 生成；仅供审计，不是券商或操作员确认的正式状态。",
        "Suggested by shadow run; promote explicitly with --accept-state or --init-state.": "由 shadow run 生成的建议状态；需用 --accept-state 或 --init-state 显式提升为正式状态。",
    }
    return translations.get(note, note)


def write_report(output_dir: Path, record: dict[str, Any]) -> Path:
    rule = record["rule_log"]
    acceptance = record["acceptance"]
    state = record["input_state"]
    state_check = record["state_check"]
    prod_allowed = record["production_action_allowed"]
    production_gate = record["production_governance"]
    operator_workflow = record["operator_workflow"]
    pending_after = rule.get("pending_order_after")
    lines = [
        f"# D100 RuleC_clean Shadow 执行审计日报 {record['market_data_date']}",
        "",
        f"- 运行日期 (`run_date`): `{record['run_date']}`",
        f"- 数据日期 (`market_data_date`): `{record['market_data_date']}`",
        f"- 策略 ID (`strategy_id`): `{record['strategy_id']}`",
        f"- 冻结基线: `{BASELINE_ID}`",
        f"- 代码提交 (`git_commit`): `{record['git_commit']}`",
        f"- Git 工作树干净 (`git_tree_clean`): `{record.get('git_tree_clean')}`",
        f"- Shadow 状态: `{acceptance['shadow_status']}`",
        f"- 是否允许生产动作: `{str(prod_allowed).lower()}`",
        "",
        "## 输入状态",
        "",
        f"- 当前持仓 (`current_holding`): `{state.get('current_holding')}`",
        f"- 当前权重 (`current_weights`): `{json.dumps(json_ready(state.get('current_weights')), ensure_ascii=False)}`",
        f"- 上次交易日 (`last_trade_date`): `{state.get('last_trade_date')}`",
        f"- 距上次交易日数: `{state_check.get('days_since_last_trade')}`",
        f"- 开盘前 pending (`pending_order_before`): `{json.dumps(json_ready(state.get('pending_order_before')), ensure_ascii=False)}`",
        f"- 状态适用 shadow 日期 (`valid_for_shadow_date`): `{state.get('valid_for_shadow_date')}`",
        f"- 日期是否匹配: `{str(state_check.get('valid_for_shadow_date_matches')).lower()}`",
        f"- 状态是否匹配 replay: `{str(state_check.get('state_match')).lower()}`",
        f"- 状态 hash 是否有效: `{str(state_check.get('operator_state_hash_valid')).lower()}`",
        f"- 状态 hash/history 链是否有效: `{str(state_check.get('operator_state_hash_chain_valid')).lower()}`",
        f"- 状态来源 (`manual_state_source`): `{state.get('manual_state_source')}`",
        f"- 操作员备注: {display_operator_note(state.get('operator_note'))}",
        f"- 数据源: `{rule.get('data_source')}`",
        f"- 复权核对通过: `{str(rule.get('price_adjustment_verified')).lower()}`",
        "",
        "## 规则路径",
        "",
        f"- MA200: 收盘 `{rule.get('ma200_close')}`, MA200 `{rule.get('ma200_value')}`, 状态 `{rule.get('ma200_status')}`",
        f"- 原始动量目标: `{rule.get('raw_momentum_target')}` {rule.get('raw_momentum_target_name') or ''} / 模式 `{rule.get('raw_target_mode')}`",
        f"- RuleC: 触发 `{str(rule.get('rulec_triggered')).lower()}`, 距 MA200 `{format_pct(rule.get('rulec_distance_to_ma200'))}`, 边界提醒 `{str(rule.get('rulec_boundary_alert')).lower()}`, 权重 `{json.dumps(json_ready(rule.get('rulec_target_weights')), ensure_ascii=False)}`",
        f"- 单日止损: 信号 `{str(rule.get('daily_stop_signal')).lower()}`, 建仓日豁免 `{str(rule.get('daily_stop_entry_day_exempt')).lower()}`, 候选退出目标 `{rule.get('daily_stop_exit_candidate')}`",
        f"- 最小持仓: 阻断 `{str(rule.get('min_hold_blocked')).lower()}`, 剩余天数 `{rule.get('min_hold_remaining_days')}`",
        f"- 最小持仓细节: `{json.dumps(json_ready(rule.get('min_hold_skip_detail')), ensure_ascii=False)}`",
        f"- 518880 过滤原因: `{rule.get('filter_reason')}`",
        f"- 收盘后 pending (`pending_order_after`): `{json.dumps(json_ready(pending_after), ensure_ascii=False)}`",
        f"- 最终可执行目标: `{rule.get('final_executable_target')}` {rule.get('final_executable_target_name') or ''}",
        f"- 最终可执行权重: `{json.dumps(json_ready(rule.get('final_executable_weights')), ensure_ascii=False)}`",
        f"- 是否需要动作 (`action_required`): `{str(rule.get('action_required')).lower()}`",
        "",
        "## 验收检查",
        "",
    ]
    lines.extend(labeled_checks(acceptance["checks"], ACCEPTANCE_LABELS))
    if acceptance["hard_failures"]:
        lines.extend(["", "硬失败项:"])
        lines.extend(f"- `{item}`" for item in acceptance["hard_failures"])
    if acceptance["warnings"]:
        lines.extend(["", "警告项:"])
        lines.extend(f"- `{item}`" for item in acceptance["warnings"])
    lines.extend(
        [
            "",
            "## 对齐结果",
            "",
            f"- 生产回放对齐: `{json.dumps(json_ready(record['production_alignment']), ensure_ascii=False)}`",
            f"- 冻结参考对齐: `{json.dumps(json_ready(record['reference_alignment']), ensure_ascii=False)}`",
            "",
            "## 生产授权门槛",
            "",
            f"- 连续 PASS 天数 (`pass_streak`): `{production_gate.get('pass_streak')}`",
            f"- streak 重置原因: `{json.dumps(json_ready(production_gate.get('streak_reset_reasons')), ensure_ascii=False)}`",
            f"- 人工授权状态: `{json.dumps(json_ready(production_gate.get('manual_approval')), ensure_ascii=False)}`",
            "",
            "生产授权条件:",
        ]
    )
    lines.extend(labeled_checks(production_gate.get("conditions") or {}, PRODUCTION_CONDITION_LABELS))
    if production_gate.get("blocking_reasons"):
        lines.extend(["", "生产授权阻断原因:"])
        lines.extend(f"- `{item}`" for item in production_gate["blocking_reasons"])
    lines.extend(
        [
            "",
            "## 操作流程",
            "",
            f"- 自动继承判定: `{json.dumps(json_ready(operator_workflow.get('auto_inherit')), ensure_ascii=False)}`",
            f"- 建议状态文件: `{operator_workflow.get('suggested_operator_state_path')}`",
            f"- 次日开盘计划: `{operator_workflow.get('pre_open_plan_path')}`",
            f"- 实际执行回填: `{json.dumps(json_ready(record.get('actual_execution')), ensure_ascii=False)}`",
            "",
            "## 治理说明",
            "",
            "- 本 shadow run 只审计执行一致性。",
            "- 本流程不扩 ETF 池、不新增风控机制、不调整 20 日动量窗口。",
            "- 浏览器 localStorage 不是审计源；本脚本生成的 JSON/JSONL/CSV/Markdown 才是权威记录。",
        ]
    )
    report_path = output_dir / f"shadow_report_{record['market_data_date']}.md"
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    return report_path


def write_outputs(output_dir: Path, record: dict[str, Any], replay: ShadowReplay, replay_days: int) -> dict[str, str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    date_part = record["market_data_date"]
    pre_open_path = output_dir / f"pre_open_plan_{record['pre_open_plan']['plan_date']}.json"
    suggested_path = None
    suggested_payload = record["operator_workflow"].get("suggested_operator_state")
    if suggested_payload is not None:
        suggested_date = suggested_payload["operator_state"]["valid_for_shadow_date"]
        suggested_path = suggested_state_path(output_dir, suggested_date)
        record["operator_workflow"]["suggested_operator_state_path"] = str(suggested_path)

    daily_path = output_dir / f"shadow_daily_{date_part}.json"
    with daily_path.open("w", encoding="utf-8") as f:
        json.dump(json_ready(record), f, ensure_ascii=False, indent=2)
    with pre_open_path.open("w", encoding="utf-8") as f:
        json.dump(json_ready(record["pre_open_plan"]), f, ensure_ascii=False, indent=2)
    if suggested_payload is not None and suggested_path is not None:
        with suggested_path.open("w", encoding="utf-8") as f:
            json.dump(json_ready(suggested_payload), f, ensure_ascii=False, indent=2)
    upsert_ledgers(output_dir, record)
    report_path = write_report(output_dir, record)
    replay_path = output_dir / "shadow_replay_recent.csv"
    replay.daily.tail(max(replay_days, 1)).to_csv(replay_path, index=False, encoding="utf-8-sig")
    return {
        "daily_json": str(daily_path),
        "ledger_jsonl": str(output_dir / "shadow_ledger.jsonl"),
        "ledger_csv": str(output_dir / "shadow_ledger.csv"),
        "report_md": str(report_path),
        "pre_open_plan_json": str(pre_open_path),
        "suggested_operator_state_json": str(suggested_path) if suggested_path else "",
        "recent_replay_csv": str(replay_path),
    }


def main() -> None:
    args = parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    state_actions = [bool(args.accept_state), bool(args.init_state), bool(args.record_execution_state)]
    if sum(state_actions) > 1:
        raise ValueError("--accept-state, --init-state, and --record-execution-state are mutually exclusive")
    if args.accept_state:
        result = promote_suggested_state(args.output_dir, str(args.accept_state), init=False)
        print("=== D shadow state accepted ===")
        for key, value in result.items():
            print(f"{key}={value}")
        return
    if args.init_state:
        result = promote_suggested_state(args.output_dir, str(args.init_state), init=True)
        print("=== D shadow state initialized ===")
        for key, value in result.items():
            print(f"{key}={value}")
        return
    if args.record_execution_state:
        result = record_execution_state(args.output_dir, str(args.record_execution_state))
        print("=== D shadow execution state recorded ===")
        for key, value in result.items():
            print(f"{key}={value}")
        return

    coverage, data_checks, full_price_calendar = inspect_price_data(args.price_dir)
    if args.market_data_date is None:
        if not data_checks["latest_common_date"]:
            raise ValueError(f"ETF latest dates are not aligned: {data_checks['latest_dates']}")
        market_data_date = pd.Timestamp(data_checks["latest_common_date"])
    else:
        market_data_date = pd.Timestamp(args.market_data_date)
    market_data_date_text = market_data_date.date().isoformat()

    start = pd.Timestamp(START_DATE)
    open_panel, close_panel = load_price_panel(args.price_dir, start, market_data_date)
    next_shadow_date = next_business_date(market_data_date, full_price_calendar)
    replay = run_shadow_replay(
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=market_data_date,
        momentum_window=MOMENTUM_WINDOW,
        cost_one_way=COST_ONE_WAY,
        initial_capital=INITIAL_CAPITAL,
    )
    daily_row = json_ready(replay.daily.iloc[-1].to_dict())
    state, state_warnings = load_shadow_state(args, daily_row, replay, market_data_date_text, next_shadow_date)
    state_check = state_checks(state, daily_row, close_panel.index, market_data_date, next_shadow_date, args.output_dir)
    streak_history_check = history_pass_streak_check(args.output_dir, market_data_date_text)
    adjustment_check = check_price_adjustments(args.price_dir)
    daily_row["data_source"] = DATA_SOURCE_LABEL
    daily_row["price_adjustment_verified"] = bool(adjustment_check.get("pass"))
    production_alignment = compare_replay_to_production(
        replay,
        open_panel,
        close_panel,
        start,
        market_data_date,
        MOMENTUM_WINDOW,
        COST_ONE_WAY,
        INITIAL_CAPITAL,
    )
    reference_alignment = compare_to_reference(replay, market_data_date)
    acceptance = build_acceptance(
        data_checks=data_checks,
        adjustment_check=adjustment_check,
        production_alignment=production_alignment,
        reference_alignment=reference_alignment,
        state_check=state_check,
        streak_history_check=streak_history_check,
        state_warnings=state_warnings,
        daily_row=daily_row,
        market_data_date=market_data_date_text,
    )
    production_gate = production_governance(
        args.output_dir,
        market_data_date_text,
        acceptance,
        state,
        state_check,
        streak_history_check,
        daily_row,
        state_warnings,
    )
    production_action_allowed = bool(production_gate["production_action_allowed"])
    actual_execution = load_actual_execution(args.output_dir, market_data_date_text)
    pre_open_plan = build_pre_open_plan(market_data_date_text, next_shadow_date, daily_row, state, actual_execution)
    auto_inherit = auto_inherit_conditions(acceptance, state_warnings, state_check, daily_row)
    suggested_operator_state = build_suggested_operator_state(
        run_date=str(args.run_date),
        market_data_date=market_data_date_text,
        next_shadow_date=next_shadow_date,
        state=state,
        state_check=state_check,
        daily_row=daily_row,
        acceptance=acceptance,
        production_gate=production_gate,
        auto_inherit=auto_inherit,
        output_dir=args.output_dir,
    )
    operator_workflow = {
        "operator_state_file": str(args.output_dir / OPERATOR_STATE_FILE),
        "operator_state_history_file": str(args.output_dir / OPERATOR_STATE_HISTORY_FILE),
        "auto_inherit": auto_inherit,
        "suggested_operator_state": suggested_operator_state,
        "suggested_operator_state_path": None,
        "pre_open_plan_path": str(args.output_dir / f"pre_open_plan_{next_shadow_date}.json"),
        "operator_state_write_policy": "shadow_run_read_only_accept_state_required",
    }
    record = {
        "run_date": str(args.run_date),
        "market_data_date": market_data_date_text,
        "next_shadow_date": next_shadow_date,
        "strategy_id": STRATEGY_ID,
        "baseline_id": BASELINE_ID,
        "git_commit": git_commit(),
        "git_tree_clean": git_tree_clean(),
        "data_price_dir": str(args.price_dir),
        "output_dir": str(args.output_dir),
        "input_state": json_ready(state),
        "state_check": json_ready(state_check),
        "pass_streak_history_check": json_ready(streak_history_check),
        "data_coverage": json_ready(coverage.to_dict(orient="records")),
        "data_checks": json_ready(data_checks),
        "price_adjustment_check": json_ready(adjustment_check),
        "rule_log": daily_row,
        "summary": json_ready(replay.summary),
        "production_alignment": json_ready(production_alignment),
        "reference_alignment": json_ready(reference_alignment),
        "acceptance": json_ready(acceptance),
        "production_governance": json_ready(production_gate),
        "production_action_allowed": production_action_allowed,
        "actual_execution": json_ready(actual_execution),
        "pre_open_plan": json_ready(pre_open_plan),
        "operator_workflow": json_ready(operator_workflow),
    }
    outputs = write_outputs(args.output_dir, record, replay, args.replay_days)
    print("=== D shadow run ===")
    target_code = daily_row.get("final_executable_target")
    target_label = target_name(target_code) if target_code else None
    action_comment = "需要动作：查看下一交易日 pre_open_plan" if daily_row.get("action_required") else "无交易动作：可按 suggested state 推进"
    prod_comment = "自动生产放行：是" if production_action_allowed else "自动生产放行：否，需人工复核/授权"
    print(f"market_data_date={record['market_data_date']} （行情日期：本次用哪天收盘数据审计）")
    print(f"shadow_status={acceptance['shadow_status']} （PASS=检查通过；WARN/FAIL=先停下来复核）")
    print(f"final_executable_target={target_code} （最终目标持仓：{target_label or '无'}）")
    print(f"action_required={daily_row.get('action_required')} （{action_comment}）")
    print(f"production_action_allowed={production_action_allowed} （{prod_comment}）")
    print("outputs:")
    for key, value in outputs.items():
        print(f"  {key}: {value}")


if __name__ == "__main__":
    main()
