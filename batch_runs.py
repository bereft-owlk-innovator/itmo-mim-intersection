"""Пакетные прогоны основной модели. Только стандартная библиотека Python.

Примеры:
    uv run python batch_runs.py --seconds 3600 --warmup 300 --seeds 101-110 --timeseries
    uv run python batch_runs.py --seconds 600 --seeds 7 17 27 --cycle 60 --ew-green 20 --clearance 4
    uv run python batch_runs.py --grid --seconds 3600 --warmup 300 --seeds 201-203 --workers 8

Из скриптов (запускать из корня репозитория: uv run python -m scripts.<имя>):
    from batch_runs import Plan, evaluate
    rows = evaluate(Plan(cycle=60, ns_green=24, ew_green=30, clearance=3), range(201, 211))

Важно: граф берётся из scenario.INITIAL_CONNECTIONS, а не из connections.json.
"""

import argparse
import csv
import math
import multiprocessing
import os
import re
import sys
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

import scenario
from simulation import SIDES, Simulation
from stats import confidence_interval, t_critical  # noqa: F401 (t_critical реэкспортируется)


DT = 0.05
STEPS_PER_SECOND = round(1 / DT)
MIN_HORIZON, MAX_HORIZON = (
    30,
    3600,
)  # границы горизонта для CLI; API принимает 1..MAX_HORIZON
MIN_GREEN = 6
DELAY_TAIL_SEC = 300  # P95 и задержки по въездам: машины, появившиеся на [W, T − 300]
RESULTS_DIR = Path("results")

# Сетка задания 4: CYCLE 30..120 с шагом 10, доля зелёного NS 0,30..0,70 с шагом 0,05
# от CYCLE - 2*CLEARANCE.
GRID_CYCLES = tuple(range(30, 121, 10))
GRID_SHARES = tuple(round(0.30 + 0.05 * i, 2) for i in range(9))

_META_KEYS = (
    "run_id",
    "plan_id",
    "seed",
    "T",
    "W",
    "demand_scale",
    "phase_scheme",
    "controller",
    "peak_enabled",
    "peak_approach",
    "peak_start",
    "peak_end",
    "peak_multiplier",
    "physics",
    "cycle",
    "clearance",
    "ns_green",
    "ew_green",
)
_METRIC_KEYS = (
    "generated",
    "completed",
    "remaining",
    "mean_queue_after_warmup",
    "max_queue_after_warmup",
    "final_queue",
    "delay_completed_sec",
    "flow_completed_per_hour",
    "conflicts",
    "conflicts_per_100_completed",
    "accumulated_delay_machine_sec",
    "mean_queue_N",
    "mean_queue_E",
    "mean_queue_S",
    "mean_queue_W",
    "max_queue_N",
    "max_queue_E",
    "max_queue_S",
    "max_queue_W",
    "mean_delay_N_sec",
    "mean_delay_E_sec",
    "mean_delay_S_sec",
    "mean_delay_W_sec",
    "accumulated_delay_N_machine_sec",
    "accumulated_delay_E_machine_sec",
    "accumulated_delay_S_machine_sec",
    "accumulated_delay_W_machine_sec",
    "delay_p95_sec",
    "queue_mean_last_quarter",
    "queue_mean_second_quarter",
    "queue_mean_last_quarter_N",
    "queue_mean_last_quarter_E",
    "queue_mean_last_quarter_S",
    "queue_mean_last_quarter_W",
    "queue_mean_second_quarter_N",
    "queue_mean_second_quarter_E",
    "queue_mean_second_quarter_S",
    "queue_mean_second_quarter_W",
    "objective_value",
    "webster_cycle_sec",
    "webster_lost_time_sec",
    "webster_flow_ratio",
    "conflicts_by_phase",
    "peak_max_queue",
    "peak_recovery_time_sec",
    "adaptive_green_extensions",
    "pet_conflicts",
)
_RUN_ONCE_RESULT_KEYS = _META_KEYS + _METRIC_KEYS

PEAK_KEYS = ("peak_approach", "peak_start", "peak_end", "peak_multiplier")

# Бонусные варианты физики (`--physics`); без флага действует исходная физика.
PHYSICS_VARIANTS = ("pet", "permissive_left", "acceleration")

#OPTION_KEYS = ("peak_start", "peak_approach", "peak_end", "peak_multiplier")

SUMMARY_GROUP_KEYS = (
    "plan_id",
    "phase_scheme",
    "controller",
    "physics",
    "demand_scale",
    "T",
    "W",
    *PEAK_KEYS,
)
# Агрегируются все числовые показатели; ненаписанные пока остаются пустыми.
SUMMARY_METRICS = tuple(
    k for k in _METRIC_KEYS if k not in ("objective_value", "conflicts_by_phase")
)
_STATS = ("mean", "std", "ci95_low", "ci95_high")
SUMMARY_COLUMNS = (
    *SUMMARY_GROUP_KEYS,
    "n",
    *(f"{m}_{s}" for m in SUMMARY_METRICS for s in _STATS),
    "paired_with_plan_id",
    "paired_n",
    "paired_difference_mean",
    "paired_difference_std",
    "paired_difference_ci95_low",
    "paired_difference_ci95_high",
    "objective_name",
    "objective_value",
    "notes",
)
TIMESERIES_COLUMNS = (
    "run_id",
    "plan_id",
    "seed",
    "t",
    "queue",
    *(f"queue_{s}" for s in SIDES),
)
DEMAND_LOG_COLUMNS = ("vehice_id", "t_born", "entry_side", "turn")


def _num(x):
    """42.0 -> 42, чтобы в CSV и plan_id не появлялись лишние «.0»."""
    x = float(x)
    return int(x) if x.is_integer() else x


# --------------------------------------------------------------------------- план


@dataclass(frozen=True)
class Plan:
    """План светофора: CYCLE = NS_GREEN + EW_GREEN + 2 * CLEARANCE."""

    cycle: float
    ns_green: float
    ew_green: float
    clearance: float

    def __post_init__(self):
        values = (self.cycle, self.ns_green, self.ew_green, self.clearance)
        if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in values):
            raise ValueError("Параметры плана должны быть конечными числами")
        if self.clearance < 0:
            raise ValueError("clearance не может быть отрицательным")
        if self.ns_green < MIN_GREEN or self.ew_green < MIN_GREEN:
            raise ValueError(
                f"Для обоих направлений требуется не менее {MIN_GREEN} с зелёного"
            )
        if not math.isclose(
            self.cycle, self.ns_green + self.ew_green + 2 * self.clearance, abs_tol=1e-6
        ):
            raise ValueError(
                f"cycle ({self.cycle:g}) != ns_green ({self.ns_green:g}) + "
                f"ew_green ({self.ew_green:g}) + 2*clearance ({self.clearance:g})"
            )

    @property
    def plan_id(self):
        return (
            f"cycle-{_num(self.cycle)!r}_ns-{_num(self.ns_green)!r}_"
            f"ew-{_num(self.ew_green)!r}_clearance-{_num(self.clearance)!r}"
        )


def make_plan(cycle=None, ns_green=None, ew_green=None, clearance=None):
    """Достраивает план: недостающее берётся из scenario.py или выводится из равенства цикла."""
    clearance = scenario.CLEARANCE if clearance is None else clearance
    if cycle is None and ns_green is not None and ew_green is not None:
        cycle = ns_green + ew_green + 2 * clearance
    if cycle is None:
        cycle = scenario.CYCLE
    if ns_green is None and ew_green is None:
        ns_green = scenario.NS_GREEN
    if ns_green is None:
        ns_green = cycle - 2 * clearance - ew_green
    if ew_green is None:
        ew_green = cycle - 2 * clearance - ns_green
    return Plan(*map(_num, (cycle, ns_green, ew_green, clearance)))


def as_plan(plan):
    """None -> базовый план scenario.py; Plan -> как есть; dict -> make_plan(**dict)."""
    if plan is None:
        return make_plan()
    if isinstance(plan, Plan):
        return plan
    if isinstance(plan, dict):
        return make_plan(**plan)
    raise ValueError(
        f"plan: ожидается None, Plan или dict, получено {type(plan).__name__}"
    )


def grid_plans(cycles=GRID_CYCLES, shares=GRID_SHARES, clearance=None):
    """Планы сетки З4: доля NS считается от CYCLE - 2*CLEARANCE."""
    clearance = scenario.CLEARANCE if clearance is None else clearance
    plans = []
    for cycle in cycles:
        usable = cycle - 2 * clearance
        for share in shares:
            ns = round(share * usable, 4)
            plans.append(make_plan(cycle, ns, round(usable - ns, 4), clearance))
    return plans


def scale_interval(t_start, duration, side, demand_scale=scenario.demand_scale, demand_peak_config=None):
    duration /= demand_scale
    if t_start is None or demand_peak_config is None or side != demand_peak_config["peak_approach"]: return duration

    peak_start = max(0, demand_peak_config["peak_start"] - t_start)
    peak_end = max(0, demand_peak_config["peak_end"] - t_start)
    peak_multiplier = demand_peak_config["peak_multiplier"]

    if duration <= peak_start: return duration
    duration -= peak_start
    if duration <= (peak_end - peak_start) * peak_multiplier: return peak_start + duration / peak_multiplier
    duration -= (peak_end - peak_start) * peak_multiplier

    return peak_end + duration

# ------------------------------------------------------------------- конфигурация

def _config_for(seed, plan, demand_scale, options=None, phase_scheme=None):
    # Отдельный объект конфигурации для каждого прогона; функции берутся из scenario.py.
    peak_keys = ("peak_start", "peak_approach", "peak_end", "peak_multiplier")
    if options:
        supplied = [options.get(key) is not None for key in peak_keys]
        if any(supplied):
            if not all(supplied):
                raise ValueError("Параметры peak_start, peak_approach, peak_end и peak_multiplier нужно задавать вместе")
            if options["peak_approach"] not in list(scenario.SIDES):
                raise ValueError("Недопустимое значение peak_approach")
            start, end, multiplier = (options[key] for key in
                                    ("peak_start", "peak_end", "peak_multiplier"))
            if not all(isinstance(value, (int, float)) and math.isfinite(value)
                    for value in (start, end, multiplier)):
                raise ValueError("Время и множитель пикового спроса должны быть конечными числами")
            if not 0 <= start < end:
                raise ValueError("Требуется 0 <= peak_start < peak_end")
            if not 0.5 <= multiplier <= 1.5:
                raise ValueError("peak_multiplier должен быть от 0.5 до 1.5")
            demand_peak_config = {k: options[k] for k in peak_keys}
        else: demand_peak_config = None
    else: demand_peak_config = None
    if not getattr(scenario, "COLLECT_STATS", False):
        raise ValueError("Для сравнения нужна COLLECT_STATS = True")
    if not getattr(scenario, "COUNT_CONFLICTS", False):
        raise ValueError("Для сравнения нужна COUNT_CONFLICTS = True")
    if not (0.1 <= demand_scale <= 1.5):
        raise ValueError("demand_scale должен быть от 0.1 до 1.5")
    config = SimpleNamespace(
        **{
            name: value
            for name, value in vars(scenario).items()
            if not name.startswith("__")
        }
    )
    if options is not None:
        controller = options.get("controller", "fixed")
        if controller not in ("fixed", "adaptive"):
            raise ValueError(f"Неизвестный контроллер: {controller}")
    else:
            controller = "fixed"
    config.CONTROLLER = controller
    physics = (options or {}).get("physics")
    if physics is not None and physics not in PHYSICS_VARIANTS:
        raise ValueError(
            f"Неизвестная физика {physics!r}; допустимо: {', '.join(PHYSICS_VARIANTS)}"
        )
    config.PHYSICS = physics
    config.SEED = seed
    config.RECORD_FINISHED = True  # нужен для задержек по въездам и P95
    config.CYCLE = plan.cycle
    config.NS_GREEN = plan.ns_green
    config.EW_GREEN = plan.ew_green
    config.CLEARANCE = plan.clearance
    config.DEMAND_LOG_LIMIT = (
        None  # по умолчанию журнал хранит только 900 последних записей
    )
    # Интервалы прибытия делит на demand_scale Simulation.interval.
    config.demand_scale = demand_scale
    options = options or {}
    unknown = options.keys() - set(PEAK_KEYS) - {"phase_scheme", "controller", "physics"}
    if unknown:
        raise ValueError(f"Неизвестные параметры прогона: {sorted(unknown)}")
    if any(options.get(key) is not None for key in PEAK_KEYS):
        approach, start, end, factor = (options.get(key) for key in PEAK_KEYS)
        if approach not in tuple(SIDES) or not all(
            isinstance(value, (int, float)) and math.isfinite(value)
            for value in (start, end, factor)
        ) or not (0 <= start < end and factor > 0):
            raise ValueError("Для пика задайте въезд, 0 <= начало < конец и положительный множитель")
        config.scale_arrival_interval = lambda side, t, interval: (
            _scale_peak_interval(t, interval, start, end, factor) if side == approach else interval
        )
    # demand_scale — множитель интенсивности, поэтому интервалы делятся на него.
    config.ARRIVALS = {
        side: (lambda rng, t=None, side=side, generate=generate: scale_interval(t, generate(rng), side, demand_scale, demand_peak_config))
        for side, generate in scenario.ARRIVALS.items()
    }
    # Исходная функция scenario.green читает параметры из файла. Для пакетных
    # запусков используем эквивалентный закон с параметрами текущего прогона.
    config.green = lambda side, lane, turn, t: scenario.signal_for(
        config, side, lane, turn, t
    )
    # З5: явно задаём схему фаз, если пользователь её выбрал.
    if phase_scheme is not None:
        allowed = getattr(scenario, "PHASE_SCHEMES", ("two_phase",))
        if phase_scheme not in allowed:
            raise ValueError(
                f"phase_scheme должен быть одним из {allowed}, получено {phase_scheme!r}"
            )
        config.PHASE_SCHEME = phase_scheme
    # З5: для четырехфазной схемы сразу проверяем расписание (длины фаз ≥ 6 с).
    if getattr(config, "PHASE_SCHEME", "two_phase") == "four_phase":
        scenario.four_phase_timings(config)
    return config


def make_config(
    seed, ns_green=None, cycle=None, demand_scale=scenario.demand_scale, ew_green=None,
    clearance=None, phase_scheme=None, options=None
):
    return _config_for(
        seed, make_plan(cycle, ns_green, ew_green, clearance),
        demand_scale, options, phase_scheme=phase_scheme,
    )


# ----------------------------------------------------------------- единичный прогон


class RunOutput(NamedTuple):
    row: dict
    timeseries: "list | None"
    demand_log: "list | None"


def _check_run_args(seed, T, W):
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed должен быть целым числом")
    if T != int(T) or W != int(W):
        raise ValueError("T и W задаются целым числом секунд")
    if not (1 <= T <= MAX_HORIZON) or not (0 <= W < T):
        raise ValueError(f"Требуется 1 <= T <= {MAX_HORIZON} и 0 <= W < T")


def _queues(sim):
    """Очередь по въездам: ожидающие вне схемы и машины со скоростью ниже 1 (как sim.metrics)."""
    queue = {side: len(sim.pending[side]) for side in SIDES}
    for car in sim.cars:
        if car.speed < 1:
            queue[car.side] += 1
    return queue


def _counters(sim):
    return SimpleNamespace(
        generated=sim.generated,
        completed=sim.completed,
        conflicts=sim.conflicts,
        delay=sim.total_delay,
        pet_conflicts=sim.pet.count if sim.pet is not None else None,
    )


def _round_or_none(x):
    return None if x is None else round(x, 6)


def percentile(values, q):
    """Перцентиль q (0..100) с линейной интерполяцией: x[⌊h⌋] + (h − ⌊h⌋)(x[⌊h⌋+1] − x[⌊h⌋]), h = (n − 1)q/100."""
    if not values:
        return None
    xs = sorted(values)
    h = (len(xs) - 1) * q / 100
    low = math.floor(h)
    high = min(low + 1, len(xs) - 1)
    return xs[low] + (h - low) * (xs[high] - xs[low])


def _selected_delays(sim, T, W):
    """(въезд, задержка) автомобилей, появившихся на [W, T − DELAY_TAIL_SEC].

    Задержка — как в модели: ожидание до въезда в схему плюс Σ dt·(1 − v/v_max).
    У завершивших берётся итоговая задержка, у находящихся в схеме — накопленная к T,
    у ещё не въехавших — T − t_появления.
    """
    born_to = T - DELAY_TAIL_SEC
    selected = [(side, delay) for side, born, delay in sim.finished if W <= born <= born_to]
    selected += [(c.side, c.delay) for c in sim.cars if W <= c.born <= born_to]
    selected += [
        (side, T - c.born)
        for side, cars in sim.pending.items()
        for c in cars
        if W <= c.born <= born_to
    ]
    return selected


def _quarter_means(series, T, k):
    """Средняя очередь по секундным отсчётам t из (T(k−1)/4, Tk/4]: суммарная и по въездам."""
    queues = [q for t, _, q in series if T * (k - 1) < 4 * t <= T * k]
    result = {"total": None, **dict.fromkeys(SIDES)}
    if queues:
        result["total"] = round(sum(sum(q.values()) for q in queues) / len(queues), 6)
        for side in SIDES:
            result[side] = round(sum(q[side] for q in queues) / len(queues), 6)
    return result


def simulate(
    plan,
    seed,
    T,
    W,
    demand_scale=scenario.demand_scale,
    options=None,
    *,
    timeseries=False,
    demand_log=False,
):
    """Один прогон; помимо строки результата может вернуть ряд очереди и журнал спроса.
    options: None или dict с 'phase_scheme' и/или PEAK_KEYS.
    """
    plan = as_plan(plan)
    options = options or {}

    unknown = set(options) - {"phase_scheme", "controller", "physics"} - set(PEAK_KEYS)
    if unknown:
        raise ValueError(
            f"Неизвестные options: {sorted(unknown)}; "
            f"допустимо 'phase_scheme', {PEAK_KEYS}, controller и physics"
        )

    '''
    if options:
        extra_keys = [k for k in options.keys() if k not in PEAK_KEYS]
        if extra_keys:
            raise ValueError(f"Параметры ({', '.join(extra_keys)}) options пока не поддерживаются: {sorted(options)}")
    '''
    if options is not None:
        controller = options.get("controller", "fixed")
        if controller not in ("fixed", "adaptive"):
            raise ValueError(f"Неизвестный контроллер: {controller}")
    else:
        controller = "fixed"

        
    _check_run_args(seed, T, W)
    T, W = int(T), int(W)
    config = _config_for(seed, plan, demand_scale, options, phase_scheme=options.get("phase_scheme"))
    sim = Simulation(config, config.INITIAL_CONNECTIONS)

    start = _counters(sim)  # состояние на t = 0, если W == 0
    initial_queue = _queues(sim)
    series = []  # секундные отсчёты (t, суммарная и по въездам)
    waiting_steps = dict.fromkeys(SIDES, 0)
    for step in range(1, T * STEPS_PER_SECOND + 1):
        sim.step(DT)
        sampled = step > W * STEPS_PER_SECOND or step % STEPS_PER_SECOND == 0
        queue = _queues(sim) if sampled else None
        if step > W * STEPS_PER_SECOND:
            for side in SIDES:
                waiting_steps[side] += queue[side]
        if step == W * STEPS_PER_SECOND:
            start = _counters(sim)  # всё, что накоплено до W, из показателей вычитается
        if step % STEPS_PER_SECOND == 0:
            series.append((step // STEPS_PER_SECOND, sum(queue.values()), queue))
    end = _counters(sim)

    observed = ([initial_queue] if W == 0 else []) + [q for t, _, q in series if t >= W]
    observed_totals = [sum(q.values()) for q in observed]
    delays = _selected_delays(sim, T, W)
    quarter_second = _quarter_means(series, T, 2)
    quarter_last = _quarter_means(series, T, 4)
    generated = end.generated - start.generated
    completed = end.completed - start.completed
    conflicts = end.conflicts - start.conflicts
    row = dict.fromkeys(_RUN_ONCE_RESULT_KEYS)
    row.update(
        run_id=f"{plan.plan_id}-{config.PHASE_SCHEME}-{config.CONTROLLER}-seed-{seed}",
        plan_id=plan.plan_id,
        seed=seed,
        T=T,
        W=W,
        demand_scale=demand_scale,
        controller=controller,
        phase_scheme=config.PHASE_SCHEME,
        cycle=plan.cycle,
        clearance=plan.clearance,
        ns_green=plan.ns_green,
        ew_green=plan.ew_green,
        generated=generated,
        completed=completed,
        remaining=generated - completed,
        mean_queue_after_warmup=round(sum(observed_totals) / len(observed), 6),
        max_queue_after_warmup=max(observed_totals),
        final_queue=series[-1][1],
        accumulated_delay_machine_sec=round(sum(waiting_steps.values()) * DT, 6),
        delay_p95_sec=_round_or_none(percentile([d for _, d in delays], 95)),
        queue_mean_second_quarter=quarter_second["total"],
        queue_mean_last_quarter=quarter_last["total"],
        delay_completed_sec=(
            round((end.delay - start.delay) / completed, 6) if completed else None
        ),
        flow_completed_per_hour=round(completed * 3600 / (T - W), 6),
        conflicts=conflicts,
        conflicts_per_100_completed=round(100 * conflicts / completed, 6)
        if completed
        else None,
    )
    if options:
        row.update(options)
        if all(options.get(key) is not None for key in PEAK_KEYS):
            row["peak_enabled"] = True
    for side in SIDES:
        side_queue = [q[side] for q in observed]
        side_delays = [d for s, d in delays if s == side]
        row[f"mean_queue_{side}"] = round(sum(side_queue) / len(side_queue), 6)
        row[f"max_queue_{side}"] = max(side_queue)
        row[f"mean_delay_{side}_sec"] = _round_or_none(
            sum(side_delays) / len(side_delays) if side_delays else None
        )
        row[f"accumulated_delay_{side}_machine_sec"] = round(waiting_steps[side] * DT, 6)
        row[f"queue_mean_second_quarter_{side}"] = quarter_second[side]
        row[f"queue_mean_last_quarter_{side}"] = quarter_last[side]
    rows = None
    if timeseries:
        rows = [
            {
                "run_id": row["run_id"],
                "plan_id": plan.plan_id,
                "seed": seed,
                "t": t,
                "queue": total,
                **{f"queue_{s}": q[s] for s in SIDES},
            }
            for t, total, q in series
        ]
    return RunOutput(row, rows, list(sim.demand_log) if demand_log else None)


def run_once(plan, seed, T, W, demand_scale, options) -> dict:
    """Один прогон одного плана с одним SEED; показатели считаются на [W, T]."""
    return simulate(plan, seed, T, W, demand_scale, options).row


# ------------------------------------------------------------------ серии прогонов


def _check_seeds(seeds):
    seeds = list(seeds)
    if not seeds:
        raise ValueError("Нужен хотя бы один SEED")
    if len(set(seeds)) != len(seeds):
        raise ValueError("SEED не должны повторяться")
    return seeds


def _run_task(task):
    index, args, kwargs = task
    return index, simulate(*args, **kwargs)


def run_batch(
    plans,
    seeds,
    T,
    W,
    demand_scale=scenario.demand_scale,
    options=None,
    *,
    workers=1,
    timeseries=False,
    demand_log=False,
    progress=None,
):
    """Все пары (план, SEED); результаты в порядке «план, затем SEED» при любом workers.

    workers=1 — в этом процессе, workers=None — по числу ядер. Журнал спроса не зависит
    от плана, поэтому возвращается только для первого плана каждого SEED.
    """
    plans = [as_plan(p) for p in plans]
    seeds = _check_seeds(seeds)
    tasks = [
        (
            i * len(seeds) + j,
            (plan, seed, T, W, demand_scale, options),
            {"timeseries": timeseries, "demand_log": demand_log and i == 0},
        )
        for i, plan in enumerate(plans)
        for j, seed in enumerate(seeds)
    ]
    if not tasks:
        raise ValueError("Нужен хотя бы один план")
    _check_run_args(seeds[0], T, W)  # ошибки параметров — до запуска процессов
    _config_for(seeds[0], plans[0], demand_scale, options, 
                phase_scheme=(options or {}).get("phase_scheme"))
    workers = (os.cpu_count() or 1) if workers is None else workers
    workers = max(1, min(workers, len(tasks)))

    outputs = [None] * len(tasks)
    if workers == 1:
        results = map(_run_task, tasks)
        pool = None
    else:
        pool = multiprocessing.Pool(workers)
        results = pool.imap_unordered(_run_task, tasks)
    try:
        for done, (index, output) in enumerate(results, 1):
            outputs[index] = output
            if progress:
                progress(done, len(tasks))
    finally:
        if pool:
            pool.terminate()
            pool.join()
    return outputs


def evaluate(plan, seeds, *, T=3600, W=300, demand_scale=scenario.demand_scale, options=None, workers=1):
    """Строки run_once для плана — по одной на SEED, в порядке seeds. Для скриптов З4–З6."""
    return [
        o.row
        for o in run_batch([plan], seeds, T, W, demand_scale, options, workers=workers)
    ]


def evaluate_grid(
    plans, seeds, *, T=3600, W=300, demand_scale=scenario.demand_scale, options=None, workers=None
):
    """Как evaluate для набора планов; плоский список строк, порядок «план, затем SEED»."""
    return [
        o.row
        for o in run_batch(plans, seeds, T, W, demand_scale, options, workers=workers)
    ]


# ------------------------------------------------------------------------- сводка


def mean_ci95(values):
    """(среднее, стд. отклонение, нижняя и верхняя границы ДИ); при n = 1 — без разброса."""
    ci = confidence_interval(values)
    return ci.mean, ci.std, ci.low, ci.high


def _format_seeds(seeds):
    seeds, parts, i = sorted(seeds), [], 0
    while i < len(seeds):
        j = i
        while j + 1 < len(seeds) and seeds[j + 1] == seeds[j] + 1:
            j += 1
        parts.append(str(seeds[i]) if i == j else f"{seeds[i]}-{seeds[j]}")
        i = j + 1
    return ",".join(parts)


def summarize(rows):
    """Одна строка на группу (план, схема, режим, спрос, T, W); ДИ — по Стьюденту, x̄ ± t·s/√n."""
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row[k] for k in SUMMARY_GROUP_KEYS)].append(row)
    result = []
    for key, members in groups.items():
        out = dict.fromkeys(SUMMARY_COLUMNS)
        out.update(zip(SUMMARY_GROUP_KEYS, key), n=len(members))
        for metric in SUMMARY_METRICS:
            values = [r[metric] for r in members]
            if all(isinstance(v, (int, float)) for v in values):
                out.update(
                    (f"{metric}_{s}", None if v is None else round(v, 6))
                    for s, v in zip(_STATS, mean_ci95(values))
                )
        first = members[0]
        out["notes"] = (
            f"seeds={_format_seeds([r['seed'] for r in members])}; "
            f"scheme={first.get('phase_scheme') or 'two_phase'}; "
            f"cycle={first['cycle']}; ns_green={first['ns_green']}; "
            f"ew_green={first['ew_green']}; clearance={first['clearance']}; "
            f"delay_sample=born in [W, T-{DELAY_TAIL_SEC}], unfinished at T"
        )
        result.append(out)
    return result


# --------------------------------------------------------------------------- CSV


def write_csv(path, columns, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(columns))
        writer.writeheader()
        writer.writerows(rows)


def write_demand_log(path, logs):
    """Блоки «Launch i» — по одному на каждый SEED серии, заголовок один."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(DEMAND_LOG_COLUMNS))
        writer.writeheader()
        for i, log in enumerate(logs, 1):
            f.write(f"Launch {i}\n")
            writer.writerows(log)


# --------------------------------------------------------------------------- CLI


def parse_seeds(text):
    """'7 17' / '201-210' / '1,5,9-12' -> список целых; диапазоны включительны."""
    seeds = []
    for part in text.split(","):
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part.strip())
        if not m:
            raise argparse.ArgumentTypeError(f"неверный SEED или диапазон: {part!r}")
        low, high = int(m[1]), int(m[2] if m[2] is not None else m[1])
        if high < low:
            raise argparse.ArgumentTypeError(f"диапазон {part!r} убывает")
        seeds.extend(range(low, high + 1))
    return seeds


def _seconds(text):
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"ожидается число, получено {text!r}"
        ) from None
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError("ожидается неотрицательное конечное число")
    return _num(value)


def build_parser():
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Показатели интервала наблюдения [W, T]: generated, completed, conflicts и задержка\n"
            "завершивших считаются с момента W (всё накопленное до W вычитается), потоки — на\n"
            "(T - W) секунд, очереди — по секундным отсчётам t = W..T. remaining = generated -\n"
            "completed на этом интервале.\n\n"
            "Файлы (в results/, суффикс серии --tag, по умолчанию дата-время):\n"
            "  runs_<tag>.csv        одна строка на прогон (контракт: CONTRACT.md)\n"
            "  summary_<tag>.csv     одна строка на план: n, среднее, std, 95% ДИ Стьюдента\n"
            "  timeseries_<tag>.csv  с --timeseries: очередь каждую секунду, 0 < t <= T\n"
            "  demand_log_<tag>.csv  журнал входного спроса, блок «Launch i» на каждый SEED\n\n"
            "SEED выбирайте из реестра в CONTRACT.md; 901-930 (holdout) до T-45 не использовать."
        ),
    )
    p.add_argument(
        "--controller",
        choices=("fixed", "adaptive"),
        default="fixed",
        help=f"тип управления светофором",
    )
    p.add_argument(
        "--seconds",
        type=int,
        default=240,
        help=f"горизонт T, модельные секунды, {MIN_HORIZON}..{MAX_HORIZON} (240)",
    )
    p.add_argument(
        "--warmup",
        type=int,
        default=60,
        help="прогрев W, с: 0 <= W < T; показатели считаются на [W, T] (60)",
    )
    p.add_argument(
        "--seeds",
        type=parse_seeds,
        nargs="+",
        default=[[7, 17, 27]],
        metavar="SEED",
        help="SEED через пробел или запятую, диапазоны включительны: 7 17 201-210 (7 17 27)",
    )
    p.add_argument(
        "--cycle",
        type=_seconds,
        default=None,
        help="общий цикл, с, 24..180 (scenario.py: CYCLE)",
    )
    p.add_argument(
        "--ns-green",
        type=_seconds,
        default=None,
        help="зелёный север-юг, с (scenario.py: NS_GREEN)",
    )
    p.add_argument(
        "--ew-green",
        type=_seconds,
        default=None,
        help="зелёный восток-запад, с; недостающее из cycle, ns-green и clearance "
        "выводится по cycle = ns + ew + 2*clearance (scenario.py)",
    )
    p.add_argument(
        "--clearance",
        type=_seconds,
        default=None,
        help="интервал «всем красный» после каждой фазы, с (scenario.py: CLEARANCE)",
    )
    p.add_argument(
        "--demand-scale",
        type=float,
        default=scenario.demand_scale,
        help="множитель интенсивности всех входящих потоков, 0.1..1.5 "
        "(scenario.py: demand_scale)",
    )
    p.add_argument(
        "--grid",
        action="store_true",
        help="сетка З4: CYCLE 30..120 шаг 10 × доля NS 0.30..0.70 шаг 0.05 от "
        "CYCLE - 2*clearance (90 планов); несовместимо с --cycle/--ns-green/--ew-green",
    )
    p.add_argument(
        "--phase-scheme",
        choices=list(getattr(scenario, "PHASE_SCHEMES", ("two_phase",))),
        default=None,
        help="схема фаз (З5): two_phase (базовая) или four_phase; "
        "по умолчанию — scenario.PHASE_SCHEME",
    )
    p.add_argument(
        "--workers",
        type=int,
        default=None,
        help="число процессов multiprocessing; 1 — без параллельности "
        "(по умолчанию число ядер, но не больше числа прогонов)",
    )
    p.add_argument(
        "--timeseries",
        nargs="?",
        const=True,
        default=None,
        type=Path,
        metavar="PATH",
        help="сохранить ряд очереди по секундам (по умолчанию results/timeseries_<tag>.csv)",
    )
    p.add_argument(
        "--tag",
        default=None,
        help="суффикс имён файлов серии (по умолчанию дата-время)",
    )
    p.add_argument(
        "--out",
        type=Path,
        default=None,
        metavar="PATH",
        help="файл подробных результатов (results/runs_<tag>.csv)",
    )
    p.add_argument(
        "--summary",
        type=Path,
        default=None,
        metavar="PATH",
        help="файл сводки (results/summary_<tag>.csv)",
    )
    p.add_argument(
        "--demand-log",
        type=Path,
        default=None,
        metavar="PATH",
        help="журнал входного спроса (results/demand_log_<tag>.csv)",
    )
    p.add_argument(
        "--no-demand-log", action="store_true", help="не писать журнал входного спроса"
    )
    p.add_argument("--peak-start", type=int, help="Время начала пиковового спроса")
    p.add_argument("--peak-approach", choices=list(scenario.SIDES), help="Сторона с которой происходит пиковый спрос")
    p.add_argument("--peak-end", type=int, help="Время начала пиковового спроса")
    p.add_argument("--peak-factor", "--peak-multiplier", dest="peak_multiplier", type=float,
                   help="Множитель интенсивности при пиковом спроса (0.5–1.5)")
    p.add_argument(
        "--physics", choices=PHYSICS_VARIANTS, default=None,
        help="бонусная физика: pet — счётчик PET (B-3); permissive_left — левый поворот "
             "уступает встречному прямому потоку (B-1), "
             "acceleration — ограниченный разгон (B-2). По умолчанию исходная физика",
    )
    return p


def _progress(done, total):
    if done == total or done % max(1, total // 20) == 0:
        print(f"  выполнено {done}/{total}", file=sys.stderr, flush=True)


def _print_report(rows, summary):
    if len(rows) <= 30:
        print(
            "plan_id | scheme | seed | generated | completed | avg queue | delay, s | conflicts | conflicts/100"
        )
        for r in rows:
            delay = (
                "-"
                if r["delay_completed_sec"] is None
                else f"{r['delay_completed_sec']:.2f}"
            )
            c100 = (
                "-"
                if r["conflicts_per_100_completed"] is None
                else f"{r['conflicts_per_100_completed']:.2f}"
            )
            scheme = r.get("phase_scheme") or "-"
            print(
                f"{r['plan_id']} | {scheme:10s} | {r['seed']:4d} | {r['generated']:9d} | "
                f"{r['completed']:9d} | {r['mean_queue_after_warmup']:9.2f} | {delay:>8} | "
                f"{r['conflicts']:9d} | {c100:>13}"
            )
    print("plan_id | scheme | n | avg queue, mean ± 95% CI | delay, s, mean ± 95% CI")
    for s in summary:

        def cell(metric):
            mean, low, high = (
                s[f"{metric}_{k}"] for k in ("mean", "ci95_low", "ci95_high")
            )
            if mean is None:
                return "-"
            return (
                f"{mean:.2f}" if low is None else f"{mean:.2f} ± {(high - low) / 2:.2f}"
            )

        scheme = s.get("phase_scheme") or "-"
        print(
            f"{s['plan_id']} | {scheme:10s} | {s['n']} | {cell('mean_queue_after_warmup')} | "
            f"{cell('delay_completed_sec')}"
        )


def main(argv=None):
    p = build_parser()
    a = p.parse_args(argv)
    seeds = [s for group in a.seeds for s in group]
    if not (MIN_HORIZON <= a.seconds <= MAX_HORIZON) or not (0 <= a.warmup < a.seconds):
        p.error(
            f"Требуется {MIN_HORIZON} <= seconds <= {MAX_HORIZON} и 0 <= warmup < seconds"
        )
    if a.cycle is not None and not (24 <= a.cycle <= 180):
        p.error("Требуется 24 <= cycle <= 180")
    if not (0.1 <= a.demand_scale <= 1.5):
        p.error("Требуется 0.1 <= demand-scale <= 1.5")
    if a.peak_multiplier is not None and not (0.5 <= a.peak_multiplier <= 1.5):
        p.error("Требуется 0.5 <= peak-multiplier <= 1.5")
    if a.workers is not None and a.workers < 1:
        p.error("Требуется workers >= 1")
    if a.tag is not None and not re.fullmatch(r"[\w.-]+", a.tag):
        p.error("tag может содержать только буквы, цифры, '_', '.', '-'")
    if a.grid and (a.cycle, a.ns_green, a.ew_green) != (None, None, None):
        p.error("--grid несовместим с --cycle, --ns-green и --ew-green")

    options = {"controller": a.controller}
    if a.phase_scheme:
        options["phase_scheme"] = a.phase_scheme

    peak_opts = {key: getattr(a, key) for key in PEAK_KEYS if getattr(a, key) is not None}
    options.update(peak_opts)
    if a.physics is not None:
        options["physics"] = a.physics

    if not options:
        options = None

    try:
        plans = (
            grid_plans(clearance=a.clearance)
            if a.grid
            else [make_plan(a.cycle, a.ns_green, a.ew_green, a.clearance)]
        )
        _check_seeds(seeds)

        # З5: для сетки в четырёхфазном режиме отбрасываем планы со слишком
        # короткой фазой (< 6 с); если не осталось ни одного — сообщаем об ошибке.
        scheme = a.phase_scheme or getattr(scenario, "PHASE_SCHEME", "two_phase")
        if a.grid and scheme == "four_phase":
            kept = []
            for plan in plans:
                try:
                    _config_for(seeds[0], plan, a.demand_scale,
                                phase_scheme=a.phase_scheme)
                except ValueError:
                    continue
                kept.append(plan)
            if not kept:
                raise ValueError(
                    "Все планы сетки несовместимы с four_phase: "
                    "увеличьте CYCLE или уменьшите CLEARANCE"
                )
            plans = kept

        started = time.perf_counter()
        outputs = run_batch(
            plans,
            seeds,
            a.seconds,
            a.warmup,
            a.demand_scale,
            options=options,
            # {k: getattr(a, k) for k in PEAK_KEYS},
            workers=a.workers,
            timeseries=a.timeseries is not None,
            demand_log=not a.no_demand_log,
            progress=_progress,
        )
    except ValueError as exc:
        p.error(str(exc))
    elapsed = time.perf_counter() - started

    tag = a.tag or datetime.now().strftime("%Y%m%d-%H%M%S")
    rows = [o.row for o in outputs]
    summary = summarize(rows)
    paths = [
        (
            a.out or RESULTS_DIR / f"runs_{tag}.csv",
            _RUN_ONCE_RESULT_KEYS,
            rows,
            "Сохранено",
        ),
        (
            a.summary or RESULTS_DIR / f"summary_{tag}.csv",
            SUMMARY_COLUMNS,
            summary,
            "Сводка",
        ),
    ]
    if a.timeseries is not None:
        path = (
            RESULTS_DIR / f"timeseries_{tag}.csv"
            if a.timeseries is True
            else a.timeseries
        )
        paths.append(
            (
                path,
                TIMESERIES_COLUMNS,
                [r for o in outputs for r in o.timeseries],
                "Ряд очереди",
            )
        )
    for path, columns, data, label in paths:
        write_csv(path, columns, data)
        print(f"{label}: {path}")
    if not a.no_demand_log:
        path = a.demand_log or RESULTS_DIR / f"demand_log_{tag}.csv"
        write_demand_log(
            path, [o.demand_log for o in outputs if o.demand_log is not None]
        )
        print(f"Журнал входного спроса: {path}")

    _print_report(rows, summary)
    print(f"Прогонов: {len(rows)}, время: {elapsed:.1f} с")
    print(
        "Предупреждение: delay усредняется только по автомобилям, завершившим поездку на [W, T]."
    )


if __name__ == "__main__":
    main()

