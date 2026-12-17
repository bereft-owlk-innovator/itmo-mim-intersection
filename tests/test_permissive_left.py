import unittest

from batch_runs import DT, make_config, run_once
from simulation import STOP, Car, Simulation


def scene(physics, oncoming_s, oncoming_turn="straight"):
    """Левоповоротный у стоп-линии N и встречная машина с S при зелёном NS."""
    options = {"physics": physics} if physics else None
    sim = Simulation(make_config(7, options=options))
    sim.next_arrival = dict.fromkeys("NESW", 1e9)
    left = Car(1, "N", "left", 0.0, lane=0, chosen=True, s=STOP)
    oncoming = Car(
        2, "S", oncoming_turn, 0.0, lane=1 if oncoming_turn == "straight" else 2, chosen=True, s=oncoming_s,
    )
    sim.cars = [left, oncoming]
    return sim, left, oncoming


def entry_time(sim, left, limit=15.0):
    while sim.time < limit:
        sim.step(DT)
        if left.stage != "approach":
            return sim.time
    return None


class PermissiveLeftChecks(unittest.TestCase):
    def test_left_waits_for_oncoming_straight_then_enters(self):
        sim, left, oncoming = scene("permissive_left", STOP - 100)
        entered = entry_time(sim, left)
        self.assertGreater(entered, 1.0)
        # Вошёл, когда встречная уже миновала зону конфликта.
        self.assertEqual(oncoming.stage, "crossing")
        self.assertGreater(oncoming.s, 82.5 + 15)  # точка конфликта + радиус конфликта

    def test_without_flag_left_enters_immediately(self):
        sim, left, _ = scene(None, STOP - 100)
        self.assertLessEqual(entry_time(sim, left), 0.2)

    def test_far_oncoming_does_not_block(self):
        sim, left, _ = scene("permissive_left", 0.0)
        self.assertLessEqual(entry_time(sim, left), 0.2)

    def test_oncoming_turning_right_does_not_block(self):
        sim, left, _ = scene("permissive_left", STOP - 100, oncoming_turn="right")
        self.assertLessEqual(entry_time(sim, left), 0.2)

    def test_default_rows_do_not_change(self):
        base = run_once(None, 7, 200, 20, 0.95, None)
        flagged = run_once(None, 7, 200, 20, 0.95, {"physics": None})
        self.assertEqual(base, flagged)
        self.assertIsNone(base["physics"])

    def test_unknown_physics_is_an_error(self):
        with self.assertRaises(ValueError):
            make_config(7, options={"physics": "nope"})


if __name__ == "__main__":
    unittest.main()
