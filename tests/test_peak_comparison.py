from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from batch_runs import TIMESERIES_COLUMNS, write_csv, write_demand_log
from scripts.compare_peak import METRICS, experiment_rows, recovery_time, summaries


def write_example(directory, controller, *, peak_enabled=True):
    """Два синтетических прогона для проверки разбора и статистики, без симуляции."""
    plan = "cycle-42_ns-18_ew-18_clearance-3"
    adaptive = controller == "adaptive"
    runs = []
    samples = []
    demand = []
    for seed, delay in zip((301, 302), (950, 1100) if adaptive else (1000, 1200)):
        run_id = f"{plan}-seed-{seed}"
        runs.append(dict(
            run_id=run_id, plan_id=plan, seed=seed, T=3600, W=300, demand_scale=1.0,
            phase_scheme="", controller=controller, physics="", cycle=42, clearance=3,
            ns_green=18, ew_green=18, peak_enabled=peak_enabled, peak_approach="E",
            peak_start=1200, peak_end=2100,
            peak_multiplier=1.5, accumulated_delay_machine_sec=delay,
        ))
        demand.append([dict(vehice_id=1, t_born=seed / 100, entry_side="E", turn="straight")])
        for t in range(1, 3601):
            east = (15 if adaptive else 24) if 1200 <= t < 2100 else 10
            samples.append(dict(
                run_id=run_id, plan_id=plan, seed=seed, t=t, queue=east + 4,
                queue_N=1, queue_E=east, queue_S=1, queue_W=2,
            ))
    write_csv(directory / "runs.csv", runs[0], runs)
    write_csv(directory / "timeseries.csv", TIMESERIES_COLUMNS, samples)
    write_demand_log(directory / "demand.csv", demand)


class ComparePeakChecks(unittest.TestCase):
    def test_recovery_requires_all_later_windows_at_or_below_threshold(self):
        queues = [10] * 3600
        queues[2199] = 71
        self.assertEqual(recovery_time(queues), 160)

        queues[2199] = 70  # ровно +10%
        self.assertEqual(recovery_time(queues), 1)

        queues[-1] = 71
        self.assertIsNone(recovery_time(queues))

    def test_real_csv_contract_and_paired_summary(self):
        with TemporaryDirectory() as temporary:
            fixed, adaptive = (Path(temporary) / p for p in ("fixed", "adaptive"))
            write_example(fixed, "")
            write_example(adaptive, "adaptive")
            _, rows, series = experiment_rows(fixed, adaptive)

            self.assertEqual([row["seed"] for row in rows["adaptive"]], [301, 302])
            self.assertEqual(len(series[0][301]), 3600)
            delay, max_queue, recovery = summaries(rows)
            self.assertEqual(delay["difference_n"], 2)
            self.assertEqual(delay["difference_mean"], -75)
            self.assertAlmostEqual(delay["difference_ci95_low"], -392.655)
            self.assertEqual(max_queue["difference_mean"], -9)
            self.assertLess(recovery["difference_mean"], 0)

            log = adaptive / "demand.csv"
            original = log.read_bytes()
            log.write_bytes(original.replace(b"straight", b"right", 1))
            with self.assertRaisesRegex(ValueError, "журналы спроса"):
                experiment_rows(fixed, adaptive)

    def test_comparison_rejects_disabled_peak_with_matching_peak_parameters(self):
        with TemporaryDirectory() as temporary:
            fixed, adaptive = (Path(temporary) / p for p in ("fixed", "adaptive"))
            write_example(fixed, "", peak_enabled=False)
            write_example(adaptive, "adaptive")
            with self.assertRaisesRegex(ValueError, "пик E"):
                experiment_rows(fixed, adaptive)

    def test_recovery_uses_only_pairs_with_two_observed_times(self):
        rows = {
            policy: [{**dict.fromkeys(METRICS, 1), "peak_recovery_time_sec": seconds}
                     for seconds in times]
            for policy, times in (("fixed", (10, 20, None)), ("adaptive", (5, None, 30)))
        }
        recovery = summaries(rows)[-1]
        self.assertEqual((recovery["fixed_n"], recovery["adaptive_n"], recovery["difference_n"]), (2, 2, 1))
        self.assertEqual(recovery["difference_mean"], -5)
        self.assertIsNone(recovery["difference_ci95_low"])
