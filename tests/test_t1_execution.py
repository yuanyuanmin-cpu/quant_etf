from types import SimpleNamespace
import unittest

import pandas as pd

from strategy.d_shadow_run_v1 import run_shadow_replay
from strategy.etf_momentum_rotation import can_sell, check_t1_constraint
from strategy.etf_momentum_rule_c import ALL_ETFS, can_sell_all


class T1ExecutionTest(unittest.TestCase):
    def test_exit_is_allowed_on_next_trading_day(self) -> None:
        position = SimpleNamespace(entry_idx=10)

        self.assertFalse(can_sell(position, 10))
        self.assertTrue(can_sell(position, 11))
        self.assertFalse(can_sell_all(position, 10))
        self.assertTrue(can_sell_all(position, 11))

    def test_t1_validator_accepts_one_trading_day_hold(self) -> None:
        check_t1_constraint(pd.DataFrame({"hold_days": [1, 2]}))

    def test_t1_validator_rejects_same_day_exit(self) -> None:
        with self.assertRaises(AssertionError):
            check_t1_constraint(pd.DataFrame({"hold_days": [0]}))

    def test_shadow_executes_regime_switch_at_next_open(self) -> None:
        dates = pd.bdate_range("2025-01-01", periods=202)
        close = pd.DataFrame(100.0, index=dates, columns=list(ALL_ETFS))
        open_ = close.copy()

        close["510500"] = [100.0 + idx * 0.05 for idx in range(len(dates))]
        close["511010"] = [100.0 + idx * 0.02 for idx in range(len(dates))]
        open_["510500"] = close["510500"]
        open_["511010"] = close["511010"]

        close.loc[dates[199], "510300"] = 101.0
        close.loc[dates[200], "510300"] = 90.0
        close.loc[dates[201], "510300"] = 90.0
        open_.loc[:, "510300"] = close["510300"]

        replay = run_shadow_replay(
            open_panel=open_,
            close_panel=close,
            start=dates[199],
            end=dates[201],
            momentum_window=20,
            cost_one_way=0.00006,
            initial_capital=100000.0,
        )

        t1_row = replay.daily.loc[replay.daily["date"] == dates[201].date().isoformat()].iloc[0]
        self.assertEqual(t1_row["executed_target"], "511010")
        self.assertFalse(bool(t1_row["execution_blocked_by_t1"]))
        self.assertEqual(int(replay.trades.iloc[0]["hold_days"]), 1)


if __name__ == "__main__":
    unittest.main()
