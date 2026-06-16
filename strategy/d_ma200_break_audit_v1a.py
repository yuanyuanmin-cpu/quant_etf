"""MA200 Downcross Audit V1a.

独立机制诊断：审计 510300 close 跌破 MA200 历史事件的假跌破（false break）比率，
以及这些事件对 D100 RuleC_clean 策略牛转熊换仓动作的影响量，判定是否值得立项
MA200 buffer / 连续确认机制（v1b）。

性质判定：独立机制诊断，不是生产变更。基线 D100 RuleC_clean @ 2026-06-09。

预注册：docs/research_d_ma200_break_audit_v1a.md（运行前锁定，本脚本不得改动定义）。

口径锁定：
- close / MA200 与生产 close_panel 完全一致（etf_momentum_rotation.load_price_panel 的
  TDX parquet close），510300 不另做分红前复权，不引入独立复权价。
- replay 用 strategy.d_shadow_run_v1.run_shadow_replay 纯 replay 结果，
  不调用 shadow main，不写 shadow / operator_state。

三态 gate（机器判定，写入 checks.json）：
- G1 false_break_rate >= 30%
- G2 action_impact_count >= 5
- G3 action_impact 中 false_break + ambiguous 事件数 >= 2
- overall_result 短路求值：
    if not G1 or not G2 -> "no-go"
    elif not G3 or classifiable_count < 8 -> "observe"
    else -> "go"
"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.paths import RESEARCH_OUTPUT_DIR, TDX_DAILY_DIR
from strategy.d_baseline_attribution_v1 import STRESS_WINDOWS
from strategy.d_shadow_run_v1 import run_shadow_replay
from strategy.etf_momentum_rotation import (
    BEAR_ETFS,
    BENCHMARK_CODE,
    BULL_ETFS,
    COST_ONE_WAY,
    INITIAL_CAPITAL,
    MOMENTUM_WINDOW,
    START_DATE,
    load_price_panel,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("d_ma200_break_audit_v1a")

# ---- 预注册锁定常量（不得改动定义） ----------------------------------------

BASELINE_ID = "D100 RuleC_clean @ 2026-06-09"
AUDIT_END_DATE = "2026-06-09"  # 冻结基线截止日
MA_WINDOW = 200
FORWARD_WINDOW = 20  # 前瞻交易日数（ret_20d / recovery 窗口）

FALSE_BREAK_RET_FLOOR = -0.02  # ret_20d >= -2% 且重新站回 -> false_break

# 分类阈值
G1_FALSE_BREAK_RATE_THRESHOLD = 0.30
G2_ACTION_IMPACT_THRESHOLD = 5
G3_FALSE_BREAK_AMBIGUOUS_THRESHOLD = 2
CLASSIFIABLE_RELIABILITY_FLOOR = 8

STRESS_WINDOW_EXPAND_DAYS = 20  # 压力窗口前后各扩展的交易日数

BULL_POOL = set(BULL_ETFS)
BEAR_POOL = set(BEAR_ETFS)

OUTPUT_DIR = RESEARCH_OUTPUT_DIR / "d_ma200_break_audit_v1a"

EVENT_COLUMNS = [
    "signal_date",
    "close_event",
    "ma200",
    "distance_to_ma200",
    "day20_date",
    "close_t20",
    "ret_20d",
    "recovered_within_20d",
    "recovery_date",
    "days_to_recover",
    "classification",
    "insufficient_forward_window",
    "pending_or_trade_impacted",
    "impact_reason",
    "stress_window_tags",
    "stress_expanded_hit",
]


# ---- 数据加载与 MA200 ------------------------------------------------------


def load_close_ma200(
    price_dir: Path, start: pd.Timestamp, end: pd.Timestamp
) -> tuple[pd.DataFrame, pd.DataFrame, pd.Series, pd.Series]:
    """加载与生产完全一致的 close panel，并计算 510300 MA200（SMA200）。

    返回 (open_panel, close_panel, benchmark_close, ma200)，索引为共同 ETF 交易日历，
    截止 end（冻结基线截止日）。
    """
    open_panel, close_panel = load_price_panel(price_dir, start, end)
    # 锁定分析区间至 end（不使用 end 之后的数据计算前瞻窗口）。
    mask = close_panel.index <= end
    open_panel = open_panel.loc[mask]
    close_panel = close_panel.loc[mask]
    benchmark_close = close_panel[BENCHMARK_CODE]
    ma200 = benchmark_close.rolling(MA_WINDOW).mean()
    return open_panel, close_panel, benchmark_close, ma200


# ---- 压力窗口 --------------------------------------------------------------


def build_stress_windows(calendar: pd.DatetimeIndex) -> dict[str, dict[str, pd.Timestamp]]:
    """将 STRESS_WINDOWS 的每个窗口前后各扩展 STRESS_WINDOW_EXPAND_DAYS 个交易日。

    返回 {窗口名: {base_start, base_end, exp_start, exp_end}}。
    """
    cal = pd.DatetimeIndex(sorted(calendar))
    n = len(cal)
    windows: dict[str, dict[str, pd.Timestamp]] = {}
    for name, (start_str, end_str) in STRESS_WINDOWS.items():
        base_start = pd.Timestamp(start_str)
        base_end = pd.Timestamp(end_str)
        # 扩展：base_start 对应交易日历的左 searchsorted 位置往前 N，base_end 往后 N。
        left = int(cal.searchsorted(base_start, side="left"))
        right = int(cal.searchsorted(base_end, side="right")) - 1
        exp_left = max(left - STRESS_WINDOW_EXPAND_DAYS, 0)
        exp_right = min(right + STRESS_WINDOW_EXPAND_DAYS, n - 1)
        windows[name] = {
            "base_start": base_start,
            "base_end": base_end,
            "exp_start": cal[exp_left] if n else base_start,
            "exp_end": cal[exp_right] if n else base_end,
        }
    return windows


def tag_stress(
    signal_date: pd.Timestamp, windows: dict[str, dict[str, pd.Timestamp]]
) -> tuple[list[str], list[str]]:
    base_tags = [
        name
        for name, w in windows.items()
        if w["base_start"] <= signal_date <= w["base_end"]
    ]
    exp_tags = [
        name
        for name, w in windows.items()
        if w["exp_start"] <= signal_date <= w["exp_end"]
    ]
    return base_tags, exp_tags


# ---- downcross 事件检测 ----------------------------------------------------


def detect_downcross_events(
    close: pd.Series, ma200: pd.Series, start: pd.Timestamp, end: pd.Timestamp
) -> list[dict[str, Any]]:
    """检测 downcross：前一交易日 close>MA200，当日 close<=MA200，两日 MA200 均有限。

    口径与生产 build_market_mode(buffer=0) 的 bull->bear 翻转完全一致。
    事件 signal_date 锁定在预注册区间 [start, end]（MA200 仍用全历史 rolling，与生产一致）。
    """
    index = close.index
    close_vals = close.to_numpy(dtype=float)
    ma_vals = ma200.to_numpy(dtype=float)
    events: list[dict[str, Any]] = []
    for i in range(1, len(index)):
        signal_date = index[i]
        if signal_date > end:
            break
        if signal_date < start:
            continue
        prev_ma = ma_vals[i - 1]
        cur_ma = ma_vals[i]
        if not (np.isfinite(prev_ma) and np.isfinite(cur_ma)):
            continue
        prev_close = close_vals[i - 1]
        cur_close = close_vals[i]
        if prev_close > prev_ma and cur_close <= cur_ma:
            events.append({"signal_idx": i, "signal_date": signal_date})
    return events


def enrich_event(
    event: dict[str, Any],
    close: pd.Series,
    ma200: pd.Series,
    windows: dict[str, dict[str, pd.Timestamp]],
) -> dict[str, Any]:
    """补全单个 downcross 事件的衍生字段（ret_20d / recovery / 分类）。"""
    index = close.index
    close_vals = close.to_numpy(dtype=float)
    ma_vals = ma200.to_numpy(dtype=float)
    n = len(index)

    i = int(event["signal_idx"])
    signal_date = index[i]
    close_event = float(close_vals[i])
    ma_event = float(ma_vals[i])
    distance_to_ma200 = close_event / ma_event - 1.0

    last_window_idx = i + FORWARD_WINDOW
    insufficient = last_window_idx >= n

    # ret_20d：基准点锁定在事件日，close_t20 = signal_date 后第 20 个交易日收盘。
    if insufficient:
        day20_date: pd.Timestamp | None = None
        close_t20: float | None = None
        ret_20d: float | None = None
    else:
        day20_date = index[last_window_idx]
        close_t20 = float(close_vals[last_window_idx])
        ret_20d = close_t20 / close_event - 1.0

    # recovery：20 日窗口内首个 close > MA200（首次站回，取最早）。
    # 区间为 signal_date 后第 1..20 个交易日（不含 signal_date）；不足 20 日时取可用区间。
    window_end_idx = min(i + FORWARD_WINDOW, n - 1)
    recovery_date: pd.Timestamp | None = None
    days_to_recover: int | None = None
    for j in range(i + 1, window_end_idx + 1):
        if np.isfinite(ma_vals[j]) and close_vals[j] > ma_vals[j]:
            recovery_date = index[j]
            days_to_recover = j - i
            break
    recovered_within_20d = recovery_date is not None

    # 分类（互斥，按优先级）；insufficient 事件不进入 gate 分母，单独标记。
    if insufficient:
        classification = "insufficient_forward_window"
    elif recovered_within_20d and ret_20d is not None and ret_20d >= FALSE_BREAK_RET_FLOOR:
        classification = "false_break"
    elif recovered_within_20d and ret_20d is not None and ret_20d < FALSE_BREAK_RET_FLOOR:
        classification = "ambiguous"
    else:
        classification = "true_down"

    base_tags, exp_tags = tag_stress(signal_date, windows)

    return {
        "signal_idx": i,
        "signal_date": signal_date.date().isoformat(),
        "close_event": close_event,
        "ma200": ma_event,
        "distance_to_ma200": distance_to_ma200,
        "day20_date": day20_date.date().isoformat() if day20_date is not None else None,
        "close_t20": close_t20,
        "ret_20d": ret_20d,
        "recovered_within_20d": bool(recovered_within_20d),
        "recovery_date": recovery_date.date().isoformat() if recovery_date is not None else None,
        "days_to_recover": int(days_to_recover) if days_to_recover is not None else None,
        "classification": classification,
        "insufficient_forward_window": bool(insufficient),
        "stress_window_tags": ",".join(base_tags),
        "stress_expanded_hit": ",".join(exp_tags),
    }


# ---- action_impact（两条件同时满足） --------------------------------------


def build_replay_daily_index(daily: pd.DataFrame) -> dict[str, dict[str, Any]]:
    """把 replay.daily 按日期（iso str）索引，便于按 signal_date / signal_date+1 查询。"""
    records: dict[str, dict[str, Any]] = {}
    for row in daily.to_dict(orient="records"):
        records[str(row["date"])] = row
    return records


def is_trend_change_to_bear(pending: Any) -> bool:
    if not isinstance(pending, dict):
        return False
    target = pending.get("target_code")
    reason = pending.get("exit_reason")
    return bool(reason == "trend_change" and target in BEAR_POOL)


def assess_action_impact(
    enriched: dict[str, Any],
    close_index: pd.DatetimeIndex,
    replay_by_date: dict[str, dict[str, Any]],
) -> tuple[bool, str]:
    """两条件同时满足才算 action_impact：

    ① signal_date 当日 replay 持仓在牛市池（current_code_after_open ∈ BULL_POOL）。
    ② replay 在 signal_date(T) 或 signal_date+1(T+1) 产生 trend_change pending 切向熊市池。

    已在熊市池时发生的 downcross 不计入（条件 ① 不满足）。
    """
    i = int(enriched["signal_idx"])
    signal_date_str = enriched["signal_date"]
    row_t = replay_by_date.get(signal_date_str)
    if row_t is None:
        return False, "no_replay_row_for_signal_date"

    # 条件 ①：当日持仓在牛市池。
    holding = row_t.get("current_code_after_open")
    if holding not in BULL_POOL:
        return False, f"holding_not_bull_pool({holding})"

    # 条件 ②：T 或 T+1 产生 trend_change pending 切向熊市池。
    if is_trend_change_to_bear(row_t.get("pending_order_after")):
        return True, "bull_holding_trend_change_T"

    next_idx = i + 1
    if next_idx < len(close_index):
        next_date_str = close_index[next_idx].date().isoformat()
        row_t1 = replay_by_date.get(next_date_str)
        if row_t1 is not None and is_trend_change_to_bear(row_t1.get("pending_order_after")):
            return True, "bull_holding_trend_change_T1"

    return False, "no_trend_change_to_bear_pending_T_or_T1"


# ---- gate 计算 -------------------------------------------------------------


def compute_gates(events: pd.DataFrame) -> dict[str, Any]:
    classifiable_mask = events["classification"].isin(["false_break", "ambiguous", "true_down"])
    classifiable = events[classifiable_mask]
    classifiable_count = int(len(classifiable))
    false_break_count = int((classifiable["classification"] == "false_break").sum())
    ambiguous_count = int((classifiable["classification"] == "ambiguous").sum())
    true_down_count = int((classifiable["classification"] == "true_down").sum())
    insufficient_count = int((events["classification"] == "insufficient_forward_window").sum())

    false_break_rate = (false_break_count / classifiable_count) if classifiable_count else 0.0

    impacted = events[events["pending_or_trade_impacted"]]
    action_impact_count = int(len(impacted))
    impact_false_break = int((impacted["classification"] == "false_break").sum())
    impact_ambiguous = int((impacted["classification"] == "ambiguous").sum())
    impact_true_down = int((impacted["classification"] == "true_down").sum())
    impact_insufficient = int((impacted["classification"] == "insufficient_forward_window").sum())
    g3_value = impact_false_break + impact_ambiguous

    g1_pass = bool(false_break_rate >= G1_FALSE_BREAK_RATE_THRESHOLD)
    g2_pass = bool(action_impact_count >= G2_ACTION_IMPACT_THRESHOLD)
    g3_pass = bool(g3_value >= G3_FALSE_BREAK_AMBIGUOUS_THRESHOLD)

    # overall_result 短路求值，单一来源，无解读空间。
    if not g1_pass or not g2_pass:
        overall_result = "no-go"
    elif not g3_pass or classifiable_count < CLASSIFIABLE_RELIABILITY_FLOOR:
        overall_result = "observe"
    else:
        overall_result = "go"

    return {
        "baseline_id": BASELINE_ID,
        "audit_end_date": AUDIT_END_DATE,
        "G1": {
            "metric": "false_break_rate",
            "value": float(false_break_rate),
            "threshold": G1_FALSE_BREAK_RATE_THRESHOLD,
            "pass": g1_pass,
        },
        "G2": {
            "metric": "action_impact_count",
            "value": action_impact_count,
            "threshold": G2_ACTION_IMPACT_THRESHOLD,
            "pass": g2_pass,
        },
        "G3": {
            "metric": "action_impact_false_break_plus_ambiguous",
            "value": g3_value,
            "threshold": G3_FALSE_BREAK_AMBIGUOUS_THRESHOLD,
            "pass": g3_pass,
        },
        "overall_result": overall_result,
        "classifiable_downcross_count": classifiable_count,
        "classifiable_reliability_floor": CLASSIFIABLE_RELIABILITY_FLOOR,
        "classifiable_reliable": bool(classifiable_count >= CLASSIFIABLE_RELIABILITY_FLOOR),
        "false_break_count": false_break_count,
        "ambiguous_count": ambiguous_count,
        "true_down_count": true_down_count,
        "insufficient_forward_window_count": insufficient_count,
        "total_downcross_events": int(len(events)),
        "action_impact_cross_tab": {
            "false_break": impact_false_break,
            "ambiguous": impact_ambiguous,
            "true_down": impact_true_down,
            "insufficient_forward_window": impact_insufficient,
        },
    }


# ---- 输出 ------------------------------------------------------------------


def write_summary_csv(gates: dict[str, Any], path: Path) -> None:
    rows = [
        {"metric": "false_break_rate", "value": gates["G1"]["value"], "threshold": gates["G1"]["threshold"], "pass": gates["G1"]["pass"]},
        {"metric": "action_impact_count", "value": gates["G2"]["value"], "threshold": gates["G2"]["threshold"], "pass": gates["G2"]["pass"]},
        {"metric": "action_impact_false_break_plus_ambiguous", "value": gates["G3"]["value"], "threshold": gates["G3"]["threshold"], "pass": gates["G3"]["pass"]},
        {"metric": "classifiable_downcross_count", "value": gates["classifiable_downcross_count"], "threshold": CLASSIFIABLE_RELIABILITY_FLOOR, "pass": gates["classifiable_reliable"]},
        {"metric": "false_break_count", "value": gates["false_break_count"], "threshold": "", "pass": ""},
        {"metric": "ambiguous_count", "value": gates["ambiguous_count"], "threshold": "", "pass": ""},
        {"metric": "true_down_count", "value": gates["true_down_count"], "threshold": "", "pass": ""},
        {"metric": "insufficient_forward_window_count", "value": gates["insufficient_forward_window_count"], "threshold": "", "pass": ""},
        {"metric": "total_downcross_events", "value": gates["total_downcross_events"], "threshold": "", "pass": ""},
        {"metric": "overall_result", "value": gates["overall_result"], "threshold": "", "pass": ""},
    ]
    pd.DataFrame(rows).to_csv(path, index=False, encoding="utf-8-sig")


def write_decision_memo(
    gates: dict[str, Any],
    adjustment_status: str,
    adjustment_note: str,
    path: Path,
) -> None:
    g1, g2, g3 = gates["G1"], gates["G2"], gates["G3"]
    ct = gates["action_impact_cross_tab"]
    overall = gates["overall_result"]

    def yn(flag: bool) -> str:
        return "PASS" if flag else "FAIL"

    lines: list[str] = []
    lines.append("# MA200 Downcross Audit V1a — Decision Memo")
    lines.append("")
    lines.append(f"- 基线: `{BASELINE_ID}`")
    lines.append(f"- 审计区间: `{START_DATE}` ~ `{AUDIT_END_DATE}`（冻结基线截止日）")
    lines.append("- 性质判定: 独立机制诊断，不是生产变更。")
    lines.append("")
    lines.append("## 执行摘要")
    lines.append("")
    lines.append(
        f"510300 close 跌破 MA200 共 {gates['total_downcross_events']} 次事件（可分类 "
        f"{gates['classifiable_downcross_count']} 次，前瞻不足 20 日 "
        f"{gates['insufficient_forward_window_count']} 次）。false_break_rate="
        f"{g1['value']:.2%}（G1 {yn(g1['pass'])}），action_impact_count={g2['value']}"
        f"（G2 {yn(g2['pass'])}），action_impact 中 false_break+ambiguous={g3['value']}"
        f"（G3 {yn(g3['pass'])}）。**结论：{overall}**。"
    )
    lines.append("")
    lines.append("## TDX 510300 close 复权状态记录（执行前置确认项）")
    lines.append("")
    lines.append("| 项 | 记录 |")
    lines.append("|----|------|")
    lines.append(f"| 复权状态（不复权 / 前复权 / 后复权） | {adjustment_status} |")
    lines.append(f"| 依据 | {adjustment_note} |")
    lines.append("")
    lines.append(
        "> 研究口径跟随生产不变（不另做分红前复权）。记录复权状态仅用于解读 false_break 中"
        "分红跳空成分占比：510300 为不复权，ex-dividend 日的跳空会自然产生伪 downcross，"
        "这些伪信号在生产中是真实触发过换仓的事件，正是本研究要捕获的信号脆弱性。"
    )
    lines.append("")
    lines.append("## Gate 结果")
    lines.append("")
    lines.append("| Gate | 指标 | 实际值 | 门槛 | 是否通过 |")
    lines.append("|------|------|--------|------|----------|")
    lines.append(f"| G1 | false_break_rate | {g1['value']:.2%} | >= 30% | {yn(g1['pass'])} |")
    lines.append(f"| G2 | action_impact_count | {g2['value']} | >= 5 | {yn(g2['pass'])} |")
    lines.append(
        f"| G3 | action_impact 中 false_break + ambiguous 事件数 | {g3['value']} | >= 2 | {yn(g3['pass'])} |"
    )
    lines.append("")
    lines.append(f"- classifiable_downcross_count = {gates['classifiable_downcross_count']}"
                 f"（可靠性下限 {CLASSIFIABLE_RELIABILITY_FLOOR}，"
                 f"{'达到' if gates['classifiable_reliable'] else '未达到'}）")
    lines.append(f"- false_break_count = {gates['false_break_count']}")
    lines.append(f"- ambiguous_count = {gates['ambiguous_count']}")
    lines.append(f"- true_down_count = {gates['true_down_count']}")
    lines.append(f"- insufficient_forward_window_count = {gates['insufficient_forward_window_count']}")
    lines.append("")
    lines.append("## action_impact × classification 交叉表")
    lines.append("")
    lines.append("| classification | action_impact 事件数 |")
    lines.append("|----------------|---------------------|")
    lines.append(f"| false_break | {ct['false_break']} |")
    lines.append(f"| ambiguous | {ct['ambiguous']} |")
    lines.append(f"| true_down | {ct['true_down']} |")
    lines.append(f"| insufficient_forward_window | {ct['insufficient_forward_window']} |")
    lines.append("")
    lines.append(f"> G3 = false_break + ambiguous 行计数 = {g3['value']}（门槛 2，{yn(g3['pass'])}）。")
    lines.append("")
    lines.append("## G3 明确表态")
    lines.append("")
    g3_action_total = ct["false_break"] + ct["ambiguous"] + ct["true_down"] + ct["insufficient_forward_window"]
    if not g1["pass"] or not g2["pass"]:
        lines.append(
            f"G1 或 G2 未通过，结论为 **no-go**，G3 不构成立项依据。"
            f"action_impact 共 {g3_action_total} 次，其中 false_break+ambiguous {g3['value']} 次。"
            f"记录数据供未来参考，不启动 v1b。"
        )
    elif not g3["pass"]:
        lines.append(
            f"G1、G2 通过但 G3 未通过：action_impact 中 false_break+ambiguous 仅 {g3['value']} 次"
            f"（< 门槛 2），换仓几乎全部为 true_down（{ct['true_down']} 次）。这些换仓是正确的"
            f"制度性退出，buffer / 连续确认机制只会延迟正确退出。结论为 **observe**，不建议 go v1b。"
        )
    else:
        lines.append(
            f"G1、G2、G3 全部通过：action_impact 中 false_break+ambiguous {g3['value']} 次"
            f"（>= 门槛 2），存在被假跌破直接驱动的不必要换仓。结论为 **go**，建议立项 "
            f"d_ma200_break_audit_v1b 做 buffer / 连续确认机制反事实回测。"
        )
        if gates["classifiable_downcross_count"] < CLASSIFIABLE_RELIABILITY_FLOOR:
            lines.append("")
            lines.append(
                f"> 注意：classifiable_downcross_count={gates['classifiable_downcross_count']} "
                f"< {CLASSIFIABLE_RELIABILITY_FLOOR}，样本可靠性不足，按结论三态定义降级为 **observe**。"
            )
    lines.append("")
    lines.append("## 结论")
    lines.append("")
    lines.append(f"**{overall}**")
    lines.append("")
    if overall == "go":
        lines.append("- 下一步：立项 `d_ma200_break_audit_v1b`，做 buffer / 连续确认机制的反事实回测。本轮不实现 v1b。")
    elif overall == "observe":
        lines.append("- 下一步：停止本方向研究，记录 false_break_rate、action_impact_count、交叉表数据供未来参考。")
        lines.append("- 不向研究窗口回退；结论交审计员（CLAUDE_AUDIT.md）复核。")
    else:
        lines.append("- 下一步：停止 MA200 buffer / 连续确认机制研究，标记 no-go。记录指标供未来参考，不启动下一步。")
        lines.append("- 结论交审计员（CLAUDE_AUDIT.md）复核。")
    lines.append("")
    lines.append("## 工程边界声明")
    lines.append("")
    lines.append("- 未扩 ETF 池，未改 20 日动量窗口 / MA200 / RuleC / -7% 止损 / 10 日 min_hold / T+1 生产逻辑。")
    lines.append("- 未手工编辑 operator_state.json 或 history；replay 用 run_shadow_replay 纯 replay，不写 shadow 产物。")
    lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def detect_adjustment_status(price_dir: Path) -> tuple[str, str]:
    """读取 tdx_price_adjustments.csv，判定 510300 的复权状态（仅用于记录，不改口径）。"""
    adj_path = price_dir / "tdx_price_adjustments.csv"
    if not adj_path.exists():
        return ("不复权", f"{adj_path} 不存在；TDX parquet close 为原始不复权价。")
    adj = pd.read_csv(adj_path, dtype={"code": str})
    codes = set(adj["code"].astype(str).str.zfill(6))
    if "510300" not in codes:
        return (
            "不复权",
            f"{adj_path.name} 中无 510300 记录（仅含 {sorted(codes)}）；"
            "510300 不在份额折算/复权清单内，TDX close 为原始不复权价。",
        )
    rows = adj[adj["code"].astype(str).str.zfill(6) == "510300"]
    statuses = sorted(set(rows["status"].dropna().astype(str)))
    return ("后复权（已应用份额折算）", f"{adj_path.name} 中 510300 status={statuses}。")


# ---- 主流程 ----------------------------------------------------------------


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MA200 downcross audit v1a (independent diagnostic).")
    parser.add_argument("--price-dir", type=Path, default=TDX_DAILY_DIR)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    parser.add_argument("--start-date", default=START_DATE)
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

    adjustment_status, adjustment_note = detect_adjustment_status(args.price_dir)
    logger.info("510300 adjustment status: %s (%s)", adjustment_status, adjustment_note)

    windows = build_stress_windows(close_panel.index)

    raw_events = detect_downcross_events(benchmark_close, ma200, start, end)
    logger.info("detected %d downcross events", len(raw_events))

    enriched = [enrich_event(ev, benchmark_close, ma200, windows) for ev in raw_events]

    logger.info("running run_shadow_replay (pure replay, no shadow/operator_state writes)")
    replay = run_shadow_replay(
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=end,
        momentum_window=MOMENTUM_WINDOW,
        cost_one_way=COST_ONE_WAY,
        initial_capital=INITIAL_CAPITAL,
    )
    replay_by_date = build_replay_daily_index(replay.daily)

    # 完整性校验：downcross 集合应与 replay 的 bull->bear 翻转一致。
    replay_bull_to_bear = {
        str(row["date"])
        for row in replay.daily.to_dict(orient="records")
        if row.get("mode_changed") and row.get("market_mode") == "bear"
    }
    downcross_dates = {ev["signal_date"] for ev in enriched}
    only_in_downcross = sorted(downcross_dates - replay_bull_to_bear)
    only_in_replay = sorted(replay_bull_to_bear - downcross_dates)
    if only_in_downcross or only_in_replay:
        logger.warning(
            "downcross vs replay flip mismatch: only_in_downcross=%s only_in_replay=%s",
            only_in_downcross,
            only_in_replay,
        )
    else:
        logger.info("integrity OK: downcross set == replay bull->bear flip set (%d events)", len(downcross_dates))

    for record in enriched:
        impacted, reason = assess_action_impact(record, close_panel.index, replay_by_date)
        record["pending_or_trade_impacted"] = bool(impacted)
        record["impact_reason"] = reason

    events_df = pd.DataFrame(enriched)
    if not events_df.empty:
        events_df = events_df[["signal_idx"] + EVENT_COLUMNS].drop(columns=["signal_idx"])
    else:
        events_df = pd.DataFrame(columns=EVENT_COLUMNS)

    gates = compute_gates(events_df)
    gates["integrity_downcross_vs_replay_flip_match"] = bool(
        not only_in_downcross and not only_in_replay
    )
    gates["adjustment_status_510300"] = adjustment_status

    action_df = events_df[events_df["pending_or_trade_impacted"]].copy()

    # 写出。
    events_path = args.output_dir / "ma200_downcross_events.csv"
    summary_path = args.output_dir / "ma200_downcross_summary.csv"
    action_path = args.output_dir / "ma200_downcross_action_events.csv"
    checks_path = args.output_dir / "checks.json"
    memo_path = args.output_dir / "decision_memo.md"

    events_df.to_csv(events_path, index=False, encoding="utf-8-sig")
    write_summary_csv(gates, summary_path)
    action_df.to_csv(action_path, index=False, encoding="utf-8-sig")
    with checks_path.open("w", encoding="utf-8") as f:
        json.dump(gates, f, ensure_ascii=False, indent=2)
    write_decision_memo(gates, adjustment_status, adjustment_note, memo_path)

    logger.info("=== gate result ===")
    logger.info("G1 false_break_rate = %.4f pass=%s", gates["G1"]["value"], gates["G1"]["pass"])
    logger.info("G2 action_impact_count = %d pass=%s", gates["G2"]["value"], gates["G2"]["pass"])
    logger.info("G3 false_break+ambiguous = %d pass=%s", gates["G3"]["value"], gates["G3"]["pass"])
    logger.info("classifiable_downcross_count = %d", gates["classifiable_downcross_count"])
    logger.info("overall_result = %s", gates["overall_result"])
    logger.info("outputs written to %s", args.output_dir)


if __name__ == "__main__":
    main()
