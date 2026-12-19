"""Регрессионные проверки B-2. Запуск из корня проекта через unittest."""

import csv
import io
import math
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import batch_runs
from batch_runs import DT, make_config, simulate
from scripts import holdout
from scripts.acceleration_webster import estimate
from simulation import Car, Simulation, STOP


def empty_road(physics="acceleration"):
    cfg = make_config(101, options={"physics": physics})
    cfg.SIGNAL_MODE = "off"
    sim = Simulation(cfg)
    sim.next_arrival = dict.fromkeys(cfg.SIDES, math.inf)
    return sim


class AccelerationChecks(unittest.TestCase):
    def test_monotonic_start_until_cap(self):
        sim = empty_road()
        cfg = sim.config
        car = Car(1, "N", "straight", 0)
        sim.pending["N"].append(car)
        self.assertEqual(car.speed, 0)
        n = math.ceil(cfg.SPEED / cfg.ACCELERATION / DT)
        for step in range(1, n + 5):
            previous = car.speed
            sim.step(DT)
            self.assertAlmostEqual(car.speed, min(step * DT * cfg.ACCELERATION, cfg.SPEED))
            if step <= n:
                self.assertGreater(car.speed, previous)
            self.assertLessEqual(car.speed, cfg.SPEED)
            if step == n:
                self.assertAlmostEqual(car.s, 63.0)
        self.assertEqual(car.speed, cfg.SPEED)

    def test_cap_inside_timestep(self):
        sim = empty_road()
        car = Car(1, "N", "straight", 0, speed=41.0)
        sim.cars = [car]
        sim.step(0.1)
        self.assertEqual(car.speed, 42)
        # Разгон до 42 занимает лишь 1/14 с из 0,1 с.
        self.assertAlmostEqual(car.s, 42 * 0.1 - 0.5 / 14)

    def test_red_then_green_no_stored_speed(self):
        sim = empty_road()
        sim.config.green = lambda *args: False
        car = Car(1, "N", "straight", 0, chosen=True, s=STOP - 1, speed=42)
        sim.cars = [car]
        for _ in range(20):
            sim.step()
            self.assertEqual((car.stage, car.s, car.speed), ("approach", STOP, 0))
        sim.config.green = lambda *args: True
        sim.step()
        self.assertEqual(car.stage, "crossing")
        self.assertAlmostEqual(car.speed, sim.config.ACCELERATION * DT)
        self.assertAlmostEqual(car.s, 0.5 * sim.config.ACCELERATION * DT**2)
        for _ in range(10):
            previous = car.speed
            sim.step()
            self.assertGreater(car.speed, previous)

    def test_stopped_leader_and_gap_across_stop_line(self):
        sim = empty_road()
        sim.config.green = lambda *args: False
        gap = sim.config.MIN_GAP
        lead = Car(1, "N", "straight", 0, chosen=True, s=STOP)
        follow = Car(2, "N", "straight", 0, chosen=True, s=STOP - gap)
        sim.cars = [follow, lead]
        for _ in range(10):
            sim.step()
            self.assertEqual(follow.speed, 0)
        sim.config.green = lambda *args: True
        for _ in range(75):
            sim.step()
            position = follow.s - STOP if follow.stage == "approach" else follow.s
            self.assertGreaterEqual(lead.s - position, gap - 1e-8)
        self.assertEqual(follow.stage, "crossing")
        self.assertEqual(follow.speed, sim.config.SPEED)

    def test_no_false_restart_at_change_crossing_or_exit(self):
        sim = empty_road()
        car = Car(1, "N", "straight", 0, lane_tiebreakers=(0.1, 0.2, 0.3))
        sim.cars = [car]
        stages = set()
        for step in range(1, 381):
            sim.step()
            stages.add(car.stage)
            self.assertAlmostEqual(car.speed, min(14 * DT * step, 42))
        self.assertEqual(stages, {"approach", "crossing", "exit"})

    def test_original_start_without_flag_or_with_other_physics(self):
        for mode in (None, "pet", "permissive_left"):
            with self.subTest(mode=mode):
                sim = empty_road(mode)
                car = Car(1, "S", "straight", 0)
                sim.cars = [car]
                sim.step()
                self.assertEqual(car.speed, sim.config.SPEED)
                self.assertEqual(car.s, sim.config.SPEED * DT)
        for parser in (batch_runs.build_parser(), holdout.build_parser()):
            self.assertIsNone(parser.parse_args([]).physics)
            self.assertEqual(parser.parse_args(["--physics", "acceleration"]).physics, "acceleration")

    def test_invalid_acceleration_only_rejected_when_enabled(self):
        for a in (0, -1, math.nan, math.inf):
            with self.subTest(a=a):
                cfg = make_config(101)
                cfg.ACCELERATION = a
                Simulation(cfg)
                cfg.PHYSICS = "acceleration"
                with self.assertRaisesRegex(ValueError, "ACCELERATION"):
                    Simulation(cfg)

    def test_common_input_and_mode_in_results(self):
        base = simulate(None, 101, 60, 10, demand_log=True)
        bonus = simulate(None, 101, 60, 10, options={"physics": "acceleration"}, demand_log=True)
        self.assertEqual(base.demand_log, bonus.demand_log)
        self.assertIsNone(base.row["physics"])
        self.assertEqual(bonus.row["physics"], "acceleration")
        self.assertNotEqual(base.row["accumulated_delay_machine_sec"],
                            bonus.row["accumulated_delay_machine_sec"])
        self.assertEqual(len(batch_runs.summarize([base.row, bonus.row])), 2)

    def test_saturated_queue_loses_time_only_at_start(self):
        _, _, loss_base, lost_base, _, _ = estimate()
        times, h, loss, lost, _, _ = estimate("acceleration")
        self.assertAlmostEqual(loss_base, 0)
        self.assertGreater(loss, 0)
        self.assertAlmostEqual(lost - lost_base, 2 * loss)
        for i in range(4, len(times)):
            self.assertAlmostEqual(times[i] - times[i - 1], h, delta=DT + 1e-9)

    def test_holdout_cli_without_grid(self):
        # Только короткая проверка записи файлов, вне holdout.
        with tempfile.TemporaryDirectory() as tmp, patch.object(holdout, "ROOT", Path(tmp)):
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                holdout.main(["--plans", "30,13.2,10.8,3", "30,14.4,9.6,3", "30,15.6,8.4,3",
                              "--physics", "acceleration", "--seconds", "30", "--warmup", "5",
                              "--seeds", "101-102", "--workers", "1"])
            folder = Path(tmp) / "results" / "recheck"
            with (folder / "runs_holdout-acceleration.csv").open(encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 8)
            self.assertEqual({r["physics"] for r in rows}, {"acceleration"})
            self.assertEqual({r["plan_id"] for r in rows},
                             {p.plan_id for p in (batch_runs.make_plan(), *batch_runs.grid_plans([30], [0.55, 0.60, 0.65]))})
            with (folder / "holdout_pairs_holdout-acceleration.csv").open(encoding="utf-8") as f:
                pairs = list(csv.DictReader(f))
            self.assertEqual(len(pairs), 18)
            self.assertTrue(all(r["n"] == "2" for r in pairs))


if __name__ == "__main__":
    unittest.main()
