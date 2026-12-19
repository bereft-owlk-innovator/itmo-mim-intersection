"""B-2. Оценка стартовой потери на одной насыщенной прямой полосе.

Из корня проекта запустите python -m scripts.acceleration_webster
и повторите с --physics acceleration. Файлы holdout не используются.
"""

import argparse
import math

import scenario
from batch_runs import DT, make_config
from simulation import CHANGE, STOP, Car, Simulation


def discharge_times(physics=None):
    """Моменты въезда восьми машин из плотной очереди после включения зелёного."""
    cfg = make_config(scenario.SEED, options={"physics": physics})
    cfg.green = lambda side, lane, turn, t: side == "N"
    sim = Simulation(cfg)
    sim.next_arrival = dict.fromkeys(scenario.SIDES, math.inf)
    if STOP - 7 * cfg.MIN_GAP < CHANGE:
        raise ValueError("После точки выбора полосы не помещаются восемь машин")
    queue = [
        Car(i + 1, "N", "straight", 0.0, chosen=True, s=STOP - i * cfg.MIN_GAP)
        for i in range(8)
    ]
    sim.cars = queue.copy()
    sim.generated = len(queue)
    times = []
    for step in range(1, round(60 / DT) + 1):
        sim.step(DT)
        while queue[len(times)].stage != "approach":
            times.append(step * DT)
            if len(times) == len(queue):
                return times
    raise RuntimeError("За 60 с очередь не успела проехать стоп-линию")


def estimate(physics=None):
    times = discharge_times(physics)
    # Четыре последних интервала задают темп установившегося потока.
    h = (times[7] - times[3]) / 4
    startup = (times[3] - times[0]) - 3 * h
    lost = 2 * (scenario.CLEARANCE + startup)
    # В исходной схеме на каждый манёвр выделена полоса. Критическая
    # полоса фазы имеет наибольший спрос из двух встречных направлений.
    rates = [
        max(scenario.demand_scale * share / scenario.MEAN_ARRIVAL_SECONDS[side]
            for side in phase for share in scenario.TURN_SHARES.values())
        for phase in ("NS", "EW")
    ]
    y = sum(rates) * h
    cycle = (1.5 * lost + 5) / (1 - y) if y < 1 else None
    return times, h, startup, lost, y, cycle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--physics", choices=["acceleration"], default=None)
    args = parser.parse_args()
    times, h, startup, lost, y, cycle = estimate(args.physics)
    print("Режим", args.physics or "исходный")
    print("Проезд стоп-линии, с", " ".join(f"{t:.2f}" for t in times))
    print(f"h = {h:.2f} с, поток насыщения = {1/h:.3f} авт./с на полосу")
    print(f"Потеря на старте фазы = {startup:.2f} с, L = {lost:.2f} с, Y = {y:.4f}")
    print(f"C0 = {cycle:.2f} с" if cycle is not None else "При Y ≥ 1 формула неприменима")


if __name__ == "__main__":
    main()
