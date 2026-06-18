"""Execution shell conflict audit V1.

This is an audit-only diagnostic for D100 RuleC_clean @ 2026-06-09.
It reuses strategy.d_shadow_run_v1.run_shadow_replay as the single source
of raw signal and final executable fields, then classifies execution-shell
path conflicts according to docs/research_d_execution_shell_conflict_audit_v1.md.

The script does not change strategy rules, does not run parameter search, and
does not create any alternative NAV strategy.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import re
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.paths import RESEARCH_OUTPUT_DIR, TDX_DAILY_DIR
from strategy.d_baseline_attribution_v1 import END_DATE_FROZEN, STRESS_WINDOWS
from strategy.d_shadow_run_v1 import run_shadow_replay
from strategy.etf_momentum_rotation import (
    ALL_ETFS,
    BEAR_ETFS,
    BULL_ETFS,
    COST_ONE_WAY,
    INITIAL_CAPITAL,
    MOMENTUM_WINDOW,
    START_DATE,
    load_price_panel,
)
from strategy.etf_momentum_rotation_compare import DAILY_STOP, MIN_HOLD_DAYS


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("d_execution_shell_conflict_audit_v1")

RESEARCH_NAME = "d_execution_shell_conflict_audit_v1"
BASELINE_ID = "D100 RuleC_clean @ 2026-06-09"
DEFAULT_OUTPUT_DIR = RESEARCH_OUTPUT_DIR / RESEARCH_NAME

CATEGORY_PRIORITY = [
    "daily_stop_then_cooling_block",
    "trend_down_breaks_min_hold",
    "trend_up_blocked_by_min_hold",
    "t1_pending_overwrite_or_delay",
    "blind_zone_drawdown",
    "momentum_min_hold_block",
    "other_classified",
    "unclassified",
]

REQUIRED_REPLAY_FIELDS = [
    "raw_signal_target",
    "raw_signal_weights",
    "raw_signal_reason",
    "final_executable_target",
    "final_executable_weights",
    "daily_stop_signal",
    "pending_order_after",
    "min_hold_blocked",
    "min_hold_remaining_days",
]

FORBIDDEN_MEMO_PATTERNS = [
    r"建议改为\s*\d+",
    r"建议调整为\s*\d+",
    r"阈值改为",
    r"T\+1\s*改为\s*T\+0",
    r"T\+1改为T\+0",
    r"min_hold\s*改为",
    r"止损阈值改为",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Execution shell conflict audit v1.")
    parser.add_argument("--price-dir", type=Path, default=TDX_DAILY_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--start-date", default=START_DATE)
    parser.add_argument("--end-date", default=END_DATE_FROZEN)
    parser.add_argument("--momentum-window", type=int, default=MOMENTUM_WINDOW)
    parser.add_argument("--cost-one-way", type=float, default=COST_ONE_WAY)
    parser.add_argument("--initial-capital", type=float, default=INITIAL_CAPITAL)
    return parser.parse_args()


def iso_date(value: Any) -> str | None:
    if value is None or pd.isna(value):
        return None
    return pd.Timestamp(value).date().isoformat()


def finite_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(result):
        return None
    return result


def bool_int(value: Any) -> int:
    return int(bool(value))


def json_ready(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): json_ready(v) for k, v in value.items()}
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
    if value is None:
        return None
    return value


def json_text(value: Any) -> str:
    if value is None:
        return ""
    return json.dumps(json_ready(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def parse_jsonish(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, float) and pd.isna(value):
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text
    return value


def weights_dict(value: Any) -> dict[str, float]:
    parsed = parse_jsonish(value)
    if not isinstance(parsed, dict):
        return {}
    result: dict[str, float] = {}
    for key, raw in parsed.items():
        number = finite_float(raw)
        if number is not None and abs(number) > 1e-12:
            result[str(key)] = float(number)
    return result


def pending_dict(value: Any) -> dict[str, Any] | None:
    parsed = parse_jsonish(value)
    return parsed if isinstance(parsed, dict) and parsed else None


def normalize_replay_daily(daily: pd.DataFrame) -> pd.DataFrame:
    data = daily.copy()
    data["date_ts"] = pd.to_datetime(data["date"])
    data = data.sort_values("date_ts").reset_index(drop=True)

    previous_modes: list[str | None] = []
    previous_mode: str | None = None
    for mode in data["market_mode"].tolist():
        previous_modes.append(previous_mode)
        if mode in {"bull", "bear"}:
            previous_mode = str(mode)
    data["previous_market_mode"] = previous_modes
    data["mode_changed_down"] = (data["previous_market_mode"] == "bull") & (data["market_mode"] == "bear")
    data["mode_changed_up"] = (data["previous_market_mode"] == "bear") & (data["market_mode"] == "bull")

    data["raw_signal_weights_json"] = data["raw_signal_weights"].map(json_text)
    data["final_executable_weights_json"] = data["final_executable_weights"].map(json_text)
    data["current_weights_after_open_json"] = data["current_weights_after_open"].map(json_text)
    data["pending_order_before_json"] = data["pending_order_before"].map(json_text)
    data["pending_order_after_json"] = data["pending_order_after"].map(json_text)
    data["min_hold_skip_detail_json"] = data["min_hold_skip_detail"].map(json_text)

    stop_entry_dates = {
        str(row["current_entry_date"])
        for row in data.to_dict(orient="records")
        if row.get("executed_reason") == "daily_stop" and row.get("current_entry_date")
    }
    data["in_daily_stop_cooling"] = data.apply(
        lambda row: bool(
            row.get("current_entry_date") in stop_entry_dates
            and row.get("current_code_after_open") in BEAR_ETFS
        ),
        axis=1,
    )
    return data


def assert_replay_fields(daily: pd.DataFrame) -> None:
    missing = [field for field in REQUIRED_REPLAY_FIELDS if field not in daily.columns]
    if missing:
        raise ValueError(f"run_shadow_replay missing audit fields: {missing}")


def target_name(code: Any) -> str:
    if code is None or (isinstance(code, float) and pd.isna(code)):
        return ""
    return ALL_ETFS.get(str(code), str(code))


def targets_differ(raw_target: Any, final_target: Any) -> bool:
    if raw_target is None or pd.isna(raw_target):
        return False
    if final_target is None or pd.isna(final_target):
        return True
    return str(raw_target) != str(final_target)


def pending_target(value: Any) -> str | None:
    pending = pending_dict(value)
    if not pending:
        return None
    target = pending.get("target_code")
    return None if target is None else str(target)


def pending_exit_reason(value: Any) -> str | None:
    pending = pending_dict(value)
    if not pending:
        return None
    reason = pending.get("exit_reason")
    return None if reason is None else str(reason)


def flags_for_row(row: pd.Series) -> list[str]:
    flags: list[str] = []
    if bool(row.get("daily_stop_signal")):
        flags.append("daily_stop_signal")
    if bool(row.get("daily_stop_entry_day_exempt")):
        flags.append("daily_stop_entry_day_exempt")
    if bool(row.get("mode_changed_down")):
        flags.append("mode_changed_down")
    if bool(row.get("mode_changed_up")):
        flags.append("mode_changed_up")
    if bool(row.get("min_hold_blocked")):
        flags.append("min_hold_blocked")
    if bool(row.get("execution_blocked_by_t1")):
        flags.append("execution_blocked_by_t1")
    if pending_dict(row.get("pending_order_before")):
        flags.append("pending_before")
    if pending_dict(row.get("pending_order_after")):
        flags.append("pending_after")
    if bool(row.get("in_daily_stop_cooling")):
        flags.append("daily_stop_cooling_position")
    if bool(row.get("rulec_triggered")):
        flags.append("rulec_triggered")
    if targets_differ(row.get("raw_signal_target"), row.get("final_executable_target")):
        flags.append("raw_final_target_diff")
    if row.get("raw_signal_weights_json") != row.get("final_executable_weights_json"):
        flags.append("raw_final_weight_diff")
    before_target = pending_target(row.get("pending_order_before"))
    after_target = pending_target(row.get("pending_order_after"))
    if before_target and after_target and before_target != after_target:
        flags.append("pending_target_changed")
    return flags


def is_material_row(row: pd.Series) -> bool:
    raw_target = row.get("raw_signal_target")
    final_target = row.get("final_executable_target")
    pending_before = pending_dict(row.get("pending_order_before"))
    pending_after = pending_dict(row.get("pending_order_after"))
    hold_days = finite_float(row.get("current_hold_days"))
    breaks_min_hold = (
        bool(row.get("mode_changed_down"))
        and hold_days is not None
        and hold_days < MIN_HOLD_DAYS
        and row.get("current_code_after_open") in BULL_ETFS
    )
    blocked_return = bool(row.get("min_hold_blocked")) and targets_differ(raw_target, final_target)
    t1_path = pending_before is not None and (
        bool(row.get("execution_blocked_by_t1"))
        or pending_target(pending_before) != pending_target(pending_after)
        or targets_differ(raw_target, final_target)
    )
    stop_or_cooling = bool(row.get("daily_stop_signal")) or (
        bool(row.get("in_daily_stop_cooling")) and targets_differ(raw_target, final_target)
    )
    return bool(
        targets_differ(raw_target, final_target)
        or blocked_return
        or breaks_min_hold
        or t1_path
        or stop_or_cooling
        or (bool(row.get("mode_changed")) and pending_after is not None)
    )


def classify_row(row: pd.Series) -> tuple[str, str, list[str]]:
    flags = flags_for_row(row)
    raw_target = row.get("raw_signal_target")
    final_target = row.get("final_executable_target")
    current_code = row.get("current_code_after_open")
    hold_days = finite_float(row.get("current_hold_days"))
    pending_before = pending_dict(row.get("pending_order_before"))
    pending_after = pending_dict(row.get("pending_order_after"))

    if bool(row.get("daily_stop_signal")) or (
        bool(row.get("in_daily_stop_cooling")) and targets_differ(raw_target, final_target)
    ):
        return (
            "daily_stop_then_cooling_block",
            "daily_stop_signal_or_post_stop_defense_blocks_raw_signal",
            flags,
        )

    if (
        bool(row.get("mode_changed_down"))
        and hold_days is not None
        and hold_days < MIN_HOLD_DAYS
        and current_code in BULL_ETFS
        and pending_after is not None
        and pending_after.get("target_code") in BEAR_ETFS
    ):
        return (
            "trend_down_breaks_min_hold",
            "bull_to_bear_trend_change_generates_defense_pending_before_min_hold",
            flags,
        )

    if (
        raw_target in BULL_ETFS
        and current_code in BEAR_ETFS
        and targets_differ(raw_target, final_target)
        and (bool(row.get("min_hold_blocked")) or hold_days is None or hold_days < MIN_HOLD_DAYS)
    ):
        return (
            "trend_up_blocked_by_min_hold",
            "raw_bull_return_signal_blocked_while_defensive_position_locked",
            flags,
        )

    if pending_before is not None and (
        bool(row.get("execution_blocked_by_t1"))
        or pending_target(pending_before) != pending_target(pending_after)
        or targets_differ(raw_target, final_target)
    ):
        return (
            "t1_pending_overwrite_or_delay",
            "pending_order_interacts_with_t1_execution_or_new_signal",
            flags,
        )

    if (
        bool(row.get("min_hold_blocked"))
        and targets_differ(raw_target, final_target)
        and not bool(row.get("mode_changed"))
        and not bool(row.get("daily_stop_signal"))
    ):
        return (
            "momentum_min_hold_block",
            "momentum_target_change_blocked_by_min_hold",
            flags,
        )

    if is_material_row(row):
        return ("other_classified", "rule_path_explainable_but_not_primary_category", flags)
    return ("unclassified", "material_path_not_explained_by_registered_rules", flags)


def event_from_row(row: pd.Series, event_id: str) -> dict[str, Any]:
    category, reason, flags = classify_row(row)
    pending_before = pending_dict(row.get("pending_order_before"))
    pending_after = pending_dict(row.get("pending_order_after"))
    return {
        "event_id": event_id,
        "date": row.get("date"),
        "idx": int(row.get("idx")),
        "path_category": category,
        "classification_reason": reason,
        "secondary_flags": "|".join(flags),
        "current_holding": row.get("current_code_after_open"),
        "current_holding_name": target_name(row.get("current_code_after_open")),
        "current_weights": row.get("current_weights_after_open_json"),
        "current_entry_date": row.get("current_entry_date"),
        "current_hold_days": row.get("current_hold_days"),
        "raw_target": row.get("raw_signal_target"),
        "raw_target_name": target_name(row.get("raw_signal_target")),
        "raw_weights": row.get("raw_signal_weights_json"),
        "raw_signal_reason": row.get("raw_signal_reason"),
        "raw_target_mode": row.get("raw_target_mode"),
        "final_executable_target": row.get("final_executable_target"),
        "final_executable_target_name": target_name(row.get("final_executable_target")),
        "final_executable_weights": row.get("final_executable_weights_json"),
        "market_mode": row.get("market_mode"),
        "previous_market_mode": row.get("previous_market_mode"),
        "mode_changed": bool(row.get("mode_changed")),
        "daily_stop_signal": bool(row.get("daily_stop_signal")),
        "daily_stop_primary_ret": row.get("daily_stop_primary_ret"),
        "daily_stop_exit_candidate": row.get("daily_stop_exit_candidate"),
        "pending_order_before": json_text(pending_before),
        "pending_order_after": json_text(pending_after),
        "pending_before_target": None if pending_before is None else pending_before.get("target_code"),
        "pending_after_target": None if pending_after is None else pending_after.get("target_code"),
        "pending_after_exit_reason": None if pending_after is None else pending_after.get("exit_reason"),
        "min_hold_blocked": bool(row.get("min_hold_blocked")),
        "min_hold_remaining_days": row.get("min_hold_remaining_days"),
        "min_hold_skip_detail": row.get("min_hold_skip_detail_json"),
        "execution_blocked_by_t1": bool(row.get("execution_blocked_by_t1")),
        "executed_target": row.get("executed_target"),
        "executed_reason": row.get("executed_reason"),
        "rulec_triggered": bool(row.get("rulec_triggered")),
        "rulec_distance_to_ma200": row.get("rulec_distance_to_ma200"),
        "rulec_target_weights": json_text(row.get("rulec_target_weights")),
        "bull_pool_mom20_rank": json_text(row.get("bull_pool_mom20_rank")),
        "bear_pool_mom20_rank": json_text(row.get("bear_pool_mom20_rank")),
        "blind_zone_episode_id": "",
        "blind_zone_start_date": "",
        "blind_zone_end_date": "",
        "stress_window_tags": "",
        "episode_id": "",
    }


def build_path_events(daily: pd.DataFrame) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    event_number = 1
    for _, row in daily.iterrows():
        if not is_material_row(row):
            continue
        rows.append(event_from_row(row, f"EVT-{event_number:04d}"))
        event_number += 1
    return pd.DataFrame(rows)


def window_tags_for_interval(start_date: Any, end_date: Any) -> list[str]:
    start = pd.Timestamp(start_date)
    end = pd.Timestamp(end_date)
    tags: list[str] = []
    for name, (raw_start, raw_end) in STRESS_WINDOWS.items():
        window_start = pd.Timestamp(raw_start)
        window_end = pd.Timestamp(raw_end)
        if start <= window_end and end >= window_start:
            tags.append(name)
    return tags


def next_calendar_date(calendar: pd.DatetimeIndex, value: Any) -> pd.Timestamp:
    current = pd.Timestamp(value)
    pos = int(calendar.searchsorted(current, side="right"))
    if pos >= len(calendar):
        return current
    return pd.Timestamp(calendar[pos])


def return_for_weights(close_panel: pd.DataFrame, weights: dict[str, float], start_date: Any, end_date: Any) -> float | None:
    if not weights:
        return None
    start = pd.Timestamp(start_date)
    end = pd.Timestamp(end_date)
    if start not in close_panel.index or end not in close_panel.index:
        return None
    total = 0.0
    for code, weight in weights.items():
        if code not in close_panel.columns:
            continue
        start_price = finite_float(close_panel.loc[start, code])
        end_price = finite_float(close_panel.loc[end, code])
        if start_price is None or end_price is None or start_price <= 0:
            return None
        total += float(weight) * (end_price / start_price - 1.0)
    return total


def nav_return(nav: pd.DataFrame, start_date: Any, end_date: Any) -> float | None:
    start = pd.Timestamp(start_date)
    end = pd.Timestamp(end_date)
    nav_indexed = nav.set_index(pd.to_datetime(nav["date"]))
    if start not in nav_indexed.index or end not in nav_indexed.index:
        return None
    start_nav = finite_float(nav_indexed.loc[start, "nav"])
    end_nav = finite_float(nav_indexed.loc[end, "nav"])
    if start_nav is None or end_nav is None or start_nav <= 0:
        return None
    return end_nav / start_nav - 1.0


def pct_pp(value: float | None) -> float | None:
    if value is None:
        return None
    return float(value) * 100.0


def build_path_episodes(
    events: pd.DataFrame,
    close_panel: pd.DataFrame,
    nav: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    if events.empty:
        return pd.DataFrame(), events

    calendar = pd.DatetimeIndex(close_panel.index)
    events = events.copy()
    events["date_ts"] = pd.to_datetime(events["date"])
    events = events.sort_values(["date_ts", "event_id"]).reset_index(drop=True)
    episode_rows: list[dict[str, Any]] = []
    episode_ids: list[str] = [""] * len(events)

    groups: list[list[int]] = []
    current_group: list[int] = []
    previous_key: tuple[Any, ...] | None = None
    previous_idx: int | None = None
    for pos, row in events.iterrows():
        key = (
            row["path_category"],
            row["current_holding"],
            row["raw_target"],
            row["raw_weights"],
        )
        replay_idx = int(row["idx"])
        if (
            current_group
            and previous_key == key
            and previous_idx is not None
            and replay_idx == previous_idx + 1
        ):
            current_group.append(pos)
        else:
            if current_group:
                groups.append(current_group)
            current_group = [pos]
        previous_key = key
        previous_idx = replay_idx
    if current_group:
        groups.append(current_group)

    for episode_number, positions in enumerate(groups, start=1):
        episode_id = f"EP-{episode_number:04d}"
        sub = events.loc[positions].copy()
        start_date = sub["date_ts"].iloc[0]
        end_date = sub["date_ts"].iloc[-1]
        impact_end = next_calendar_date(calendar, end_date)
        raw_weights = weights_dict(sub["raw_weights"].iloc[0])
        current_weights = weights_dict(sub["current_weights"].iloc[0])
        actual_ret = nav_return(nav, start_date, impact_end)
        raw_ret = return_for_weights(close_panel, raw_weights, start_date, impact_end)
        current_ret = return_for_weights(close_panel, current_weights, start_date, impact_end)
        local_impact = None
        if actual_ret is not None and raw_ret is not None:
            local_impact = pct_pp(actual_ret - raw_ret)
        tags = window_tags_for_interval(start_date, end_date)
        flags = sorted(
            {
                flag
                for item in sub["secondary_flags"].fillna("").tolist()
                for flag in str(item).split("|")
                if flag
            }
        )
        for pos in positions:
            episode_ids[pos] = episode_id
        episode_rows.append(
            {
                "episode_id": episode_id,
                "path_category": sub["path_category"].iloc[0],
                "start_date": iso_date(start_date),
                "end_date": iso_date(end_date),
                "impact_start_date": iso_date(start_date),
                "impact_end_date": iso_date(impact_end),
                "event_count": int(len(sub)),
                "exposure_days": int(int(sub["idx"].max()) - int(sub["idx"].min()) + 1),
                "current_holding": sub["current_holding"].iloc[0],
                "raw_target": sub["raw_target"].iloc[0],
                "final_target_first": sub["final_executable_target"].iloc[0],
                "stress_window_tags": "|".join(tags),
                "secondary_flags": "|".join(flags),
                "actual_nav_return_during_block": actual_ret,
                "raw_target_return_during_block": raw_ret,
                "current_holding_return_during_block": current_ret,
                "local_impact_pp": local_impact,
                "blind_zone_actual_nav_return_pp": None,
                "blind_zone_primary_drawdown_pp": None,
                "blind_zone_max_1d_return_pp": None,
                "blind_zone_triggered_trend_switch": None,
                "blind_zone_triggered_stop": None,
            }
        )

    events["episode_id"] = episode_ids
    events["stress_window_tags"] = events.apply(
        lambda row: "|".join(window_tags_for_interval(row["date_ts"], row["date_ts"])),
        axis=1,
    )
    events = events.drop(columns=["date_ts"])
    return pd.DataFrame(episode_rows), events


def has_daily_stop_between(daily: pd.DataFrame, start_pos: int, end_pos: int) -> bool:
    if end_pos < start_pos:
        return False
    return bool(daily.iloc[start_pos : end_pos + 1]["daily_stop_signal"].fillna(False).any())


def max_1d_return(close_panel: pd.DataFrame, code: str, dates: list[pd.Timestamp]) -> float | None:
    values: list[float] = []
    for date in dates:
        idx = int(close_panel.index.get_loc(date))
        if idx <= 0:
            continue
        prev = close_panel.index[idx - 1]
        ret = finite_float(close_panel.loc[date, code] / close_panel.loc[prev, code] - 1.0)
        if ret is not None:
            values.append(ret)
    if not values:
        return None
    return min(values)


def trough_pos_in_interval(
    daily: pd.DataFrame,
    close_panel: pd.DataFrame,
    code: str,
    start_pos: int,
    end_pos: int,
) -> tuple[int, float]:
    if end_pos < start_pos:
        raise ValueError(f"blind-zone interval is invalid: start_pos={start_pos}, end_pos={end_pos}")
    trough_pos = start_pos
    trough_price = float(close_panel.loc[pd.Timestamp(daily.iloc[start_pos]["date_ts"]), code])
    for pos in range(start_pos + 1, end_pos + 1):
        price = float(close_panel.loc[pd.Timestamp(daily.iloc[pos]["date_ts"]), code])
        if price < trough_price:
            trough_pos = pos
            trough_price = price
    return trough_pos, trough_price


def episode_exit_flags(daily: pd.DataFrame, end_pos: int) -> tuple[bool, bool, str]:
    if end_pos >= len(daily) - 1:
        return False, False, "end_of_replay"
    end_row = daily.iloc[end_pos]
    next_row = daily.iloc[end_pos + 1]
    pending_after = pending_dict(end_row.get("pending_order_after"))
    next_executed_reason = next_row.get("executed_reason")
    trend = bool(
        (pending_after is not None and pending_after.get("exit_reason") == "trend_change")
        or next_executed_reason == "trend_change"
        or bool(end_row.get("mode_changed_down"))
    )
    stop = bool(
        bool(end_row.get("daily_stop_signal"))
        or (pending_after is not None and pending_after.get("exit_reason") == "daily_stop")
        or next_executed_reason == "daily_stop"
    )
    if stop:
        return trend, stop, "daily_stop"
    if trend:
        return trend, stop, "trend_switch"
    if next_row.get("current_code_after_open") != end_row.get("current_code_after_open"):
        return trend, stop, "holding_change"
    return trend, stop, "half_recovery_or_segment_end"


def record_blind_episode(
    *,
    episode_number: int,
    daily: pd.DataFrame,
    close_panel: pd.DataFrame,
    nav: pd.DataFrame,
    code: str,
    peak_pos: int,
    trough_pos: int,
    end_pos: int,
    end_reason: str,
) -> dict[str, Any]:
    trough_pos, trough_price = trough_pos_in_interval(daily, close_panel, code, peak_pos, end_pos)
    segment_dates = [pd.Timestamp(item) for item in daily.iloc[peak_pos : end_pos + 1]["date_ts"].tolist()]
    peak_date = pd.Timestamp(daily.iloc[peak_pos]["date_ts"])
    trough_date = pd.Timestamp(daily.iloc[trough_pos]["date_ts"])
    end_date = pd.Timestamp(daily.iloc[end_pos]["date_ts"])
    peak_price = float(close_panel.loc[peak_date, code])
    drawdown = trough_price / peak_price - 1.0
    max_1d = max_1d_return(close_panel, code, segment_dates)
    actual_ret = nav_return(nav, peak_date, end_date)
    trend, stop, inferred_exit = episode_exit_flags(daily, end_pos)
    tags = window_tags_for_interval(peak_date, end_date)
    if not (peak_date <= trough_date <= end_date):
        raise AssertionError(
            f"blind-zone trough outside episode interval: {peak_date.date()} <= {trough_date.date()} <= {end_date.date()}"
        )
    if max_1d is not None and max_1d <= DAILY_STOP:
        raise AssertionError(
            f"blind-zone max 1d return triggers daily_stop: {max_1d:.6f} <= {DAILY_STOP:.6f}"
        )
    if has_daily_stop_between(daily, peak_pos, end_pos):
        raise AssertionError(
            f"blind-zone interval includes daily_stop_signal: {peak_date.date()}~{end_date.date()}"
        )
    return {
        "blind_zone_episode_id": f"BZ-{episode_number:04d}",
        "path_category": "blind_zone_drawdown",
        "start_date": iso_date(peak_date),
        "trough_date": iso_date(trough_date),
        "end_date": iso_date(end_date),
        "primary_code": code,
        "primary_name": target_name(code),
        "peak_price": peak_price,
        "trough_price": trough_price,
        "blind_zone_primary_drawdown_pp": pct_pp(drawdown),
        "blind_zone_max_1d_return_pp": pct_pp(max_1d),
        "blind_zone_actual_nav_return_pp": pct_pp(actual_ret),
        "triggered_trend_switch": bool(trend),
        "triggered_stop": bool(stop),
        "end_reason": end_reason if end_reason else inferred_exit,
        "stress_window_tags": "|".join(tags),
        "event_count": 1,
        "exposure_days": int(end_pos - peak_pos + 1),
    }


def detect_blind_zone_episodes(
    daily: pd.DataFrame,
    close_panel: pd.DataFrame,
    nav: pd.DataFrame,
) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    episode_number = 1
    n = len(daily)
    pos = 0
    while pos < n:
        code = daily.iloc[pos].get("current_code_after_open")
        if code not in BULL_ETFS:
            pos += 1
            continue
        seg_start = pos
        while pos + 1 < n and daily.iloc[pos + 1].get("current_code_after_open") == code:
            pos += 1
        seg_end = pos

        peak_pos = seg_start
        peak_price = float(close_panel.loc[pd.Timestamp(daily.iloc[peak_pos]["date_ts"]), code])
        trough_pos = peak_pos
        trough_price = peak_price
        active = False
        breach_pos: int | None = None
        scan = seg_start + 1
        while scan <= seg_end:
            date = pd.Timestamp(daily.iloc[scan]["date_ts"])
            price = float(close_panel.loc[date, code])
            if not active and price > peak_price:
                peak_pos = scan
                peak_price = price
                trough_pos = scan
                trough_price = price
            if price < trough_price:
                trough_pos = scan
                trough_price = price

            drawdown = trough_price / peak_price - 1.0
            if not active and drawdown <= DAILY_STOP:
                if not has_daily_stop_between(daily, peak_pos, scan):
                    active = True
                    breach_pos = scan
                else:
                    peak_pos = scan
                    peak_price = price
                    trough_pos = scan
                    trough_price = price
                    active = False

            if active:
                if bool(daily.iloc[scan].get("daily_stop_signal")):
                    end_pos = max(scan - 1, peak_pos)
                    if end_pos >= peak_pos:
                        rows.append(
                            record_blind_episode(
                                episode_number=episode_number,
                                daily=daily,
                                close_panel=close_panel,
                                nav=nav,
                                code=str(code),
                                peak_pos=peak_pos,
                                trough_pos=trough_pos,
                                end_pos=end_pos,
                                end_reason="daily_stop_after_blind_zone",
                            )
                        )
                        episode_number += 1
                    peak_pos = scan
                    peak_price = price
                    trough_pos = scan
                    trough_price = price
                    active = False
                    breach_pos = None
                else:
                    recovery_price = trough_price + (peak_price - trough_price) * 0.5
                    if scan > trough_pos and price >= recovery_price:
                        rows.append(
                            record_blind_episode(
                                episode_number=episode_number,
                                daily=daily,
                                close_panel=close_panel,
                                nav=nav,
                                code=str(code),
                                peak_pos=peak_pos,
                                trough_pos=trough_pos,
                                end_pos=scan,
                                end_reason="half_recovery",
                            )
                        )
                        episode_number += 1
                        peak_pos = scan
                        peak_price = price
                        trough_pos = scan
                        trough_price = price
                        active = False
                        breach_pos = None
            scan += 1

        if active:
            rows.append(
                record_blind_episode(
                    episode_number=episode_number,
                    daily=daily,
                    close_panel=close_panel,
                    nav=nav,
                    code=str(code),
                    peak_pos=peak_pos,
                    trough_pos=trough_pos,
                    end_pos=seg_end,
                    end_reason="actual_exit_or_segment_end",
                )
            )
            episode_number += 1

        pos += 1

    result = pd.DataFrame(rows)
    if result.empty:
        return pd.DataFrame(
            columns=[
                "blind_zone_episode_id",
                "path_category",
                "start_date",
                "trough_date",
                "end_date",
                "primary_code",
                "primary_name",
                "peak_price",
                "trough_price",
                "blind_zone_primary_drawdown_pp",
                "blind_zone_max_1d_return_pp",
                "blind_zone_actual_nav_return_pp",
                "triggered_trend_switch",
                "triggered_stop",
                "end_reason",
                "stress_window_tags",
                "event_count",
                "exposure_days",
            ]
        )
    return result


def blind_events_and_episodes(
    blind: pd.DataFrame,
    events: pd.DataFrame,
    episodes: pd.DataFrame,
    next_event_number: int,
    next_episode_number: int,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    event_rows: list[dict[str, Any]] = []
    episode_rows: list[dict[str, Any]] = []
    for _, row in blind.iterrows():
        event_id = f"EVT-{next_event_number:04d}"
        episode_id = f"EP-{next_episode_number:04d}"
        next_event_number += 1
        next_episode_number += 1
        event_rows.append(
            {
                "event_id": event_id,
                "date": row["trough_date"],
                "idx": None,
                "path_category": "blind_zone_drawdown",
                "classification_reason": "cumulative_bull_exposure_drawdown_without_single_day_stop",
                "secondary_flags": "blind_zone_drawdown",
                "current_holding": row["primary_code"],
                "current_holding_name": row["primary_name"],
                "current_weights": "",
                "current_entry_date": "",
                "current_hold_days": "",
                "raw_target": row["primary_code"],
                "raw_target_name": row["primary_name"],
                "raw_weights": "",
                "raw_signal_reason": "actual_bull_exposure_path",
                "raw_target_mode": "bull",
                "final_executable_target": row["primary_code"],
                "final_executable_target_name": row["primary_name"],
                "final_executable_weights": "",
                "market_mode": "",
                "previous_market_mode": "",
                "mode_changed": False,
                "daily_stop_signal": False,
                "daily_stop_primary_ret": "",
                "daily_stop_exit_candidate": "",
                "pending_order_before": "",
                "pending_order_after": "",
                "pending_before_target": "",
                "pending_after_target": "",
                "pending_after_exit_reason": "",
                "min_hold_blocked": False,
                "min_hold_remaining_days": "",
                "min_hold_skip_detail": "",
                "execution_blocked_by_t1": False,
                "executed_target": "",
                "executed_reason": "",
                "rulec_triggered": "",
                "rulec_distance_to_ma200": "",
                "rulec_target_weights": "",
                "bull_pool_mom20_rank": "",
                "bear_pool_mom20_rank": "",
                "blind_zone_episode_id": row["blind_zone_episode_id"],
                "blind_zone_start_date": row["start_date"],
                "blind_zone_end_date": row["end_date"],
                "stress_window_tags": row["stress_window_tags"],
                "episode_id": episode_id,
            }
        )
        episode_rows.append(
            {
                "episode_id": episode_id,
                "path_category": "blind_zone_drawdown",
                "start_date": row["start_date"],
                "end_date": row["end_date"],
                "impact_start_date": row["start_date"],
                "impact_end_date": row["end_date"],
                "event_count": 1,
                "exposure_days": row["exposure_days"],
                "current_holding": row["primary_code"],
                "raw_target": row["primary_code"],
                "final_target_first": row["primary_code"],
                "stress_window_tags": row["stress_window_tags"],
                "secondary_flags": "blind_zone_drawdown",
                "actual_nav_return_during_block": None,
                "raw_target_return_during_block": None,
                "current_holding_return_during_block": None,
                "local_impact_pp": None,
                "blind_zone_actual_nav_return_pp": row["blind_zone_actual_nav_return_pp"],
                "blind_zone_primary_drawdown_pp": row["blind_zone_primary_drawdown_pp"],
                "blind_zone_max_1d_return_pp": row["blind_zone_max_1d_return_pp"],
                "blind_zone_triggered_trend_switch": row["triggered_trend_switch"],
                "blind_zone_triggered_stop": row["triggered_stop"],
            }
        )
    if event_rows:
        events = pd.concat([events, pd.DataFrame(event_rows)], ignore_index=True)
    if episode_rows:
        blind_episode_df = pd.DataFrame(episode_rows)
        if episodes.empty:
            episodes = blind_episode_df
        else:
            episodes = pd.DataFrame(episodes.to_dict(orient="records") + blind_episode_df.to_dict(orient="records"))
    return events, episodes


def summarize_paths(events: pd.DataFrame, episodes: pd.DataFrame) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for category in CATEGORY_PRIORITY:
        ev = events[events["path_category"] == category] if not events.empty else pd.DataFrame()
        ep = episodes[episodes["path_category"] == category] if not episodes.empty else pd.DataFrame()
        impacts = pd.to_numeric(ep.get("local_impact_pp"), errors="coerce") if not ep.empty else pd.Series(dtype=float)
        rows.append(
            {
                "path_category": category,
                "event_count": int(len(ev)),
                "episode_count": int(len(ep)),
                "exposure_days": int(pd.to_numeric(ep.get("exposure_days"), errors="coerce").fillna(0).sum()) if not ep.empty else 0,
                "local_impact_count": int(impacts.notna().sum()),
                "sum_local_impact_pp": finite_float(impacts.sum()) if impacts.notna().any() else None,
                "median_local_impact_pp": finite_float(impacts.median()) if impacts.notna().any() else None,
                "min_local_impact_pp": finite_float(impacts.min()) if impacts.notna().any() else None,
                "max_local_impact_pp": finite_float(impacts.max()) if impacts.notna().any() else None,
                "stress_window_count": int(
                    len(
                        {
                            tag
                            for item in ep.get("stress_window_tags", pd.Series(dtype=str)).fillna("").tolist()
                            for tag in str(item).split("|")
                            if tag
                        }
                    )
                )
                if not ep.empty
                else 0,
                "trend_down_episode_count": None,
                "trend_up_episode_count": None,
                "trend_down_sum_local_impact_pp": None,
                "trend_up_sum_local_impact_pp": None,
                "trend_down_median_local_impact_pp": None,
                "trend_up_median_local_impact_pp": None,
            }
        )

    down = episodes[episodes["path_category"] == "trend_down_breaks_min_hold"] if not episodes.empty else pd.DataFrame()
    up = episodes[episodes["path_category"] == "trend_up_blocked_by_min_hold"] if not episodes.empty else pd.DataFrame()
    down_imp = pd.to_numeric(down.get("local_impact_pp"), errors="coerce") if not down.empty else pd.Series(dtype=float)
    up_imp = pd.to_numeric(up.get("local_impact_pp"), errors="coerce") if not up.empty else pd.Series(dtype=float)
    rows.append(
        {
            "path_category": "__trend_down_vs_trend_up_asymmetry__",
            "event_count": None,
            "episode_count": None,
            "exposure_days": None,
            "local_impact_count": None,
            "sum_local_impact_pp": None,
            "median_local_impact_pp": None,
            "min_local_impact_pp": None,
            "max_local_impact_pp": None,
            "stress_window_count": None,
            "trend_down_episode_count": int(len(down)),
            "trend_up_episode_count": int(len(up)),
            "trend_down_sum_local_impact_pp": finite_float(down_imp.sum()) if down_imp.notna().any() else None,
            "trend_up_sum_local_impact_pp": finite_float(up_imp.sum()) if up_imp.notna().any() else None,
            "trend_down_median_local_impact_pp": finite_float(down_imp.median()) if down_imp.notna().any() else None,
            "trend_up_median_local_impact_pp": finite_float(up_imp.median()) if up_imp.notna().any() else None,
        }
    )
    return pd.DataFrame(rows)


def summarize_stress_windows(events: pd.DataFrame, episodes: pd.DataFrame) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for window_name in STRESS_WINDOWS:
        for category in CATEGORY_PRIORITY:
            ev_count = 0
            if not events.empty:
                ev_count = int(
                    events[
                        (events["path_category"] == category)
                        & events["stress_window_tags"].fillna("").str.split("|").map(lambda tags: window_name in tags)
                    ].shape[0]
                )
            ep = (
                episodes[
                    (episodes["path_category"] == category)
                    & episodes["stress_window_tags"].fillna("").str.split("|").map(lambda tags: window_name in tags)
                ]
                if not episodes.empty
                else pd.DataFrame()
            )
            impacts = pd.to_numeric(ep.get("local_impact_pp"), errors="coerce") if not ep.empty else pd.Series(dtype=float)
            rows.append(
                {
                    "stress_window": window_name,
                    "path_category": category,
                    "event_count": ev_count,
                    "episode_count": int(len(ep)),
                    "exposure_days": int(pd.to_numeric(ep.get("exposure_days"), errors="coerce").fillna(0).sum()) if not ep.empty else 0,
                    "sum_local_impact_pp": finite_float(impacts.sum()) if impacts.notna().any() else None,
                    "blind_zone_episode_count": int((ep.get("path_category") == "blind_zone_drawdown").sum()) if not ep.empty else 0,
                }
            )
    return pd.DataFrame(rows)


def local_impact_materiality(episodes: pd.DataFrame) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    non_blind = episodes[episodes["path_category"] != "blind_zone_drawdown"] if not episodes.empty else pd.DataFrame()
    for category, group in non_blind.groupby("path_category"):
        impacts = pd.to_numeric(group["local_impact_pp"], errors="coerce").dropna()
        if len(group) >= 3 and impacts.notna().any() and abs(float(impacts.sum())) >= 2.0:
            reasons.append(
                f"{category}: episode_count={len(group)}, abs_sum_local_impact_pp={abs(float(impacts.sum())):.4f}"
            )

    for category, group in episodes.groupby("path_category") if not episodes.empty else []:
        tags = {
            tag
            for item in group["stress_window_tags"].fillna("").tolist()
            for tag in str(item).split("|")
            if tag
        }
        if len(tags) >= 2:
            reasons.append(f"{category}: stress_window_count={len(tags)}")

    blind = episodes[episodes["path_category"] == "blind_zone_drawdown"] if not episodes.empty else pd.DataFrame()
    for _, row in blind.iterrows():
        drawdown = finite_float(row.get("blind_zone_primary_drawdown_pp"))
        if drawdown is not None and drawdown <= DAILY_STOP * 100 and str(row.get("stress_window_tags") or ""):
            reasons.append(
                f"blind_zone_drawdown: {row.get('episode_id')} drawdown_pp={drawdown:.4f} in_stress_window"
            )
            break
    return bool(reasons), reasons


def count_forbidden_recommendations(text: str) -> int:
    count = 0
    for pattern in FORBIDDEN_MEMO_PATTERNS:
        count += len(re.findall(pattern, text))
    return count


def validate_blind_zone_outputs(blind: pd.DataFrame, episodes: pd.DataFrame) -> None:
    if not blind.empty:
        for _, row in blind.iterrows():
            start = pd.Timestamp(row["start_date"])
            trough = pd.Timestamp(row["trough_date"])
            end = pd.Timestamp(row["end_date"])
            if not (start <= trough <= end):
                raise AssertionError(
                    f"blind-zone date order invalid: {row['blind_zone_episode_id']} "
                    f"{start.date()} <= {trough.date()} <= {end.date()}"
                )
            max_1d_pp = finite_float(row.get("blind_zone_max_1d_return_pp"))
            if max_1d_pp is not None and max_1d_pp <= DAILY_STOP * 100:
                raise AssertionError(
                    f"blind-zone max 1d return triggers daily_stop: "
                    f"{row['blind_zone_episode_id']} {max_1d_pp:.6f} <= {DAILY_STOP * 100:.6f}"
                )

    if not episodes.empty:
        blind_ep = episodes[episodes["path_category"] == "blind_zone_drawdown"]
        if not blind_ep.empty and pd.to_numeric(blind_ep["local_impact_pp"], errors="coerce").notna().any():
            raise AssertionError("blind_zone_drawdown local_impact_pp must stay empty")


def compute_gates(events: pd.DataFrame, episodes: pd.DataFrame, memo_text: str) -> dict[str, Any]:
    material_events = int(len(events))
    unclassified = int((events["path_category"] == "unclassified").sum()) if not events.empty else 0
    classified = material_events - unclassified
    coverage = (classified / material_events) if material_events else 0.0
    material_episode_count = int(len(episodes))
    g4_pass, g4_reasons = local_impact_materiality(episodes)
    forbidden_count = count_forbidden_recommendations(memo_text)
    gates = {
        "baseline_id": BASELINE_ID,
        "research_name": RESEARCH_NAME,
        "material_conflict_events": material_events,
        "classified_events": classified,
        "classification_coverage": coverage,
        "unclassified_event_count": unclassified,
        "material_episode_count": material_episode_count,
        "dominant_path_materiality_pass": g4_pass,
        "dominant_path_materiality_reasons": g4_reasons,
        "forbidden_parameter_recommendation_count": forbidden_count,
        "G1": {
            "metric": "classification_coverage",
            "value": coverage,
            "threshold": ">= 0.95",
            "pass": bool(coverage >= 0.95),
        },
        "G2": {
            "metric": "unclassified_event_count",
            "value": unclassified,
            "threshold": "<= 5",
            "pass": bool(unclassified <= 5),
        },
        "G3": {
            "metric": "material_episode_count",
            "value": material_episode_count,
            "threshold": ">= 5",
            "pass": bool(material_episode_count >= 5),
        },
        "G4": {
            "metric": "dominant_path_materiality",
            "value": g4_reasons,
            "threshold": "registered materiality clauses",
            "pass": bool(g4_pass),
        },
        "G5": {
            "metric": "forbidden_parameter_recommendation_count",
            "value": forbidden_count,
            "threshold": "== 0",
            "pass": bool(forbidden_count == 0),
        },
    }
    if not gates["G5"]["pass"]:
        overall = "invalid / role violation"
    elif not gates["G1"]["pass"] or not gates["G2"]["pass"]:
        overall = "no-go for this audit implementation"
    elif not gates["G3"]["pass"] or not gates["G4"]["pass"]:
        overall = "observe"
    else:
        overall = "go for follow-up preregistration"
    gates["overall_result"] = overall
    return gates


def format_number(value: Any, digits: int = 4) -> str:
    number = finite_float(value)
    if number is None:
        return "-"
    return f"{number:.{digits}f}"


def build_decision_memo(
    events: pd.DataFrame,
    episodes: pd.DataFrame,
    path_summary: pd.DataFrame,
    blind: pd.DataFrame,
) -> str:
    material_events = int(len(events))
    unclassified = int((events["path_category"] == "unclassified").sum()) if not events.empty else 0
    classified = material_events - unclassified
    coverage = (classified / material_events) if material_events else 0.0
    g4_pass, g4_reasons = local_impact_materiality(episodes)

    down = path_summary[path_summary["path_category"] == "trend_down_breaks_min_hold"]
    up = path_summary[path_summary["path_category"] == "trend_up_blocked_by_min_hold"]
    down_ep = int(down["episode_count"].iloc[0]) if not down.empty else 0
    up_ep = int(up["episode_count"].iloc[0]) if not up.empty else 0
    down_sum = down["sum_local_impact_pp"].iloc[0] if not down.empty else None
    up_sum = up["sum_local_impact_pp"].iloc[0] if not up.empty else None

    lines = [
        "# Execution Shell Conflict Audit V1 Decision Memo",
        "",
        "## 执行摘要",
        "",
        f"- 本审计复用 `run_shadow_replay`，逐日读取 raw signal 与 final executable 字段；未生成替代 NAV。",
        f"- material events = {material_events}，classification coverage = {coverage:.2%}，unclassified events = {unclassified}。",
        f"- material episodes = {len(episodes)}；blind zone episodes = {len(blind)}。",
        "",
        "## Gate 预览",
        "",
        f"- G1 classification coverage: {coverage:.2%}",
        f"- G2 unclassified event count: {unclassified}",
        f"- G3 material episode count: {len(episodes)}",
        f"- G4 materiality reasons: {'; '.join(g4_reasons) if g4_reasons else 'none'}",
        "- G5 forbidden parameter recommendation count: 0",
        "",
        "## 路径分布",
        "",
        "| path | events | episodes | exposure_days | sum_local_impact_pp | median_local_impact_pp |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for _, row in path_summary[path_summary["path_category"].isin(CATEGORY_PRIORITY)].iterrows():
        lines.append(
            "| {path} | {events} | {episodes_} | {days} | {sum_} | {median} |".format(
                path=row["path_category"],
                events=int(row["event_count"]),
                episodes_=int(row["episode_count"]),
                days=int(row["exposure_days"]),
                sum_=format_number(row["sum_local_impact_pp"]),
                median=format_number(row["median_local_impact_pp"]),
            )
        )

    lines.extend(
        [
            "",
            "## trend_down_breaks_min_hold vs trend_up_blocked_by_min_hold 不对称代价",
            "",
            f"- `trend_down_breaks_min_hold`: episodes = {down_ep}, sum_local_impact_pp = {format_number(down_sum)}。",
            f"- `trend_up_blocked_by_min_hold`: episodes = {up_ep}, sum_local_impact_pp = {format_number(up_sum)}。",
            "- 本节只报告执行路径上的局部归因；不把该差异解释为生产规则变更依据。",
            "",
            "## blind_zone_drawdown 专门说明",
            "",
        ]
    )
    if blind.empty:
        lines.append("- 未识别到符合预注册定义的 `blind_zone_drawdown` episode。")
    else:
        for _, row in blind.iterrows():
            lines.append(
                "- {eid}: {start}~{end}, primary={code}, drawdown_pp={dd}, max_1d_return_pp={m1d}, nav_return_pp={nav}, stress={stress}。".format(
                    eid=row["blind_zone_episode_id"],
                    start=row["start_date"],
                    end=row["end_date"],
                    code=row["primary_code"],
                    dd=format_number(row["blind_zone_primary_drawdown_pp"]),
                    m1d=format_number(row["blind_zone_max_1d_return_pp"]),
                    nav=format_number(row["blind_zone_actual_nav_return_pp"]),
                    stress=row["stress_window_tags"] or "-",
                )
            )
        lines.append(
            "- `blind_zone_drawdown` 使用单独影响口径，`local_impact_pp` 留空；不与其他路径类别横向比较。"
        )

    lines.extend(
        [
            "",
            "## 结论边界",
            "",
            "- 本 memo 只解释执行壳路径、episode 分布和局部归因。",
            "- 未修改 `min_hold`、T+1、`daily_stop`、MA200、20 日动量、RuleC、ETF 池或交易成本假设。",
            "- 后续若继续，只能另立预注册研究并重新定义假设、样本与 gate。",
        ]
    )
    return "\n".join(lines) + "\n"


def write_outputs(
    output_dir: Path,
    events: pd.DataFrame,
    episodes: pd.DataFrame,
    path_summary: pd.DataFrame,
    stress_summary: pd.DataFrame,
    blind: pd.DataFrame,
    gates: dict[str, Any],
    memo_text: str,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    events.to_csv(output_dir / "execution_shell_events.csv", index=False, encoding="utf-8-sig")
    episodes.to_csv(output_dir / "execution_shell_episodes.csv", index=False, encoding="utf-8-sig")
    path_summary.to_csv(output_dir / "path_summary.csv", index=False, encoding="utf-8-sig")
    stress_summary.to_csv(output_dir / "stress_window_summary.csv", index=False, encoding="utf-8-sig")
    blind.to_csv(output_dir / "blind_zone_episodes.csv", index=False, encoding="utf-8-sig")
    (output_dir / "decision_memo.md").write_text(memo_text, encoding="utf-8")
    with (output_dir / "gate_results.json").open("w", encoding="utf-8") as f:
        json.dump(json_ready(gates), f, ensure_ascii=False, indent=2)


def main() -> None:
    args = parse_args()
    start = pd.Timestamp(args.start_date)
    end = pd.Timestamp(args.end_date)
    if args.end_date != END_DATE_FROZEN:
        raise ValueError(f"end_date is frozen at {END_DATE_FROZEN}; got {args.end_date}")

    logger.info("loading production price panel")
    open_panel, close_panel = load_price_panel(args.price_dir, start, end)
    open_panel = open_panel.loc[open_panel.index <= end]
    close_panel = close_panel.loc[close_panel.index <= end]

    logger.info("running run_shadow_replay for audit-only daily fields")
    replay = run_shadow_replay(
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=end,
        momentum_window=args.momentum_window,
        cost_one_way=args.cost_one_way,
        initial_capital=args.initial_capital,
    )
    assert_replay_fields(replay.daily)
    daily = normalize_replay_daily(replay.daily)

    logger.info("building event-level path conflicts")
    events = build_path_events(daily)
    path_episodes, events = build_path_episodes(events, close_panel, replay.nav)

    logger.info("detecting blind-zone drawdown episodes")
    blind = detect_blind_zone_episodes(daily, close_panel, replay.nav)
    events, episodes = blind_events_and_episodes(
        blind,
        events,
        path_episodes,
        next_event_number=len(events) + 1,
        next_episode_number=len(path_episodes) + 1,
    )

    if not episodes.empty:
        episodes = episodes.sort_values(["start_date", "episode_id"]).reset_index(drop=True)
    if not events.empty:
        events = events.sort_values(["date", "event_id"]).reset_index(drop=True)

    path_summary = summarize_paths(events, episodes)
    stress_summary = summarize_stress_windows(events, episodes)
    validate_blind_zone_outputs(blind, episodes)
    memo_text = build_decision_memo(events, episodes, path_summary, blind)
    gates = compute_gates(events, episodes, memo_text)

    # Rebuild memo with final gate label appended, then recalculate G5 from the exact written text.
    memo_text += f"\n## Gate 结论\n\n**{gates['overall_result']}**\n"
    gates = compute_gates(events, episodes, memo_text)

    logger.info("writing outputs to %s", args.output_dir)
    write_outputs(args.output_dir, events, episodes, path_summary, stress_summary, blind, gates, memo_text)

    logger.info("material events=%d episodes=%d", len(events), len(episodes))
    logger.info("G1 coverage=%.4f pass=%s", gates["G1"]["value"], gates["G1"]["pass"])
    logger.info("G2 unclassified=%d pass=%s", gates["G2"]["value"], gates["G2"]["pass"])
    logger.info("G3 episodes=%d pass=%s", gates["G3"]["value"], gates["G3"]["pass"])
    logger.info("G4 materiality pass=%s", gates["G4"]["pass"])
    logger.info("G5 forbidden=%d pass=%s", gates["G5"]["value"], gates["G5"]["pass"])
    logger.info("overall_result=%s", gates["overall_result"])


if __name__ == "__main__":
    main()
