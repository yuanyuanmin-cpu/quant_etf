import unittest

import pandas as pd

from strategy.d_etf_t1_selection_improvement_v1 import consensus_target, decide, same_pool_switches_by_year


class ConsensusTargetTest(unittest.TestCase):
    def setUp(self) -> None:
        self.date = pd.Timestamp("2026-01-05")
        self.mode = pd.Series(["bear"], index=[self.date])
        self.mom20 = pd.DataFrame({"518880": [0.02], "511010": [0.01]}, index=[self.date])

    def test_disagreement_holds_current_asset(self) -> None:
        mom60 = pd.DataFrame({"518880": [0.01], "511010": [0.02]}, index=[self.date])
        result = consensus_target(self.date, "bear", False, "511010", self.mode, self.mom20, mom60)

        self.assertEqual(result["raw_target_20"], "518880")
        self.assertEqual(result["winner_60"], "511010")
        self.assertEqual(result["candidate_target"], "511010")
        self.assertEqual(result["consensus_status"], "disagreement_hold")

    def test_consensus_allows_switch(self) -> None:
        mom60 = pd.DataFrame({"518880": [0.03], "511010": [0.01]}, index=[self.date])
        result = consensus_target(self.date, "bear", False, "511010", self.mode, self.mom20, mom60)

        self.assertEqual(result["candidate_target"], "518880")
        self.assertEqual(result["consensus_status"], "consensus")

    def test_regime_entry_uses_raw_target(self) -> None:
        mom60 = pd.DataFrame({"518880": [0.01], "511010": [0.02]}, index=[self.date])
        result = consensus_target(self.date, "bear", True, "510300", self.mode, self.mom20, mom60)

        self.assertEqual(result["candidate_target"], "518880")
        self.assertEqual(result["consensus_status"], "regime_entry")


class DecisionTest(unittest.TestCase):
    def test_g2_failure_is_no_go(self) -> None:
        gates = {name: {"passed": True} for name in ["G0", "G1", "G2", "G3", "G4", "G5", "G6"]}
        gates["G2"]["passed"] = False
        self.assertEqual(decide(gates), "no-go")

    def test_g5_failure_is_observe_only(self) -> None:
        gates = {name: {"passed": True} for name in ["G0", "G1", "G2", "G3", "G4", "G5", "G6"]}
        gates["G5"]["passed"] = False
        self.assertEqual(decide(gates), "observe only")

    def test_g2_failure_has_priority_over_g1_failure(self) -> None:
        gates = {name: {"passed": True} for name in ["G0", "G1", "G2", "G3", "G4", "G5", "G6"]}
        gates["G1"]["passed"] = False
        gates["G2"]["passed"] = False
        self.assertEqual(decide(gates), "no-go")


class SwitchCountTest(unittest.TestCase):
    def test_switches_are_assigned_to_execution_year(self) -> None:
        legs = pd.DataFrame(
            [
                {"event": "entry", "date": "2025-12-30", "primary_code": "510300"},
                {"event": "entry", "date": "2026-01-05", "primary_code": "510500"},
                {"event": "entry", "date": "2026-02-02", "primary_code": "518880"},
                {"event": "entry", "date": "2026-03-02", "primary_code": "511010"},
            ]
        )

        self.assertEqual(same_pool_switches_by_year(legs), {2026: 2})


if __name__ == "__main__":
    unittest.main()
