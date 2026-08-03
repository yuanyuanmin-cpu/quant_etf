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

from config.paths import RESEARCH_OUTPUT_DIR, TDX_DAILY_DIR
from data_pipeline.tdx_daily_to_parquet import infer_market, normalize_code


START_DATE = "2015-01-01"
END_DATE = "2026-06-02"
MA_WINDOW = 200
MOMENTUM_WINDOW = 20
COST_ONE_WAY = 0.00006
INITIAL_CAPITAL = 100000.0
TREND_BUFFER = 0.0

BULL_ETFS = {
    "510300": "沪深300ETF",
    "510500": "中证500ETF",
    "159915": "创业板ETF",
}
BEAR_ETFS = {
    "518880": "黄金ETF",
    "511010": "国债ETF",
}
BENCHMARK_CODE = "510300"
ALL_ETFS = {**BULL_ETFS, **BEAR_ETFS}
DISPLAY_NAMES = {
    "沪深300ETF": "CSI 300 ETF",
    "中证500ETF": "CSI 500 ETF",
    "创业板ETF": "ChiNext ETF",
    "黄金ETF": "Gold ETF",
    "国债ETF": "Treasury ETF",
    "CASH": "CASH",
}
OUTPUT_DIR = RESEARCH_OUTPUT_DIR / "etf_momentum_rotation_v1"


@dataclass
class OpenTrade:
    entry_date: pd.Timestamp
    entry_idx: int
    code: str
    name: str
    entry_price: float
    entry_cash: float
    entry_cost: float
    shares: float
    bull_or_bear: str


@dataclass
class PendingOrder:
    signal_date: pd.Timestamp
    target_code: str
    bull_or_bear: str


def pct(value: float | int | None) -> str:
    if value is None or pd.isna(value):
        return ""
    return f"{float(value) * 100:.2f}%"


def resolve_price_file(price_dir: Path, code: str) -> Path:
    normalized = normalize_code(code)
    market = infer_market(normalized)
    candidates = [
        price_dir / f"{market}_{normalized}.parquet",
        price_dir / f"sh_{normalized}.parquet",
        price_dir / f"sz_{normalized}.parquet",
        price_dir / f"{normalized}.parquet",
    ]
    for path in candidates:
        if path.exists():
            return path
    raise FileNotFoundError(f"price parquet not found for {normalized}: {candidates}")


def load_price(path: Path, code: str) -> pd.DataFrame:
    data = pd.read_parquet(path)
    required = {"date", "open", "close"}
    if not required.issubset(set(data.columns)):
        raise ValueError(f"price file missing columns {required - set(data.columns)}: {path}")
    data = data.copy()
    data["date"] = pd.to_datetime(data["date"], errors="coerce")
    data["open"] = pd.to_numeric(data["open"], errors="coerce")
    data["close"] = pd.to_numeric(data["close"], errors="coerce")
    data["open"] = data["open"].fillna(data["close"])
    if "code" in data.columns:
        data["code"] = data["code"].astype(str).map(normalize_code)
        data = data[data["code"] == normalize_code(code)].copy()
    return data[["date", "open", "close"]].dropna(subset=["date", "open", "close"]).sort_values("date")


def load_price_panel(price_dir: Path, start: pd.Timestamp, end: pd.Timestamp) -> tuple[pd.DataFrame, pd.DataFrame]:
    frames: dict[str, pd.DataFrame] = {}
    print("=== ETF数据覆盖 ===")
    for code, name in ALL_ETFS.items():
        path = resolve_price_file(price_dir, code)
        frame = load_price(path, code)
        if frame.empty:
            raise ValueError(f"empty price data: {code} {path}")
        first_date = pd.Timestamp(frame["date"].iloc[0])
        last_date = pd.Timestamp(frame["date"].iloc[-1])
        last_close = float(frame["close"].iloc[-1])
        print(f"{code} {name} file={path.name} rows={len(frame)} range={first_date.date()}~{last_date.date()} last_close={last_close:.4f}")
        if first_date > start:
            raise ValueError(f"{code} starts after backtest start: {first_date.date()} > {start.date()}")
        if last_date < end:
            raise ValueError(f"{code} ends before backtest end: {last_date.date()} < {end.date()}")
        frames[code] = frame.set_index("date")[["open", "close"]]

    common_dates = None
    for frame in frames.values():
        dates = set(frame.index)
        common_dates = dates if common_dates is None else common_dates & dates
    if not common_dates:
        raise ValueError("no common trading dates across ETF pool")

    calendar = pd.DatetimeIndex(sorted(common_dates))
    if end not in calendar:
        raise ValueError(f"END_DATE not present in common ETF calendar: {end.date()}")

    open_panel = pd.DataFrame({code: frames[code].reindex(calendar)["open"] for code in ALL_ETFS})
    close_panel = pd.DataFrame({code: frames[code].reindex(calendar)["close"] for code in ALL_ETFS})
    return open_panel, close_panel


def build_market_mode(close: pd.DataFrame, trend_ma: pd.Series, buffer: float) -> pd.Series:
    modes: list[str | None] = []
    previous: str | None = None
    for date in close.index:
        benchmark_close = close.loc[date, BENCHMARK_CODE]
        ma_value = trend_ma.loc[date]
        if pd.isna(benchmark_close) or pd.isna(ma_value):
            modes.append(None)
            continue

        if buffer <= 0:
            previous = "bull" if benchmark_close > ma_value else "bear"
        elif benchmark_close > ma_value * (1.0 + buffer):
            previous = "bull"
        elif benchmark_close < ma_value * (1.0 - buffer):
            previous = "bear"
        elif previous is None:
            previous = "bull" if benchmark_close > ma_value else "bear"
        modes.append(previous)
    return pd.Series(modes, index=close.index, name="market_mode")


def choose_target(date: pd.Timestamp, market_mode: pd.Series, momentum: pd.DataFrame) -> tuple[str | None, str | None]:
    mode = market_mode.loc[date]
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


def can_sell(open_trade: OpenTrade | None, current_idx: int) -> bool:
    if open_trade is None:
        return True
    # A position opened on T can be exited at the next trading day's open (T+1).
    return current_idx - open_trade.entry_idx >= 1


def buy_position(
    date: pd.Timestamp,
    idx: int,
    code: str,
    mode: str,
    cash: float,
    open_price: float,
    cost_rate: float,
) -> tuple[OpenTrade, float]:
    entry_cost = cash * cost_rate
    invest_cash = cash - entry_cost
    shares = invest_cash / open_price
    trade = OpenTrade(
        entry_date=date,
        entry_idx=idx,
        code=code,
        name=ALL_ETFS[code],
        entry_price=float(open_price),
        entry_cash=float(cash),
        entry_cost=float(entry_cost),
        shares=float(shares),
        bull_or_bear=mode,
    )
    return trade, 0.0


def close_position(
    trade: OpenTrade,
    exit_date: pd.Timestamp,
    exit_idx: int,
    exit_price: float,
    cost_rate: float,
) -> tuple[dict[str, object], float]:
    gross_cash = trade.shares * exit_price
    exit_cost = gross_cash * cost_rate
    cash_after_exit = gross_cash - exit_cost
    total_cost = trade.entry_cost + exit_cost
    ret = cash_after_exit / trade.entry_cash - 1.0
    row = {
        "entry_date": trade.entry_date.date().isoformat(),
        "exit_date": exit_date.date().isoformat(),
        "code": trade.code,
        "name": trade.name,
        "entry_price": trade.entry_price,
        "exit_price": float(exit_price),
        "ret": float(ret),
        "hold_days": int(exit_idx - trade.entry_idx),
        "cost": float(total_cost / trade.entry_cash),
        "bull_or_bear": trade.bull_or_bear,
    }
    return row, float(cash_after_exit)


def run_backtest(
    open_panel: pd.DataFrame,
    close_panel: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    ma_window: int,
    momentum_window: int,
    trend_buffer: float,
    cost_rate: float,
    initial_capital: float,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    close = close_panel.copy()
    open_ = open_panel.copy()
    trend_ma = close[BENCHMARK_CODE].rolling(ma_window).mean()
    market_mode = build_market_mode(close, trend_ma, trend_buffer)
    momentum = close.pct_change(momentum_window)
    backtest_dates = [date for date in close.index if start <= date <= end]
    if not backtest_dates:
        raise ValueError("no backtest dates after filtering start/end")

    cash = float(initial_capital)
    open_trade: OpenTrade | None = None
    pending: PendingOrder | None = None
    trade_rows: list[dict[str, object]] = []
    nav_rows: list[dict[str, object]] = []
    all_index = {date: idx for idx, date in enumerate(close.index)}
    benchmark_base = float(close.loc[backtest_dates[0], BENCHMARK_CODE])

    for date in backtest_dates:
        idx = all_index[date]

        if pending is not None and (open_trade is None or pending.target_code != open_trade.code):
            if can_sell(open_trade, idx):
                if open_trade is not None:
                    trade_row, cash = close_position(
                        open_trade,
                        exit_date=date,
                        exit_idx=idx,
                        exit_price=float(open_.loc[date, open_trade.code]),
                        cost_rate=cost_rate,
                    )
                    trade_rows.append(trade_row)
                    open_trade = None
                open_trade, cash = buy_position(
                    date=date,
                    idx=idx,
                    code=pending.target_code,
                    mode=pending.bull_or_bear,
                    cash=cash,
                    open_price=float(open_.loc[date, pending.target_code]),
                    cost_rate=cost_rate,
                )
                pending = None

        if open_trade is None:
            portfolio_value = cash
            hold_etf = "CASH"
        else:
            portfolio_value = open_trade.shares * float(close.loc[date, open_trade.code])
            hold_etf = open_trade.name

        benchmark_nav = float(close.loc[date, BENCHMARK_CODE] / benchmark_base)
        nav_rows.append(
            {
                "date": date.date().isoformat(),
                "nav": float(portfolio_value / initial_capital),
                "benchmark_nav": benchmark_nav,
                "hold_etf": hold_etf,
            }
        )

        target, mode = choose_target(date, market_mode, momentum)
        if target is None or mode is None:
            continue
        if open_trade is not None and target == open_trade.code:
            pending = None
        else:
            pending = PendingOrder(signal_date=date, target_code=target, bull_or_bear=mode)

    nav = pd.DataFrame(nav_rows)
    nav["date"] = pd.to_datetime(nav["date"])
    nav["drawdown"] = nav["nav"] / nav["nav"].cummax() - 1.0
    nav = nav[["date", "nav", "drawdown", "benchmark_nav", "hold_etf"]]
    trades = pd.DataFrame(
        trade_rows,
        columns=[
            "entry_date",
            "exit_date",
            "code",
            "name",
            "entry_price",
            "exit_price",
            "ret",
            "hold_days",
            "cost",
            "bull_or_bear",
        ],
    )
    signals = pd.DataFrame(
        {
            "date": close.index,
            "trend_ma": trend_ma,
            "market_mode": market_mode,
            **{f"mom_{code}": momentum[code] for code in ALL_ETFS},
        }
    )
    return nav, trades, signals


def max_drawdown_info(nav: pd.DataFrame) -> dict[str, object]:
    if nav.empty:
        return {"MDD": np.nan, "mdd_start": None, "mdd_end": None, "mdd_days": 0, "mdd_hold_etf": ""}
    trough_idx = nav["drawdown"].idxmin()
    trough = nav.loc[trough_idx]
    peak_idx = nav.loc[:trough_idx, "nav"].idxmax()
    peak = nav.loc[peak_idx]
    start_date = pd.Timestamp(peak["date"])
    end_date = pd.Timestamp(trough["date"])
    return {
        "MDD": float(trough["drawdown"]),
        "mdd_start": start_date.date().isoformat(),
        "mdd_end": end_date.date().isoformat(),
        "mdd_days": int((end_date - start_date).days),
        "mdd_hold_etf": str(trough["hold_etf"]),
    }


def longest_loss_streak(returns: pd.Series) -> int:
    longest = 0
    current = 0
    for value in returns:
        if value < 0:
            current += 1
            longest = max(longest, current)
        else:
            current = 0
    return int(longest)


def performance_summary(nav: pd.DataFrame, trades: pd.DataFrame, initial_capital: float) -> dict[str, object]:
    first_date = pd.Timestamp(nav["date"].iloc[0])
    last_date = pd.Timestamp(nav["date"].iloc[-1])
    total_ret = float(nav["nav"].iloc[-1] - 1.0)
    years = max((last_date - first_date).days / 365.25, 1e-9)
    annual_ret = float(nav["nav"].iloc[-1] ** (1.0 / years) - 1.0)
    daily_ret = nav["nav"].pct_change().dropna()
    sharpe = float(daily_ret.mean() / daily_ret.std(ddof=0) * math.sqrt(252.0)) if len(daily_ret) > 1 and daily_ret.std(ddof=0) > 0 else np.nan
    mdd = max_drawdown_info(nav)
    calmar = float(annual_ret / abs(mdd["MDD"])) if mdd["MDD"] and not pd.isna(mdd["MDD"]) else np.nan

    trade_ret = pd.to_numeric(trades["ret"], errors="coerce").dropna() if not trades.empty else pd.Series(dtype="float64")
    summary = {
        "initial_capital": float(initial_capital),
        "start_date": first_date.date().isoformat(),
        "end_date": last_date.date().isoformat(),
        "total_ret": total_ret,
        "annual_ret": annual_ret,
        "MDD": mdd["MDD"],
        "mdd_start": mdd["mdd_start"],
        "mdd_end": mdd["mdd_end"],
        "mdd_days": mdd["mdd_days"],
        "mdd_hold_etf": mdd["mdd_hold_etf"],
        "sharpe": sharpe,
        "calmar": calmar,
        "win_rate_by_trade": float((trade_ret > 0).mean()) if len(trade_ret) else np.nan,
        "avg_hold_days": float(pd.to_numeric(trades["hold_days"], errors="coerce").mean()) if not trades.empty else np.nan,
        "n_total_trades": int(len(trades)),
        "n_bull_trades": int((trades["bull_or_bear"] == "bull").sum()) if not trades.empty else 0,
        "n_bear_trades": int((trades["bull_or_bear"] == "bear").sum()) if not trades.empty else 0,
        "longest_loss_streak": longest_loss_streak(trade_ret),
        "max_single_trade_loss": float(trade_ret.min()) if len(trade_ret) else np.nan,
        "最长连续亏损笔数": longest_loss_streak(trade_ret),
        "最大单笔亏损": float(trade_ret.min()) if len(trade_ret) else np.nan,
    }
    return summary


def annual_returns(nav: pd.DataFrame, trades: pd.DataFrame) -> pd.DataFrame:
    data = nav.copy()
    data["year"] = data["date"].dt.year
    trades_copy = trades.copy()
    if not trades_copy.empty:
        trades_copy["entry_date"] = pd.to_datetime(trades_copy["entry_date"], errors="coerce")
        trades_copy["year"] = trades_copy["entry_date"].dt.year
    rows: list[dict[str, object]] = []
    prev_strategy_nav = 1.0
    prev_benchmark_nav = 1.0
    for year, group in data.groupby("year", sort=True):
        end_strategy_nav = float(group["nav"].iloc[-1])
        end_benchmark_nav = float(group["benchmark_nav"].iloc[-1])
        hold_counts = group[group["hold_etf"] != "CASH"]["hold_etf"].value_counts()
        hold_etf_most = str(hold_counts.idxmax()) if not hold_counts.empty else "CASH"
        n_trades = int((trades_copy["year"] == year).sum()) if not trades_copy.empty else 0
        rows.append(
            {
                "year": int(year),
                "strategy_ret": float(end_strategy_nav / prev_strategy_nav - 1.0),
                "benchmark_ret(510300)": float(end_benchmark_nav / prev_benchmark_nav - 1.0),
                "hold_etf_most": hold_etf_most,
                "n_trades": n_trades,
            }
        )
        prev_strategy_nav = end_strategy_nav
        prev_benchmark_nav = end_benchmark_nav
    return pd.DataFrame(rows)


def save_nav_chart(nav: pd.DataFrame, output: Path) -> None:
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(3, 1, figsize=(13, 9), sharex=True, gridspec_kw={"height_ratios": [2, 2, 1]})
    axes[0].plot(nav["date"], nav["nav"], label="Strategy NAV", color="#1f77b4", linewidth=1.5)
    axes[0].set_ylabel("Strategy")
    axes[0].grid(alpha=0.25)
    axes[0].legend(loc="upper left")

    axes[1].plot(nav["date"], nav["benchmark_nav"], label="510300 Buy & Hold", color="#2ca02c", linewidth=1.3)
    axes[1].set_ylabel("Benchmark")
    axes[1].grid(alpha=0.25)
    axes[1].legend(loc="upper left")

    axes[2].fill_between(nav["date"], nav["drawdown"], 0, color="#d62728", alpha=0.35, label="Drawdown")
    axes[2].set_ylabel("Drawdown")
    axes[2].grid(alpha=0.25)
    axes[2].legend(loc="lower left")

    fig.suptitle("ETF Momentum Rotation v1", fontsize=14, fontweight="bold")
    fig.tight_layout()
    fig.savefig(output, dpi=180, bbox_inches="tight")
    plt.close(fig)


def save_table_png(data: pd.DataFrame, output: Path, title: str) -> None:
    import matplotlib.pyplot as plt

    fig_h = max(2.4, 0.42 * (len(data) + 1))
    fig_w = max(12.0, 1.55 * len(data.columns))
    fig, ax = plt.subplots(figsize=(fig_w, fig_h))
    ax.axis("off")
    table = ax.table(cellText=data.values, colLabels=data.columns, cellLoc="center", loc="center")
    table.auto_set_font_size(False)
    table.set_fontsize(8 if len(data.columns) >= 8 else 9)
    table.scale(1, 1.35)
    for (row, _col), cell in table.get_celld().items():
        if row == 0:
            cell.set_text_props(weight="bold", color="white")
            cell.set_facecolor("#2f4858")
        elif row % 2 == 0:
            cell.set_facecolor("#f5f7fa")
    ax.set_title(title, fontsize=13, fontweight="bold", pad=14)
    fig.tight_layout()
    fig.savefig(output, dpi=180, bbox_inches="tight")
    plt.close(fig)


def check_t1_constraint(trades: pd.DataFrame) -> None:
    if trades.empty:
        return
    bad = trades[pd.to_numeric(trades["hold_days"], errors="coerce") < 1]
    if not bad.empty:
        raise AssertionError(f"T+1 constraint violated, hold_days < 1:\n{bad.to_string(index=False)}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Daily ETF trend/momentum rotation backtest.")
    parser.add_argument("--price-dir", type=Path, default=TDX_DAILY_DIR)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    parser.add_argument("--start-date", default=START_DATE)
    parser.add_argument("--end-date", default=END_DATE)
    parser.add_argument("--ma-window", type=int, default=MA_WINDOW)
    parser.add_argument("--momentum-window", type=int, default=MOMENTUM_WINDOW)
    parser.add_argument("--trend-buffer", type=float, default=TREND_BUFFER)
    parser.add_argument("--cost-one-way", type=float, default=COST_ONE_WAY)
    parser.add_argument("--initial-capital", type=float, default=INITIAL_CAPITAL)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    start = pd.Timestamp(args.start_date)
    end = pd.Timestamp(args.end_date)
    args.output_dir.mkdir(parents=True, exist_ok=True)

    open_panel, close_panel = load_price_panel(args.price_dir, start, end)
    nav, trades, signals = run_backtest(
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=end,
        ma_window=args.ma_window,
        momentum_window=args.momentum_window,
        trend_buffer=args.trend_buffer,
        cost_rate=args.cost_one_way,
        initial_capital=args.initial_capital,
    )
    check_t1_constraint(trades)
    summary = performance_summary(nav, trades, args.initial_capital)
    annual = annual_returns(nav, trades)

    nav.to_csv(args.output_dir / "nav_daily.csv", index=False, encoding="utf-8")
    trades.to_csv(args.output_dir / "trades.csv", index=False, encoding="utf-8")
    annual.to_csv(args.output_dir / "annual_returns.csv", index=False, encoding="utf-8")
    signals.to_csv(args.output_dir / "signals_debug.csv", index=False, encoding="utf-8")
    with (args.output_dir / "summary.json").open("w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    save_nav_chart(nav, args.output_dir / "nav_chart.png")

    print("\n=== 策略绩效 ===")
    print(f"回测期：{args.start_date} ~ {args.end_date}")
    print(f"总收益：{pct(summary['total_ret'])}")
    print(f"年化收益：{pct(summary['annual_ret'])}")
    print(f"最大回撤：{pct(summary['MDD'])}（发生在{summary['mdd_start']} ~ {summary['mdd_end']}）")
    print(f"Sharpe：{summary['sharpe']:.2f}" if not pd.isna(summary["sharpe"]) else "Sharpe：")
    print(f"Calmar：{summary['calmar']:.2f}" if not pd.isna(summary["calmar"]) else "Calmar：")
    print(f"总交易次数：{summary['n_total_trades']}")
    print(f"趋势均线：MA{args.ma_window}")
    print(f"趋势缓冲：{args.trend_buffer:.4f}")
    print(f"单边手续费：{args.cost_one_way:.8f}")

    print("\n=== 年度收益 ===")
    show_annual = annual.copy()
    show_annual["strategy_ret"] = show_annual["strategy_ret"].map(pct)
    show_annual["benchmark_ret(510300)"] = show_annual["benchmark_ret(510300)"].map(pct)
    summary_table = pd.DataFrame(
        [
            {"metric": "total_ret", "value": pct(summary["total_ret"])},
            {"metric": "annual_ret", "value": pct(summary["annual_ret"])},
            {"metric": "MDD", "value": pct(summary["MDD"])},
            {"metric": "mdd_period", "value": f"{summary['mdd_start']} ~ {summary['mdd_end']}"},
            {"metric": "sharpe", "value": "" if pd.isna(summary["sharpe"]) else f"{summary['sharpe']:.2f}"},
            {"metric": "calmar", "value": "" if pd.isna(summary["calmar"]) else f"{summary['calmar']:.2f}"},
            {"metric": "win_rate_by_trade", "value": pct(summary["win_rate_by_trade"])},
            {"metric": "avg_hold_days", "value": "" if pd.isna(summary["avg_hold_days"]) else f"{summary['avg_hold_days']:.2f}"},
            {"metric": "n_total_trades", "value": summary["n_total_trades"]},
            {"metric": "n_bull_trades", "value": summary["n_bull_trades"]},
            {"metric": "n_bear_trades", "value": summary["n_bear_trades"]},
            {"metric": "longest_loss_streak", "value": summary["longest_loss_streak"]},
            {"metric": "max_single_trade_loss", "value": pct(summary["max_single_trade_loss"])},
        ]
    )
    annual_png = show_annual.copy()
    annual_png["hold_etf_most"] = annual_png["hold_etf_most"].map(lambda x: DISPLAY_NAMES.get(x, x))
    save_table_png(annual_png, args.output_dir / "annual_returns_table.png", "Annual Returns")
    save_table_png(summary_table, args.output_dir / "summary_table.png", "Performance Summary")
    print(show_annual.to_string(index=False))

    print("\n=== 最大回撤发生时段 ===")
    print(
        f"从{summary['mdd_start']}到{summary['mdd_end']}，持续{summary['mdd_days']}天\n"
        f"当时持仓：{summary['mdd_hold_etf']}"
    )
    print(f"\noutputs={args.output_dir}")


if __name__ == "__main__":
    main()
