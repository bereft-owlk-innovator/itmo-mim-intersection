import csv
import io
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import batch_runs


class DemandLogChecks(unittest.TestCase):
    def test_common_seed_produces_identical_csv_for_different_signal_plans(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)
            ns14, delay14 = self.run_plan(path, ns_green=14, seed=7)
            ns22, delay22 = self.run_plan(path, ns_green=22, seed=7)
            other_seed, _ = self.run_plan(path, ns_green=14, seed=8)

            self.assertEqual(ns14, ns22)
            self.assertNotEqual(ns14, other_seed)
            self.assertNotEqual(delay14, delay22)

    def run_plan(self, directory, *, ns_green, seed):
        directory = directory / f"ns-{ns_green}-seed-{seed}"
        demand = directory / "demand.csv"
        runs = directory / "runs.csv"
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            batch_runs.main([
                "--seconds", "1800", "--warmup", "0", "--seeds", str(seed),
                "--cycle", "42", "--clearance", "3", "--ns-green", str(ns_green), "--workers", "1",
                "--out", str(runs), "--summary", str(directory / "summary.csv"),
                "--demand-log", str(demand),
            ])

        with runs.open(encoding="utf-8", newline="") as stream:
            (row,) = csv.DictReader(stream)
        self.assertEqual(
            (row["seed"], row["T"], row["W"], row["cycle"], row["ns_green"], row["ew_green"]),
            (str(seed), "1800", "0", "42", str(ns_green), str(36 - ns_green)),
        )

        contents = demand.read_bytes()
        header, launch, *events = contents.decode("utf-8").splitlines()
        self.assertEqual(launch, "Launch 1")
        self.assertEqual(len(events), int(row["generated"]))
        self.assertGreater(len(events), 900)  # проверяем полный журнал, включая ранние прибытия
        last_arrival = max(float(row["t_born"]) for row in csv.DictReader([header, *events]))
        self.assertGreater(last_arrival, 1700)
        self.assertLessEqual(last_arrival, 1800)
        return contents, row["accumulated_delay_machine_sec"]
