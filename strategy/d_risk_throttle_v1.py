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

from config.paths import TDX_DAILY_DIR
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
    choose_target,
    load_price,
    load_price_panel,
    max_drawdown_info,
    pct,
    performance_summary,
    resolve_price_file,
)
from strategy.etf_momentum_rotation_compare import DAILY_STOP, MIN_HOLD_DAYS, VERSION_D, choose_bear_target
from strategy.etf_momentum_rule_c import combine_with_sb1, run_variant_c
from strategy.etf_momentum_rule_c_clean import OVERHEAT_CHECK_ETFS_CLEAN


OUTPUT_DIR = PROJECT_ROOT / "exports" / "research" / "d_risk_throttle_v1"
PRICE_CODES = ["510300", "510500", "159915", "518880", "511010"]
TARGET_VOLS_SINGLE = [0.10, 0.12, 0.14, 0.16, 0.18, 0.20]
TARGET_VOLS_GRID = [0.12, 0.14, 0.16, 0.18, 0.20]
FALLBACKS = ["511010", "cash"]
SCALE_BANDS = [1.00, 0.80, 0.60, 0.40, 0.30]
MIN_EXPOSURE = 0.30
MAX_RECOVER_STEP = 0.20
CUT_LOOKBACK = 20
RECOVER_LOOKBACK = 60
TRADING_DAYS = 252.0
BASELINE_DOC = {
    "d_annual_ret": 0.2303,
    "d_mdd": -0.2469,
    "portfolio_annual_ret": 0.1999,
    "portfolio_mdd": -0.2297,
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
class PendingTarget:
    signal_date: pd.Timestamp
    target_code: str
    bull_or_bear: str
    exit_reason: str
    base_target_weight: float
    rulec_triggered: bool


def floor_scale(raw: float) -> float:
    if not np.isfinite(raw):
        return 1.0
    clipped = min(1.0, max(MIN_EXPOSURE, float(raw)))
    eligible = [band for band in SCALE_BANDS if band <= clipped + 1e-12]
    return float(max(eligible)) if eligible else MIN_EXPOSURE


def compute_scale_series(close: pd.Series, target_vol: float) -> pd.DataFrame:
    ret = close.pct_change()
    vol20 = ret.rolling(CUT_LOOKBACK).std(ddof=0) * math.sqrt(TRADING_DAYS)
    vol60 = ret.rolling(RECOVER_LOOKBACK).std(ddof=0) * math.sqrt(TRADING_DAYS)
    rows: list[dict[str, object]] = []
    prev = 1.0
    for date in close.index:
        v20 = float(vol20.loc[date]) if pd.notna(vol20.loc[date]) else np.nan
        v60 = float(vol60.loc[date]) if pd.notna(vol60.loc[date]) else np.nan
        if not np.isfinite(v20) or v20 <= 0 or not np.isfinite(v60) or v60 <= 0:
            final = 1.0
            cut = 1.0
            recover = 1.0
        else:
            cut = floor_scale(target_vol / v20)
            recover = floor_scale(min(target_vol / v60, prev + MAX_RECOVER_STEP))
            final = cut if cut < prev else recover
        rows.append(
            {
                "date": date,
                "vol20": v20,
                "vol60": v60,
                "cut_scale": cut,
                "recover_scale": recover,
                "final_scale": final,
            }
        )
        prev = final
    return pd.DataFrame(rows).set_index("date")


def drawdown(nav: pd.Series) -> pd.Series:
    return nav / nav.cummax() - 1.0


def window_mdd(nav: pd.DataFrame, start: str, end: str, nav_col: str = "nav") -> float:
    data = nav[(nav["date"] >= pd.Timestamp(start)) & (nav["date"] <= pd.Timestamp(end))].copy()
    if data.empty:
        return np.nan
    rebased = data[nav_col] / float(data[nav_col].iloc[0])
    return float((rebased / rebased.cummax() - 1.0).min())


def summarize_nav_basic(nav: pd.DataFrame, trades: pd.DataFrame | None = None) -> dict[str, object]:
    first = pd.Timestamp(nav["date"].iloc[0])
    last = pd.Timestamp(nav["date"].iloc[-1])
    years = max((last - first).days / 365.25, 1e-9)
    total_ret = float(nav["nav"].iloc[-1] - 1.0)
    annual_ret = float(nav["nav"].iloc[-1] ** (1.0 / years) - 1.0)
    daily = nav["nav"].pct_change().dropna()
    sharpe = float(daily.mean() / daily.std(ddof=0) * math.sqrt(TRADING_DAYS)) if len(daily) > 1 and daily.std(ddof=0) > 0 else np.nan
    mdd_info = max_drawdown_info(nav)
    calmar = float(annual_ret / abs(mdd_info["MDD"])) if mdd_info["MDD"] and pd.notna(mdd_info["MDD"]) else np.nan
    if trades is None or trades.empty:
        annual_turnover = np.nan
        avg_holding_days = np.nan
    else:
        annual_turnover = float(trades["turnover"].sum() / years) if "turnover" in trades.columns else np.nan
        avg_holding_days = float(pd.to_numeric(trades.get("hold_days", pd.Series(dtype=float)), errors="coerce").mean())
    return {
        "annual_return": annual_ret,
        "total_return": total_ret,
        "mdd": mdd_info["MDD"],
        "mdd_start": mdd_info["mdd_start"],
        "mdd_end": mdd_info["mdd_end"],
        "sharpe": sharpe,
        "calmar": calmar,
        "annual_turnover": annual_turnover,
        "avg_holding_days": avg_holding_days,
    }


def phase0_data_quality(price_dir: Path, start: pd.Timestamp, end: pd.Timestamp, output_dir: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    frames: dict[str, pd.DataFrame] = {}
    rows: list[dict[str, object]] = []
    for code in PRICE_CODES:
        path = resolve_price_file(price_dir, code)
        frame = load_price(path, code)
        frame = frame[(frame["date"] >= start) & (frame["date"] <= end)].copy()
        frames[code] = frame.set_index("date")[["open", "close"]]
    union_calendar = pd.DatetimeIndex(sorted(set().union(*[set(frame.index) for frame in frames.values()])))
    for code, frame in frames.items():
        aligned = frame.reindex(union_calendar)
        missing = aligned["close"].isna()
        max_missing_run = 0
        current = 0
        for flag in missing:
            current = current + 1 if flag else 0
            max_missing_run = max(max_missing_run, current)
        bad_open = int((pd.to_numeric(aligned["open"], errors="coerce") <= 0).sum())
        bad_close = int((pd.to_numeric(aligned["close"], errors="coerce") <= 0).sum())
        rows.append(
            {
                "code": code,
                "start": frame.index.min().date().isoformat(),
                "end": frame.index.max().date().isoformat(),
                "rows": int(len(frame)),
                "missing_days_vs_union": int(missing.sum()),
                "max_consecutive_missing": int(max_missing_run),
                "nonpositive_open": bad_open,
                "nonpositive_close": bad_close,
                "pass": bool(max_missing_run <= 5 and bad_open == 0 and bad_close == 0),
            }
        )
    quality = pd.DataFrame(rows)
    quality.to_csv(output_dir / "phase0_data_quality.csv", index=False, encoding="utf-8")

    close_511010 = frames["511010"]["close"].copy()
    ret = close_511010.pct_change()
    vol20 = ret.rolling(20).std(ddof=0) * math.sqrt(TRADING_DAYS)
    vol_diag = pd.DataFrame(
        {
            "date": vol20.index,
            "close": close_511010,
            "ret": ret,
            "vol20_annualized": vol20,
            "fallback_warning": vol20 > 0.03,
            "fallback_high_risk": vol20 > 0.05,
        }
    ).reset_index(drop=True)
    vol_diag.to_csv(output_dir / "511010_vol_diagnostic.csv", index=False, encoding="utf-8")
    return quality, vol_diag


def rebalance_weights(
    date: pd.Timestamp,
    cash: float,
    shares: dict[str, float],
    target_weights: dict[str, float],
    open_prices: pd.Series,
    cost_rate: float,
) -> tuple[float, dict[str, float], float]:
    tradable = sorted(set(shares) | {code for code in target_weights if code != "cash"})
    value = float(cash + sum(shares.get(code, 0.0) * float(open_prices[code]) for code in tradable))
    turnover = 0.0
    current_values = {code: shares.get(code, 0.0) * float(open_prices[code]) for code in tradable}
    target_values = {code: value * target_weights.get(code, 0.0) for code in tradable}

    for code in tradable:
        diff = current_values.get(code, 0.0) - target_values.get(code, 0.0)
        if diff <= 1e-8:
            continue
        price = float(open_prices[code])
        qty = min(shares.get(code, 0.0), diff / price)
        gross = qty * price
        cost = gross * cost_rate
        shares[code] = shares.get(code, 0.0) - qty
        cash += gross - cost
        turnover += gross / max(value, 1e-12)

    for code in tradable:
        price = float(open_prices[code])
        current_value = shares.get(code, 0.0) * price
        buy_value = target_values.get(code, 0.0) - current_value
        if buy_value <= 1e-8:
            continue
        gross = min(buy_value, cash / (1.0 + cost_rate))
        if gross <= 1e-8:
            continue
        cost = gross * cost_rate
        qty = gross / price
        shares[code] = shares.get(code, 0.0) + qty
        cash -= gross + cost
        turnover += gross / max(value, 1e-12)
    shares = {code: qty for code, qty in shares.items() if abs(qty) > 1e-10}
    return float(cash), shares, float(turnover)


def portfolio_close_value(cash: float, shares: dict[str, float], close_prices: pd.Series) -> float:
    return float(cash + sum(qty * float(close_prices[code]) for code, qty in shares.items()))


def single_asset_backtest(
    open_panel: pd.DataFrame,
    close_panel: pd.DataFrame,
    target_vol: float,
    fallback: str,
    start: pd.Timestamp,
    end: pd.Timestamp,
    cost_rate: float,
    initial_capital: float,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    dates = pd.DatetimeIndex([date for date in open_panel.index if start <= date <= end])
    scale = compute_scale_series(close_panel["159915"], target_vol)
    cash = float(initial_capital)
    shares: dict[str, float] = {}
    nav_rows: list[dict[str, object]] = []
    trade_rows: list[dict[str, object]] = []
    pending_weights: dict[str, float] | None = None
    last_rebalance_idx: int | None = None
    all_index = {date: idx for idx, date in enumerate(open_panel.index)}
    bench_base = float(close_panel.loc[dates[0], "159915"])

    for date in dates:
        idx = all_index[date]
        if pending_weights is None:
            s = float(scale.loc[date, "final_scale"]) if date in scale.index else 1.0
            pending_weights = {"159915": s}
            if fallback == "511010":
                pending_weights["511010"] = 1.0 - s
            else:
                pending_weights["cash"] = 1.0 - s

        cash, shares, turnover = rebalance_weights(date, cash, shares, pending_weights, open_panel.loc[date], cost_rate)
        if turnover > 1e-10:
            trade_rows.append(
                {
                    "date": date,
                    "turnover": turnover,
                    "hold_days": np.nan if last_rebalance_idx is None else idx - last_rebalance_idx,
                }
            )
            last_rebalance_idx = idx

        value = portfolio_close_value(cash, shares, close_panel.loc[date])
        current_scale = float(scale.loc[date, "final_scale"]) if date in scale.index else 1.0
        nav_rows.append(
            {
                "date": date,
                "nav": value / initial_capital,
                "drawdown": np.nan,
                "benchmark_nav": float(close_panel.loc[date, "159915"] / bench_base),
                "hold_etf": "159915_throttle",
                "final_scale": current_scale,
                "target_weight": current_scale,
                "fallback_weight": 1.0 - current_scale,
            }
        )

        next_weights = {"159915": current_scale}
        if fallback == "511010":
            next_weights["511010"] = 1.0 - current_scale
        else:
            next_weights["cash"] = 1.0 - current_scale
        pending_weights = next_weights

    nav = pd.DataFrame(nav_rows)
    nav["drawdown"] = nav["nav"] / nav["nav"].cummax() - 1.0
    trades = pd.DataFrame(trade_rows)
    scale_out = scale.reset_index().rename(columns={"index": "date"})
    return nav, trades, scale_out


def rulec_base_weight(target: str, date: pd.Timestamp, close: pd.DataFrame) -> tuple[float, bool]:
    if target not in OVERHEAT_CHECK_ETFS_CLEAN:
        return 1.0, False
    ma200 = close[target].rolling(200).mean().loc[date]
    if pd.isna(ma200) or ma200 <= 0:
        return 1.0, False
    distance = float(close.loc[date, target] / ma200 - 1.0)
    if distance > 0.25:
        return 0.5, True
    return 1.0, False


def d_throttle_backtest(
    open_panel: pd.DataFrame,
    close_panel: pd.DataFrame,
    target_vol: float,
    fallback: str,
    start: pd.Timestamp,
    end: pd.Timestamp,
    cost_rate: float,
    initial_capital: float,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    close = close_panel.copy()
    open_ = open_panel.copy()
    trend_ma = close["510300"].rolling(VERSION_D.ma_window).mean()
    market_mode = build_market_mode(close, trend_ma, VERSION_D.buffer)
    momentum = close.pct_change(MOMENTUM_WINDOW)
    scales = {code: compute_scale_series(close[code], target_vol) for code in ALL_ETFS}
    dates = [date for date in close.index if start <= date <= end]
    all_index = {date: idx for idx, date in enumerate(close.index)}
    benchmark_base = float(close.loc[dates[0], "510300"])

    cash = float(initial_capital)
    shares: dict[str, float] = {}
    current_primary: str | None = None
    entry_idx: int | None = None
    last_mode: str | None = None
    pending: PendingTarget | None = None
    pending_weights: dict[str, float] | None = None
    nav_rows: list[dict[str, object]] = []
    trade_rows: list[dict[str, object]] = []
    scale_rows: list[dict[str, object]] = []
    min_hold_skips = 0

    for date in dates:
        idx = all_index[date]
        if pending is not None:
            can_switch = current_primary is None or idx - (entry_idx or idx) >= 2
            if can_switch:
                current_primary = pending.target_code
                entry_idx = idx
                s = 1.0 if current_primary == "511010" else float(scales[current_primary].loc[date, "final_scale"])
                target_weight = pending.base_target_weight * s
                weights = {current_primary: target_weight}
                fallback_weight = 1.0 - target_weight
                if fallback_weight > 1e-12:
                    weights[fallback if fallback != "cash" else "cash"] = fallback_weight
                pending_weights = weights
                pending = None

        if pending_weights is not None:
            cash, shares, turnover = rebalance_weights(date, cash, shares, pending_weights, open_.loc[date], cost_rate)
            if turnover > 1e-10:
                trade_rows.append(
                    {
                        "date": date,
                        "turnover": turnover,
                        "primary": current_primary or "",
                        "hold_days": np.nan if entry_idx is None else idx - entry_idx,
                    }
                )
            pending_weights = None

        value = portfolio_close_value(cash, shares, close.loc[date])
        if current_primary is None:
            primary_scale = 1.0
            target_weight = 0.0
            fallback_weight = 1.0
            hold_etf = "CASH"
        else:
            primary_scale = 1.0 if current_primary == "511010" else float(scales[current_primary].loc[date, "final_scale"])
            current_value = shares.get(current_primary, 0.0) * float(close.loc[date, current_primary])
            target_weight = current_value / max(value, 1e-12)
            fallback_weight = 1.0 - target_weight
            hold_etf = current_primary
        nav_rows.append(
            {
                "date": date,
                "nav": value / initial_capital,
                "drawdown": np.nan,
                "benchmark_nav": float(close.loc[date, "510300"] / benchmark_base),
                "hold_etf": hold_etf,
            }
        )
        scale_rows.append(
            {
                "date": date,
                "primary": current_primary or "CASH",
                "final_scale": primary_scale,
                "target_weight": target_weight,
                "fallback_weight": fallback_weight,
            }
        )

        mode = market_mode.loc[date]
        mode_changed = mode in {"bull", "bear"} and last_mode in {"bull", "bear"} and mode != last_mode
        triggered_stop = False
        if current_primary is not None:
            prev_idx = idx - 1
            if prev_idx >= 0:
                prev_date = close.index[prev_idx]
                primary_ret = float(close.loc[date, current_primary] / close.loc[prev_date, current_primary] - 1.0)
                if primary_ret <= DAILY_STOP:
                    bear_target = choose_bear_target(date, momentum)
                    if bear_target is not None:
                        pending = PendingTarget(date, bear_target, "bear", "daily_stop", 1.0, False)
                        triggered_stop = True

        if not triggered_stop:
            target, target_mode = choose_target(date, market_mode, momentum)
            if target is not None and target_mode is not None:
                if target == current_primary:
                    base_weight, _rulec = rulec_base_weight(target, date, close)
                    s = 1.0 if target == "511010" else float(scales[target].loc[date, "final_scale"])
                    target_weight = base_weight * s
                    next_weights = {target: target_weight}
                    fallback_weight = 1.0 - target_weight
                    if fallback_weight > 1e-12:
                        next_weights[fallback if fallback != "cash" else "cash"] = fallback_weight
                    pending_weights = next_weights
                else:
                    within_min_hold = current_primary is not None and idx - (entry_idx or idx) < MIN_HOLD_DAYS and not mode_changed
                    if within_min_hold:
                        min_hold_skips += 1
                    else:
                        base_weight, rulec = rulec_base_weight(target, date, close)
                        pending = PendingTarget(date, target, target_mode, "trend_change" if mode_changed else "momentum", base_weight, rulec)

        if mode in {"bull", "bear"}:
            last_mode = str(mode)

    nav = pd.DataFrame(nav_rows)
    nav["drawdown"] = nav["nav"] / nav["nav"].cummax() - 1.0
    trades = pd.DataFrame(trade_rows)
    scale_ts = pd.DataFrame(scale_rows)
    return nav, trades, scale_ts


def add_candidate_metrics(
    label: str,
    nav: pd.DataFrame,
    trades: pd.DataFrame,
    scale_ts: pd.DataFrame,
    baseline_summary: dict[str, object],
    baseline_turnover: float,
    target_vol: float,
    fallback: str,
) -> dict[str, object]:
    summary = summarize_nav_basic(nav, trades)
    stress = {name: window_mdd(nav, start, end) for name, (start, end) in STRESS_WINDOWS.items()}
    vol_active_rate = float((scale_ts["final_scale"] < 1.0).mean()) if not scale_ts.empty else np.nan
    avg_scale = float(scale_ts["final_scale"].mean()) if not scale_ts.empty else np.nan
    avg_target_weight = float(scale_ts["target_weight"].mean()) if not scale_ts.empty else np.nan
    avg_fallback_weight = float(scale_ts["fallback_weight"].mean()) if not scale_ts.empty else np.nan
    annual_turnover = summary["annual_turnover"]
    fast_fail = fast_crash_fail(scale_ts)
    pass_rule = (
        summary["annual_return"] >= 0.15
        and summary["mdd"] >= -0.15
        and abs(summary["mdd"]) <= abs(baseline_summary["mdd"]) * 0.70
        and all(pd.notna(value) and value >= -0.18 for value in stress.values())
        and sum(pd.notna(value) and value >= -0.15 for value in stress.values()) >= 5
    )
    eliminated = (
        (vol_active_rate > 0.60 and avg_scale < 0.80)
        or (pd.notna(annual_turnover) and annual_turnover > baseline_turnover * 1.5)
        or (pd.notna(summary["avg_holding_days"]) and summary["avg_holding_days"] < 5)
    )
    row = {
        "label": label,
        "target_vol": target_vol,
        "fallback": fallback,
        **summary,
        "annual_turnover": annual_turnover,
        "baseline_turnover_ratio": annual_turnover / baseline_turnover if baseline_turnover and pd.notna(annual_turnover) else np.nan,
        "vol_active_rate": vol_active_rate,
        "avg_vol_scale": avg_scale,
        "avg_target_weight": avg_target_weight,
        "avg_fallback_weight": avg_fallback_weight,
        "fast_crash_protection_fail": fast_fail,
        "formal_pass": pass_rule,
        "eliminated": eliminated,
    }
    row.update({f"mdd_{key}": value for key, value in stress.items()})
    return row


def fast_crash_fail(scale_ts: pd.DataFrame) -> bool:
    start = pd.Timestamp("2015-06-15")
    data = scale_ts[scale_ts["date"] >= start].head(5)
    if len(data) < 5:
        return True
    return bool(float(data["final_scale"].iloc[-1]) > 0.60)


def robust_flags(grid: pd.DataFrame) -> pd.DataFrame:
    if grid.empty:
        grid["robust_pass"] = []
        return grid
    result = grid.copy()
    result["robust_pass"] = False
    relaxed_cols = [col for col in result.columns if col.startswith("mdd_")]
    for idx, row in result.iterrows():
        if not bool(row.get("formal_pass", False)):
            continue
        fallback = row["fallback"]
        tv = float(row["target_vol"])
        neighbors = result[(result["fallback"] == fallback) & (result["target_vol"].sub(tv).abs().round(8).isin([0.02]))]
        relaxed = neighbors[
            (neighbors["annual_return"] >= 0.14)
            & (neighbors["mdd"] >= -0.16)
            & (neighbors[relaxed_cols].ge(-0.19).all(axis=1))
        ]
        result.loc[idx, "robust_pass"] = not relaxed.empty
    return result


def write_memo(
    output_dir: Path,
    baseline_ok: bool,
    phase15_pass: bool,
    best_grid: pd.DataFrame,
    fallback_diag: pd.DataFrame,
) -> None:
    high_risk_count = int(fallback_diag["fallback_high_risk"].sum())
    warning_count = int(fallback_diag["fallback_warning"].sum())
    if not baseline_ok:
        decision = "STOP: Phase 1 baseline reproduction deviates from documented benchmark by more than 5%."
    elif not phase15_pass:
        decision = "STOP: Phase 1.5 single-asset 159915 throttle diagnostic did not pass hard protection gates."
    elif best_grid.empty:
        decision = "NO GO: Phase 2 produced no robust candidate."
    else:
        best = best_grid.iloc[0]
        decision = (
            "RESEARCH RESULT ONLY: best candidate found, but do not promote to production without separate review. "
            f"target_vol={best['target_vol']}, fallback={best['fallback']}, annual={pct(best['annual_return'])}, mdd={pct(best['mdd'])}."
        )
    text = f"""# D_risk_throttle_v1 decision memo

Status: research-only

Decision:
{decision}

Important caveat:
511010 is not risk-free cash. Phase 0 found {warning_count} days with 511010 vol20 > 3% and {high_risk_count} days with vol20 > 5%.
This experiment uses 511010 or cash only as a simple fallback. A separate defense_fallback_v1 is still required before any production consideration.

Production rule impact:
None. This experiment does not modify D strategy, RuleC_clean, SB1, run_today, or the HTML execution assistant.

Implementation note:
The Phase 2 throttle simulation rebalances the target/fallback weights from close-confirmed scale signals at the next open. It is a research approximation for risk overlay behavior and is not an execution rule.
"""
    (output_dir / "decision_memo.md").write_text(text, encoding="utf-8")


def run_experiment(args: argparse.Namespace) -> None:
    output_dir: Path = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    start = pd.Timestamp(args.start_date)
    end = pd.Timestamp(args.end_date)

    quality, fallback_diag = phase0_data_quality(args.price_dir, start, end, output_dir)
    if not bool(quality["pass"].all()):
        pd.DataFrame().to_csv(output_dir / "baseline_summary.csv", index=False)
        pd.DataFrame().to_csv(output_dir / "single_asset_159915_summary.csv", index=False)
        pd.DataFrame().to_csv(output_dir / "parameter_grid_summary.csv", index=False)
        pd.DataFrame().to_csv(output_dir / "vol_scale_timeseries.csv", index=False)
        pd.DataFrame().to_csv(output_dir / "stress_window_summary.csv", index=False)
        write_memo(output_dir, baseline_ok=False, phase15_pass=False, best_grid=pd.DataFrame(), fallback_diag=fallback_diag)
        raise SystemExit("Phase 0 failed: data quality check did not pass.")

    open_panel, close_panel = load_price_panel(args.price_dir, start, end)
    nav_clean, trades_clean, annual_clean, summary_clean, _overheat, _legs = run_variant_c(
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=end,
        momentum_window=args.momentum_window,
        cost_one_way=args.cost_one_way,
        initial_capital=args.initial_capital,
        overheat_check_etfs=OVERHEAT_CHECK_ETFS_CLEAN,
    )
    calendar = pd.DatetimeIndex(nav_clean["date"])
    sb1_open, sb1_close, sb1_coverage = load_sb1_prices(args.price_dir, calendar)
    sb1 = run_sb1(
        open_panel=sb1_open,
        close_panel=sb1_close,
        benchmark_nav=nav_clean.set_index("date")["benchmark_nav"],
        initial_capital=args.initial_capital,
        cost_rate=args.cost_one_way,
        start=start,
        end=end,
        coverage=sb1_coverage,
        pre_bond_proxy_code=None,
    )
    portfolio_clean = combine_with_sb1(nav_clean, sb1.nav)
    summary_portfolio = summarize_nav(portfolio_clean, n_trades=int(summary_clean["n_total_trades"]) + sb1.rebalance_count)
    baseline_rows = [
        {
            "version": "D_RuleC_clean_100",
            "annual_return": summary_clean["annual_ret"],
            "mdd": summary_clean["MDD"],
            "sharpe": summary_clean["sharpe"],
            "calmar": summary_clean["calmar"],
        },
        {
            "version": "D70_SB30_RuleC_clean",
            "annual_return": summary_portfolio["annual_ret"],
            "mdd": summary_portfolio["MDD"],
            "sharpe": summary_portfolio["sharpe"],
            "calmar": summary_portfolio["calmar"],
        },
    ]
    baseline = pd.DataFrame(baseline_rows)
    baseline["doc_annual_return"] = [BASELINE_DOC["d_annual_ret"], BASELINE_DOC["portfolio_annual_ret"]]
    baseline["doc_mdd"] = [BASELINE_DOC["d_mdd"], BASELINE_DOC["portfolio_mdd"]]
    baseline["annual_rel_diff"] = (baseline["annual_return"] - baseline["doc_annual_return"]).abs() / baseline["doc_annual_return"].abs()
    baseline["mdd_rel_diff"] = (baseline["mdd"] - baseline["doc_mdd"]).abs() / baseline["doc_mdd"].abs()
    baseline["pass"] = (baseline["annual_rel_diff"] <= 0.05) & (baseline["mdd_rel_diff"] <= 0.05)
    baseline.to_csv(output_dir / "baseline_summary.csv", index=False, encoding="utf-8")
    baseline_ok = bool(baseline["pass"].all())

    if not baseline_ok:
        pd.DataFrame().to_csv(output_dir / "single_asset_159915_summary.csv", index=False)
        pd.DataFrame().to_csv(output_dir / "parameter_grid_summary.csv", index=False)
        pd.DataFrame().to_csv(output_dir / "vol_scale_timeseries.csv", index=False)
        pd.DataFrame().to_csv(output_dir / "stress_window_summary.csv", index=False)
        write_memo(output_dir, baseline_ok=False, phase15_pass=False, best_grid=pd.DataFrame(), fallback_diag=fallback_diag)
        print("Phase 1 failed; stopping before Phase 1.5.")
        return

    single_rows: list[dict[str, object]] = []
    single_scale_frames: list[pd.DataFrame] = []
    baseline_turnover = max(float(len(trades_clean)) / max((end - start).days / 365.25, 1e-9), 1e-9)
    for tv in TARGET_VOLS_SINGLE:
        nav, trades, scale = single_asset_backtest(open_panel, close_panel, tv, "511010", start, end, args.cost_one_way, args.initial_capital)
        summary = summarize_nav_basic(nav, trades)
        mdd_2015 = window_mdd(nav, "2015-06-15", "2015-08-26")
        row = {
            "target_vol": tv,
            **summary,
            "mdd_2015_0615_0826": mdd_2015,
            "pass_full_mdd": summary["mdd"] >= -0.40,
            "pass_2015_window": mdd_2015 >= -0.45,
        }
        row["phase15_pass"] = bool(row["pass_full_mdd"] and row["pass_2015_window"])
        single_rows.append(row)
        scale_out = scale.copy()
        scale_out["target_vol"] = tv
        single_scale_frames.append(scale_out)
    single = pd.DataFrame(single_rows)
    single.to_csv(output_dir / "single_asset_159915_summary.csv", index=False, encoding="utf-8")
    pd.concat(single_scale_frames, ignore_index=True).to_csv(
        output_dir / "single_asset_159915_scale_timeseries.csv", index=False, encoding="utf-8"
    )
    phase15_pass = bool(single["phase15_pass"].any())

    if not phase15_pass:
        pd.DataFrame().to_csv(output_dir / "parameter_grid_summary.csv", index=False)
        pd.DataFrame().to_csv(output_dir / "vol_scale_timeseries.csv", index=False)
        pd.DataFrame().to_csv(output_dir / "stress_window_summary.csv", index=False)
        write_memo(output_dir, baseline_ok=True, phase15_pass=False, best_grid=pd.DataFrame(), fallback_diag=fallback_diag)
        print("Phase 1.5 failed; stopping before Phase 2.")
        return

    grid_rows: list[dict[str, object]] = []
    scale_frames: list[pd.DataFrame] = []
    stress_rows: list[dict[str, object]] = []
    for fallback in FALLBACKS:
        for tv in TARGET_VOLS_GRID:
            nav, trades, scale_ts = d_throttle_backtest(open_panel, close_panel, tv, fallback, start, end, args.cost_one_way, args.initial_capital)
            row = add_candidate_metrics(
                label=f"target_vol_{tv:.2f}_{fallback}",
                nav=nav,
                trades=trades,
                scale_ts=scale_ts,
                baseline_summary={"mdd": summary_clean["MDD"]},
                baseline_turnover=baseline_turnover,
                target_vol=tv,
                fallback=fallback,
            )
            grid_rows.append(row)
            scale_out = scale_ts.copy()
            scale_out["target_vol"] = tv
            scale_out["fallback"] = fallback
            scale_frames.append(scale_out)
            for name, (s, e) in STRESS_WINDOWS.items():
                stress_rows.append(
                    {
                        "target_vol": tv,
                        "fallback": fallback,
                        "window": name,
                        "start": s,
                        "end": e,
                        "mdd": window_mdd(nav, s, e),
                    }
                )
    grid = robust_flags(pd.DataFrame(grid_rows))
    grid.to_csv(output_dir / "parameter_grid_summary.csv", index=False, encoding="utf-8")
    pd.concat(scale_frames, ignore_index=True).to_csv(output_dir / "vol_scale_timeseries.csv", index=False, encoding="utf-8")
    pd.DataFrame(stress_rows).to_csv(output_dir / "stress_window_summary.csv", index=False, encoding="utf-8")
    best = grid[(grid["formal_pass"]) & (grid["robust_pass"]) & (~grid["eliminated"])].sort_values(
        ["mdd", "annual_return"], ascending=[False, False]
    )
    write_memo(output_dir, baseline_ok=True, phase15_pass=True, best_grid=best, fallback_diag=fallback_diag)

    print("\n=== Phase 0 data quality ===")
    print(quality.to_string(index=False))
    print("\n=== Phase 1 baseline ===")
    print(baseline.to_string(index=False))
    print("\n=== Phase 1.5 single asset ===")
    print(single.to_string(index=False))
    print("\n=== Phase 2 grid summary ===")
    show_cols = [
        "target_vol",
        "fallback",
        "annual_return",
        "mdd",
        "sharpe",
        "calmar",
        "annual_turnover",
        "vol_active_rate",
        "avg_vol_scale",
        "formal_pass",
        "robust_pass",
        "eliminated",
    ]
    print(grid[show_cols].to_string(index=False))
    print(f"\noutputs={output_dir}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Research-only D_risk_throttle_v1 experiment.")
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
