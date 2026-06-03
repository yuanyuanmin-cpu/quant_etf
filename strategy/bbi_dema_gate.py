from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.paths import RESEARCH_OUTPUT_DIR, TDX_DAILY_DIR
from data_pipeline.tdx_daily_to_parquet import normalize_code


@dataclass(frozen=True)
class BbiDemaParams:
    n1: int = 10
    n2: int = 10
    m1: int = 14
    m2: int = 28
    m3: int = 57
    m4: int = 114
    ma_fast: int = 5
    ma_slow: int = 20
    exit_rule: str = "break_yl_close"
    enable_ma_fallback: bool = True


def load_price(path: Path) -> pd.DataFrame:
    df = pd.read_parquet(path)
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna(subset=["date", "open", "high", "low", "close"]).sort_values("date")
    df = df.drop_duplicates("date", keep="last")
    for col in ["open", "high", "low", "close"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return df.reset_index(drop=True)


def resolve_price_file(code: str, price_dir: Path) -> Path:
    normalized = normalize_code(code)
    candidates = [
        price_dir / f"sh_{normalized}.parquet",
        price_dir / f"sz_{normalized}.parquet",
        price_dir / f"etf_{normalized}.parquet",
        price_dir / f"stock_{normalized}.parquet",
        price_dir / f"{normalized}.parquet",
    ]
    for path in candidates:
        if path.exists():
            return path
    raise FileNotFoundError(f"price parquet not found for {normalized}: {candidates}")


def ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()


def build_weekly_bars(daily: pd.DataFrame) -> pd.DataFrame:
    indexed = daily.set_index("date").sort_index()
    bars = indexed.resample("W-FRI").agg(
        {
            "open": "first",
            "high": "max",
            "low": "min",
            "close": "last",
        }
    ).dropna(subset=["close"])

    daily_index = indexed.index
    last_trade_dates: list[pd.Timestamp] = []
    next_trade_dates: list[pd.Timestamp | pd.NaT] = []
    for bar_date in bars.index:
        in_bar = daily_index[daily_index <= bar_date]
        last_date = in_bar[-1] if len(in_bar) else pd.NaT
        last_trade_dates.append(last_date)
        after = daily_index[daily_index > last_date] if pd.notna(last_date) else []
        next_trade_dates.append(after[0] if len(after) else pd.NaT)

    bars["last_trade_date"] = last_trade_dates
    bars["next_trade_date"] = next_trade_dates
    return bars.reset_index(names="bar_date")


def compute_indicators(bars: pd.DataFrame, params: BbiDemaParams) -> pd.DataFrame:
    out = bars.copy()
    close = out["close"]
    out["WL"] = ema(ema(close, params.n1), params.n2)
    out["YL"] = (
        close.rolling(params.m1).mean()
        + close.rolling(params.m2).mean()
        + close.rolling(params.m3).mean()
        + close.rolling(params.m4).mean()
    ) / 4.0

    wl_prev = out["WL"].shift(1)
    yl_prev = out["YL"].shift(1)
    out["golden_cross"] = ((out["WL"] > out["YL"]) & (wl_prev <= yl_prev)).fillna(False)
    out["dead_cross"] = ((out["WL"] < out["YL"]) & (wl_prev >= yl_prev)).fillna(False)
    out["touch_yl"] = ((out["low"] <= out["YL"]) & (out["close"] >= out["YL"])).fillna(False)
    below_wl = out["close"] < out["WL"]
    below_yl = out["close"] < out["YL"]
    out["break_wl_2k"] = (below_wl & below_wl.shift(1)).fillna(False)
    out["break_yl_close"] = below_yl.fillna(False)
    out["break_yl_2k"] = (below_yl & below_yl.shift(1)).fillna(False)
    ma_fast = close.rolling(params.ma_fast).mean()
    ma_slow = close.rolling(params.ma_slow).mean()
    out["ma_cross_up"] = ((ma_fast > ma_slow) & (ma_fast.shift(1) <= ma_slow.shift(1))).fillna(False)
    out["bullish_alignment"] = (out["WL"] > out["YL"]).fillna(False)
    out["ma_breakout_entry"] = out["ma_cross_up"] & out["bullish_alignment"]
    return out


def build_gate_actions(indicators: pd.DataFrame, params: BbiDemaParams) -> pd.DataFrame:
    if params.exit_rule not in {"break_wl_2k", "break_yl_close", "break_yl_2k"}:
        raise ValueError(f"unsupported exit rule: {params.exit_rule}")

    state = "FLAT"
    rows: list[dict[str, object]] = []
    for _, row in indicators.iterrows():
        action = "hold"
        action_date = row["next_trade_date"]
        if pd.isna(row["WL"]) or pd.isna(row["YL"]):
            action = "warmup"
        elif state == "FLAT":
            if bool(row["golden_cross"]):
                state = "ARMED"
                action = "armed_by_golden_cross"
            elif params.enable_ma_fallback and bool(row["ma_breakout_entry"]):
                state = "LONG"
                action = "enter_by_ma_breakout"
        elif state == "ARMED":
            if bool(row["dead_cross"]):
                state = "FLAT"
                action = "cancel_by_dead_cross"
            elif bool(row["touch_yl"]):
                state = "LONG"
                action = "enter_by_pullback"
        elif state == "LONG":
            if bool(row[params.exit_rule]):
                state = "FLAT"
                action = f"exit_by_{params.exit_rule}"

        rows.append(
            {
                "bar_date": row["bar_date"],
                "last_trade_date": row["last_trade_date"],
                "next_trade_date": action_date,
                "state_after_bar": state,
                "gate_long_after_bar": state == "LONG",
                "action": action,
                "WL": row["WL"],
                "YL": row["YL"],
                "close": row["close"],
                "golden_cross": bool(row["golden_cross"]),
                "dead_cross": bool(row["dead_cross"]),
                "touch_yl": bool(row["touch_yl"]),
                "ma_breakout_entry": bool(row["ma_breakout_entry"]),
                "exit_triggered": bool(row[params.exit_rule]) if params.exit_rule in row else False,
            }
        )
    return pd.DataFrame(rows)


def expand_gate_to_daily(daily: pd.DataFrame, actions: pd.DataFrame) -> pd.DataFrame:
    out = daily[["date", "open", "high", "low", "close"]].copy().sort_values("date")
    out["gate_long"] = False
    current = False
    actions_by_date = actions.dropna(subset=["next_trade_date"]).copy()
    actions_by_date["next_trade_date"] = pd.to_datetime(actions_by_date["next_trade_date"], errors="coerce")
    action_map = actions_by_date.groupby("next_trade_date")["gate_long_after_bar"].last().to_dict()

    states: list[bool] = []
    for day in out["date"]:
        if day in action_map:
            current = bool(action_map[day])
        states.append(current)
    out["gate_long"] = states
    out["ret_close"] = out["close"].pct_change().fillna(0.0)
    out["strategy_ret"] = out["gate_long"].shift(1).fillna(False).astype(float) * out["ret_close"]
    out["buy_hold_nav"] = (1.0 + out["ret_close"]).cumprod()
    out["gate_nav"] = (1.0 + out["strategy_ret"]).cumprod()
    return out


def summarize_daily(code: str, daily_gate: pd.DataFrame, actions: pd.DataFrame) -> dict[str, object]:
    ret = pd.to_numeric(daily_gate["strategy_ret"], errors="coerce").fillna(0.0)
    nav = daily_gate["gate_nav"]
    bh = daily_gate["buy_hold_nav"]
    n = len(ret)
    total = float(nav.iloc[-1] - 1.0) if n else 0.0
    bh_total = float(bh.iloc[-1] - 1.0) if n else 0.0
    ann = float((1.0 + total) ** (252.0 / n) - 1.0) if n and total > -1 else 0.0
    bh_ann = float((1.0 + bh_total) ** (252.0 / n) - 1.0) if n and bh_total > -1 else 0.0
    vol = float(ret.std(ddof=0) * math.sqrt(252.0)) if n else 0.0
    sharpe = float(ret.mean() * 252.0 / vol) if vol > 0 else 0.0
    mdd = float((nav / nav.cummax() - 1.0).min()) if n else 0.0
    bh_mdd = float((bh / bh.cummax() - 1.0).min()) if n else 0.0
    long_days = int(daily_gate["gate_long"].sum())
    action_counts = actions["action"].value_counts().to_dict() if not actions.empty else {}
    return {
        "code": code,
        "start_date": str(daily_gate["date"].min().date()) if n else "",
        "end_date": str(daily_gate["date"].max().date()) if n else "",
        "n_days": int(n),
        "long_days": long_days,
        "long_day_ratio": float(long_days / n) if n else 0.0,
        "entries": int(sum(v for k, v in action_counts.items() if str(k).startswith("enter_"))),
        "exits": int(sum(v for k, v in action_counts.items() if str(k).startswith("exit_"))),
        "total_return": total,
        "annual_return": ann,
        "annual_vol": vol,
        "sharpe": sharpe,
        "max_drawdown": mdd,
        "buy_hold_total_return": bh_total,
        "buy_hold_annual_return": bh_ann,
        "buy_hold_max_drawdown": bh_mdd,
    }


def run_one(code: str, price_dir: Path, out_dir: Path, params: BbiDemaParams) -> dict[str, object]:
    normalized = normalize_code(code)
    price_path = resolve_price_file(normalized, price_dir)
    daily = load_price(price_path)
    bars = build_weekly_bars(daily)
    indicators = compute_indicators(bars, params)
    actions = build_gate_actions(indicators, params)
    daily_gate = expand_gate_to_daily(daily, actions)
    summary = summarize_daily(normalized, daily_gate, actions)

    out_dir.mkdir(parents=True, exist_ok=True)
    indicators.to_csv(out_dir / f"{normalized}_bbi_dema_weekly_indicators.csv", index=False, encoding="utf-8")
    actions.to_csv(out_dir / f"{normalized}_bbi_dema_actions.csv", index=False, encoding="utf-8")
    daily_gate.to_csv(out_dir / f"{normalized}_bbi_dema_daily_gate.csv", index=False, encoding="utf-8")
    return summary


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate lightweight BBI-DEMA ETF gate signals.")
    parser.add_argument("--codes", default="510300,518880,511260")
    parser.add_argument("--price-dir", type=Path, default=TDX_DAILY_DIR)
    parser.add_argument("--out-dir", type=Path, default=RESEARCH_OUTPUT_DIR / "bbi_dema_gate")
    parser.add_argument("--exit-rule", choices=["break_wl_2k", "break_yl_close", "break_yl_2k"], default="break_yl_close")
    parser.add_argument("--disable-ma-fallback", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    params = BbiDemaParams(exit_rule=args.exit_rule, enable_ma_fallback=not args.disable_ma_fallback)
    codes = [normalize_code(item) for item in args.codes.split(",") if item.strip()]
    summaries = [run_one(code, args.price_dir, args.out_dir, params) for code in codes]
    summary_df = pd.DataFrame(summaries)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    summary_path = args.out_dir / "bbi_dema_gate_summary.csv"
    summary_df.to_csv(summary_path, index=False, encoding="utf-8")
    print(f"rows={len(summary_df)} output={summary_path}")
    print(summary_df.to_string(index=False))


if __name__ == "__main__":
    main()
