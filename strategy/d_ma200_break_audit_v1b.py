"""MA200 Downcross Confirmation V1b — 反事实回测.

对 510300 牛转熊（close 跌破 MA200）的 regime 翻转施加 **N 日连续确认**（仅 downcross 加
确认，upcross 维持生产即时），相对生产即时翻转，做全周期 [2015-01-01, 2026-06-09] 反事实
回测，评估是否净改善风险调整收益且不在缓慢下跌 episode 显著恶化 worst-case 回撤。

性质判定：机制研究反事实回测，**不是生产变更**。基线 D100 RuleC_clean @ 2026-06-09。

预注册（执行前锁定，已 commit）：docs/research_d_ma200_break_audit_v1b.md。本脚本不得改动任何
预注册定义；所有 gate 数值在看到回测结果前盲设。

口径锁定（与预注册"方法"节一致）：
- close / MA200 / 成本 / ETF 池 / RuleC / -7% 止损 / 10 日 min_hold / T+1 全部沿用生产，
  唯一改动 = downcross regime 翻转加 N 日连续确认。
- 回测引擎：本脚本内自包含复刻 strategy.d_shadow_run_v1.run_shadow_replay 的 nav/trade
  控制流（不改动冻结的生产引擎），并参数化 confirm_n / buffer。baseline 与各配置同脚本、
  同引擎、同区间重算，gate 基于同引擎 Δ。
- 完整性断言：run_confirmed_replay(confirm_n=0, buffer=0) 必须与生产 run_shadow_replay
  逐日 nav、逐笔 trade 完全一致，否则脚本 abort —— 这保证 baseline 即生产引擎。

7 条执行语义（预注册已锁，见 docs §66-75）：
1. min_hold/T+1 时钟原点 = 确认完成日为新 signal_date，T+1 执行。
2. 确认窗口内任一日 close > MA200 即清零重数（连续不累计）。
3. 仅 downcross 加确认，upcross 即时。
4. regime（含确认）先定牛熊，RuleC 在确认后 regime 下照常。
5. 确认完成的 trend_change 打破 10 日 min_hold（同生产）。
6. daily_stop 优先于未完成确认：确认窗口内主目标 ETF 触发 -7%，立即按 daily_stop 切熊市池、
   确认窗口作废（counter 清零，regime 维持 bull，由 daily_stop 接管退出，保留封顶效应）。
7. episode 边界 = 510300 close 连续 >= 10 个交易日站回 MA200 上方（Z=10 a-priori）。

Gate（仅在 N=3 主配置上评估，vs 同引擎 baseline）：
- G1 Δ(bull->bear switch count) < 0          （sanity，非决策门槛）
- G2 ΔCalmar >= +0.10                          （核心决策门槛）
- G3 ΔCAGR >= -0.5pp                           （不大幅牺牲 CAGR）
- G4 max 缓慢下跌 episode MDD 恶化 <= +2pp     （worst-case 护栏）
- overall：G1-G4 全过 -> "go"，任一失败 -> "no-go"。sensitivity 不得救主配置。
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.paths import RESEARCH_OUTPUT_DIR, TDX_DAILY_DIR
from strategy.d_baseline_attribution_v1 import STRESS_WINDOWS
from strategy.d_ma200_break_audit_v1a import (
    detect_downcross_events,
    enrich_event,
    load_close_ma200,
)
from strategy.d_shadow_run_v1 import (
    OVERHEAT_CHECK_ETFS_CLEAN,
    run_shadow_replay,
)
from strategy.etf_momentum_rotation import (
    BEAR_ETFS,
    BENCHMARK_CODE,
    BULL_ETFS,
    COST_ONE_WAY,
    INITIAL_CAPITAL,
    MOMENTUM_WINDOW,
    build_market_mode,
    check_t1_constraint,
    performance_summary,
)
from strategy.etf_momentum_rotation_compare import DAILY_STOP, MIN_HOLD_DAYS, choose_bear_target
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

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("d_ma200_break_audit_v1b")

# ---- 预注册锁定常量（不得改动定义） ----------------------------------------

BASELINE_ID = "D100 RuleC_clean @ 2026-06-09"
AUDIT_START_DATE = "2015-01-01"
AUDIT_END_DATE = "2026-06-09"  # 冻结基线截止日
MA_WINDOW = 200

# 配置矩阵（预注册锁定）：(label, confirm_n, buffer)。N>=1 与 buffer 互斥（不组合）。
CONFIG_BASELINE = "baseline"
CONFIG_N3 = "N=3"  # 主 gate 配置
CONFIGS: list[tuple[str, int, float]] = [
    (CONFIG_BASELINE, 0, 0.0),
    (CONFIG_N3, 3, 0.0),
    ("N=2", 2, 0.0),
    ("buffer 0.5%", 0, 0.005),
    ("buffer 1.0%", 0, 0.010),
]

# episode 边界 Z（a-priori 锁定，与 min_hold 同量级）。
EPISODE_RECOVERY_DAYS = 10

# Gate 门槛（看结果前盲设）。
G1_SWITCH_DELTA_MAX = 0.0     # Δswitch < 0
G2_CALMAR_DELTA_MIN = 0.10    # ΔCalmar >= +0.10
G3_CAGR_DELTA_MIN_PP = -0.5   # ΔCAGR >= -0.5pp
G4_EPISODE_MDD_WORSEN_MAX_PP = 2.0  # 缓慢下跌 episode MDD 恶化 <= +2pp

OUTPUT_DIR = RESEARCH_OUTPUT_DIR / "d_ma200_break_audit_v1b"

BULL_POOL = set(BULL_ETFS)
BEAR_POOL = set(BEAR_ETFS)


# ---- 参数化回测引擎 --------------------------------------------------------


@dataclass
class ConfiguredReplay:
    label: str
    confirm_n: int
    buffer: float
    nav: pd.DataFrame
    trades: pd.DataFrame
    summary: dict[str, Any]
    bull_to_bear_switch_count: int
    total_cost_paid: float


def _pick_target(mode: str | None, date: pd.Timestamp, momentum: pd.DataFrame) -> tuple[str | None, str | None]:
    """复刻 etf_momentum_rotation.choose_target，直接吃 mode（避免为 N>=1 构造整条 series）。"""
    if mode not in {"bull", "bear"}:
        return None, None
    if mode == "bull":
        values = momentum.loc[date, list(BULL_ETFS)].dropna()
        if values.empty:
            return None, None
        return str(values.idxmax()), mode
    values = momentum.loc[date, list(BEAR_ETFS)].dropna()
    if values.empty:
        return None, None
    if (values < 0).all():
        return "511010", mode
    return str(values.idxmax()), mode


def run_confirmed_replay(
    open_panel: pd.DataFrame,
    close_panel: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    momentum_window: int,
    cost_one_way: float,
    initial_capital: float,
    confirm_n: int,
    buffer: float,
) -> ConfiguredReplay:
    """run_shadow_replay 的 nav/trade 控制流忠实复刻 + downcross N 日确认状态机.

    confirm_n == 0：mode 完全委托 build_market_mode(buffer)（持仓无关、可预计算），
      与生产逐字节一致（baseline 与 buffer sensitivity 走此路）。
    confirm_n >= 1：buffer 必须为 0；mode 由循环内确认状态机产生（仅 downcross 加确认，
      upcross 即时；§6 daily_stop void）。
    """
    if confirm_n >= 1 and buffer != 0.0:
        raise ValueError(f"confirm_n>=1 与 buffer!=0 不可组合（预注册矩阵互斥）：n={confirm_n} buffer={buffer}")

    close = close_panel.copy()
    open_ = open_panel.copy()
    trend_ma = close[BENCHMARK_CODE].rolling(MA_WINDOW).mean()
    market_mode_series = build_market_mode(close, trend_ma, buffer)  # confirm_n==0 用；confirm_n>=1 仅 buffer=0
    momentum = close.pct_change(momentum_window)
    bull_ma200 = close[list(BULL_ETFS)].rolling(200).mean()

    dates = [pd.Timestamp(item) for item in close.index if start <= item <= end]
    if not dates or dates[-1] != end:
        raise ValueError(f"end={end.date()} 不在共同 ETF 交易日历内")
    all_index = {date: idx for idx, date in enumerate(close.index)}
    benchmark_base = float(close.loc[dates[0], BENCHMARK_CODE])

    close_vals_benchmark = close[BENCHMARK_CODE]
    ma_vals = trend_ma

    cash = float(initial_capital)
    open_trade = None
    pending: PendingAllocation | None = None
    trade_rows: list[dict[str, Any]] = []
    nav_rows: list[dict[str, Any]] = []
    last_mode: str | None = None
    min_hold_skips = 0
    switch_count = 0
    total_cost_paid = 0.0

    # 确认状态机（仅 confirm_n>=1 生效）。
    eff_regime: str | None = None
    confirm_counter = 0

    for current_date in dates:
        idx = all_index[current_date]

        # --- T+1 执行 pending（与生产一致），附 bull->bear switch 计数 + cost 累计 ---
        if pending is not None and (open_trade is None or pending.target_code != open_trade.primary_code):
            if can_sell_all(open_trade, idx):
                exec_reason = pending.exit_reason
                exec_target = pending.target_code
                sold_primary = None if open_trade is None else open_trade.primary_code
                if open_trade is not None:
                    exit_gross = sum(
                        float(qty) * float(open_.loc[current_date, code])
                        for code, qty in open_trade.shares.items()
                    )
                    total_cost_paid += exit_gross * cost_one_way
                    trade_row, cash, _legs = close_allocation(
                        open_trade,
                        exit_date=current_date,
                        exit_idx=idx,
                        open_prices=open_.loc[current_date],
                        cost_rate=cost_one_way,
                        exit_reason=exec_reason,
                    )
                    trade_rows.append(trade_row)
                    open_trade = None
                total_cost_paid += cash * cost_one_way
                open_trade, cash, _legs = buy_allocation(
                    date=current_date,
                    idx=idx,
                    pending=pending,
                    cash=cash,
                    open_prices=open_.loc[current_date],
                    cost_rate=cost_one_way,
                )
                if exec_reason == "trend_change" and sold_primary in BULL_POOL and exec_target in BEAR_POOL:
                    switch_count += 1
                pending = None

        portfolio_value = allocation_value(open_trade, cash, close.loc[current_date])
        nav_rows.append(
            {
                "date": current_date.date().isoformat(),
                "nav": float(portfolio_value / initial_capital),
                "benchmark_nav": float(close.loc[current_date, BENCHMARK_CODE] / benchmark_base),
                "hold_etf": "CASH" if open_trade is None else allocation_name(open_trade),
            }
        )

        # --- 是否当日触发 daily_stop（用于 §6 void；仅依赖价格与当前持仓，可在定 mode 前计算）---
        daily_stop_will_fire = False
        primary_ret = None
        if open_trade is not None:
            prev_idx = idx - 1
            if prev_idx >= 0 and idx != open_trade.entry_idx:
                prev_date = close.index[prev_idx]
                primary_ret = float(
                    close.loc[current_date, open_trade.primary_code]
                    / close.loc[prev_date, open_trade.primary_code]
                    - 1.0
                )
                if primary_ret <= DAILY_STOP and choose_bear_target(current_date, momentum) is not None:
                    daily_stop_will_fire = True

        # --- 确定当日 mode ---
        if confirm_n == 0:
            mode = market_mode_series.loc[current_date]
        else:
            cval = float(close_vals_benchmark.loc[current_date])
            mval = float(ma_vals.loc[current_date])
            if not (np.isfinite(cval) and np.isfinite(mval)):
                mode = None
            else:
                below = cval <= mval
                if eff_regime is None:
                    eff_regime = "bear" if below else "bull"
                    confirm_counter = 0
                elif eff_regime == "bear":
                    if not below:  # upcross 即时
                        eff_regime = "bull"
                    confirm_counter = 0
                else:  # eff_regime == "bull"
                    if not below:
                        confirm_counter = 0
                    else:
                        # downcross 进行中
                        if daily_stop_will_fire:
                            # §6：daily_stop 优先，确认作废，regime 维持 bull，止损接管退出
                            confirm_counter = 0
                        else:
                            confirm_counter += 1
                            if confirm_counter >= confirm_n:
                                eff_regime = "bear"
                                confirm_counter = 0
                mode = eff_regime

        mode_changed = mode in {"bull", "bear"} and last_mode in {"bull", "bear"} and mode != last_mode

        # --- 目标 + RuleC 仓位 ---
        normal_target, normal_target_mode = _pick_target(mode, current_date, momentum)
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

        # --- daily_stop（优先于趋势判断，§2/§6/§211）---
        triggered_stop = False
        if open_trade is not None and primary_ret is not None and primary_ret <= DAILY_STOP:
            if idx == open_trade.entry_idx:
                pass  # 入场日豁免（与生产一致）
            else:
                bear_target = choose_bear_target(current_date, momentum)
                if bear_target is not None:
                    pending = PendingAllocation(current_date, bear_target, "bear", "daily_stop", 1.0, None)
                    triggered_stop = True

        # --- 正常目标换仓（含 min_hold 与趋势切换打破规则）---
        if not triggered_stop:
            target = normal_target
            target_mode = normal_target_mode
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
                        pending = PendingAllocation(
                            signal_date=current_date,
                            target_code=target,
                            bull_or_bear=target_mode,
                            exit_reason="trend_change" if mode_changed else "momentum",
                            target_ratio=normal_ratio,
                            overheat_distance=normal_distance,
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
    summary["min_hold_skip_count"] = int(min_hold_skips)
    summary["bull_to_bear_switch_count"] = int(switch_count)
    summary["total_cost_paid"] = float(total_cost_paid)

    return ConfiguredReplay(
        label="",
        confirm_n=confirm_n,
        buffer=buffer,
        nav=nav,
        trades=trades,
        summary=summary,
        bull_to_bear_switch_count=int(switch_count),
        total_cost_paid=float(total_cost_paid),
    )


# ---- 完整性断言：replica(0,0) == 生产 run_shadow_replay ---------------------


def assert_replica_matches_production(
    open_panel: pd.DataFrame,
    close_panel: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
) -> dict[str, Any]:
    """run_confirmed_replay(0,0) 必须与生产 run_shadow_replay 逐日 nav、逐笔 trade 完全一致。"""
    prod = run_shadow_replay(
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=end,
        momentum_window=MOMENTUM_WINDOW,
        cost_one_way=COST_ONE_WAY,
        initial_capital=INITIAL_CAPITAL,
    )
    repl = run_confirmed_replay(
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=end,
        momentum_window=MOMENTUM_WINDOW,
        cost_one_way=COST_ONE_WAY,
        initial_capital=INITIAL_CAPITAL,
        confirm_n=0,
        buffer=0.0,
    )
    merged = prod.nav[["date", "nav", "hold_etf"]].merge(
        repl.nav[["date", "nav", "hold_etf"]],
        on="date",
        how="outer",
        suffixes=("_prod", "_repl"),
        indicator=True,
    )
    date_mismatch = int((merged["_merge"] != "both").sum())
    max_abs_nav_diff = float((merged["nav_prod"] - merged["nav_repl"]).abs().max())
    hold_mismatch = int((merged["hold_etf_prod"] != merged["hold_etf_repl"]).fillna(True).sum())

    sig_cols = ["entry_date", "exit_date", "code", "exit_reason", "target_ratio"]
    prod_sig = prod.trades.reindex(columns=sig_cols).reset_index(drop=True)
    repl_sig = repl.trades.reindex(columns=sig_cols).reset_index(drop=True)
    trade_count_match = bool(len(prod_sig) == len(repl_sig))
    trade_sig_match = bool(trade_count_match and (prod_sig.astype(str) == repl_sig.astype(str)).all().all())

    ok = date_mismatch == 0 and max_abs_nav_diff <= 1e-12 and hold_mismatch == 0 and trade_sig_match
    result = {
        "pass": bool(ok),
        "date_mismatch_count": date_mismatch,
        "max_abs_nav_diff": max_abs_nav_diff,
        "hold_mismatch_count": hold_mismatch,
        "prod_trade_count": int(len(prod_sig)),
        "repl_trade_count": int(len(repl_sig)),
        "trade_signature_match": trade_sig_match,
        "prod_n_trades": int(prod.summary.get("n_total_trades", len(prod.trades))),
        "repl_n_trades": int(repl.summary.get("n_total_trades", len(repl.trades))),
    }
    if not ok:
        raise AssertionError(
            "完整性断言失败：run_confirmed_replay(0,0) 与生产 run_shadow_replay 不一致 -> "
            f"{json.dumps(result, ensure_ascii=False)}"
        )
    return result


# ---- episode 检测（Z=10 连续站回 MA200） ------------------------------------


@dataclass
class Episode:
    episode_id: int
    start_date: pd.Timestamp
    end_date: pd.Timestamp
    contained_event_dates: list[str]
    contained_classifications: list[str]
    is_slow_down: bool


def detect_episodes(
    benchmark_close: pd.Series,
    ma200: pd.Series,
    start: pd.Timestamp,
    end: pd.Timestamp,
) -> list[Episode]:
    """downcross episode 折叠：episode 从 downcross 日起，到 close 连续 >= Z 个交易日站回
    MA200 上方止（Z=EPISODE_RECOVERY_DAYS，a-priori）。其后新 downcross 才算新 episode。

    口径与 v1a detect_downcross_events 一致：仅 signal_date ∈ [start, end] 的 downcross 起始。
    """
    index = benchmark_close.index
    cvals = benchmark_close.to_numpy(dtype=float)
    mvals = ma200.to_numpy(dtype=float)
    n = len(index)

    episodes: list[Episode] = []
    in_episode = False
    ep_start_i = 0
    above_streak = 0
    eid = 0

    for i in range(1, n):
        cur_date = index[i]
        if cur_date > end:
            break
        cur_ma = mvals[i]
        if not np.isfinite(cur_ma):
            continue
        cur_close = cvals[i]

        if not in_episode:
            prev_ma = mvals[i - 1]
            prev_close = cvals[i - 1]
            if (
                start <= cur_date <= end
                and np.isfinite(prev_ma)
                and prev_close > prev_ma
                and cur_close <= cur_ma
            ):
                in_episode = True
                ep_start_i = i
                above_streak = 0
        else:
            if cur_close > cur_ma:
                above_streak += 1
                if above_streak >= EPISODE_RECOVERY_DAYS:
                    eid += 1
                    episodes.append(
                        Episode(
                            episode_id=eid,
                            start_date=index[ep_start_i],
                            end_date=cur_date,
                            contained_event_dates=[],
                            contained_classifications=[],
                            is_slow_down=False,
                        )
                    )
                    in_episode = False
                    above_streak = 0
            else:
                above_streak = 0

    if in_episode:
        eid += 1
        episodes.append(
            Episode(
                episode_id=eid,
                start_date=index[ep_start_i],
                end_date=index[min(n - 1, len(index) - 1)],
                contained_event_dates=[],
                contained_classifications=[],
                is_slow_down=False,
            )
        )
    return episodes


def map_events_to_episodes(episodes: list[Episode], enriched_events: list[dict[str, Any]]) -> None:
    """把 v1a 分类（true_down 等）映射进 episode；含 true_down 的 episode 标 is_slow_down。"""
    for ep in episodes:
        for ev in enriched_events:
            ev_date = pd.Timestamp(ev["signal_date"])
            if ep.start_date <= ev_date <= ep.end_date:
                ep.contained_event_dates.append(ev["signal_date"])
                ep.contained_classifications.append(str(ev["classification"]))
        ep.is_slow_down = "true_down" in ep.contained_classifications


def episode_mdd(nav: pd.DataFrame, ep: Episode) -> float:
    """config nav 在 episode 窗口 [start, end] 内的回撤（窗口内 peak-to-trough）。"""
    window = nav[(nav["date"] >= ep.start_date) & (nav["date"] <= ep.end_date)]
    if window.empty:
        return float("nan")
    dd = window["nav"] / window["nav"].cummax() - 1.0
    return float(dd.min())


# ---- 压力窗口回撤 ----------------------------------------------------------


def window_drawdown(nav: pd.DataFrame, w_start: pd.Timestamp, w_end: pd.Timestamp) -> float:
    window = nav[(nav["date"] >= w_start) & (nav["date"] <= w_end)]
    if window.empty:
        return float("nan")
    dd = window["nav"] / window["nav"].cummax() - 1.0
    return float(dd.min())


# ---- gate 计算（仅 N=3 vs baseline） ---------------------------------------


def compute_gates(
    results: dict[str, ConfiguredReplay],
    episodes: list[Episode],
) -> dict[str, Any]:
    base = results[CONFIG_BASELINE]
    n3 = results[CONFIG_N3]

    switch_delta = n3.bull_to_bear_switch_count - base.bull_to_bear_switch_count
    calmar_base = float(base.summary["calmar"])
    calmar_n3 = float(n3.summary["calmar"])
    calmar_delta = calmar_n3 - calmar_base
    cagr_base = float(base.summary["annual_ret"])
    cagr_n3 = float(n3.summary["annual_ret"])
    cagr_delta_pp = (cagr_n3 - cagr_base) * 100.0

    slow_eps = [ep for ep in episodes if ep.is_slow_down]
    episode_worsen: list[dict[str, Any]] = []
    worst_worsen_pp = float("-inf")
    for ep in slow_eps:
        mdd_base = episode_mdd(base.nav, ep)
        mdd_n3 = episode_mdd(n3.nav, ep)
        # MDD <= 0；worsen_pp > 0 表示 N=3 回撤更深（更差）。
        worsen_pp = (mdd_base - mdd_n3) * 100.0
        episode_worsen.append(
            {
                "episode_id": ep.episode_id,
                "start_date": ep.start_date.date().isoformat(),
                "end_date": ep.end_date.date().isoformat(),
                "mdd_baseline": mdd_base,
                "mdd_n3": mdd_n3,
                "worsen_pp": float(worsen_pp),
            }
        )
        if np.isfinite(worsen_pp):
            worst_worsen_pp = max(worst_worsen_pp, worsen_pp)
    if worst_worsen_pp == float("-inf"):
        worst_worsen_pp = float("nan")

    g1_pass = bool(switch_delta < G1_SWITCH_DELTA_MAX)
    g2_pass = bool(calmar_delta >= G2_CALMAR_DELTA_MIN)
    g3_pass = bool(cagr_delta_pp >= G3_CAGR_DELTA_MIN_PP)
    g4_pass = bool(np.isfinite(worst_worsen_pp) and worst_worsen_pp <= G4_EPISODE_MDD_WORSEN_MAX_PP) or (
        not slow_eps
    )
    # 若无缓慢下跌 episode，G4 无约束对象 -> 视为通过但显式标注（不应发生，仅防御）。

    overall = "go" if (g1_pass and g2_pass and g3_pass and g4_pass) else "no-go"

    return {
        "baseline_id": BASELINE_ID,
        "audit_start_date": AUDIT_START_DATE,
        "audit_end_date": AUDIT_END_DATE,
        "main_config": CONFIG_N3,
        "G1": {
            "metric": "delta_bull_to_bear_switch_count",
            "value": int(switch_delta),
            "threshold": "< 0",
            "pass": g1_pass,
            "nature": "sanity_check_non_decision",
        },
        "G2": {
            "metric": "delta_calmar",
            "value": float(calmar_delta),
            "threshold": ">= +0.10",
            "pass": g2_pass,
            "nature": "core_decision",
        },
        "G3": {
            "metric": "delta_cagr_pp",
            "value": float(cagr_delta_pp),
            "threshold": ">= -0.5pp",
            "pass": g3_pass,
            "nature": "decision",
        },
        "G4": {
            "metric": "max_slow_down_episode_mdd_worsen_pp",
            "value": float(worst_worsen_pp),
            "threshold": "<= +2pp",
            "pass": g4_pass,
            "nature": "worst_case_guardrail",
        },
        "overall_result": overall,
        "slow_down_episode_count": len(slow_eps),
        "episode_worsen_detail": episode_worsen,
        "baseline_calmar": calmar_base,
        "n3_calmar": calmar_n3,
        "baseline_cagr": cagr_base,
        "n3_cagr": cagr_n3,
        "baseline_switch_count": int(base.bull_to_bear_switch_count),
        "n3_switch_count": int(n3.bull_to_bear_switch_count),
    }


# ---- 输出 ------------------------------------------------------------------


def config_metric_row(label: str, res: ConfiguredReplay) -> dict[str, Any]:
    s = res.summary
    return {
        "config": label,
        "confirm_n": res.confirm_n,
        "buffer": res.buffer,
        "CAGR": float(s["annual_ret"]),
        "MDD": float(s["MDD"]),
        "mdd_start": s["mdd_start"],
        "mdd_end": s["mdd_end"],
        "Sharpe": float(s["sharpe"]) if not pd.isna(s["sharpe"]) else None,
        "Calmar": float(s["calmar"]) if not pd.isna(s["calmar"]) else None,
        "bull_to_bear_switch_count": int(res.bull_to_bear_switch_count),
        "n_total_trades": int(s["n_total_trades"]),
        "total_cost_paid": float(res.total_cost_paid),
        "total_ret": float(s["total_ret"]),
    }


def write_config_metrics_csv(results: dict[str, ConfiguredReplay], path: Path) -> None:
    rows = [config_metric_row(label, results[label]) for label, _, _ in CONFIGS]
    pd.DataFrame(rows).to_csv(path, index=False, encoding="utf-8-sig")


def write_stress_windows_csv(results: dict[str, ConfiguredReplay], path: Path) -> None:
    rows: list[dict[str, Any]] = []
    for label, _, _ in CONFIGS:
        res = results[label]
        row: dict[str, Any] = {"config": label}
        for wname, (wstart, wend) in STRESS_WINDOWS.items():
            row[f"dd_{wname}"] = window_drawdown(
                res.nav, pd.Timestamp(wstart), pd.Timestamp(wend)
            )
        rows.append(row)
    pd.DataFrame(rows).to_csv(path, index=False, encoding="utf-8-sig")


def write_episode_table_csv(
    results: dict[str, ConfiguredReplay], episodes: list[Episode], path: Path
) -> None:
    base = results[CONFIG_BASELINE]
    n3 = results[CONFIG_N3]
    rows: list[dict[str, Any]] = []
    for ep in episodes:
        mdd_base = episode_mdd(base.nav, ep)
        mdd_n3 = episode_mdd(n3.nav, ep)
        rows.append(
            {
                "episode_id": ep.episode_id,
                "start_date": ep.start_date.date().isoformat(),
                "end_date": ep.end_date.date().isoformat(),
                "is_slow_down": ep.is_slow_down,
                "contained_event_dates": ",".join(ep.contained_event_dates),
                "contained_classifications": ",".join(ep.contained_classifications),
                "mdd_baseline": mdd_base,
                "mdd_n3": mdd_n3,
                "mdd_worsen_pp": float((mdd_base - mdd_n3) * 100.0),
            }
        )
    pd.DataFrame(rows).to_csv(path, index=False, encoding="utf-8-sig")


def write_gates_json(gates: dict[str, Any], integrity: dict[str, Any], path: Path) -> None:
    payload = dict(gates)
    payload["integrity_replica_vs_production"] = integrity
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def write_decision_memo(
    results: dict[str, ConfiguredReplay],
    gates: dict[str, Any],
    integrity: dict[str, Any],
    episodes: list[Episode],
    path: Path,
) -> None:
    def yn(flag: bool) -> str:
        return "PASS" if flag else "FAIL"

    g1, g2, g3, g4 = gates["G1"], gates["G2"], gates["G3"], gates["G4"]
    overall = gates["overall_result"]
    base = results[CONFIG_BASELINE]
    n3 = results[CONFIG_N3]
    slow_eps = [ep for ep in episodes if ep.is_slow_down]

    lines: list[str] = []
    lines.append("# MA200 Downcross Confirmation V1b — Decision Memo")
    lines.append("")
    lines.append(f"- 基线: `{BASELINE_ID}`")
    lines.append(f"- 回测区间: `{AUDIT_START_DATE}` ~ `{AUDIT_END_DATE}`（冻结基线截止日，同引擎重算）")
    lines.append("- 性质判定: 机制研究反事实回测，**不是生产变更**。go 仅意味着值得提生产变更提案。")
    lines.append("")
    lines.append("## 完整性断言（baseline = 生产引擎）")
    lines.append("")
    lines.append(
        f"`run_confirmed_replay(confirm_n=0, buffer=0)` vs 生产 `run_shadow_replay`："
        f"date_mismatch={integrity['date_mismatch_count']}，max_abs_nav_diff="
        f"{integrity['max_abs_nav_diff']:.2e}，hold_mismatch={integrity['hold_mismatch_count']}，"
        f"trade_signature_match={integrity['trade_signature_match']}，"
        f"trades prod/repl={integrity['prod_trade_count']}/{integrity['repl_trade_count']}。"
        f"**{'PASS' if integrity['pass'] else 'FAIL'}**（baseline 即生产引擎，gate Δ 同引擎有效）。"
    )
    lines.append("")
    lines.append("## 执行摘要")
    lines.append("")
    lines.append(
        f"主配置 N=3 vs 同引擎 baseline：ΔCalmar={g2['value']:+.4f}（G2 {yn(g2['pass'])}），"
        f"ΔCAGR={g3['value']:+.2f}pp（G3 {yn(g3['pass'])}），"
        f"Δ换仓={g1['value']:+d}（G1 {yn(g1['pass'])}），"
        f"缓慢下跌 episode 最坏 MDD 恶化={g4['value']:+.2f}pp（G4 {yn(g4['pass'])}）。"
        f"**结论：{overall}**。"
    )
    lines.append("")
    lines.append("## Gate 结果（仅 N=3 主配置 vs baseline）")
    lines.append("")
    lines.append("| Gate | 指标 | 实际值 | 门槛 | 性质 | 是否通过 |")
    lines.append("|------|------|--------|------|------|----------|")
    lines.append(f"| G1 | Δ(bull→bear switch count) | {g1['value']:+d} | < 0 | sanity | {yn(g1['pass'])} |")
    lines.append(f"| G2 | ΔCalmar | {g2['value']:+.4f} | >= +0.10 | 核心 | {yn(g2['pass'])} |")
    lines.append(f"| G3 | ΔCAGR | {g3['value']:+.2f}pp | >= -0.5pp | 决策 | {yn(g3['pass'])} |")
    lines.append(
        f"| G4 | max 缓慢下跌 episode MDD 恶化 | {g4['value']:+.2f}pp | <= +2pp | 护栏 | {yn(g4['pass'])} |"
    )
    lines.append("")
    lines.append(f"> `v1b_gates.json` overall_result = **{overall}**。G1-G4 全过才 go；任一失败 no-go。")
    lines.append("> sensitivity（N=2 / buffer）不参与 gate，不得救主配置失败。")
    lines.append("")
    lines.append("## 配置对比（主 + 次级）")
    lines.append("")
    lines.append("| 配置 | CAGR | MDD | Sharpe | Calmar | 换仓次数 | 总交易 | cost |")
    lines.append("|------|------|-----|--------|--------|---------|--------|------|")
    for label, _, _ in CONFIGS:
        s = results[label].summary
        sharpe = "" if pd.isna(s["sharpe"]) else f"{s['sharpe']:.2f}"
        calmar = "" if pd.isna(s["calmar"]) else f"{s['calmar']:.2f}"
        tag = " （主）" if label == CONFIG_N3 else ""
        lines.append(
            f"| {label}{tag} | {s['annual_ret']*100:.2f}% | {s['MDD']*100:.2f}% | {sharpe} | "
            f"{calmar} | {results[label].bull_to_bear_switch_count} | {s['n_total_trades']} | "
            f"{results[label].total_cost_paid:.2f} |"
        )
    lines.append("")
    lines.append("## 缓慢下跌 episode worst-case（G4 计算基础）")
    lines.append("")
    if slow_eps:
        lines.append("| episode | 区间 | baseline MDD | N=3 MDD | 恶化(pp) |")
        lines.append("|---------|------|--------------|---------|----------|")
        for d in gates["episode_worsen_detail"]:
            lines.append(
                f"| {d['episode_id']} | {d['start_date']}~{d['end_date']} | "
                f"{d['mdd_baseline']*100:.2f}% | {d['mdd_n3']*100:.2f}% | {d['worsen_pp']:+.2f} |"
            )
    else:
        lines.append("（未检出缓慢下跌 episode；G4 无约束对象——异常，需复核。）")
    lines.append("")
    lines.append(
        f"> episode 边界 Z={EPISODE_RECOVERY_DAYS} 连续站回交易日（a-priori 锁定）。"
        f"缓慢下跌 episode 数 = {len(slow_eps)}，按 episode 加权 robustness，非 36 独立样本。"
    )
    lines.append("")
    lines.append("## 结论")
    lines.append("")
    lines.append(f"**{overall}**")
    lines.append("")
    if overall == "go":
        lines.append("- 机制净改善且 worst-case 受控。建议写生产变更提案（另立项，走正式变更流程），交审计员复核。**本轮不生产化。**")
    else:
        failed = [g for g in ("G1", "G2", "G3", "G4") if not gates[g]["pass"]]
        lines.append(
            f"- 未通过 gate：{', '.join(failed)}。标记 no-go，停止 MA200 确认机制方向。"
            f"记录全部配置指标 / episode 表 / robustness 供未来参考，不启动生产变更。"
        )
        lines.append("- sensitivity 配置数字更好不改变结论（预注册明锁）。结论交审计员（CLAUDE_AUDIT.md）复核。")
    lines.append("")
    lines.append("## 工程边界声明")
    lines.append("")
    lines.append("- 未改任何冻结规则（20 日动量 / RuleC 25% / -7% 止损 / 10 日 min_hold / T+1 / ETF 池 / 牛熊只看 510300）。")
    lines.append("- 唯一改动 = downcross regime 翻转加 N 日连续确认；upcross 即时；daily_stop 优先于未完成确认（§6）。")
    lines.append("- 未改动冻结的生产引擎 run_shadow_replay；baseline 由其忠实复刻 + 完整性断言锁定。")
    lines.append("- 未写 shadow / operator_state 产物；纯反事实回测。")
    lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---- 主流程 ----------------------------------------------------------------


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MA200 downcross confirmation v1b counterfactual backtest.")
    parser.add_argument("--price-dir", type=Path, default=TDX_DAILY_DIR)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    parser.add_argument("--start-date", default=AUDIT_START_DATE)
    parser.add_argument("--end-date", default=AUDIT_END_DATE)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    start = pd.Timestamp(args.start_date)
    end = pd.Timestamp(args.end_date)

    logger.info("loading close panel & MA200 (caliber = production close_panel)")
    open_panel, close_panel, benchmark_close, ma200 = load_close_ma200(args.price_dir, start, end)
    logger.info(
        "panel loaded: %d trading days, %s ~ %s",
        len(close_panel),
        close_panel.index[0].date(),
        close_panel.index[-1].date(),
    )

    # 完整性断言：replica(0,0) == 生产 run_shadow_replay。
    logger.info("integrity check: run_confirmed_replay(0,0) vs production run_shadow_replay")
    integrity = assert_replica_matches_production(open_panel, close_panel, start, end)
    logger.info("integrity PASS: %s", json.dumps(integrity, ensure_ascii=False))

    # episode 检测 + v1a 分类映射。
    from strategy.d_ma200_break_audit_v1a import build_stress_windows

    windows = build_stress_windows(close_panel.index)
    raw_events = detect_downcross_events(benchmark_close, ma200, start, end)
    enriched = [enrich_event(ev, benchmark_close, ma200, windows) for ev in raw_events]
    episodes = detect_episodes(benchmark_close, ma200, start, end)
    map_events_to_episodes(episodes, enriched)
    logger.info(
        "detected %d downcross events, %d episodes (%d slow-down)",
        len(enriched),
        len(episodes),
        sum(1 for ep in episodes if ep.is_slow_down),
    )

    # 跑配置矩阵（同脚本、同引擎、同区间）。
    results: dict[str, ConfiguredReplay] = {}
    for label, n, buf in CONFIGS:
        logger.info("running config %s (confirm_n=%d buffer=%.4f)", label, n, buf)
        res = run_confirmed_replay(
            open_panel=open_panel,
            close_panel=close_panel,
            start=start,
            end=end,
            momentum_window=MOMENTUM_WINDOW,
            cost_one_way=COST_ONE_WAY,
            initial_capital=INITIAL_CAPITAL,
            confirm_n=n,
            buffer=buf,
        )
        res.label = label
        results[label] = res
        logger.info(
            "  %s: CAGR=%.2f%% MDD=%.2f%% Calmar=%.3f switch=%d trades=%d",
            label,
            res.summary["annual_ret"] * 100,
            res.summary["MDD"] * 100,
            res.summary["calmar"],
            res.bull_to_bear_switch_count,
            res.summary["n_total_trades"],
        )

    gates = compute_gates(results, episodes)

    # 写出。
    write_config_metrics_csv(results, args.output_dir / "v1b_config_metrics.csv")
    write_stress_windows_csv(results, args.output_dir / "v1b_stress_windows.csv")
    write_episode_table_csv(results, episodes, args.output_dir / "v1b_episode_table.csv")
    write_gates_json(gates, integrity, args.output_dir / "v1b_gates.json")
    write_decision_memo(results, gates, integrity, episodes, args.output_dir / "decision_memo.md")

    logger.info("=== gate result ===")
    logger.info("G1 Δswitch = %d pass=%s", gates["G1"]["value"], gates["G1"]["pass"])
    logger.info("G2 ΔCalmar = %.4f pass=%s", gates["G2"]["value"], gates["G2"]["pass"])
    logger.info("G3 ΔCAGR = %.3fpp pass=%s", gates["G3"]["value"], gates["G3"]["pass"])
    logger.info("G4 max slow-episode MDD worsen = %.3fpp pass=%s", gates["G4"]["value"], gates["G4"]["pass"])
    logger.info("overall_result = %s", gates["overall_result"])
    logger.info("outputs written to %s", args.output_dir)


if __name__ == "__main__":
    main()
