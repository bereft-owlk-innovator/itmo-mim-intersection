import unittest
from unittest.mock import patch

from batch_runs import make_plan, simulate, summarize
from scripts import accelerated_search as search
from scripts import stats_report
from simulation import Simulation


class ExperimentChecks(unittest.TestCase):
    def test_pet_after_warmup_and_summary(self):
        def step(sim, dt):
            sim.time += dt
            sim.pet.count += 1

        with patch.object(Simulation, "step", step):
            row = simulate(None, 7, 3, 1, options={"physics": "pet"}).row
        self.assertEqual(row["pet_conflicts"], 40)
        self.assertEqual(summarize([row])[0]["pet_conflicts_mean"], 40)
        self.assertIsNone(simulate(None, 7, 3, 1).row["pet_conflicts"])

    def test_unfinished_is_independent_of_warmup(self):
        whole = simulate(None, 7, 30, 0).row
        observed = simulate(None, 7, 30, 15).row
        self.assertEqual(observed["unfinished_at_T"], whole["generated"] - whole["completed"])
        self.assertEqual(observed["remaining"], observed["generated"] - observed["completed"])
        self.assertNotEqual(observed["remaining"], observed["unfinished_at_T"])

    def test_queue_growth_is_diagnostic(self):
        def node(idx, plan, delay, gap):
            row = {"accumulated_delay_machine_sec": delay}
            for side in "NESW":
                row[f"queue_mean_second_quarter_{side}"] = 5
                row[f"queue_mean_last_quarter_{side}"] = 5 + gap
            return search.Node(idx, plan, [row, row])

        first = node((0, 4), make_plan(30, 12, 12, 3), 100, 2)
        second = node((1, 4), make_plan(40, 17, 17, 3), 110, -1)
        self.assertLess(first.key, second.key)
        self.assertIs(search.select([first, second])[0], first)

    def test_statistical_report_includes_objective(self):
        self.assertIn("accumulated_delay_machine_sec", [key for key, *_ in stats_report.METRICS])
