from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from batch_runs import DT, STEPS_PER_SECOND, make_config, write_demand_log
from simulation import Simulation


class JournalIdentityChecks(unittest.TestCase):
    def journal_bytes(self, directory, name, ns_green, seed):
        simulation = Simulation(make_config(seed, ns_green=ns_green))
        for _ in range(1800 * STEPS_PER_SECOND):
            simulation.step(DT)
        path = Path(directory) / name
        write_demand_log(path, [simulation.demand_log])
        return path.read_bytes()

    def test_same_seed_is_identical_across_signal_plans(self):
        with TemporaryDirectory() as temporary:
            plan_14 = self.journal_bytes(temporary, "ns14.csv", 14, 7)
            plan_22 = self.journal_bytes(temporary, "ns22.csv", 22, 7)
            different_seed = self.journal_bytes(temporary, "seed8.csv", 14, 8)

        self.assertEqual(plan_14, plan_22)
        self.assertNotEqual(plan_14, different_seed)
