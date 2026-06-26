"""
B2 受控窥视 — bear_pool_selection
协议来源: scratch/b2_protocol_bear_pool_selection_v1.md (commit 5ec5c78)
只读既有产物，不跑生产引擎，不改任何锁定参数。
"""
import json
import json.encoder
import logging
from pathlib import Path

import pandas as pd
import numpy as np


class NumpySafeEncoder(json.JSONEncoder):
    def default(self, o):
        if isinstance(o, (np.integer,)):    return int(o)
        if isinstance(o, (np.floating,)):   return float(o)
        if isinstance(o, (np.bool_,)):     return bool(o)
        if isinstance(o, (np.ndarray,)):   return o.tolist()
        return super().default(o)

logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(message)s")
log = logging.getLogger(__name__)

# ── 路径常量 ────────────────────────────────────────────────────────────────
DATA = Path("/home/jovyan/data")
TDX  = DATA / "processed/tdx_daily"
RC   = DATA / "research_outputs/quant_etf/etf_momentum_rule_c_v1"
SIG  = DATA / "research_outputs/quant_etf/etf_momentum_rotation_v1/signals_debug.csv"
OUT  = DATA / "research_outputs/quant_etf/b2_peek_bear_pool_selection_v1"
OUT.mkdir(parents=True, exist_ok=True)

# ── 锁定常量（协议禁止修改）────────────────────────────────────────────────
TRIGGER_DD   = -0.10   # leg 触发阈值
END_DD       = -0.05   # leg 回补结束阈值
DOM_THRESH   = 0.60    # 单 episode 主导线
DATE_START   = "2015-01-01"
DATE_END     = "2026-06-09"

# ══════════════════════════════════════════════════════════════════════════════
# 1. 加载数据
# ══════════════════════════════════════════════════════════════════════════════
def load_data() -> dict:
    p300   = pd.read_parquet(TDX / "sh_510300.parquet")[["date","close"]].rename(columns={"close":"close_300"})
    p518   = pd.read_parquet(TDX / "sh_518880.parquet")[["date","close"]].rename(columns={"close":"close_518"})
    p511   = pd.read_parquet(TDX / "sh_511010.parquet")[["date","close"]].rename(columns={"close":"close_511"})

    sig    = pd.read_csv(SIG, parse_dates=["date"])[["date","ma200"]].dropna()
    nav    = pd.read_csv(RC / "rule_c_clean_nav_daily.csv", parse_dates=["date"])
    trades = pd.read_csv(RC / "rule_c_clean_trades.csv",
                         parse_dates=["entry_date","exit_date"])

    # 合并日频价格 + MA200
    df = p300.merge(sig, on="date", how="left")
    df = df.merge(p518, on="date", how="left")
    df = df.merge(p511, on="date", how="left")
    df = df.sort_values("date").reset_index(drop=True)
    return {"daily": df, "nav": nav, "trades": trades}


# ══════════════════════════════════════════════════════════════════════════════
# 2. 验证 MA200 校准（cross-check rolling(200) vs signals_debug）
# ══════════════════════════════════════════════════════════════════════════════
def validate_ma200(daily: pd.DataFrame) -> pd.DataFrame:
    daily = daily.copy()
    daily["ma200_calc"] = daily["close_300"].rolling(200, min_periods=200).mean()

    # 有效日期（两列均非 NaN）
    mask = daily["ma200"].notna() & daily["ma200_calc"].notna()
    overlap = daily.loc[mask, ["date","ma200","ma200_calc"]].copy()
    overlap["diff_pct"] = (overlap["ma200_calc"] - overlap["ma200"]) / overlap["ma200"] * 100

    max_diff = overlap["diff_pct"].abs().max()
    log.info("MA200 cross-check max_diff=%.6f%%  (rows=%d)", max_diff, len(overlap))
    if max_diff > 0.5:
        log.warning("MA200 差异 > 0.5%%，请检查 signals_debug 数据源")

    # 使用 signals_debug 的 ma200（权威产物），回退到 calc
    daily["ma200_use"] = daily["ma200"].fillna(daily["ma200_calc"])
    return daily


# ══════════════════════════════════════════════════════════════════════════════
# 3. 构建日频熊市持仓序列（来自 rule_c_clean_trades）
# ══════════════════════════════════════════════════════════════════════════════
def build_daily_holding(trades: pd.DataFrame, daily: pd.DataFrame) -> pd.DataFrame:
    """返回 daily 列 bear_hold: 该日策略持有的熊市池资产代码（仅 518880/511010），否则 NaN"""
    daily = daily.copy()
    daily["bear_hold"] = None

    bear_trades = trades[trades["bull_or_bear"] == "bear"].copy()
    # entry_date 含，exit_date 含（交易在 exit_date 卖出，exit_date 当日仍持有）
    # 从 hold_days 校验：entry到 exit 含首尾的交易日数
    for _, row in bear_trades.iterrows():
        # convention: [entry_date, exit_date) — exit_date 属下一笔进入日
        mask = (daily["date"] >= row["entry_date"]) & (daily["date"] < row["exit_date"])
        daily.loc[mask, "bear_hold"] = str(int(row["code"]))

    log.info("熊市持仓日：%d 天 (518880:%d  511010:%d)",
             daily["bear_hold"].notna().sum(),
             (daily["bear_hold"] == "518880").sum(),
             (daily["bear_hold"] == "511010").sum())
    return daily


# ══════════════════════════════════════════════════════════════════════════════
# 4. 枚举 crash leg（协议 D 规则，机械应用）
# ══════════════════════════════════════════════════════════════════════════════
def enumerate_crash_legs(daily: pd.DataFrame, bear_hold_col: str = "bear_hold") -> list[dict]:
    """
    返回 list of dict，每 leg 含:
      leg_id, start_date, end_date, end_reason,
      no_decision, bear_hold_days_in_leg, dominant_hold
    """
    df = daily[(daily["date"] >= DATE_START) & (daily["date"] <= DATE_END)].copy()
    df = df.reset_index(drop=True)

    # 容器内 running peak（errata 修正：每个 below-MA200 容器独立计算，重上 MA200 时 reset）
    # 全量 daily 用于正确初始化容器边界
    full = daily[["date","close_300","ma200_use"]].copy()
    # 容器内 running peak: 每个 below-MA200 段独立计算,重上 MA200 时 reset
    full["in_bear"] = full["close_300"] < full["ma200_use"]
    full["bear_group"] = (~full["in_bear"]).cumsum()  # 每次重上 MA200 时 group+1
    full["running_peak"] = full.groupby("bear_group")["close_300"].cummax()
    full["drawdown"] = full["close_300"] / full["running_peak"] - 1.0
    df = df.merge(full[["date","running_peak","drawdown"]], on="date", how="left")

    legs = []
    i = 0
    n = len(df)
    leg_counter = 0

    while i < n:
        row = df.iloc[i]
        # 容器条件：在熊市 regime（close < MA200）
        if pd.isna(row["ma200_use"]) or row["close_300"] >= row["ma200_use"]:
            i += 1
            continue
        # 触发条件：drawdown ≤ -10%
        if row["drawdown"] > TRIGGER_DD:
            i += 1
            continue

        # ── leg 开始 ──
        leg_start = row["date"]
        j = i

        # 向前找 leg 结束：回补 ≥ -5% 或重上 MA200，先到先算
        while j < n:
            r = df.iloc[j]
            above_ma200 = r["close_300"] >= r["ma200_use"] if pd.notna(r["ma200_use"]) else False
            recovered   = r["drawdown"] >= END_DD

            if j > i and (above_ma200 or recovered):
                break
            j += 1
        # j 是第一个满足结束条件的日期（含），或 n（到头）
        leg_end_idx = min(j, n - 1)
        leg_end = df.iloc[leg_end_idx]["date"]
        end_reason = "above_ma200" if (df.iloc[leg_end_idx]["close_300"] >= df.iloc[leg_end_idx]["ma200_use"]
                                        if pd.notna(df.iloc[leg_end_idx]["ma200_use"]) else False) else "recovered"
        if j >= n:
            end_reason = "data_end"

        # no-decision 判断：leg 内须有 ≥1 天实际持有熊市池资产
        leg_mask = (df["date"] >= leg_start) & (df["date"] <= leg_end)
        leg_df = df[leg_mask]
        bear_days = leg_df[bear_hold_col].notna().sum()
        no_decision = (bear_days == 0)

        dominant = None
        if not no_decision:
            vc = leg_df[bear_hold_col].value_counts()
            dominant = vc.idxmax() if len(vc) else None

        leg_counter += 1
        legs.append({
            "leg_id":             leg_counter,
            "start_date":         leg_start.date().isoformat(),
            "end_date":           leg_end.date().isoformat(),
            "end_reason":         end_reason,
            "peak_at_trigger":    float(df.iloc[i]["running_peak"]),
            "drawdown_at_trigger":float(df.iloc[i]["drawdown"]),
            "no_decision":        bool(no_decision),
            "bear_hold_days":     int(bear_days),
            "total_leg_days":     int(len(leg_df)),
            "dominant_hold":      dominant,
        })

        # 下一轮从 leg_end 之后第一天开始（双底确定性切分：
        # 回补后二次破 -10% → 自然触发新 leg；未回补则 j 停在同 leg 内不会重触发）
        i = leg_end_idx + 1

    log.info("共枚举 %d 个 crash leg（含 no-decision）", len(legs))
    return legs


# ══════════════════════════════════════════════════════════════════════════════
# 5. KPI 1/2/3/4 计算
# ══════════════════════════════════════════════════════════════════════════════
def compute_kpis(legs: list[dict], daily: pd.DataFrame) -> list[dict]:
    results = []
    for leg in legs:
        nd = leg["no_decision"]
        s = pd.Timestamp(leg["start_date"])
        e = pd.Timestamp(leg["end_date"])
        mask = (daily["date"] >= s) & (daily["date"] <= e)
        ldf = daily[mask].copy()

        # ── KPI 1: 实际持有序列 + 主导 ──
        kpi1_seq = ldf["bear_hold"].tolist()
        dominant = leg["dominant_hold"]

        # ── KPI 2: sleeve 自身回撤（peak-to-trough of sleeve nav）──
        # sleeve nav: 日度链式收益，仅用实际持有资产当日收益
        # bear regime 无 RuleC 分流 → 100% in single bear asset
        kpi2_sleeve_dd = None
        if not nd:
            nav_series = [1.0]
            for idx, row in ldf.iterrows():
                hold = row["bear_hold"]
                if hold == "518880":
                    prev = ldf.loc[ldf.index[ldf.index.get_loc(idx) - 1]]["close_518"] if ldf.index.get_loc(idx) > 0 else None
                    prev_val = ldf.iloc[max(0, ldf.index.get_loc(idx) - 1)]["close_518"]
                    cur_val  = row["close_518"]
                elif hold == "511010":
                    prev_val = ldf.iloc[max(0, ldf.index.get_loc(idx) - 1)]["close_511"]
                    cur_val  = row["close_511"]
                else:
                    prev_val = cur_val = 1.0  # 持仓空白日，无收益
                if ldf.index.get_loc(idx) == 0:
                    daily_ret = 0.0
                else:
                    daily_ret = cur_val / prev_val - 1.0 if prev_val > 0 else 0.0
                nav_series.append(nav_series[-1] * (1 + daily_ret))
            nav_arr = np.array(nav_series[1:])  # 与 ldf 对齐
            peak_nav = np.maximum.accumulate(nav_arr)
            dd_series = nav_arr / peak_nav - 1.0
            kpi2_sleeve_dd = float(dd_series.min())

        # ── KPI 3: 静态对比 + 选错标记（事后诊断，见协议注2）──
        kpi3 = None
        wrong_flag = False
        if not nd and len(ldf) >= 2:
            # 静态 518880
            p518_s = ldf["close_518"].iloc[0]
            p518_e = ldf["close_518"].iloc[-1]
            ret_518_static = p518_e / p518_s - 1.0 if p518_s > 0 else None

            # 静态 511010
            p511_s = ldf["close_511"].iloc[0]
            p511_e = ldf["close_511"].iloc[-1]
            ret_511_static = p511_e / p511_s - 1.0 if p511_s > 0 else None

            # 实际 sleeve 回报 = nav_series 最后一个 / 第一个 - 1
            actual_ret = nav_arr[-1] / nav_arr[0] - 1.0 if len(nav_arr) > 1 else 0.0

            best_static = max(filter(lambda x: x is not None, [ret_518_static, ret_511_static]))
            wrong_flag = bool(actual_ret < best_static)

            # 事后诊断：静态优选资产（哪只表现更好）
            better_static_asset = "518880" if ret_518_static >= ret_511_static else "511010"
            kpi3 = {
                "actual_sleeve_ret":    round(float(actual_ret), 6),
                "static_518880_ret":    round(float(ret_518_static), 6) if ret_518_static is not None else None,
                "static_511010_ret":    round(float(ret_511_static), 6) if ret_511_static is not None else None,
                "better_static_asset":  better_static_asset,
                "wrong":                wrong_flag,  # 事后口径：actual_ret < max(static)
            }

        # ── KPI 4: 选错时 sleeve 回撤绝对值 ──
        kpi4_sleeve_dd_abs = abs(kpi2_sleeve_dd) if (wrong_flag and kpi2_sleeve_dd is not None) else None

        results.append({
            **leg,
            "kpi1_hold_seq_summary": {
                "518880_days": sum(1 for x in kpi1_seq if x == "518880"),
                "511010_days": sum(1 for x in kpi1_seq if x == "511010"),
                "no_hold_days": sum(1 for x in kpi1_seq if x is None),
                "dominant": dominant,
            },
            "kpi2_sleeve_dd":        round(kpi2_sleeve_dd, 6) if kpi2_sleeve_dd is not None else None,
            "kpi3_static_compare":   kpi3,
            "kpi4_wrong_sleeve_dd_abs": round(kpi4_sleeve_dd_abs, 6) if kpi4_sleeve_dd_abs is not None else None,
        })

    return results


# ══════════════════════════════════════════════════════════════════════════════
# 6. 裁决计算（协议"裁决规则"，二选一）
# ══════════════════════════════════════════════════════════════════════════════
def compute_verdict(kpi_results: list[dict]) -> dict:
    decision_legs = [r for r in kpi_results if not r["no_decision"]]
    wrong_legs = [r for r in decision_legs if r.get("kpi3_static_compare") and r["kpi3_static_compare"]["wrong"]]

    total_wrong_dd = sum(r["kpi4_wrong_sleeve_dd_abs"] for r in wrong_legs if r["kpi4_wrong_sleeve_dd_abs"] is not None)
    dom_leg_id = None
    dom_ratio  = None
    single_episode_dominant = False

    if total_wrong_dd > 0:
        max_dd = max(r["kpi4_wrong_sleeve_dd_abs"] for r in wrong_legs if r["kpi4_wrong_sleeve_dd_abs"] is not None)
        dom_ratio = max_dd / total_wrong_dd
        single_episode_dominant = (dom_ratio >= DOM_THRESH)
        for r in wrong_legs:
            if r["kpi4_wrong_sleeve_dd_abs"] and abs(r["kpi4_wrong_sleeve_dd_abs"] - max_dd) < 1e-9:
                dom_leg_id = r["leg_id"]

    total_decision_legs = len(decision_legs)
    total_wrong_legs    = len(wrong_legs)
    wrong_rate          = total_wrong_legs / total_decision_legs if total_decision_legs > 0 else 0.0

    # 裁决：二选一
    if total_wrong_legs == 0 or single_episode_dominant:
        verdict = "负向关闭"
    else:
        verdict = "已污染候选"

    return {
        "verdict":                  verdict,
        "total_legs":               len(kpi_results),
        "no_decision_legs":         sum(1 for r in kpi_results if r["no_decision"]),
        "decision_legs":            total_decision_legs,
        "wrong_legs":               total_wrong_legs,
        "wrong_rate":               round(wrong_rate, 4),
        "total_wrong_sleeve_dd":    round(total_wrong_dd, 6),
        "dom_leg_id":               dom_leg_id,
        "dom_ratio":                round(dom_ratio, 4) if dom_ratio is not None else None,
        "single_episode_dominant":  single_episode_dominant,
        "dom_threshold_applied":    DOM_THRESH,
        "verdict_rule_applied":     "④ ≥60% 单 episode 主导 → 偏向负向关闭",
    }


# ══════════════════════════════════════════════════════════════════════════════
# main
# ══════════════════════════════════════════════════════════════════════════════
def main():
    log.info("=== B2 peek bear_pool_selection_v1 start ===")

    data   = load_data()
    daily  = validate_ma200(data["daily"])
    daily  = build_daily_holding(data["trades"], daily)

    legs   = enumerate_crash_legs(daily)

    # 写 crash_legs.csv
    legs_df = pd.DataFrame(legs)
    legs_df.to_csv(OUT / "crash_legs.csv", index=False)
    log.info("写出 crash_legs.csv  (%d rows)", len(legs_df))

    kpi_results = compute_kpis(legs, daily)
    verdict     = compute_verdict(kpi_results)

    # 写 kpi_results.json
    output = {
        "protocol_ref":    "scratch/b2_protocol_bear_pool_selection_v1.md @ 5ec5c78",
        "date_range":      f"{DATE_START} ~ {DATE_END}",
        "verdict":         verdict,
        "kpi_per_leg":     kpi_results,
    }
    with open(OUT / "kpi_results.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2, cls=NumpySafeEncoder)
    log.info("写出 kpi_results.json")

    # 终端摘要
    log.info("───── 裁决: %s ─────", verdict["verdict"])
    log.info("  total_legs=%d  no_decision=%d  decision=%d  wrong=%d  wrong_rate=%.1f%%",
             verdict["total_legs"], verdict["no_decision_legs"],
             verdict["decision_legs"], verdict["wrong_legs"],
             verdict["wrong_rate"] * 100)
    if verdict["dom_ratio"] is not None:
        log.info("  总选错sleeve_dd=%.4f  主导leg#%s占%.1f%%  单episode主导=%s",
                 verdict["total_wrong_sleeve_dd"],
                 verdict["dom_leg_id"], verdict["dom_ratio"] * 100,
                 verdict["single_episode_dominant"])


if __name__ == "__main__":
    main()
