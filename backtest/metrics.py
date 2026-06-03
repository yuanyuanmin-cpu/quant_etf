from __future__ import annotations

import math
from dataclasses import dataclass

import pandas as pd


@dataclass(frozen=True)
class PerformanceStats:
    total_return: float
    annual_return: float
    annual_vol: float
    sharpe: float
    max_drawdown: float
    calmar: float
    n_days: int

    def as_dict(self) -> dict[str, float | int]:
        return {
            "total_return": self.total_return,
            "annual_return": self.annual_return,
            "annual_vol": self.annual_vol,
            "sharpe": self.sharpe,
            "max_drawdown": self.max_drawdown,
            "calmar": self.calmar,
            "n_days": self.n_days,
        }


def nav_from_returns(daily_returns: pd.Series) -> pd.Series:
    returns = pd.to_numeric(daily_returns, errors="coerce").fillna(0.0)
    return (1.0 + returns).cumprod()


def max_drawdown(nav: pd.Series) -> float:
    clean = pd.to_numeric(nav, errors="coerce").dropna()
    if clean.empty:
        return 0.0
    return float((clean / clean.cummax() - 1.0).min())


def performance_stats(daily_returns: pd.Series) -> PerformanceStats:
    returns = pd.to_numeric(daily_returns, errors="coerce").dropna()
    n_days = int(len(returns))
    if n_days == 0:
        return PerformanceStats(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0)

    nav = nav_from_returns(returns)
    total = float(nav.iloc[-1] - 1.0)
    annual_return = float((1.0 + total) ** (252.0 / n_days) - 1.0)
    annual_vol = float(returns.std(ddof=0) * math.sqrt(252.0))
    sharpe = float(returns.mean() * 252.0 / annual_vol) if annual_vol > 0 else 0.0
    mdd = max_drawdown(nav)
    calmar = float(annual_return / abs(mdd)) if mdd < 0 else 0.0
    return PerformanceStats(total, annual_return, annual_vol, sharpe, mdd, calmar, n_days)
