"""Проверки каркаса модели (не проверяют качество оптимизации)."""

import argparse
import csv
import random
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import scenario
import batch_runs
from batch_runs import (
    Plan,
    evaluate,
    evaluate_grid,
    grid_plans,
    make_config,
    make_plan,
    mean_ci95,
    parse_seeds,
    run_once,
    simulate,
    summarize,
    t_critical,
)
import stats
from pet import PostEncroachment
from simulation import Simulation, Car, STOP
from unittest.mock import patch


class StarterChecks(unittest.TestCase):
    def test_run_once_returns_every_result_field(self):
        result = run_once(plan=None, seed=7, T=60, W=10, demand_scale=1.0, options={})
        expected_keys = set(
            """
            run_id plan_id seed T W demand_scale phase_scheme controller
            peak_enabled peak_approach peak_start peak_end peak_multiplier physics
            cycle clearance ns_green ew_green
            generated completed remaining unfinished_at_T mean_queue_after_warmup
            max_queue_after_warmup final_queue delay_completed_sec
            flow_completed_per_hour conflicts conflicts_per_100_completed
            accumulated_delay_machine_sec
            mean_queue_N mean_queue_E mean_queue_S mean_queue_W
            max_queue_N max_queue_E max_queue_S max_queue_W
            mean_delay_N_sec mean_delay_E_sec mean_delay_S_sec mean_delay_W_sec
            accumulated_delay_N_machine_sec accumulated_delay_E_machine_sec
            accumulated_delay_S_machine_sec accumulated_delay_W_machine_sec
            delay_p95_sec queue_mean_last_quarter queue_mean_second_quarter
            queue_mean_last_quarter_N queue_mean_last_quarter_E
            queue_mean_last_quarter_S queue_mean_last_quarter_W
            queue_mean_second_quarter_N queue_mean_second_quarter_E
            queue_mean_second_quarter_S queue_mean_second_quarter_W
            objective_value webster_cycle_sec webster_lost_time_sec
            webster_flow_ratio conflicts_by_phase peak_max_queue
            peak_recovery_time_sec adaptive_green_extensions pet_conflicts
        """.split()
        )

        self.assertEqual(set(result), expected_keys)
        self.assertEqual(list(result), list(batch_runs._RUN_ONCE_RESULT_KEYS))
        self.assertEqual(result["controller"], "fixed")
        implemented = """controller run_id plan_id seed T W demand_scale phase_scheme
            cycle clearance ns_green ew_green generated 
            completed remaining unfinished_at_T mean_queue_after_warmup
            max_queue_after_warmup final_queue delay_completed_sec
            accumulated_delay_machine_sec
            mean_queue_N mean_queue_E mean_queue_S mean_queue_W
            max_queue_N max_queue_E max_queue_S max_queue_W
            accumulated_delay_N_machine_sec accumulated_delay_E_machine_sec
            accumulated_delay_S_machine_sec accumulated_delay_W_machine_sec
            queue_mean_last_quarter queue_mean_second_quarter
            queue_mean_last_quarter_N queue_mean_last_quarter_E
            queue_mean_last_quarter_S queue_mean_last_quarter_W
            queue_mean_second_quarter_N queue_mean_second_quarter_E
            queue_mean_second_quarter_S queue_mean_second_quarter_W
            flow_completed_per_hour conflicts conflicts_per_100_completed""".split()
        for key in implemented:
            self.assertIsNotNone(result[key], key)
        for key in expected_keys - set(implemented):
            self.assertIsNone(result[key], key)

    def test_gui_and_batch_signals_agree_on_baseline(self):
        config = make_config(7)
        for t in [0, 12, 17.99, 18, 20.99, 21, 38.99, 39, 41.99, 42]:
            for side in "NESW":
                for lane in range(3):
                    for turn in ("left", "straight", "right"):
                        self.assertEqual(
                            scenario.green(side, lane, turn, t),
                            config.green(side, lane, turn, t),
                        )

    def test_green_time_parameter_changes_signal(self):
        a, b = make_config(7, ns_green=12), make_config(7, ns_green=24)
        self.assertFalse(a.green("N", 1, "straight", 18))
        self.assertTrue(b.green("N", 1, "straight", 18))

    def test_demand_scale_scales_interarrival_time(self):
        a, b = Simulation(make_config(7, demand_scale=1)), Simulation(make_config(7, demand_scale=1.25))
        for side in "NESW":
            self.assertAlmostEqual(a.next_arrival[side] / 1.25, b.next_arrival[side])

    def test_peak_interval(self):
        a = make_config(7)
        interval = a.ARRIVALS["N"](random.Random(11))
        b = make_config(7, options={"peak_start": interval / 2, "peak_end": interval, "peak_multiplier": 1.5, "peak_approach": 'N'})
        interval_b = b.ARRIVALS["N"](random.Random(11), 0)
        self.assertAlmostEqual(interval / 2 / 1.5, interval_b - interval / 2)
        c = make_config(7, options={"peak_start": 0, "peak_end": interval, "peak_multiplier": 1.5, "peak_approach": 'N'})
        interval_c = c.ARRIVALS["N"](random.Random(11), 0)
        self.assertAlmostEqual(interval / 1.5, interval_c)
        d = make_config(7, options={"peak_start": 0, "peak_end": interval / 2, "peak_multiplier": 1.5, "peak_approach": 'N'})
        interval_d = d.ARRIVALS["N"](random.Random(11), 0)
        self.assertAlmostEqual(interval * 0.75, interval_d)
        e = make_config(7, options={"peak_start": 0, "peak_end": 1, "peak_multiplier": 1.5, "peak_approach": 'N'})
        interval_e = e.ARRIVALS["N"](random.Random(11), 1)
        self.assertAlmostEqual(interval, interval_e)
        f = make_config(7, options={"peak_start": interval, "peak_end": interval * 2, "peak_multiplier": 1.5, "peak_approach": 'N'})
        interval_f = f.ARRIVALS["N"](random.Random(11), 0)
        self.assertAlmostEqual(interval, interval_f)


    def test_conservation_and_reproducibility(self):
        config = make_config(7)
        simulation = Simulation(config)
        for _ in range(240):
            simulation.step()
        self.assertEqual(
            simulation.generated,
            simulation.completed
            + len(simulation.cars)
            + sum(map(len, simulation.pending.values())),
        )
        self.assertEqual(
            run_once(None, 7, 60, 10, 1.0, {}), run_once(None, 7, 60, 10, 1.0, {})
        )

    def test_arrival_journal_is_independent_of_signal_plan(self):
        journals = []
        for ns_green in (14, 22):
            simulation = Simulation(make_config(7, ns_green=ns_green))
            for _ in range(260):
                simulation.step()
            journals.append(
                [
                    (row["t_born"], row["entry_side"], row["turn"])
                    for row in simulation.demand_log
                ]
            )
        self.assertEqual(journals[0], journals[1])

    def test_default_demand_scale_scales_interarrival_time(self):
        config_default = make_config(7)
        config_scale1 = make_config(7, demand_scale=1.0)
        simulation = Simulation(config_default)
        for index, side in enumerate("NESW"):
            multiplier = config_default.demand_scale
            self.assertEqual(multiplier, 0.95)
            raw_interval = config_scale1.ARRIVALS[side](
                random.Random(config_scale1.SEED * 1000 + index)
            )
            self.assertAlmostEqual(
                max(0.05, raw_interval / multiplier),
                simulation.next_arrival[side],
            )

    def test_conflicts(self):
        config = make_config(7, phase_scheme="two_phase")
        simulation = Simulation(config)

        def is_expected(c):
            (s1_from, _, s1_to, _), (s2_from, _, s2_to, _) = c
            s1_from = scenario.SIDES.index(s1_from)
            s1_to = scenario.SIDES.index(s1_to)
            s2_from = scenario.SIDES.index(s2_from)
            s2_to = scenario.SIDES.index(s2_to)
            return ((4 + s1_from - s2_from) % 4 == 2 and
                ((4 + s1_to - s1_from) % 4 == 1 and (3 + s2_to - s2_from) % 4 <= 1 or
                (4 + s2_to - s2_from) % 4 == 1 and (3 + s1_to - s1_from) % 4 <= 1))

        conflicts = simulation.get_conflicting_connections()
        self.assertIn((("N", 0, "E", 0), ("S", 1, "N", 1)), conflicts, "Ожидался известный конфликт для phase_scheme=two_phase")
        extra_conflicts = [str(c) for c in conflicts if not is_expected(c)]
        self.assertFalse(any(extra_conflicts), "Найдены незадукоментирование конфликты для phase_scheme=two_phase:\n" + '\n'.join(extra_conflicts))
        
        config = make_config(7, phase_scheme="four_phase")
        simulation = Simulation(config)
        conflicts = simulation.get_conflicting_connections()
        extra_conflicts = [str(c) for c in conflicts]
        self.assertFalse(any(extra_conflicts), "Найдены незадукоментирование конфликты для phase_scheme=four_phase:\n" + '\n'.join(extra_conflicts))

    def test_four_phase_schedule_is_valid(self):
        config = make_config(7, cycle=60, phase_scheme="four_phase")
        timings = scenario.four_phase_timings(config)
        self.assertEqual([s for s, _, _ in timings], ["N", "E", "S", "W"])
        total = sum(end - start for _, start, end in timings) + 4 * config.CLEARANCE
        self.assertAlmostEqual(total, config.CYCLE, 6)
        for side, start, end in timings:
            self.assertGreaterEqual(end - start, 6, side)

    def test_four_phase_only_one_approach_green_at_a_time(self):
        for cycle in (42, 60, 90):
            config = make_config(7, cycle=cycle, phase_scheme="four_phase")
            for i in range(cycle * 10):
                t = i * 0.1
                green_sides = [s for s in "NESW" if config.green(s, 1, "straight", t)]
                self.assertLessEqual(len(green_sides), 1, (cycle, t, green_sides))

    def test_four_phase_each_side_gets_green(self):
        config = make_config(7, cycle=60, phase_scheme="four_phase")
        for side in "NESW":
            self.assertTrue(
                any(config.green(side, 1, "straight", i * 0.1) for i in range(600)),
                side,
            )

    def test_four_phase_matches_timings(self):
        config = make_config(7, cycle=60, phase_scheme="four_phase")
        for side, start, end in scenario.four_phase_timings(config):
            self.assertTrue(config.green(side, 1, "straight", (start + end) / 2), side)
            self.assertFalse(config.green(side, 1, "straight", end + 0.01), side)

    def test_four_phase_rejects_short_green(self):
        with self.assertRaises(ValueError):
            make_config(7, cycle=30, phase_scheme="four_phase")

    def test_phase_scheme_validation(self):
        with self.assertRaises(ValueError):
            make_config(7, phase_scheme="protected_left")

    def test_phase_scheme_propagates_to_row(self):
        a = run_once(None, 7, 60, 10, 1.0, {})
        self.assertEqual(a["phase_scheme"], "two_phase")
        b = run_once(None, 7, 60, 10, 1.0, {"phase_scheme": "four_phase"})
        self.assertEqual(b["phase_scheme"], "four_phase")
        self.assertNotEqual(a["run_id"], b["run_id"])

    def test_unknown_options_rejected(self):
        with self.assertRaises(ValueError):
            run_once(None, 7, 60, 10, 1.0, {"foo": "bar"})


class BatchRunChecks(unittest.TestCase):
    def test_plan_resolution(self):
        base = make_plan()
        self.assertEqual(
            (base.cycle, base.ns_green, base.ew_green, base.clearance), (42, 18, 18, 3)
        )
        self.assertEqual(base, Plan(42, 18, 18, 3))
        self.assertEqual(make_plan(ew_green=24).ns_green, 12)  # цикл остаётся 42
        self.assertEqual(make_plan(ns_green=20, ew_green=24, clearance=4).cycle, 52)
        self.assertEqual(make_plan(cycle=60, ew_green=20, clearance=4).ns_green, 32)
        self.assertEqual(make_plan(clearance=5).ew_green, 14)
        self.assertEqual(
            make_plan(cycle=42, ns_green=18, ew_green=18, clearance=3), base
        )
        with self.assertRaises(ValueError):
            make_plan(cycle=42, ns_green=18, ew_green=20)  # противоречие
        with self.assertRaises(ValueError):
            make_plan(ns_green=5)  # зелёный < 6 с
        with self.assertRaises(ValueError):
            Plan(42, 18, 18, -3)

    def test_config_takes_all_plan_parameters(self):
        config = make_config(7, cycle=60, ew_green=20, clearance=4)
        self.assertEqual(
            (config.CYCLE, config.NS_GREEN, config.EW_GREEN, config.CLEARANCE),
            (60, 32, 20, 4),
        )
        self.assertTrue(config.green("N", 1, "straight", 31.9))
        self.assertFalse(config.green("N", 1, "straight", 32))
        self.assertFalse(config.green("E", 1, "straight", 35.9))  # 32 + clearance 4
        self.assertTrue(config.green("E", 1, "straight", 36))
        self.assertFalse(config.green("E", 1, "straight", 56))

    def test_grid_matches_assignment(self):
        plans = grid_plans()
        self.assertEqual(len(plans), 90)
        self.assertEqual(len({p.plan_id for p in plans}), 90)
        for plan in plans:
            self.assertAlmostEqual(plan.cycle, plan.ns_green + plan.ew_green + 6)
        self.assertEqual((plans[0].cycle, plans[0].ns_green), (30, 7.2))
        self.assertEqual((plans[-1].cycle, plans[-1].ns_green), (120, 79.8))

    def test_seed_parsing(self):
        self.assertEqual(parse_seeds("7"), [7])
        self.assertEqual(parse_seeds("201-204"), [201, 202, 203, 204])
        self.assertEqual(parse_seeds("1,5,9-10"), [1, 5, 9, 10])
        for bad in ("10-5", "a", "1-", "-3", ""):
            with self.assertRaises(argparse.ArgumentTypeError, msg=bad):
                parse_seeds(bad)

    def test_warmup_is_applied_to_every_indicator(self):
        full = simulate(None, 7, 120, 0, 1.0, demand_log=True)
        warm = simulate(None, 7, 120, 40, 1.0, demand_log=True)
        before_w = sum(r["t_born"] <= 40 for r in full.demand_log)
        self.assertEqual(full.row["generated"] - warm.row["generated"], before_w)
        self.assertGreater(before_w, 0)
        self.assertLess(warm.row["completed"], full.row["completed"])
        self.assertLess(warm.row["conflicts"], full.row["conflicts"])
        self.assertAlmostEqual(
            warm.row["flow_completed_per_hour"], warm.row["completed"] * 3600 / 80, 4
        )
        # Без прогрева показатели совпадают с итогами самой модели.
        config = make_config(7, demand_scale=1.0)
        sim = Simulation(config)
        for _ in range(120 * 20):
            sim.step(0.05)
        self.assertEqual(full.row["generated"], sim.generated)
        self.assertEqual(full.row["completed"], sim.completed)
        self.assertEqual(full.row["conflicts"], sim.conflicts)
        self.assertAlmostEqual(
            full.row["delay_completed_sec"], sim.total_delay / sim.completed, 5
        )

    def test_timeseries_is_consistent_with_row(self):
        out = simulate(None, 7, 90, 30, 1.0, timeseries=True)
        series = out.timeseries
        self.assertEqual([r["t"] for r in series], list(range(1, 91)))
        for r in series:
            self.assertEqual(r["queue"], sum(r[f"queue_{s}"] for s in "NESW"))
        observed = [r["queue"] for r in series if r["t"] >= 30]
        self.assertAlmostEqual(
            out.row["mean_queue_after_warmup"], sum(observed) / len(observed), 5
        )
        self.assertEqual(out.row["max_queue_after_warmup"], max(observed))
        self.assertEqual(out.row["final_queue"], series[-1]["queue"])
        self.assertIsNone(simulate(None, 7, 60, 10, 1.0).timeseries)

    def test_per_approach_metrics_sum_to_totals(self):
        out = simulate(None, 7, 120, 20, 1.0, timeseries=True)
        row, series = out.row, out.timeseries
        for total, part in [
            ("mean_queue_after_warmup", "mean_queue_{}"),
            ("accumulated_delay_machine_sec", "accumulated_delay_{}_machine_sec"),
            ("queue_mean_second_quarter", "queue_mean_second_quarter_{}"),
            ("queue_mean_last_quarter", "queue_mean_last_quarter_{}"),
        ]:
            self.assertAlmostEqual(
                row[total], sum(row[part.format(s)] for s in "NESW"), 4, total
            )
        for s in "NESW":
            observed = [r[f"queue_{s}"] for r in series if r["t"] >= 20]
            self.assertAlmostEqual(row[f"mean_queue_{s}"], sum(observed) / len(observed), 5)
            self.assertEqual(row[f"max_queue_{s}"], max(observed))
        # T = 120: вторая четверть — t = 31..60, последняя — t = 91..120
        for key, lo, hi in [("second", 31, 60), ("last", 91, 120)]:
            part = [r["queue"] for r in series if lo <= r["t"] <= hi]
            self.assertAlmostEqual(
                row[f"queue_mean_{key}_quarter"], sum(part) / len(part), 5
            )

    def test_delay_metrics_use_selection_rule(self):
        # [W, T - 300] = [10, 100]; незавершённые берутся с задержкой на момент T
        def step_with_known_cars(sim, dt):
            sim.time += dt
            if sim.generated == 0:
                sim.generated = 7
                sim.finished = [
                    ("N", 20.0, 10.0),
                    ("N", 50.0, 20.0),
                    ("E", 100.0, 4.0),
                    ("E", 5.0, 99.0),  # до W
                    ("N", 101.0, 500.0),  # позже T - 300
                ]
                sim.cars.append(
                    Car(id=6, side="S", turn="straight", born=60.0, delay=6.0, speed=9)
                )
                sim.cars.append(
                    Car(id=7, side="S", turn="straight", born=150.0, delay=77.0, speed=9)
                )
                sim.pending["W"].append(Car(id=8, side="W", turn="left", born=80.0))

        with patch.object(Simulation, "step", step_with_known_cars):
            result = run_once(None, 7, 400, 10, 1.0, {})
        self.assertAlmostEqual(result["mean_delay_N_sec"], 15.0)
        self.assertAlmostEqual(result["mean_delay_E_sec"], 4.0)
        self.assertAlmostEqual(result["mean_delay_S_sec"], 6.0)
        self.assertAlmostEqual(result["mean_delay_W_sec"], 320.0)  # 400 - 80
        # выборка 4, 6, 10, 20, 320: h = 0.95 * 4 = 3.8 -> 20 + 0.8 * (320 - 20)
        self.assertAlmostEqual(result["delay_p95_sec"], 260.0)

    def test_delay_metrics_are_empty_without_selected_cars(self):
        result = run_once(None, 7, 60, 10, 1.0, {})  # T - 300 < W
        for key in ["delay_p95_sec"] + [f"mean_delay_{s}_sec" for s in "NESW"]:
            self.assertIsNone(result[key], key)

    def test_percentile(self):
        self.assertIsNone(batch_runs.percentile([], 95))
        self.assertEqual(batch_runs.percentile([5], 95), 5)
        self.assertAlmostEqual(batch_runs.percentile(range(1, 102), 95), 96)
        self.assertAlmostEqual(batch_runs.percentile([4, 1], 50), 2.5)

    def test_run_arguments_are_validated(self):
        for kwargs in (
            {"T": 60, "W": 60},
            {"T": 60, "W": -1},
            {"T": 3601, "W": 0},
            {"T": 60.5, "W": 0},
        ):
            with self.assertRaises(ValueError, msg=kwargs):
                run_once(None, 7, demand_scale=1.0, options={}, **kwargs)
        with self.assertRaises(ValueError):
            run_once(None, 7, 60, 10, 2.0, {})
        # Закомментировал старую проверку
        # with self.assertRaises(ValueError):
        #     run_once(
        #         None, 7, 60, 10, 1.0, {"controller": "adaptive"}
        #     )  # молча не игнорируем
        # Известная опция, но неизвестное значение.
        with self.assertRaises(ValueError):
            run_once(None, 7, 60, 10, 1.0, {"controller": "typo"})

        # Неизвестное имя самой опции.
        with self.assertRaises(ValueError):
            run_once(None, 7, 60, 10, 1.0, {"typo": "adaptive"})

    def test_demand_log_is_not_truncated_on_long_runs(self):
        log = simulate(None, 7, 500, 0, 1.5, demand_log=True).demand_log
        self.assertGreater(len(log), 900)
        self.assertEqual([r["vehice_id"] for r in log], list(range(1, len(log) + 1)))

    def test_evaluate_returns_row_per_seed_and_parallel_matches_serial(self):
        plan = Plan(cycle=36, ns_green=12, ew_green=18, clearance=3)
        serial = evaluate(plan, [201, 202, 203], T=60, W=10)
        self.assertEqual([r["seed"] for r in serial], [201, 202, 203])
        self.assertEqual(serial, evaluate(plan, range(201, 204), T=60, W=10, workers=2))
        self.assertEqual(serial[1], run_once(plan, 202, 60, 10, 0.95, {}))
        grid = evaluate_grid([plan, None], [201, 202], T=60, W=10, workers=2)
        self.assertEqual(
            [(r["plan_id"], r["seed"]) for r in grid],
            [
                (plan.plan_id, 201),
                (plan.plan_id, 202),
                (make_plan().plan_id, 201),
                (make_plan().plan_id, 202),
            ],
        )
        self.assertEqual(grid[:2], serial[:2])
        with self.assertRaises(ValueError):
            evaluate(plan, [201, 201], T=60, W=10)

    def test_student_interval(self):
        self.assertAlmostEqual(t_critical(9), 2.2622, 4)
        self.assertAlmostEqual(t_critical(40), 2.0211, 3)
        mean, std, low, high = mean_ci95([1.0, 2.0, 3.0, 4.0])
        self.assertAlmostEqual(mean, 2.5)
        self.assertAlmostEqual(std, 1.2909944, 6)
        self.assertAlmostEqual(high - mean, 3.1824 * std / 2, 6)
        self.assertAlmostEqual(mean - low, high - mean)
        self.assertEqual(mean_ci95([5.0]), (5.0, None, None, None))

    def test_paired_difference_interval(self):
        a, b = [5.0, 7.0, 6.0, 9.0], [4.0, 4.5, 5.0, 6.5]
        ci = stats.paired_difference_interval(a, b)
        self.assertEqual(ci.n, 4)
        self.assertAlmostEqual(ci.mean, 1.75)
        self.assertAlmostEqual(ci.std, 0.8660254, 6)
        self.assertAlmostEqual(ci.half_width, 3.1824 * ci.std / 2, 6)
        self.assertTrue(ci.excludes_zero())
        self.assertFalse(stats.paired_difference_interval([1.0, 2.0], [2.0, 1.0]).excludes_zero())
        with self.assertRaises(ValueError):
            stats.paired_difference_interval([1.0, 2.0], [1.0])

    def test_paired_metric_interval_matches_by_seed(self):
        rows_a = [{"seed": 1, "m": 3.0}, {"seed": 2, "m": 5.0}, {"seed": 3, "m": 8.0}]
        rows_b = [{"seed": 3, "m": 6.0}, {"seed": 1, "m": 2.0}, {"seed": 2, "m": 3.0}]
        ci = stats.paired_metric_interval(rows_a, rows_b, "m")
        self.assertAlmostEqual(ci.mean, 5 / 3)
        with self.assertRaises(ValueError):
            stats.paired_metric_interval(rows_a, rows_b[:2], "m")
        with self.assertRaises(ValueError):
            stats.paired_metric_interval(rows_a, [{"seed": 1, "m": None}] * 3, "m")

    def test_summary_schema_and_values(self):
        plan = Plan(36, 12, 18, 3)
        rows = evaluate(plan, [1, 2, 3], T=60, W=10)
        (summary,) = summarize(rows)
        self.assertEqual(list(summary), list(batch_runs.SUMMARY_COLUMNS))
        self.assertEqual(summary["n"], 3)
        self.assertEqual(summary["plan_id"], plan.plan_id)
        values = [r["generated"] for r in rows]
        self.assertAlmostEqual(summary["generated_mean"], sum(values) / 3, 5)
        self.assertLess(summary["generated_ci95_low"], summary["generated_mean"])
        self.assertIsNone(summary["delay_p95_sec_mean"])  # не реализован -> пусто
        self.assertIsNone(summary["paired_n"])
        self.assertIn("seeds=1-3", summary["notes"])

    def test_cli_writes_one_row_per_run_and_all_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            batch_runs.main(
                [
                    "--controller",
                    "adaptive",
                    "--seconds",
                    "60",
                    "--warmup",
                    "10",
                    "--seeds",
                    "5-7",
                    "--ew-green",
                    "20",
                    "--clearance",
                    "4",
                    "--workers",
                    "2",
                    "--timeseries",
                    str(tmp / "ts.csv"),
                    "--out",
                    str(tmp / "runs.csv"),
                    "--summary",
                    str(tmp / "summary.csv"),
                    "--demand-log",
                    str(tmp / "demand.csv"),
                ]
            )

            def read(name):
                with (tmp / name).open(encoding="utf-8") as f:
                    return list(csv.DictReader(f))

            runs = read("runs.csv")
            self.assertEqual({r["controller"] for r in runs}, {"adaptive"})
            self.assertEqual(read("summary.csv")[0]["controller"], "adaptive")
            self.assertEqual(
                [r["seed"] for r in runs], ["5", "6", "7"]
            )  # последняя строка не теряется
            self.assertEqual(
                {
                    (r["cycle"], r["ns_green"], r["ew_green"], r["clearance"])
                    for r in runs
                },
                {("42", "14", "20", "4")},
            )
            self.assertEqual(list(runs[0]), list(batch_runs._RUN_ONCE_RESULT_KEYS))
            self.assertEqual(len(read("summary.csv")), 1)
            self.assertEqual(len(read("ts.csv")), 3 * 60)
            text = (tmp / "demand.csv").read_text(encoding="utf-8")
            self.assertEqual(text.count("Launch"), 3)

    def test_cli_rejects_bad_arguments(self):
        for argv in (
            ["--seconds", "3601"],
            ["--seconds", "100", "--warmup", "100"],
            ["--seeds", "1", "1"],
            ["--cycle", "40", "--ns-green", "20", "--ew-green", "20"],
            ["--grid", "--cycle", "60"],
            ["--ns-green", "3"],
        ):
            with self.assertRaises(SystemExit, msg=argv):
                batch_runs.main(argv)

    def test_pending_car_delay_after_warmup(self):
        def step_with_waiting_cars(sim, dt):
            sim.time += dt
            if sim.generated == 0:
                sim.pending["N"].append(Car(id=1, side="N", turn="straight", born=0.0))
                sim.cars.append(
                    Car(id=2, side="E", turn="straight", born=0.0, speed=0.5)
                )
                sim.generated = 2

        with patch.object(Simulation, "step", step_with_waiting_cars):
            for warmup, expected_delay in [(0, 4.0), (1, 2.0)]:
                with self.subTest(warmup=warmup):
                    # N — ожидающая машина, E — медленная машина в схеме
                    self.assertEqual(
                        {
                            s: run_once(None, 7, 2, warmup, 1.0, {})[
                                f"accumulated_delay_{s}_machine_sec"
                            ]
                            for s in "NESW"
                        },
                        {"N": expected_delay / 2, "E": expected_delay / 2, "S": 0, "W": 0},
                    )
                    result = run_once(
                        plan=None,
                        seed=7,
                        T=2,
                        W=warmup,
                        demand_scale=1.0,
                        options={},
                    )
                    self.assertAlmostEqual(
                        result["accumulated_delay_machine_sec"],
                        expected_delay,
                    )


class AcceleratedSearchChecks(unittest.TestCase):
    """T-44: поиск на синтетической поверхности J без запуска модели."""

    class Fake:
        def __init__(self, idx, target):
            self.idx = idx
            self.key = (0, (idx[0] - target[0]) ** 2 + (idx[1] - target[1]) ** 2)

    def setUp(self):
        from scripts import accelerated_search as search

        self.search = search
        self.calls = set()

        def ev(idx):
            self.calls.add(idx)
            return self.Fake(idx, (2, 6))

        self.ev = ev

    def test_coordinate_descent_finds_minimum_with_few_nodes(self):
        self.assertEqual(self.search.coordinate_descent(self.ev, (7, 1)), (2, 6))
        self.assertLess(len(self.calls), 90)

    def test_golden_section_finds_axis_minimum(self):
        self.assertEqual(self.search.golden_section(self.ev, 6, 0, 10), 2)
        self.assertEqual(self.search.golden_section(self.ev, 2, 1, 9), 6)

    def test_golden_coordinate_search_never_worse_than_start(self):
        final = self.search.golden_coordinate_search(self.ev, (7, 1))
        self.assertLessEqual(self.ev(final).key, self.ev((7, 1)).key)


class HoldoutChecks(unittest.TestCase):
    """T-45: выбор трёх планов по предрегистрации на синтетическом переборе."""

    def test_pick_top_plans_applies_tie_break_and_removes_chosen(self):
        from scripts import holdout

        far, near = grid_plans(cycles=[120], shares=[0.7])[0], grid_plans(cycles=[110], shares=[0.7])[0]
        rows = []
        for plan in grid_plans():
            level = 100 if plan == far else 101 if plan == near else 1000
            rows += [
                dict(plan_id=plan.plan_id, cycle=plan.cycle, ns_green=plan.ns_green,
                     ew_green=plan.ew_green, clearance=3, T=3600, W=300, demand_scale=0.95,
                     seed=seed, controller="fixed", phase_scheme="two_phase", physics="",
                     peak_enabled="", peak_approach="", unfinished_at_T=10,
                     accumulated_delay_machine_sec=level + (seed - 205),
                     **{f"queue_mean_{q}_quarter_{side}": int(q == "last")
                        for q in ("second", "last") for side in "NESW"})
                for seed in range(201, 211)
            ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "grid.csv"
            with path.open("w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
            top = holdout.pick_top_plans(path)
            for field, value in (("seed", 202), ("unfinished_at_T", ""),
                                 ("demand_scale", 0.9025), ("physics", "pet")):
                with self.subTest(field=field):
                    changed = dict(rows[0], **{field: value})
                    batch_runs.write_csv(path, rows[0], [changed, *rows[1:]])
                    with self.assertRaises(ValueError):
                        holdout.pick_top_plans(path)
        # ДИ far и near пересекаются: побеждает ближайший к базовому; далее — узел (40; 0,50).
        self.assertEqual(top[:2], [near, far])
        self.assertEqual((top[2].cycle, top[2].ns_green), (40, 17))


class PeakChecks(unittest.TestCase):
    def test_peak_changes_only_the_selected_arrival_stream(self):
        peak = {"peak_approach": "E", "peak_start": 100, "peak_end": 200, "peak_multiplier": 1.5}
        baseline = simulate(None, 301, 300, 30, demand_log=True)
        result = simulate(None, 301, 300, 30, options=peak, demand_log=True)

        def times(output, side):
            return [row["t_born"] for row in output.demand_log if row["entry_side"] == side]

        for side in "NSW":
            self.assertEqual(times(result, side), times(baseline, side))
        before = times(baseline, "E")
        during = times(result, "E")
        self.assertEqual([t for t in before if t < 100], [t for t in during if t < 100])
        self.assertGreater(sum(100 <= t < 200 for t in during), sum(100 <= t < 200 for t in before))
        self.assertIs(result.row["peak_enabled"], True)
        self.assertEqual(len(summarize([baseline.row, result.row])), 2)


class AdaptiveChecks(unittest.TestCase):
    def make_sim(self, phase_scheme="two_phase"):
        cfg = make_config(7, phase_scheme=phase_scheme, options={"controller": "adaptive"})
        cfg.G_MIN, cfg.G_MAX, cfg.CLEARANCE = 6, 10, 3
        cfg.DETECTOR_LENGTH = 40
        sim = Simulation(cfg)

        # Машины для каждого случая расставляем сами.
        sim.next_arrival = dict.fromkeys("NESW", float("inf"))
        return sim

    def assert_open(self, sim, expected):
        actual = {s for s in "NESW" if sim.green(s, 1, "straight")}
        self.assertEqual(actual, set(expected))

    def test_empty_direction_switches_after_minimum_and_clearance(self):
        sim = self.make_sim()

        # Шаг модели 0.05 с. До t=6 у NS сохраняется зелёный.
        for _ in range(119):
            sim.step()
            self.assert_open(sim, "NS")

        # С t=6 по t=8.95 включительно всем красный.
        for _ in range(60):
            sim.step()
            self.assert_open(sim, "")

        sim.step()  # t=9
        self.assert_open(sim, "EW")

    def test_detector_zone_at_minimum_green(self):
        # Сторона, стадия, расстояние до стоп-линии, открытые стороны.
        cases = [
            ("N", "approach", 0, "NS"),      # ровно на стоп-линии
            ("S", "approach", 40, "NS"),     # дальняя граница детектора
            ("N", "approach", 40.01, ""),    # за пределами детектора
            ("E", "approach", 0, ""),        # закрытое направление
            ("N", "crossing", 0, ""),        # уже на перекрёстке
            ("S", "exit", 0, ""),            # уже на выезде
        ]
        for side, stage, distance, expected in cases:
            with self.subTest(side=side, stage=stage, distance=distance):
                sim = self.make_sim()
                sim.cars = [
                    Car(1, side, "straight", 0, stage=stage, s=STOP - distance)
                ]
                sim.time = sim.config.G_MIN
                sim.update_adaptive_phase()
                self.assert_open(sim, expected)

    def test_green_ends_after_last_car_enters_intersection(self):
        sim = self.make_sim()
        for _ in range(119):
            sim.step()

        car = Car(1, "N", "straight", 0, chosen=True, s=STOP)
        sim.cars.append(car)

        sim.step()  # t=6: детектор видит машину, зелёный продлевается
        self.assert_open(sim, "NS")
        self.assertEqual(car.stage, "crossing")

        sim.step()  # машина покинула зону, следующей за ней нет
        self.assert_open(sim, "")

    def test_ew_green_ends_at_maximum_even_with_demand(self):
        sim = self.make_sim()
        for _ in range(180):
            sim.step()
        self.assert_open(sim, "EW")
        start = sim.time

        # Машина остаётся у линии. Проверяем решение контроллера
        # при разной длительности одной и той же фазы EW.
        sim.cars = [Car(1, "W", "straight", 0, s=STOP)]
        for elapsed, expected in [(6, "EW"), (9.95, "EW"), (10, "")]:
            with self.subTest(elapsed=elapsed):
                sim.time = start + elapsed
                sim.update_adaptive_phase()
                self.assert_open(sim, expected)

    def test_four_phase_adaptive_extends_green_and_cycles_all_sides(self):
        sim = self.make_sim("four_phase")

        def steps(n):
            for _ in range(n):
                sim.step(0.05)

        self.assert_open(sim, "N")

        # За один шаг до G_MIN ставим машину на стоп-линию севера.
        steps(119)
        sim.cars.append(Car(1, "N", "straight", 0, chosen=True, s=STOP))

        steps(1)  # t=6.00: детектор продлевает зелёный, машина въезжает
        self.assert_open(sim, "N")
        steps(1)  # t=6.05: зона освободилась, начинается общий красный
        self.assert_open(sim, "")

        for side in "ESW":
            with self.subTest(side=side):
                steps(60)   # 3 с общего красного
                self.assert_open(sim, side)
                steps(120)  # 6 с зелёного на пустом въезде
                self.assert_open(sim, "")

        steps(60)
        self.assert_open(sim, "N")  # цикл замкнулся

if __name__ == "__main__":
    unittest.main()
