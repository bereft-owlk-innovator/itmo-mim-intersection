"""Проверки T-63: фазы, детектор, движение машин и сигналы для UI."""

import unittest
from unittest.mock import patch

import app
import batch_runs
from simulation import Car, SIDES, STOP, Simulation


def adaptive_sim():
    cfg = batch_runs.make_config(7)
    cfg.CONTROLLER = "adaptive"
    cfg.G_MIN = 6
    cfg.G_MAX = 30
    cfg.CLEARANCE = 3
    cfg.DETECTOR_LENGTH = 40

    sim = Simulation(cfg)

    # В каждом тесте сами расставляем нужные машины.
    sim.next_arrival = dict.fromkeys(SIDES, float("inf"))
    return sim


def open_sides(sim):
    """Стороны, с которых сейчас разрешён проезд прямо."""
    return {side for side in SIDES if sim.green(side, 1, "straight")}


class AdaptiveChecks(unittest.TestCase):
    def test_empty_cycle_at_normal_step_size(self):
        sim = adaptive_sim()

        # При dt=0.05 границы фаз приходятся на шаги 120, 180, 300, 360.
        for tick in range(361):
            with self.subTest(tick=tick):
                if tick < 120 or tick >= 360:
                    expected = {"N", "S"}
                elif 180 <= tick < 300:
                    expected = {"E", "W"}
                else:
                    expected = set()

                self.assertEqual(open_sides(sim), expected)

            sim.step(0.05)

    def test_detector_filters_and_inclusive_distance(self):
        # Сторона, стадия, расстояние до стоп-линии, ожидаемое обнаружение.
        cases = [
            ("N", "approach", 0, True),
            ("S", "approach", 40, True),
            ("N", "approach", 40.01, False),
            ("S", "approach", -0.01, False),
            ("E", "approach", 0, False),
            ("N", "crossing", 0, False),
            ("S", "exit", 0, False),
        ]

        for side, stage, distance, detected in cases:
            with self.subTest(side=side, stage=stage, distance=distance):
                sim = adaptive_sim()
                sim.cars = [Car(1, side, "straight", 0, s=STOP - distance, stage=stage)]
                sim.time = sim.config.G_MIN

                sim.update_adaptive_phase()

                self.assertEqual(open_sides(sim), {"N", "S"} if detected else set())

    def test_ew_demand_ends_at_maximum(self):
        sim = adaptive_sim()
        sim.step(6)  # NS закончилась, всем красный
        sim.step(3)  # в момент t=9 началась EW
        sim.cars = [Car(1, "W", "straight", 0, s=STOP)]

        sim.time = 9 + 29.95
        sim.update_adaptive_phase()
        self.assertEqual(open_sides(sim), {"E", "W"})

        # Машина всё ещё у линии, но G_MAX достигнут.
        sim.time = 9 + 30
        sim.update_adaptive_phase()
        self.assertEqual(open_sides(sim), set())

        sim.time += 3
        sim.update_adaptive_phase()
        self.assertEqual(open_sides(sim), {"N", "S"})

    def test_green_ends_when_last_detected_car_leaves(self):
        sim = adaptive_sim()
        sim.cars = [Car(1, "S", "straight", 0, s=STOP)]
        sim.time = 8

        sim.update_adaptive_phase()
        self.assertEqual(open_sides(sim), {"N", "S"})

        sim.cars.clear()
        sim.time += 0.05
        sim.update_adaptive_phase()
        self.assertEqual(open_sides(sim), set())

    def test_car_at_stop_line_enters_only_on_its_green(self):
        sim = adaptive_sim()
        car = Car(1, "E", "straight", 0, chosen=True, s=STOP)
        sim.cars.append(car)

        # Первые 6 секунд зелёный у NS, следующие 3 — всем красный.
        for _ in range(179):
            sim.step()
            self.assertEqual(car.stage, "approach")
            self.assertEqual(car.s, STOP)

        # На 180-м шаге открывается EW и машина въезжает на перекрёсток.
        sim.step()
        self.assertEqual(open_sides(sim), {"E", "W"})
        self.assertEqual(car.stage, "crossing")

    def test_zero_clearance_switches_directly(self):
        sim = adaptive_sim()
        sim.config.CLEARANCE = 0

        sim.step(6)
        self.assertEqual(open_sides(sim), {"E", "W"})

        sim.step(6)
        self.assertEqual(open_sides(sim), {"N", "S"})

    def test_update_once_per_adaptive_step_and_never_on_read(self):
        for controller, expected in [("adaptive", 1), ("fixed", 0)]:
            with self.subTest(controller=controller):
                sim = adaptive_sim()
                sim.config.CONTROLLER = controller

                with patch.object(
                    sim,
                    "update_adaptive_phase",
                    wraps=sim.update_adaptive_phase,
                ) as update:
                    sim.step()
                    sim.signals()
                    sim.snapshot()
                    self.assertEqual(update.call_count, expected)

    def test_ui_and_batch_agree_through_phase_changes(self):
        cfg = app.load_scenario()
        cfg.CONTROLLER = "adaptive"

        with patch.object(app, "load_scenario", return_value=cfg):
            gui = app.App().sim

        batch_cfg = batch_runs._config_for(
            cfg.SEED, batch_runs.make_plan(), 1, options={"controller": "adaptive"}
        )
        batch = Simulation(batch_cfg)

        seen = set()
        for tick in range(800):
            self.assertEqual(gui.signals(), batch.signals(), tick)
            seen.add(frozenset(open_sides(gui)))
            gui.step()
            batch.step()

        # За время сравнения обе зелёные фазы и общий красный
        # действительно успели появиться.
        self.assertEqual(seen, {frozenset("NS"), frozenset("EW"), frozenset()})
