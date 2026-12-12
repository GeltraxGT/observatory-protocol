import unittest

from observatory import (
    SCENARIOS,
    SCHEDULERS,
    Conditions,
    Proposal,
    generate_proposals,
    simulate,
    weather_series,
)

EXPECTED_KEYS = {
    "scheduler",
    "scenario",
    "seed",
    "nights",
    "total_blocks",
    "observed_blocks",
    "weather_lost_blocks",
    "idle_blocks",
    "proposals",
    "completed",
    "completion_rate",
    "science_yield",
    "too_total",
    "too_completed",
    "too_mean_latency_blocks",
    "fairness_jain",
    "excellent_seeing_wasted_blocks",
}


class SurfaceTest(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(
            SCHEDULERS, ("classical", "fifo", "priority", "observatory")
        )
        self.assertEqual(
            SCENARIOS, ("clear", "variable", "stormy", "too_heavy")
        )

    def test_dataclass_defaults(self):
        p = Proposal(
            id="P-1", pi="PI-01", target="Target-1", science_value=10.0,
            blocks=4, max_seeing=1.1, priority=2,
        )
        self.assertFalse(p.too)
        self.assertEqual(p.arrival_tick, 0)
        self.assertIsNone(p.deadline_tick)
        c = Conditions(seeing=1.0, cloud=0.2, open=True)
        self.assertTrue(c.open)

    def test_simulate_exact_keys(self):
        result = simulate("observatory")
        self.assertEqual(set(result), EXPECTED_KEYS)
        self.assertEqual(result["total_blocks"], 400)
        self.assertEqual(result["scheduler"], "observatory")
        self.assertEqual(result["scenario"], "variable")
        self.assertEqual(result["seed"], 42)


class DeterminismTest(unittest.TestCase):
    def test_simulate_deterministic_per_seed(self):
        for scheduler in SCHEDULERS:
            self.assertEqual(
                simulate(scheduler, seed=7, scenario="stormy"),
                simulate(scheduler, seed=7, scenario="stormy"),
            )

    def test_different_seeds_differ(self):
        self.assertNotEqual(
            simulate("observatory", seed=1)["science_yield"],
            simulate("observatory", seed=2)["science_yield"],
        )

    def test_generators_deterministic(self):
        self.assertEqual(
            generate_proposals(42, "variable", 400),
            generate_proposals(42, "variable", 400),
        )
        self.assertEqual(
            weather_series(42, 400, "variable"),
            weather_series(42, 400, "variable"),
        )

    def test_identical_inputs_across_schedulers(self):
        # Same seed/scenario: every scheduler reports the same proposal
        # count, ToO count and weather losses (identical inputs).
        for scenario in SCENARIOS:
            results = [
                simulate(s, seed=42, scenario=scenario) for s in SCHEDULERS
            ]
            self.assertEqual(len({r["proposals"] for r in results}), 1)
            self.assertEqual(len({r["too_total"] for r in results}), 1)
            self.assertEqual(
                len({r["weather_lost_blocks"] for r in results}), 1
            )


class AccountingTest(unittest.TestCase):
    def test_blocks_accounted_for(self):
        for scenario in SCENARIOS:
            for scheduler in SCHEDULERS:
                r = simulate(scheduler, seed=42, scenario=scenario)
                self.assertEqual(
                    r["observed_blocks"]
                    + r["weather_lost_blocks"]
                    + r["idle_blocks"],
                    r["total_blocks"],
                    (scheduler, scenario),
                )
                self.assertLessEqual(r["completed"], r["proposals"])
                self.assertGreaterEqual(r["completion_rate"], 0.0)
                self.assertLessEqual(r["completion_rate"], 1.0)
                self.assertGreaterEqual(r["science_yield"], 0.0)
                self.assertLessEqual(
                    r["excellent_seeing_wasted_blocks"],
                    r["observed_blocks"],
                )

    def test_weather_series_shape_and_bounds(self):
        for scenario in SCENARIOS:
            series = weather_series(3, 200, scenario)
            self.assertEqual(len(series), 200)
            for cond in series:
                self.assertGreaterEqual(cond.seeing, 0.5)
                self.assertLessEqual(cond.seeing, 3.0)
                self.assertGreaterEqual(cond.cloud, 0.0)
                self.assertLessEqual(cond.cloud, 1.0)

    def test_stormy_loses_more_weather_than_clear(self):
        clear = simulate("fifo", seed=42, scenario="clear")
        stormy = simulate("fifo", seed=42, scenario="stormy")
        self.assertGreater(
            stormy["weather_lost_blocks"], clear["weather_lost_blocks"]
        )


class TooTest(unittest.TestCase):
    def test_too_proposals_arrive_mid_run_with_deadlines(self):
        proposals = generate_proposals(42, "too_heavy", 400)
        toos = [p for p in proposals if p.too]
        self.assertGreater(len(toos), 5)
        for p in toos:
            self.assertGreater(p.arrival_tick, 0)
            self.assertIsNotNone(p.deadline_tick)
            self.assertGreater(p.deadline_tick, p.arrival_tick)
            self.assertEqual(p.priority, 1)

    def test_too_heavy_has_more_toos(self):
        heavy = simulate("observatory", seed=42, scenario="too_heavy")
        normal = simulate("observatory", seed=42, scenario="variable")
        self.assertGreater(heavy["too_total"], normal["too_total"])

    def test_observatory_preempts_for_too(self):
        # Observatory starts ToOs essentially on arrival (when the dome
        # is open) and completes them; classical never observes ToOs.
        obs = simulate("observatory", seed=42, scenario="too_heavy")
        self.assertEqual(obs["too_completed"], obs["too_total"])
        self.assertIsNotNone(obs["too_mean_latency_blocks"])
        self.assertLess(obs["too_mean_latency_blocks"], 2.0)
        classical = simulate("classical", seed=42, scenario="too_heavy")
        self.assertEqual(classical["too_completed"], 0)
        self.assertIsNone(classical["too_mean_latency_blocks"])

    def test_too_counts_consistent(self):
        for scheduler in SCHEDULERS:
            r = simulate(scheduler, seed=42, scenario="too_heavy")
            self.assertLessEqual(r["too_completed"], r["too_total"])
            if r["too_mean_latency_blocks"] is not None:
                self.assertGreaterEqual(r["too_mean_latency_blocks"], 0.0)


class FairnessTest(unittest.TestCase):
    def test_jain_bounds(self):
        for scenario in SCENARIOS:
            for scheduler in SCHEDULERS:
                r = simulate(scheduler, seed=42, scenario=scenario)
                self.assertGreater(r["fairness_jain"], 0.0)
                self.assertLessEqual(r["fairness_jain"], 1.0)


class InvalidInputTest(unittest.TestCase):
    def test_unknown_scheduler(self):
        with self.assertRaises(ValueError):
            simulate("round-robin")

    def test_unknown_scenario(self):
        with self.assertRaises(ValueError):
            simulate("fifo", scenario="monsoon")
        with self.assertRaises(ValueError):
            generate_proposals(42, "monsoon", 400)
        with self.assertRaises(ValueError):
            weather_series(42, 400, "monsoon")

    def test_invalid_sizes(self):
        with self.assertRaises(ValueError):
            simulate("fifo", nights=0)
        with self.assertRaises(ValueError):
            simulate("fifo", blocks_per_night=0)
        with self.assertRaises(ValueError):
            generate_proposals(42, "clear", 0)
        with self.assertRaises(ValueError):
            weather_series(42, 0, "clear")


class ComparisonTest(unittest.TestCase):
    def test_observatory_beats_classical_variable_weather(self):
        # Verified true in local runs for seeds 1..10 (mean yield
        # observatory >> classical); assert per-seed and on the mean.
        obs_yields, classical_yields = [], []
        for seed in range(1, 11):
            obs = simulate("observatory", seed=seed, scenario="variable")
            classical = simulate(
                "classical", seed=seed, scenario="variable"
            )
            obs_yields.append(obs["science_yield"])
            classical_yields.append(classical["science_yield"])
            self.assertGreater(
                obs["science_yield"], classical["science_yield"], seed
            )
        self.assertGreater(
            sum(obs_yields) / len(obs_yields),
            sum(classical_yields) / len(classical_yields),
        )


if __name__ == "__main__":
    unittest.main()
