from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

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
    COST_ONE_WAY,
    INITIAL_CAPITAL,
    annual_returns,
    build_market_mode,
    check_t1_constraint,
    choose_target,
    load_price_panel,
    performance_summary,
    resolve_price_file,
)
from strategy.etf_momentum_rotation_compare import DAILY_STOP, MIN_HOLD_DAYS, VERSION_D, choose_bear_target
from strategy.etf_momentum_rule_c import (
    AllocationTrade,
    PendingAllocation,
    allocation_name,
    allocation_value,
    buy_allocation,
    can_sell_all,
    close_allocation,
    end_allocation,
    position_ratio,
    run_variant_c,
)


BASELINE_ID = "D100 RuleC_clean @ 2026-06-09 / T1-corrected-v1"
CANDIDATE_ID = "dual_horizon_consensus_20_60_v1"
PREREG_COMMIT = "90acd0b554ece8a9a92314ebe5cbbcfbea2d12fe"
ERRATA_COMMIT = "eeacab18327990c326d01abcb724d95d23b5b0c4"
START_DATE = "2015-01-01"
END_DATE = "2026-06-09"
MOMENTUM_20 = 20
MOMENTUM_60 = 60
OVERHEAT_CHECK_ETFS_CLEAN = {"510300", "510500", "159915"}
REFERENCE_DIR = RESEARCH_OUTPUT_DIR / "d100_rulec_clean_baseline_20260609_t1_corrected_v1"
OUTPUT_DIR = RESEARCH_OUTPUT_DIR / "d_etf_t1_selection_improvement_v1"
REFERENCE_NAV_FILE = "d100_rulec_clean_reference_nav_20260609.csv"
REFERENCE_TRADES_FILE = "d100_rulec_clean_reference_trades_20260609.csv"
OUTPUT_FILES = [
    "provenance.json",
    "baseline_integrity.json",
    "daily_selection_trace.csv",
    "selection_events.csv",
    "performance_summary.csv",
    "year_summary.csv",
    "stress_window_summary.csv",
    "gate_results.json",
    "decision_memo.md",
]
STRESS_WINDOWS = {
    "2015_crash": ("2015-06-15", "2015-08-26"),
    "2018_full": ("2018-01-01", "2018-12-31"),
    "2021_full": ("2021-01-01", "2021-12-31"),
    "2022_full": ("2022-01-01", "2022-12-31"),
    "2024_full": ("2024-01-01", "2024-12-31"),
}


@dataclass
class ResearchRun:
    nav: pd.DataFrame
    trades: pd.DataFrame
    annual: pd.DataFrame
    summary: dict[str, object]
    legs: pd.DataFrame
    trace: pd.DataFrame
    selection_events: pd.DataFrame


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the preregistered 20/60 ETF selection consensus study.")
    parser.add_argument("--price-dir", type=Path, default=TDX_DAILY_DIR)
    parser.add_argument("--reference-dir", type=Path, default=REFERENCE_DIR)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    parser.add_argument("--start-date", default=START_DATE)
    parser.add_argument("--end-date", default=END_DATE)
    parser.add_argument("--cost-one-way", type=float, default=COST_ONE_WAY)
    parser.add_argument("--initial-capital", type=float, default=INITIAL_CAPITAL)
    return parser.parse_args()


def git_value(*args: str) -> str:
    result = subprocess.run(
        ["git", "-c", f"safe.directory={PROJECT_ROOT}", *args],
        cwd=PROJECT_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def json_write(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def pool_for_mode(mode: str | None) -> list[str]:
    if mode == "bull":
        return list(BULL_ETFS)
    if mode == "bear":
        return list(BEAR_ETFS)
    return []


def same_pool(left: str | None, right: str | None) -> bool:
    return bool(
        left
        and right
        and left != right
        and ((left in BULL_ETFS and right in BULL_ETFS) or (left in BEAR_ETFS and right in BEAR_ETFS))
    )


def consensus_target(
    date: pd.Timestamp,
    mode: str | None,
    mode_changed: bool,
    current_asset: str | None,
    market_mode: pd.Series,
    momentum_20: pd.DataFrame,
    momentum_60: pd.DataFrame,
) -> dict[str, object]:
    raw_target, raw_mode = choose_target(date, market_mode, momentum_20)
    pool = pool_for_mode(raw_mode)
    result: dict[str, object] = {
        "raw_target_20": raw_target,
        "target_mode": raw_mode,
        "winner_60": None,
        "candidate_target": raw_target,
        "consensus_status": "not_ready",
        "selection_reason": "raw_target_not_ready",
    }
    if raw_target is None or raw_mode not in {"bull", "bear"}:
        return result
    if mode_changed or current_asset not in pool:
        result.update(consensus_status="regime_entry", selection_reason="consensus_not_applied_on_regime_entry")
        return result
    if raw_target == current_asset:
        result.update(consensus_status="same_target", candidate_target=current_asset, selection_reason="raw_target_unchanged")
        return result

    values_60 = momentum_60.loc[date, pool]
    if values_60.isna().any():
        result.update(consensus_status="insufficient_history", selection_reason="fallback_to_raw_target_20")
        return result
    winner_60 = str(values_60.idxmax())
    result["winner_60"] = winner_60
    if raw_target == winner_60:
        result.update(consensus_status="consensus", selection_reason="mom20_and_mom60_agree")
    else:
        result.update(
            candidate_target=current_asset,
            consensus_status="disagreement_hold",
            selection_reason="mom20_and_mom60_disagree_hold_current",
        )
    return result


def run_candidate(
    open_panel: pd.DataFrame,
    close_panel: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    cost_one_way: float,
    initial_capital: float,
) -> ResearchRun:
    close = close_panel.copy()
    open_ = open_panel.copy()
    trend_ma = close["510300"].rolling(VERSION_D.ma_window).mean()
    market_mode = build_market_mode(close, trend_ma, VERSION_D.buffer)
    momentum_20 = close.pct_change(MOMENTUM_20)
    momentum_60 = close.pct_change(MOMENTUM_60)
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
    trace_rows: list[dict[str, object]] = []
    selection_rows: list[dict[str, object]] = []
    active_selection_event_idx: int | None = None
    last_mode: str | None = None
    min_hold_skips = 0
    daily_stop_signal_count = 0
    daily_stop_entry_day_exempt_count = 0

    for date in backtest_dates:
        idx = all_index[date]
        if pending is not None and (open_trade is None or pending.target_code != open_trade.primary_code):
            if can_sell_all(open_trade, idx):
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
                open_trade, cash, rows = buy_allocation(
                    date=date,
                    idx=idx,
                    pending=pending,
                    cash=cash,
                    open_prices=open_.loc[date],
                    cost_rate=cost_one_way,
                )
                leg_rows.extend(rows)
                if active_selection_event_idx is not None:
                    selection_rows[active_selection_event_idx]["execution_status"] = "executed"
                    selection_rows[active_selection_event_idx]["execution_date"] = date.date().isoformat()
                    active_selection_event_idx = None
                pending = None

        portfolio_value = allocation_value(open_trade, cash, close.loc[date])
        nav_rows.append(
            {
                "date": date.date().isoformat(),
                "nav": float(portfolio_value / initial_capital),
                "benchmark_nav": float(close.loc[date, "510300"] / benchmark_base),
                "hold_etf": "CASH" if open_trade is None else allocation_name(open_trade),
            }
        )

        mode = market_mode.loc[date]
        mode_changed = mode in {"bull", "bear"} and last_mode in {"bull", "bear"} and mode != last_mode
        current_code = open_trade.primary_code if open_trade is not None else None
        decision = consensus_target(
            date,
            mode,
            bool(mode_changed),
            current_code,
            market_mode,
            momentum_20,
            momentum_60,
        )
        raw_target = decision["raw_target_20"]
        candidate_target = decision["candidate_target"]
        target_mode = decision["target_mode"]
        pool = pool_for_mode(str(target_mode) if target_mode else None)
        is_switch_attempt = bool(current_code in pool and raw_target in pool and raw_target != current_code)
        event: dict[str, object] | None = None
        if is_switch_attempt:
            event = {
                "decision_date": date.date().isoformat(),
                "market_mode": mode,
                "current_asset": current_code,
                "raw_target_20": raw_target,
                "winner_60": decision["winner_60"],
                "candidate_target": candidate_target,
                "consensus_status": decision["consensus_status"],
                "changed_target": bool(candidate_target != raw_target),
                "execution_status": "not_generated",
                "execution_date": None,
            }

        triggered_stop = False
        if open_trade is not None:
            prev_idx = idx - 1
            if prev_idx >= 0:
                prev_date = close.index[prev_idx]
                primary_ret = float(close.loc[date, open_trade.primary_code] / close.loc[prev_date, open_trade.primary_code] - 1.0)
                if primary_ret <= DAILY_STOP:
                    if idx == open_trade.entry_idx:
                        daily_stop_entry_day_exempt_count += 1
                    else:
                        bear_target = choose_bear_target(date, momentum_20)
                        if bear_target is not None:
                            if active_selection_event_idx is not None:
                                selection_rows[active_selection_event_idx]["execution_status"] = "overridden_by_daily_stop"
                                active_selection_event_idx = None
                            pending = PendingAllocation(date, bear_target, "bear", "daily_stop", 1.0, None)
                            daily_stop_signal_count += 1
                            triggered_stop = True
                            if event is not None:
                                event["execution_status"] = "overridden_by_daily_stop"

        if not triggered_stop and candidate_target is not None and target_mode is not None:
            if candidate_target == current_code:
                if active_selection_event_idx is not None:
                    selection_rows[active_selection_event_idx]["execution_status"] = "cancelled_by_later_selection"
                    active_selection_event_idx = None
                pending = None
                if event is not None:
                    event["execution_status"] = "held_by_consensus"
            else:
                within_min_hold = open_trade is not None and idx - open_trade.entry_idx < MIN_HOLD_DAYS and not mode_changed
                if within_min_hold:
                    min_hold_skips += 1
                    if event is not None:
                        event["execution_status"] = "blocked_by_min_hold"
                else:
                    if active_selection_event_idx is not None:
                        selection_rows[active_selection_event_idx]["execution_status"] = "superseded_by_later_selection"
                        active_selection_event_idx = None
                    ratio, distance = position_ratio(
                        str(candidate_target), date, close, ma200, OVERHEAT_CHECK_ETFS_CLEAN
                    )
                    pending = PendingAllocation(
                        signal_date=date,
                        target_code=str(candidate_target),
                        bull_or_bear=str(target_mode),
                        exit_reason="trend_change" if mode_changed else "momentum",
                        target_ratio=ratio,
                        overheat_distance=distance,
                    )
                    if event is not None:
                        event["execution_status"] = "pending_next_open"

        if event is not None:
            selection_rows.append(event)
            if event["execution_status"] == "pending_next_open":
                active_selection_event_idx = len(selection_rows) - 1
        trace_row: dict[str, object] = {
            "date": date.date().isoformat(),
            "market_mode": mode,
            "mode_changed": bool(mode_changed),
            "current_asset": current_code,
            **decision,
            "selection_applied": bool(is_switch_attempt),
            "pending_target_after": None if pending is None else pending.target_code,
        }
        for code in ALL_ETFS:
            trace_row[f"mom20_{code}"] = momentum_20.loc[date, code]
            trace_row[f"mom60_{code}"] = momentum_60.loc[date, code]
        trace_rows.append(trace_row)
        if mode in {"bull", "bear"}:
            last_mode = str(mode)

    if active_selection_event_idx is not None:
        selection_rows[active_selection_event_idx]["execution_status"] = "pending_at_end_of_backtest"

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
    columns = [
        "entry_date", "exit_date", "code", "name", "entry_price", "exit_price", "ret", "hold_days",
        "cost", "bull_or_bear", "exit_reason", "target_ratio", "overheat_distance",
    ]
    trades = pd.DataFrame(trade_rows, columns=columns)
    check_t1_constraint(trades[trades["exit_reason"] != "end_of_backtest"].copy())
    summary = performance_summary(nav, trades, initial_capital)
    summary["daily_stop_exit_count"] = int((trades["exit_reason"] == "daily_stop").sum())
    summary["daily_stop_signal_count"] = daily_stop_signal_count
    summary["daily_stop_entry_day_exempt_count"] = daily_stop_entry_day_exempt_count
    summary["min_hold_skip_count"] = min_hold_skips
    return ResearchRun(
        nav=nav,
        trades=trades,
        annual=annual_returns(nav, trades),
        summary=summary,
        legs=pd.DataFrame(leg_rows),
        trace=pd.DataFrame(trace_rows),
        selection_events=pd.DataFrame(selection_rows),
    )


def compare_frames(generated: pd.DataFrame, reference: pd.DataFrame) -> dict[str, object]:
    left = generated.copy().reset_index(drop=True)
    right = reference.copy().reset_index(drop=True)
    for frame in (left, right):
        for column in frame.columns:
            if "date" in column:
                frame[column] = pd.to_datetime(frame[column], errors="coerce").dt.strftime("%Y-%m-%d")
    same_columns = list(left.columns) == list(right.columns)
    if not same_columns or len(left) != len(right):
        return {
            "pass": False,
            "same_columns": same_columns,
            "generated_rows": len(left),
            "reference_rows": len(right),
            "max_abs_numeric_diff": None,
            "categorical_mismatch_count": None,
        }
    max_diff = 0.0
    categorical_mismatch = 0
    for column in left.columns:
        left_num = pd.to_numeric(left[column], errors="coerce")
        right_num = pd.to_numeric(right[column], errors="coerce")
        numeric = bool(left_num.notna().any() or right_num.notna().any()) and not ("date" in column)
        if numeric:
            diff = (left_num - right_num).abs()
            if diff.notna().any():
                max_diff = max(max_diff, float(diff.max()))
            categorical_mismatch += int((left_num.isna() != right_num.isna()).sum())
        else:
            categorical_mismatch += int(
                (left[column].fillna("<NA>").astype(str) != right[column].fillna("<NA>").astype(str)).sum()
            )
    passed = bool(max_diff <= 1e-12 and categorical_mismatch == 0)
    return {
        "pass": passed,
        "same_columns": same_columns,
        "generated_rows": len(left),
        "reference_rows": len(right),
        "max_abs_numeric_diff": max_diff,
        "categorical_mismatch_count": categorical_mismatch,
    }


def nav_slice_metrics(nav: pd.DataFrame, start: str, end: str | None = None) -> dict[str, float]:
    dates = pd.to_datetime(nav["date"])
    mask = dates >= pd.Timestamp(start)
    if end is not None:
        mask &= dates <= pd.Timestamp(end)
    data = nav.loc[mask, ["date", "nav"]].copy()
    if len(data) < 2:
        return {"return": math.nan, "annual_ret": math.nan, "MDD": math.nan, "sharpe": math.nan, "calmar": math.nan}
    data["nav"] = data["nav"] / float(data["nav"].iloc[0])
    data["drawdown"] = data["nav"] / data["nav"].cummax() - 1.0
    total_ret = float(data["nav"].iloc[-1] - 1.0)
    years = max((pd.Timestamp(data["date"].iloc[-1]) - pd.Timestamp(data["date"].iloc[0])).days / 365.25, 1e-9)
    annual_ret = float(data["nav"].iloc[-1] ** (1.0 / years) - 1.0)
    daily = data["nav"].pct_change().dropna()
    std = float(daily.std(ddof=0))
    sharpe = float(daily.mean() / std * math.sqrt(252.0)) if std > 0 else math.nan
    mdd = float(data["drawdown"].min())
    calmar = float(annual_ret / abs(mdd)) if mdd < 0 else math.nan
    return {"return": total_ret, "annual_ret": annual_ret, "MDD": mdd, "sharpe": sharpe, "calmar": calmar}


def entry_sequence(legs: pd.DataFrame) -> pd.DataFrame:
    if legs.empty:
        return pd.DataFrame(columns=["date", "primary_code"])
    return (
        legs.loc[legs["event"] == "entry", ["date", "primary_code"]]
        .drop_duplicates()
        .sort_values("date")
        .reset_index(drop=True)
    )


def actual_same_pool_switch_count(legs: pd.DataFrame) -> int:
    entries = entry_sequence(legs)
    if len(entries) < 2:
        return 0
    return sum(same_pool(str(entries.iloc[idx - 1]["primary_code"]), str(entries.iloc[idx]["primary_code"])) for idx in range(1, len(entries)))


def same_pool_switches_by_year(legs: pd.DataFrame) -> dict[int, int]:
    entries = entry_sequence(legs)
    counts: dict[int, int] = {}
    for idx in range(1, len(entries)):
        previous = str(entries.iloc[idx - 1]["primary_code"])
        current = str(entries.iloc[idx]["primary_code"])
        if same_pool(previous, current):
            year = int(pd.Timestamp(entries.iloc[idx]["date"]).year)
            counts[year] = counts.get(year, 0) + 1
    return counts


def total_transaction_cost(legs: pd.DataFrame, cost_one_way: float) -> float:
    if legs.empty:
        return 0.0
    entry_cost = pd.to_numeric(legs.loc[legs["event"] == "entry", "cost_allocated"], errors="coerce").fillna(0).sum()
    exit_gross = pd.to_numeric(legs.loc[legs["event"] == "exit", "gross_value"], errors="coerce").fillna(0).sum()
    return float(entry_cost + exit_gross * cost_one_way)


def performance_rows(baseline: ResearchRun, candidate: ResearchRun, cost_one_way: float) -> pd.DataFrame:
    rows = []
    for label, run in [("baseline", baseline), ("candidate", candidate)]:
        rows.append(
            {
                "version": label,
                "annual_ret": run.summary["annual_ret"],
                "MDD": run.summary["MDD"],
                "sharpe": run.summary["sharpe"],
                "calmar": run.summary["calmar"],
                "n_total_trades": run.summary["n_total_trades"],
                "same_pool_switch_count": actual_same_pool_switch_count(run.legs),
                "total_transaction_cost": total_transaction_cost(run.legs, cost_one_way),
            }
        )
    return pd.DataFrame(rows)


def year_rows(baseline: ResearchRun, candidate: ResearchRun) -> pd.DataFrame:
    annual = baseline.annual[["year", "strategy_ret"]].rename(columns={"strategy_ret": "baseline_return"})
    annual = annual.merge(
        candidate.annual[["year", "strategy_ret"]].rename(columns={"strategy_ret": "candidate_return"}),
        on="year",
        how="outer",
    )
    baseline_switches = same_pool_switches_by_year(baseline.legs)
    candidate_switches = same_pool_switches_by_year(candidate.legs)
    rows = []
    for _, row in annual.sort_values("year").iterrows():
        year = int(row["year"])
        base_metrics = nav_slice_metrics(baseline.nav, f"{year}-01-01", f"{year}-12-31")
        cand_metrics = nav_slice_metrics(candidate.nav, f"{year}-01-01", f"{year}-12-31")
        rows.append(
            {
                "year": year,
                "baseline_return": row["baseline_return"],
                "candidate_return": row["candidate_return"],
                "return_delta": row["candidate_return"] - row["baseline_return"],
                "baseline_mdd": base_metrics["MDD"],
                "candidate_mdd": cand_metrics["MDD"],
                "mdd_delta": cand_metrics["MDD"] - base_metrics["MDD"],
                "baseline_same_pool_switches": baseline_switches.get(year, 0),
                "candidate_same_pool_switches": candidate_switches.get(year, 0),
                "same_pool_switch_delta": candidate_switches.get(year, 0) - baseline_switches.get(year, 0),
            }
        )
    return pd.DataFrame(rows)


def stress_rows(baseline: ResearchRun, candidate: ResearchRun) -> pd.DataFrame:
    rows = []
    for name, (start, end) in STRESS_WINDOWS.items():
        base = nav_slice_metrics(baseline.nav, start, end)
        cand = nav_slice_metrics(candidate.nav, start, end)
        rows.append(
            {
                "window": name,
                "start": start,
                "end": end,
                "baseline_return": base["return"],
                "candidate_return": cand["return"],
                "return_delta": cand["return"] - base["return"],
                "baseline_mdd": base["MDD"],
                "candidate_mdd": cand["MDD"],
                "mdd_delta": cand["MDD"] - base["MDD"],
            }
        )
    return pd.DataFrame(rows)


def decide(gates: dict[str, dict[str, object]]) -> str:
    if not gates["G0"]["passed"] or not gates["G6"]["passed"]:
        return "invalid"
    if any(not gates[name]["passed"] for name in ["G2", "G3", "G4"]):
        return "no-go"
    if not gates["G1"]["passed"] or not gates["G5"]["passed"]:
        return "observe only"
    return "go for independent audit review"


def build_gate_results(
    baseline: ResearchRun,
    candidate: ResearchRun,
    integrity: dict[str, object],
    performance: pd.DataFrame,
    years: pd.DataFrame,
    stress: pd.DataFrame,
) -> dict[str, object]:
    perf = performance.set_index("version")
    attempts = int(len(candidate.selection_events))
    changed = int(candidate.selection_events["changed_target"].sum()) if attempts else 0
    delta_calmar = float(perf.loc["candidate", "calmar"] - perf.loc["baseline", "calmar"])
    delta_cagr_pp = float((perf.loc["candidate", "annual_ret"] - perf.loc["baseline", "annual_ret"]) * 100.0)
    delta_mdd_pp = float((perf.loc["candidate", "MDD"] - perf.loc["baseline", "MDD"]) * 100.0)
    worst_stress_mdd_delta_pp = float(stress["mdd_delta"].min() * 100.0)
    base_switches = int(perf.loc["baseline", "same_pool_switch_count"])
    cand_switches = int(perf.loc["candidate", "same_pool_switch_count"])
    switch_reduction = float(1.0 - cand_switches / base_switches) if base_switches else 0.0
    base_cost = float(perf.loc["baseline", "total_transaction_cost"])
    cand_cost = float(perf.loc["candidate", "total_transaction_cost"])
    non2015_base = nav_slice_metrics(baseline.nav, "2016-01-01")
    non2015_cand = nav_slice_metrics(candidate.nav, "2016-01-01")
    non2015_delta_calmar = float(non2015_cand["calmar"] - non2015_base["calmar"])
    positive = years.loc[years["return_delta"] > 0, "return_delta"]
    concentration = float(positive.max() / positive.sum()) if not positive.empty and positive.sum() > 0 else math.inf

    gates: dict[str, dict[str, object]] = {
        "G0": {
            "passed": bool(integrity["passed"]),
            "criterion": "reference NAV/trades align, provenance is clean, and data hashes match",
            "observed": integrity,
        },
        "G1": {
            "passed": bool(attempts >= 20 and changed >= 15),
            "criterion": "same-pool attempts >= 20 and changed targets >= 15",
            "observed": {"same_pool_attempts": attempts, "changed_targets": changed},
        },
        "G2": {
            "passed": bool(delta_calmar >= 0.05 and delta_cagr_pp >= -0.50),
            "criterion": "delta_calmar >= +0.05 and delta_cagr_pp >= -0.50pp",
            "observed": {"delta_calmar": delta_calmar, "delta_cagr_pp": delta_cagr_pp},
        },
        "G3": {
            "passed": bool(delta_mdd_pp >= -0.50 and worst_stress_mdd_delta_pp >= -1.00),
            "criterion": "full delta_mdd_pp >= -0.50pp and every stress-window delta >= -1.00pp",
            "observed": {
                "delta_mdd_pp": delta_mdd_pp,
                "worst_stress_mdd_delta_pp": worst_stress_mdd_delta_pp,
            },
        },
        "G4": {
            "passed": bool(switch_reduction >= 0.15 and cand_cost < base_cost),
            "criterion": "actual same-pool switches reduced >= 15% and total transaction cost declines",
            "observed": {
                "baseline_switches": base_switches,
                "candidate_switches": cand_switches,
                "switch_reduction_pct": switch_reduction,
                "baseline_total_cost": base_cost,
                "candidate_total_cost": cand_cost,
            },
        },
        "G5": {
            "passed": bool(non2015_delta_calmar >= 0 and concentration <= 0.70),
            "criterion": "non-2015 delta_calmar >= 0 and max positive-year contribution share <= 70%",
            "observed": {
                "non2015_delta_calmar": non2015_delta_calmar,
                "max_positive_year_contribution_share": concentration,
            },
        },
        "G6": {
            "passed": True,
            "criterion": "research-only output; no production, execution, pool, cost, or post-hoc variant changes",
            "observed": {"candidate_count": 1, "windows": [20, 60], "production_change": False},
        },
    }
    return {"candidate_id": CANDIDATE_ID, "gates": gates, "decision": decide(gates)}


def build_memo(gates: dict[str, object], performance: pd.DataFrame) -> str:
    failed_gates = [name for name, gate in gates["gates"].items() if not gate["passed"]]
    lines = [
        f"# {CANDIDATE_ID} decision memo",
        "",
        f"**Decision:** `{gates['decision']}`",
        "",
        "## Gate results",
        "",
        "| Gate | Passed | Observed |",
        "|---|---|---|",
    ]
    for name, gate in gates["gates"].items():
        observed = json.dumps(gate["observed"], ensure_ascii=False, sort_keys=True)
        lines.append(f"| {name} | {str(gate['passed']).lower()} | `{observed}` |")
    lines.extend(
        [
            "",
            "## Failed gates",
            "",
            "None." if not failed_gates else ", ".join(failed_gates),
            "",
            "## Performance",
            "",
            performance.to_markdown(index=False),
            "",
            "## Boundary",
            "",
            "This memo reports the preregistered single 20/60 candidate only. It does not authorize production,",
            "shadow, operator-state, execution, pool, cost, or parameter changes. Failed gates are not tuned.",
            "",
        ]
    )
    return "\n".join(lines)


def ensure_output_is_new(output_dir: Path) -> None:
    existing = [name for name in OUTPUT_FILES if (output_dir / name).exists()]
    if existing:
        raise FileExistsError(f"research output already exists and is immutable: {existing}")
    output_dir.mkdir(parents=True, exist_ok=True)


def main() -> None:
    args = parse_args()
    if args.start_date != START_DATE or args.end_date != END_DATE:
        raise ValueError("sample dates are preregistered and cannot be changed")
    if not math.isclose(args.cost_one_way, COST_ONE_WAY, rel_tol=0.0, abs_tol=1e-15):
        raise ValueError("transaction cost is preregistered and cannot be changed")
    if not math.isclose(args.initial_capital, INITIAL_CAPITAL, rel_tol=0.0, abs_tol=1e-9):
        raise ValueError("initial capital is preregistered and cannot be changed")
    git_commit = git_value("rev-parse", "HEAD")
    git_tree_clean = not bool(git_value("status", "--porcelain"))
    if not git_tree_clean:
        raise RuntimeError("candidate run requires a clean git worktree")

    output_dir = args.output_dir.resolve()
    ensure_output_is_new(output_dir)
    reference_dir = args.reference_dir.resolve()
    reference_nav_path = reference_dir / REFERENCE_NAV_FILE
    reference_trades_path = reference_dir / REFERENCE_TRADES_FILE
    reference_provenance_path = reference_dir / "provenance.json"
    for path in [reference_nav_path, reference_trades_path, reference_provenance_path]:
        if not path.exists():
            raise FileNotFoundError(f"required corrected reference file missing: {path}")

    start = pd.Timestamp(args.start_date)
    end = pd.Timestamp(args.end_date)
    open_panel, close_panel = load_price_panel(args.price_dir, start, end)
    base_parts = run_variant_c(
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=end,
        momentum_window=MOMENTUM_20,
        cost_one_way=args.cost_one_way,
        initial_capital=args.initial_capital,
        overheat_check_etfs=OVERHEAT_CHECK_ETFS_CLEAN,
    )
    baseline = ResearchRun(
        nav=base_parts[0], trades=base_parts[1], annual=base_parts[2], summary=base_parts[3],
        legs=base_parts[5], trace=pd.DataFrame(), selection_events=pd.DataFrame(),
    )
    candidate = run_candidate(open_panel, close_panel, start, end, args.cost_one_way, args.initial_capital)

    reference_nav = pd.read_csv(reference_nav_path)
    reference_trades = pd.read_csv(reference_trades_path)
    nav_alignment = compare_frames(baseline.nav, reference_nav)
    trade_alignment = compare_frames(baseline.trades, reference_trades)
    reference_provenance = json.loads(reference_provenance_path.read_text(encoding="utf-8"))
    current_data_hashes = {
        code: sha256_file(resolve_price_file(args.price_dir, code)) for code in ALL_ETFS
    }
    reference_data_hashes = {
        code: item["sha256"] for code, item in reference_provenance.get("data_files", {}).items()
    }
    data_hashes_match = current_data_hashes == reference_data_hashes
    integrity = {
        "passed": bool(
            nav_alignment["pass"]
            and trade_alignment["pass"]
            and reference_provenance.get("baseline_id") == BASELINE_ID
            and reference_provenance.get("git_tree_clean") is True
            and data_hashes_match
        ),
        "baseline_id_match": reference_provenance.get("baseline_id") == BASELINE_ID,
        "reference_git_commit": reference_provenance.get("git_commit"),
        "reference_git_tree_clean": reference_provenance.get("git_tree_clean"),
        "data_hashes_match": data_hashes_match,
        "nav_alignment": nav_alignment,
        "trade_alignment": trade_alignment,
    }

    performance = performance_rows(baseline, candidate, args.cost_one_way)
    years = year_rows(baseline, candidate)
    stress = stress_rows(baseline, candidate)
    gate_results = build_gate_results(baseline, candidate, integrity, performance, years, stress)

    json_write(output_dir / "baseline_integrity.json", integrity)
    candidate.trace.to_csv(output_dir / "daily_selection_trace.csv", index=False, encoding="utf-8")
    candidate.selection_events.to_csv(output_dir / "selection_events.csv", index=False, encoding="utf-8")
    performance.to_csv(output_dir / "performance_summary.csv", index=False, encoding="utf-8")
    years.to_csv(output_dir / "year_summary.csv", index=False, encoding="utf-8")
    stress.to_csv(output_dir / "stress_window_summary.csv", index=False, encoding="utf-8")
    json_write(output_dir / "gate_results.json", gate_results)
    (output_dir / "decision_memo.md").write_text(build_memo(gate_results, performance), encoding="utf-8")

    output_hashes = {
        name: sha256_file(output_dir / name) for name in OUTPUT_FILES if name != "provenance.json"
    }
    provenance = {
        "candidate_id": CANDIDATE_ID,
        "baseline_id": BASELINE_ID,
        "generated_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
        "git_commit": git_commit,
        "git_tree_clean": git_tree_clean,
        "preregister_commit": PREREG_COMMIT,
        "errata_commit": ERRATA_COMMIT,
        "prior_candidate_result_seen": False,
        "command": [sys.executable, *sys.argv],
        "parameters": {
            "start_date": START_DATE,
            "end_date": END_DATE,
            "momentum_windows": [MOMENTUM_20, MOMENTUM_60],
            "cost_one_way": args.cost_one_way,
            "initial_capital": args.initial_capital,
        },
        "data_hashes": current_data_hashes,
        "reference_provenance": str(reference_provenance_path),
        "outputs": output_hashes,
    }
    json_write(output_dir / "provenance.json", provenance)
    print(json.dumps(gate_results, ensure_ascii=False, indent=2))
    print(f"output_dir={output_dir}")


if __name__ == "__main__":
    main()
