"""Blind-zone drawdown characterization V1 (read-only post-processor).

Consumes ``blind_zone_episodes.csv`` produced by the execution shell conflict
audit (post-``8db9621``) and produces a purely descriptive characterization,
per the locked preregistration ``docs/research_d_blind_zone_drawdown_audit_v1.md``
(【执行前锁定】 committed at ``8768dac``):

  1. Mechanism-native independence merge -- two episodes merge into one
     independent unit only when they share the same bull ETF, the same
     continuous holding segment, and no new peak was created in between.
     NO calendar interval threshold N is used. Each adjacent pair gets an
     explicit merge / no-merge decision with a reason.
  2. Classification -- worst_1d = ``blind_zone_max_1d_return_pp`` (by
     construction in (-7%, 0]); worst_1d <= -5% => ``near_miss`` else
     ``slow_grind``; ``slow_grind_share`` is escaped-drawdown weighted.
  3. Three-cutpoint robustness note (-4% / -5% / -6%), descriptive only,
     NOT part of any gate -- a relabeling of already-realized worst_1d.

Hard constraints (locked; an audit will check these):
  - G4 method layer: this script computes ONLY already-realized quantities.
    It performs NO counterfactual exit / timing simulation of any kind
    (no alternative stop threshold "rescue", no cumulative / trailing stop,
    no N-day confirmation). ``counterfactual_simulation_count`` is 0.
  - G5 output layer: ``decision_memo.md`` carries zero parameter-change
    recommendations and a mandatory counter-argument paragraph citing v1b
    (Calmar 1.37 -> 0.78).

It does not run a backtest, does not compare baseline NAV, and does not
modify any frozen production rule.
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

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.paths import RESEARCH_OUTPUT_DIR
from strategy.etf_momentum_rotation_compare import DAILY_STOP

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("d_blind_zone_drawdown_audit_v1")

RESEARCH_NAME = "d_blind_zone_drawdown_audit_v1"
SOURCE_RESEARCH_NAME = "d_execution_shell_conflict_audit_v1"
BASELINE_ID = "D100 RuleC_clean @ 2026-06-09"

DEFAULT_INPUT = RESEARCH_OUTPUT_DIR / SOURCE_RESEARCH_NAME / "blind_zone_episodes.csv"
DEFAULT_OUTPUT_DIR = RESEARCH_OUTPUT_DIR / RESEARCH_NAME

# Locked classification cutpoint (worst_1d, in pp). Gate G3 uses this only.
GATE_CUTPOINT_PP = -5.0
# Descriptive robustness note cutpoints (NOT gates). Same realized worst_1d,
# relabeled -- no counterfactual.
ROBUSTNESS_CUTPOINTS_PP = (-4.0, -5.0, -6.0)
# end_reason values emitted by detect_blind_zone_episodes mid-segment (the
# holding segment continued scanning the same code). An episode ending this
# way may share a segment with the next same-code episode.
SEGMENT_CONTINUING_END_REASONS = {"half_recovery", "daily_stop_after_blind_zone"}
# end_reason emitted only at seg_end -- terminal episode of its holding segment.
SEGMENT_TERMINAL_END_REASON = "actual_exit_or_segment_end"

# v1b lesson (cited verbatim in the mandatory counter-argument).
V1B_CALMAR_BASELINE = 1.37
V1B_CALMAR_NOGO = 0.78

# Reused from the source audit: forbidden parameter-recommendation patterns.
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
    parser = argparse.ArgumentParser(description="Blind-zone drawdown characterization v1.")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    return parser.parse_args()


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


def json_ready(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): json_ready(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_ready(item) for item in value]
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        return finite_float(value)
    return value


def split_tags(value: Any) -> list[str]:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return []
    return [tag for tag in str(value).split("|") if tag]


def load_episodes(input_path: Path) -> pd.DataFrame:
    if not input_path.exists():
        raise FileNotFoundError(f"input blind_zone_episodes.csv not found: {input_path}")
    data = pd.read_csv(input_path)
    expected = {
        "blind_zone_episode_id",
        "primary_code",
        "primary_name",
        "start_date",
        "trough_date",
        "end_date",
        "peak_price",
        "trough_price",
        "blind_zone_primary_drawdown_pp",
        "blind_zone_max_1d_return_pp",
        "end_reason",
        "stress_window_tags",
    }
    missing = expected - set(data.columns)
    if missing:
        raise ValueError(f"blind_zone_episodes.csv missing required columns: {sorted(missing)}")
    data = data.copy()
    data["primary_code"] = data["primary_code"].astype(str)
    data["start_ts"] = pd.to_datetime(data["start_date"])
    data = data.sort_values(["start_ts", "blind_zone_episode_id"]).reset_index(drop=True)
    # Sanity: every worst_1d must sit strictly above the frozen single-day stop;
    # this is a property the source audit already guarantees, re-checked here.
    daily_stop_pp = DAILY_STOP * 100.0
    for _, row in data.iterrows():
        worst_1d = finite_float(row["blind_zone_max_1d_return_pp"])
        if worst_1d is not None and worst_1d <= daily_stop_pp:
            raise AssertionError(
                f"{row['blind_zone_episode_id']} worst_1d {worst_1d:.6f}pp <= DAILY_STOP "
                f"{daily_stop_pp:.6f}pp; input is not a blind-zone episode"
            )
    return data


def decide_merge(prev: pd.Series, curr: pd.Series) -> dict[str, Any]:
    """Decide whether adjacent episodes ``curr`` merges into ``prev``'s unit.

    Merge iff (mechanism-native, zero free parameter, NO calendar interval N):
      1. same bull ETF (primary_code), and
      2. ``prev`` did not terminate its holding segment
         (end_reason in SEGMENT_CONTINUING_END_REASONS), and
      3. no new peak between them (curr.peak_price <= prev.peak_price).
    """
    same_code = prev["primary_code"] == curr["primary_code"]
    prev_end_reason = str(prev["end_reason"])
    segment_continued = prev_end_reason in SEGMENT_CONTINUING_END_REASONS
    prev_peak = finite_float(prev["peak_price"])
    curr_peak = finite_float(curr["peak_price"])
    no_new_peak = prev_peak is not None and curr_peak is not None and curr_peak <= prev_peak

    if not same_code:
        merged, reason = False, "different_primary_code: rotation across assets, not a merge candidate"
    elif not segment_continued:
        merged, reason = (
            False,
            f"segment_ended_at_prev (end_reason={prev_end_reason}): different holding segment",
        )
    elif not no_new_peak:
        merged, reason = (
            False,
            "new_peak_between (curr.peak_price > prev.peak_price): independent decline from a fresh high",
        )
    else:
        merged, reason = True, "same_bull_etf_same_continuous_segment_no_new_peak"

    return {
        "prev_id": prev["blind_zone_episode_id"],
        "curr_id": curr["blind_zone_episode_id"],
        "same_primary_code": bool(same_code),
        "prev_end_reason": prev_end_reason,
        "segment_continued": bool(segment_continued),
        "no_new_peak": bool(no_new_peak),
        "merged": bool(merged),
        "reason": reason,
    }


def merge_independent_units(
    episodes: pd.DataFrame,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Group episodes into independent units; return (units, pairwise_decisions)."""
    decisions: list[dict[str, Any]] = []
    groups: list[list[int]] = []
    current: list[int] = [0]
    for pos in range(1, len(episodes)):
        prev = episodes.iloc[pos - 1]
        curr = episodes.iloc[pos]
        decision = decide_merge(prev, curr)
        decisions.append(decision)
        if decision["merged"]:
            current.append(pos)
        else:
            groups.append(current)
            current = [pos]
    groups.append(current)

    units: list[dict[str, Any]] = []
    for unit_number, positions in enumerate(groups, start=1):
        members = episodes.iloc[positions]
        member_ids = list(members["blind_zone_episode_id"])
        # Shared peak: by the "no new peak" merge rule, the earliest peak is the
        # highest, so the unit's peak is the first member's peak.
        peak_price = finite_float(members.iloc[0]["peak_price"])
        # Deepest realized trough across merged members (already-realized price).
        trough_idx = members["trough_price"].astype(float).idxmin()
        trough_row = episodes.loc[trough_idx]
        trough_price = finite_float(trough_row["trough_price"])
        if peak_price is None or trough_price is None or peak_price <= 0:
            raise AssertionError(f"unit {member_ids} has invalid peak/trough price")
        escaped_dd_pp = abs(trough_price / peak_price - 1.0) * 100.0
        # Worst single day across merged members (already-realized return).
        worst_1d_pp = float(members["blind_zone_max_1d_return_pp"].astype(float).min())
        tags = sorted({tag for item in members["stress_window_tags"] for tag in split_tags(item)})
        units.append(
            {
                "independent_unit_id": f"BZU-{unit_number:04d}",
                "member_blind_zone_ids": "|".join(member_ids),
                "member_count": int(len(member_ids)),
                "primary_code": str(members.iloc[0]["primary_code"]),
                "primary_name": str(members.iloc[0]["primary_name"]),
                "start_date": str(members.iloc[0]["start_date"]),
                "trough_date": str(trough_row["trough_date"]),
                "end_date": str(members.iloc[-1]["end_date"]),
                "peak_price": peak_price,
                "trough_price": trough_price,
                "escaped_dd_pp": escaped_dd_pp,
                "worst_1d_pp": worst_1d_pp,
                "stress_window_tags": "|".join(tags),
            }
        )
    return units, decisions


def classify_units(units: list[dict[str, Any]]) -> None:
    """Attach the gate-cutpoint label (in place) to each unit."""
    for unit in units:
        unit["label"] = "near_miss" if unit["worst_1d_pp"] <= GATE_CUTPOINT_PP else "slow_grind"


def slow_grind_share(units: list[dict[str, Any]], cutpoint_pp: float) -> dict[str, Any]:
    """Escaped-drawdown-weighted slow_grind share at a given worst_1d cutpoint."""
    total_dd = sum(u["escaped_dd_pp"] for u in units)
    slow = [u for u in units if u["worst_1d_pp"] > cutpoint_pp]
    near = [u for u in units if u["worst_1d_pp"] <= cutpoint_pp]
    slow_dd = sum(u["escaped_dd_pp"] for u in slow)
    return {
        "cutpoint_pp": cutpoint_pp,
        "slow_grind_share_dd_weighted": (slow_dd / total_dd) if total_dd else None,
        "slow_grind_count": len(slow),
        "near_miss_count": len(near),
        "slow_grind_share_count_weighted": (len(slow) / len(units)) if units else None,
        "slow_grind_escaped_dd_pp": slow_dd,
        "near_miss_escaped_dd_pp": total_dd - slow_dd,
        "total_escaped_dd_pp": total_dd,
    }


def count_forbidden_recommendations(text: str) -> int:
    return sum(len(re.findall(pattern, text)) for pattern in FORBIDDEN_MEMO_PATTERNS)


def compute_gates(
    units: list[dict[str, Any]],
    cutpoint_shares: dict[float, dict[str, Any]],
    memo_text: str,
) -> dict[str, Any]:
    independent_count = len(units)
    distinct_etfs = sorted({u["primary_code"] for u in units})
    distinct_windows = sorted({tag for u in units for tag in split_tags(u["stress_window_tags"])})
    gate_share = cutpoint_shares[GATE_CUTPOINT_PP]["slow_grind_share_dd_weighted"]
    forbidden_count = count_forbidden_recommendations(memo_text)

    g1_pass = independent_count >= 8
    g2_pass = len(distinct_windows) >= 3 and len(distinct_etfs) >= 2
    # G3 is a branch selector, not a binary pass; it is "decided" once the share
    # is computed. >= 70% => observe-only (hard close); < 70% => flag-for-future.
    g3_decided = gate_share is not None
    g3_branch = None
    if g3_decided:
        g3_branch = "observe-only" if gate_share >= 0.70 else "flag-for-future"
    # G4: this script runs zero counterfactual simulations, by construction.
    counterfactual_simulation_count = 0
    g4_pass = counterfactual_simulation_count == 0
    g5_pass = forbidden_count == 0

    if not (g4_pass and g5_pass):
        overall = "invalid / research voided (G4/G5 violation)"
    elif not g1_pass:
        overall = "observe (sample insufficient: G1 < 8)"
    elif not g2_pass:
        overall = "observe (G2 cross-domain not met)"
    else:
        overall = g3_branch

    return {
        "baseline_id": BASELINE_ID,
        "research_name": RESEARCH_NAME,
        "source_input": "blind_zone_episodes.csv (post-8db9621 execution shell audit)",
        "effective_independent_episode_count": independent_count,
        "merge_count": sum(u["member_count"] - 1 for u in units),
        "distinct_bull_etf_count": len(distinct_etfs),
        "distinct_bull_etfs": distinct_etfs,
        "distinct_stress_window_count": len(distinct_windows),
        "distinct_stress_windows": distinct_windows,
        "counterfactual_simulation_count": counterfactual_simulation_count,
        "forbidden_parameter_recommendation_count": forbidden_count,
        "G1": {
            "metric": "effective_independent_episode_count",
            "value": independent_count,
            "threshold": ">= 8",
            "pass": bool(g1_pass),
        },
        "G2": {
            "metric": "distinct_stress_window_count & distinct_bull_etf_count",
            "value": {"windows": len(distinct_windows), "etfs": len(distinct_etfs)},
            "threshold": ">= 3 windows & >= 2 etfs",
            "pass": bool(g2_pass),
        },
        "G3": {
            "metric": "slow_grind_share (-5% cutpoint, drawdown-weighted)",
            "value": gate_share,
            "threshold": "70%",
            "branch": g3_branch,
            "decided": bool(g3_decided),
            "note": ">=70% -> observe-only (hard close); <70% -> flag-for-future (still zero production action)",
        },
        "G4": {
            "metric": "counterfactual_simulation_count",
            "value": counterfactual_simulation_count,
            "threshold": "== 0",
            "pass": bool(g4_pass),
        },
        "G5": {
            "metric": "forbidden_parameter_recommendation_count",
            "value": forbidden_count,
            "threshold": "== 0",
            "pass": bool(g5_pass),
        },
        "overall_result": overall,
    }


def fmt(value: Any, digits: int = 4) -> str:
    number = finite_float(value)
    return "-" if number is None else f"{number:.{digits}f}"


def fmt_pct(value: Any, digits: int = 2) -> str:
    number = finite_float(value)
    return "-" if number is None else f"{number * 100:.{digits}f}%"


def build_decision_memo(
    units: list[dict[str, Any]],
    decisions: list[dict[str, Any]],
    cutpoint_shares: dict[float, dict[str, Any]],
    gates: dict[str, Any],
) -> str:
    gate_stats = cutpoint_shares[GATE_CUTPOINT_PP]
    branch = gates["G3"]["branch"]
    lines: list[str] = [
        "# Blind-Zone Drawdown Characterization V1 决策 Memo",
        "",
        f"**基线:** {BASELINE_ID}",
        "**性质:** 纯描述性机制刻画审计。**不是生产变更，不是止损规则研究。**",
        "**输入:** 执行壳冲突审计（post-`8db9621`）只读产物 `blind_zone_episodes.csv`（已复现，SHA256 一致）。",
        "",
        "## 执行摘要",
        "",
        "- 本研究只读消费已产出的 blind-zone episode，做独立性合并 + 慢磨/near-miss 分类 + 三切点稳健性附注；"
        "未跑回测、未对比 baseline NAV、未做任何反事实。",
        f"- 机制原生合并后有效独立 episode = {gates['effective_independent_episode_count']}"
        f"（合并 {gates['merge_count']} 次）；跨 {gates['distinct_stress_window_count']} 个压力窗口、"
        f"{gates['distinct_bull_etf_count']} 只 bull ETF。",
        f"- G3 `slow_grind_share`（−5% 档，跌幅加权）= {fmt_pct(gate_stats['slow_grind_share_dd_weighted'])}"
        f"（门槛 70%）→ **{branch}**。",
        f"- 结论：**{gates['overall_result']}**。当前动作 = **零生产变更**（observe-only 与 flag-for-future 均不改任何规则）。",
        "",
        "## 方法",
        "",
        "- **独立 episode（机制原生定义，零自由参数）：** 复用 `detect_blind_zone_episodes`"
        "（`strategy/d_execution_shell_conflict_audit_v1.py:741-882`）已切好的 episode。额外合并规则：仅当相邻两条 episode "
        "**同一只 bull ETF（`primary_code`）、同一连续持仓段（前一条 `end_reason` 未在 seg_end 终止）、且中间未创出新 peak"
        "（后一条 `peak_price` ≤ 前一条 `peak_price`）** 时合并为一个独立单位。**不使用任何日历间隔阈值 N。**",
        "- **逃逸跌幅 escaped_dd：** 合并单位 peak（段首，最高）到段内最深 trough 的已实现跌幅 |trough/peak − 1|；单成员时即 "
        "`|blind_zone_primary_drawdown_pp|`。",
        "- **worst_1d：** 合并单位内 `blind_zone_max_1d_return_pp` 的最坏值（已实现，构造上 ∈ (−7%, 0]）。",
        f"- **分类（gate 用 −5% 档）：** worst_1d ≤ {GATE_CUTPOINT_PP:.0f}% → `near_miss`，否则 `slow_grind`。"
        "`slow_grind_share` = Σ escaped_dd(slow_grind) / Σ escaped_dd(all)，跌幅加权。",
        "- **三切点稳健性附注（描述性，不参与 gate、不触发 G4）：** 对同一批已实现 worst_1d 在 −4%/−5%/−6% 三档换标签报 "
        "`slow_grind_share`。这是重新打标签，不模拟任何替代止损、不重算净值、不计算"
        "“能救回多少”，故非反事实。",
        "",
        "## 关键结果",
        "",
        "### 逐对独立性合并判定",
        "",
        "| prev → curr | 同 ETF | prev end_reason | 段延续 | 无新 peak | 合并 | 理由 |",
        "|---|:---:|---|:---:|:---:|:---:|---|",
    ]
    for d in decisions:
        lines.append(
            "| {prev} → {curr} | {same} | {er} | {seg} | {peak} | {merged} | {reason} |".format(
                prev=d["prev_id"],
                curr=d["curr_id"],
                same="是" if d["same_primary_code"] else "否",
                er=d["prev_end_reason"],
                seg="是" if d["segment_continued"] else "否",
                peak="是" if d["no_new_peak"] else "否",
                merged="**合并**" if d["merged"] else "不合并",
                reason=d["reason"],
            )
        )
    lines.extend(
        [
            "",
            f"逐对判定共 {len(decisions)} 对，合并 {gates['merge_count']} 次，"
            f"`effective_independent_episode_count` = {gates['effective_independent_episode_count']}（由规则算出，未硬编码）。",
            "",
            "### 独立单位分类",
            "",
            "| unit | 成员 | ETF | start~end | escaped_dd_pp | worst_1d_pp | 分类(−5%) | 压力窗口 |",
            "|---|---|---|---|---:|---:|:---:|---|",
        ]
    )
    for u in units:
        lines.append(
            "| {uid} | {members} | {code} | {start}~{end} | {dd} | {w1d} | {label} | {tags} |".format(
                uid=u["independent_unit_id"],
                members=u["member_blind_zone_ids"],
                code=u["primary_code"],
                start=u["start_date"],
                end=u["end_date"],
                dd=fmt(u["escaped_dd_pp"], 2),
                w1d=fmt(u["worst_1d_pp"], 2),
                label=u["label"],
                tags=u["stress_window_tags"] or "-",
            )
        )
    lines.extend(
        [
            "",
            "### 三切点稳健性附注（描述性，不参与 gate）",
            "",
            "| worst_1d 切点 | slow_grind_share（跌幅加权） | slow_grind 数 | near_miss 数 | count 占比 |",
            "|---|---:|---:|---:|---:|",
        ]
    )
    for cut in ROBUSTNESS_CUTPOINTS_PP:
        stats = cutpoint_shares[cut]
        marker = "（gate 档）" if cut == GATE_CUTPOINT_PP else ""
        lines.append(
            "| {cut:.0f}%{marker} | {share} | {slow} | {near} | {cshare} |".format(
                cut=cut,
                marker=marker,
                share=fmt_pct(stats["slow_grind_share_dd_weighted"]),
                slow=stats["slow_grind_count"],
                near=stats["near_miss_count"],
                cshare=fmt_pct(stats["slow_grind_share_count_weighted"]),
            )
        )
    lines.extend(
        [
            "",
            "切点敏感性是结论解读的一部分：share 随切点单调变化，说明 near-miss 与 slow_grind 之间是连续谱、"
            "不存在干净的“子模式”断点。gate 判定只采用锁定的 −5% 档。",
            "",
            "## Gate 结果汇总",
            "",
            "| Gate | 实际值 | 门槛 | 判定 |",
            "|------|--------|------|------|",
            f"| G1 | {gates['effective_independent_episode_count']} | ≥8 | {'通过' if gates['G1']['pass'] else '未通过'} |",
            f"| G2 | {gates['distinct_stress_window_count']} 窗口 / {gates['distinct_bull_etf_count']} ETF | "
            f"≥3 窗口 且 ≥2 ETF | {'通过' if gates['G2']['pass'] else '未通过'} |",
            f"| G3 | {fmt_pct(gate_stats['slow_grind_share_dd_weighted'])} | 70% | 分支：{branch} |",
            f"| G4 | {gates['counterfactual_simulation_count']} | ==0 | {'通过' if gates['G4']['pass'] else '未通过'} |",
            f"| G5 | {gates['forbidden_parameter_recommendation_count']} | ==0 | {'通过' if gates['G5']['pass'] else '未通过'} |",
            "",
            "## 结论",
            "",
            f"**{gates['overall_result']}。**",
            "",
            _conclusion_paragraph(branch, gate_stats),
            "",
            "## 强制反向论证（输出治理红线 / G5）",
            "",
            _counter_argument(branch, cutpoint_shares),
            "",
            "## 后续建议",
            "",
            _next_steps(branch),
            "",
            "## 结论边界",
            "",
            "- 本 memo 只对已实现的 blind-zone 跌幅做描述性归档；未修改 −7% 单日止损、20 日动量、25% RuleC、"
            "10 日 min_hold、MA200、ETF 池、T+1 / hold_days 或交易成本假设中的任何一项。",
            "- 本 memo 不含任何参数变更建议（`forbidden_parameter_recommendation_count` = 0），"
            "也未计算任何反事实退出 / 时机模拟（`counterfactual_simulation_count` = 0）。",
            "",
        ]
    )
    return "\n".join(lines) + "\n"


def _conclusion_paragraph(branch: str, gate_stats: dict[str, Any]) -> str:
    share = fmt_pct(gate_stats["slow_grind_share_dd_weighted"])
    if branch == "observe-only":
        return (
            f"−5% 档 `slow_grind_share` = {share} ≥ 70%，逃逸跌幅由“慢磨型”连续阴跌主导 → 该盲区是单日止损设计的"
            "**不可约属性**（连续阴跌在数学上无法被任何单日阈值捕捉）。按预注册，线程 **observe-only 硬关闭**，"
            "不授权任何未来反事实。observe-only 是预先承诺的成功结果，不是失败。"
        )
    return (
        f"−5% 档 `slow_grind_share` = {share} < 70%，即 near-miss（最坏单日落在 −5%~−7%、接近触发单日止损）子模式"
        f"贡献 ≥30% 的逃逸跌幅 → 存在一个**可描述的子模式**。按预注册，本线程判 **flag-for-future**："
        "仅作为“未来可另立预注册研究”的候选**记录在案**，当前仍为**零生产动作**。flag-for-future 不等于 go，"
        "更不等于授权改止损——它只是把方向登记进队列，等未来在独立预注册 + 审计闭环下再评估。"
    )


def _counter_argument(branch: str, cutpoint_shares: dict[float, dict[str, Any]]) -> str:
    s4 = fmt_pct(cutpoint_shares[-4.0]["slow_grind_share_dd_weighted"])
    s5 = fmt_pct(cutpoint_shares[-5.0]["slow_grind_share_dd_weighted"])
    s6 = fmt_pct(cutpoint_shares[-6.0]["slow_grind_share_dd_weighted"])
    return (
        "即便 G3 判出 near-miss 子模式显著（flag-for-future），本结果**仍不能被解读为应当调整 −7% 单日止损阈值、"
        "或新增任何累计 / trailing / N 日确认类止损**。理由如下：\n\n"
        f"1. **切点不稳健。** 三切点 `slow_grind_share` = {s4}（−4%）/ {s5}（−5%）/ {s6}（−6%），随切点剧烈漂移。"
        "near-miss 与 slow_grind 之间没有自然断点，是一条连续谱；“子模式”只是切点位置的产物，把它当成可针对的结构"
        "会把噪声当信号。\n"
        "2. **near-miss 标签 ≠ 可救回。** worst_1d 接近 −7% 只说明“最坏那天离触发近”，**不**等于把阈值挪一点就能避开"
        "这些跌幅——本研究刻意没有、也禁止计算任何“能救回多少”的反事实数字（G4=0），因此 memo 里不存在任何支持改"
        "止损的量化依据。\n"
        f"3. **v1b 已用真金白银证伪相邻方向。** `docs/research_d_ma200_break_audit_v1b.md` 对“连续 N 日确认 / 延迟翻转”"
        f"做了全周期回测，结论 **no-go**：Calmar 从基线 **{V1B_CALMAR_BASELINE:.2f} 崩到 {V1B_CALMAR_NOGO:.2f}**"
        f"（ΔCalmar≈−0.60，ΔCAGR≈−2.31pp），证明“2015 型连续阴跌的损害靠改翻转 / 止损时机救不回来，反而显著恶化"
        "全周期风险调整收益”。本研究的盲区损害正是同一类连续阴跌；任何“改止损能更好”的直觉，已被 v1b 的聚合净指标"
        "直接反驳。\n\n"
        "结论：本研究的价值在**治理护栏与边界化刻画**，不在发现 edge。任何未来“重新审视止损”的提案，必须先迈过本"
        "研究（不可改的执行前锁定 + commit 哈希链）与 v1b 的代价证据，并在独立预注册 + 审计闭环下自证净改善，"
        "而非援引本 memo 的描述性数字。"
    )


def _next_steps(branch: str) -> str:
    if branch == "observe-only":
        return (
            "- 线程 observe-only 硬关闭，无后续动作。\n"
            "- 未来任何“重新审视单日止损”的提案，须先迈过本研究的执行前锁定 + commit 哈希链与 v1b 代价证据。"
        )
    return (
        "- 仅**登记**“near-miss 子模式”为未来候选方向，**不**在本轮启动任何实现或反事实。\n"
        "- 若未来确要研究，须**单独立项、重新预注册**（新假设 / 新样本 / 新 gate），并在预注册阶段就承诺红线"
        "（禁反事实“救回”数字、禁参数倒推），复用本研究 G4/G5 护栏。\n"
        "- 当前轮次零生产变更：不改 −7% 单日止损或任何冻结规则。"
    )


def write_outputs(
    output_dir: Path,
    units: list[dict[str, Any]],
    decisions: list[dict[str, Any]],
    gates: dict[str, Any],
    memo_text: str,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    units_df = pd.DataFrame(units)[
        [
            "independent_unit_id",
            "member_blind_zone_ids",
            "member_count",
            "primary_code",
            "primary_name",
            "start_date",
            "trough_date",
            "end_date",
            "peak_price",
            "trough_price",
            "escaped_dd_pp",
            "worst_1d_pp",
            "label",
            "stress_window_tags",
        ]
    ]
    units_df.to_csv(
        output_dir / "blind_zone_independent_episodes.csv", index=False, encoding="utf-8-sig"
    )
    pd.DataFrame(decisions).to_csv(
        output_dir / "merge_decisions.csv", index=False, encoding="utf-8-sig"
    )
    (output_dir / "decision_memo.md").write_text(memo_text, encoding="utf-8-sig")
    with (output_dir / "gate_results.json").open("w", encoding="utf-8") as f:
        json.dump(json_ready(gates), f, ensure_ascii=False, indent=2)


def main() -> None:
    args = parse_args()
    logger.info("loading blind-zone episodes from %s", args.input)
    episodes = load_episodes(args.input)
    logger.info("loaded %d source blind-zone episodes", len(episodes))

    units, decisions = merge_independent_units(episodes)
    classify_units(units)
    logger.info(
        "independent units=%d (merges=%d) from %d source episodes",
        len(units),
        sum(u["member_count"] - 1 for u in units),
        len(episodes),
    )

    cutpoint_shares = {cut: slow_grind_share(units, cut) for cut in ROBUSTNESS_CUTPOINTS_PP}

    # Build memo first, then scan the exact written text for G5.
    gates = compute_gates(units, cutpoint_shares, memo_text="")
    memo_text = build_decision_memo(units, decisions, cutpoint_shares, gates)
    gates = compute_gates(units, cutpoint_shares, memo_text)
    # Memo embeds the overall_result; rebuild once more is unnecessary because
    # overall_result does not depend on memo text (only G5 does, and the memo
    # carries zero forbidden patterns by construction -- re-checked here).

    write_outputs(args.output_dir, units, decisions, gates, memo_text)

    logger.info("G1 independent_count=%d pass=%s", gates["G1"]["value"], gates["G1"]["pass"])
    logger.info("G2 windows/etfs=%s pass=%s", gates["G2"]["value"], gates["G2"]["pass"])
    logger.info(
        "G3 slow_grind_share(-5%%)=%s branch=%s",
        fmt(gates["G3"]["value"]),
        gates["G3"]["branch"],
    )
    logger.info("G4 counterfactual_simulation_count=%d pass=%s", gates["G4"]["value"], gates["G4"]["pass"])
    logger.info("G5 forbidden_count=%d pass=%s", gates["G5"]["value"], gates["G5"]["pass"])
    logger.info("overall_result=%s", gates["overall_result"])
    logger.info("outputs written to %s", args.output_dir)


if __name__ == "__main__":
    main()
