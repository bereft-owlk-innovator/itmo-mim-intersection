"""T-44: ускоренный поиск плана (координатный спуск, золотое сечение) и сравнение с перебором.

Постановка — report/task4_preregistration.md: J = среднее по SEED `accumulated_delay_machine_sec`,
минимальный зелёный 6 с, правило выбора с ДИ и разрешением ничьих. Поиск идёт по узлам
сетки 10 × 9 (CYCLE × доля NS), SEED 201–210 те же, что у перебора, T = 3600, W = 300,
`--demand-scale 0.95`. Число прогонов — число уникальных пар «план, SEED», запрошенных поиском.

Запуск из корня репозитория:
    uv run python -m scripts.accelerated_search [--workers N] [--grid-runs results/recheck/grid.csv]

Если файла перебора нет, перебор (900 прогонов) считается здесь же и сохраняется в этот файл.
Результат: таблица в Markdown на stdout и results/recheck/search_t44.csv.
"""

import argparse
import csv
import math
from pathlib import Path

import scenario
from batch_runs import (
    MIN_GREEN,
    GRID_CYCLES,
    GRID_SHARES,
    _RUN_ONCE_RESULT_KEYS,
    evaluate_grid,
    grid_plans,
    write_csv,
)
from stats import confidence_interval

SEEDS = tuple(range(201, 211))
T, W, DEMAND_SCALE = 3600, 300, scenario.demand_scale
START = (1, 4)  # CYCLE = 40, доля NS = 0,50 — ближайший к базовому плану узел сетки
BASE_CYCLE, BASE_SHARE = 42, 0.50
SIDES = ("N", "E", "S", "W")
ROOT = Path(__file__).resolve().parent.parent
GRID_RUNS = ROOT / "results" / "recheck" / "grid.csv"
OUT = GRID_RUNS.parent / "search_t44.csv"
CSV_COLUMNS = (
    "method", "cycle", "ns_green", "ew_green", "share", "J_mean", "J_ci95_low",
    "J_ci95_high", "feasible", "max_queue_gap", "runs", "nodes", "grid_rank", "in_T_b",
)


class Node:
    """Результат плана на всех SEED: J, ДИ J и допустимость по предрегистрации."""

    def __init__(self, idx, plan, rows):
        self.idx, self.plan = idx, plan
        self.cycle, self.share = GRID_CYCLES[idx[0]], GRID_SHARES[idx[1]]
        self.ci = confidence_interval([float(r["accumulated_delay_machine_sec"]) for r in rows])
        self.J = self.ci.mean
        gaps = [
            _mean(float(r[f"queue_mean_last_quarter_{s}"]) for r in rows)
            - _mean(float(r[f"queue_mean_second_quarter_{s}"]) for r in rows)
            for s in SIDES
        ]
        self.max_queue_gap = max(gaps)  # v(plan) из раздела 6
        self.feasible = min(plan.ns_green, plan.ew_green) >= MIN_GREEN

    @property
    def key(self):
        """Отклонение 1. Сравниваем узлы по J."""
        return self.J

    @property
    def distance(self):
        return math.hypot((self.cycle - BASE_CYCLE) / 10, (self.share - BASE_SHARE) / 0.05)


def _mean(values):
    values = list(values)
    return math.fsum(values) / len(values)


def _node_plan(idx):
    return grid_plans(cycles=[GRID_CYCLES[idx[0]]], shares=[GRID_SHARES[idx[1]]])[0]


class Evaluator:
    """Прогоняет узлы по требованию; считает уникальные пары «план, SEED»."""

    def __init__(self, workers=None, cache=None):
        self.cache = cache
        self.workers = workers
        self.nodes = {}

    def __call__(self, idx):
        if idx not in self.nodes and self.cache is not None:
            self.nodes[idx] = self.cache[idx]
        if idx not in self.nodes:
            plan = _node_plan(idx)
            rows = evaluate_grid(
                [plan], SEEDS, T=T, W=W, demand_scale=DEMAND_SCALE, workers=self.workers
            )
            self.nodes[idx] = Node(idx, plan, rows)
        return self.nodes[idx]

    @property
    def runs(self):
        return len(self.nodes) * len(SEEDS)


def _inside(idx):
    return 0 <= idx[0] < len(GRID_CYCLES) and 0 <= idx[1] < len(GRID_SHARES)


def coordinate_descent(ev, start=START):
    """Раздел 6 предрегистрации: поочерёдно по осям, шаг к соседнему узлу при строго лучшем J."""
    cur = start
    while True:
        moved = False
        for axis in (0, 1):
            neighbours = []
            for step in (-1, 1):
                idx = list(cur)
                idx[axis] += step
                if _inside(tuple(idx)):
                    neighbours.append(tuple(idx))
            best = min((ev(i) for i in neighbours), key=lambda n: n.key)
            if best.key < ev(cur).key:
                cur, moved = best.idx, True
        if not moved:
            return cur


def golden_section(ev, fixed, axis, size):
    """Дискретное золотое сечение по оси `axis` при фиксированной другой координате."""
    phi = (math.sqrt(5) - 1) / 2
    node = lambda i: ev((i, fixed) if axis == 0 else (fixed, i))  # noqa: E731
    a, b = 0, size - 1
    while b - a > 3:
        c = round(b - phi * (b - a))
        d = round(a + phi * (b - a))
        if c == d:
            d = c + 1
        kc, kd = node(c).key, node(d).key
        if kc < kd:
            b = d - 1
        elif kc > kd:
            a = c + 1
        else:
            a, b = c, d
    return min((node(i) for i in range(a, b + 1)), key=lambda n: n.key).idx[axis]


def golden_coordinate_search(ev, start=START, max_rounds=6):
    """Координатный спуск, в котором одномерный поиск по каждой оси — золотое сечение."""
    cur = start
    for _ in range(max_rounds):
        before = cur
        cur = (golden_section(ev, cur[1], 0, len(GRID_CYCLES)), cur[1])
        cur = (cur[0], golden_section(ev, cur[0], 1, len(GRID_SHARES)))
        if ev(cur).key > ev(before).key:  # не ухудшаем найденное
            cur = before
        if cur == before:
            break
    return cur


def select(nodes):
    """Раздел 6: лучший по J, множество T(b) неотличимых по ДИ, ничьи по расстоянию до базового."""
    nodes = list(nodes)
    feasible = [n for n in nodes if n.feasible]
    if not feasible:
        return min(nodes, key=lambda n: n.key), set()
    best = min(feasible, key=lambda n: n.J)
    tie = {
        n.idx
        for n in feasible
        if n.ci.low <= best.ci.high and best.ci.low <= n.ci.high
    }
    chosen = min(
        (n for n in feasible if n.idx in tie),
        key=lambda n: (n.distance, n.cycle, n.J, n.plan.ns_green),
    )
    return chosen, tie


def read_grid(path):
    """Не смешиваем старые выгрузки с двойным масштабированием и новую серию."""
    plans = {plan.plan_id: plan for plan in grid_plans()}
    seen = set()
    with path.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        plan = plans.get(row["plan_id"])
        key = row["plan_id"], int(row["seed"])
        if (plan is None or key in seen or key[1] not in SEEDS
                or not row.get("unfinished_at_T")
                or (int(row["T"]), int(row["W"]), float(row["demand_scale"])) != (T, W, DEMAND_SCALE)
                or row["phase_scheme"] != "two_phase" or row["controller"] != "fixed"
                or row["physics"] or row["peak_enabled"] or row["peak_approach"]
                or tuple(float(row[k]) for k in ("cycle", "ns_green", "ew_green", "clearance"))
                != (plan.cycle, plan.ns_green, plan.ew_green, plan.clearance)
                or not math.isfinite(float(row["accumulated_delay_machine_sec"]))):
            raise ValueError(f"{path}: неверная конфигурация или повтор {key}. Пересчитайте сетку.")
        seen.add(key)
    if len(seen) != len(plans) * len(SEEDS):
        raise ValueError(f"{path}: неполная сетка, нужны 90 планов на SEED 201–210")
    return rows


def load_grid(path):
    by_plan = {}
    for r in read_grid(path):
        by_plan.setdefault(r["plan_id"], []).append(r)
    nodes = {}
    for i, cycle in enumerate(GRID_CYCLES):
        for j, _ in enumerate(GRID_SHARES):
            plan = _node_plan((i, j))
            nodes[(i, j)] = Node((i, j), plan, by_plan[plan.plan_id])
    return nodes


def top_plans(nodes, count=3):
    remaining = dict(nodes)
    chosen = []
    for _ in range(count):
        node, _ = select(remaining.values())
        chosen.append(node.plan)
        del remaining[node.idx]
    return chosen


def _f(x, digits=2):
    return f"{x:.{digits}f}".replace(".", ",")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--workers", type=int, default=None)
    parser.add_argument("--grid-runs", type=Path, default=GRID_RUNS)
    parser.add_argument("--reuse-grid", action="store_true",
                        help="читать только запрошенные поиском узлы из готовой сетки")
    args = parser.parse_args(argv)

    if not args.grid_runs.exists():
        rows = evaluate_grid(grid_plans(), SEEDS, T=T, W=W, demand_scale=DEMAND_SCALE,
                             workers=args.workers)
        write_csv(args.grid_runs, _RUN_ONCE_RESULT_KEYS, rows)
    grid = load_grid(args.grid_runs)
    ranking = sorted((n for n in grid.values() if n.feasible), key=lambda n: n.J)
    rank = {n.idx: k for k, n in enumerate(ranking, 1)}
    grid_choice, grid_tie = select(grid.values())

    methods = []
    for name, search in (
        ("Координатный спуск (шаг по узлам)", coordinate_descent),
        ("Золотое сечение по CYCLE и доле", golden_coordinate_search),
    ):
        ev = Evaluator(args.workers, grid if args.reuse_grid else None)
        final = search(ev)
        chosen, _ = select(ev.nodes.values())
        # Живые прогоны обязаны совпасть с перебором (детерминизм SEED).
        for idx, node in ev.nodes.items():
            if not math.isclose(node.J, grid[idx].J, rel_tol=1e-9):
                raise SystemExit(f"Расхождение с перебором в узле {idx}")
        methods.append((name, ev, final, chosen))

    lines = [
        "| Метод | План (CYCLE / NS / EW) | Доля NS | J, маш·с (95% ДИ) | Допустим | Прогонов | Узлов | Ранг в переборе | В T(b) |",
        "| --- | --- | ---: | --- | :---: | ---: | ---: | ---: | :---: |",
    ]
    csv_rows = []

    def add(name, node, runs, nodes, in_tie):
        p = node.plan
        lines.append(
            f"| {name} | {p.cycle:g} / {p.ns_green:g} / {p.ew_green:g} | {_f(node.share)} | "
            f"{_f(node.J, 0)} [{_f(node.ci.low, 0)}; {_f(node.ci.high, 0)}] | "
            f"{'да' if node.feasible else 'нет'} | {runs} | {nodes} | "
            f"{rank.get(node.idx, '—')} | {'да' if in_tie else 'нет'} |"
        )
        csv_rows.append(
            dict(
                zip(
                    CSV_COLUMNS,
                    (
                        name, p.cycle, p.ns_green, p.ew_green, node.share,
                        round(node.J, 3), round(node.ci.low, 3), round(node.ci.high, 3),
                        node.feasible, round(node.max_queue_gap, 4), runs, nodes,
                        rank.get(node.idx, ""), node.idx in grid_tie,
                    ),
                )
            )
        )

    add("Перебор (сетка 10 × 9)", grid_choice, len(grid) * len(SEEDS), len(grid), True)
    for name, ev, final, chosen in methods:
        add(name, chosen, ev.runs, len(ev.nodes), chosen.idx in grid_tie)

    print(f"SEED {SEEDS[0]}–{SEEDS[-1]}, T = {T}, W = {W}, demand-scale = {DEMAND_SCALE}\n")
    print("\n".join(lines))

    best = ranking[0]
    print(
        f"\nЛучший по J в переборе: {best.plan.cycle:g} / {best.plan.ns_green:g} / "
        f"{best.plan.ew_green:g}, доля {_f(best.share)}, J = {_f(best.J, 0)}; "
        f"допустимых планов {len(ranking)} из {len(grid)}; |T(b)| = {len(grid_tie)}"
    )
    print(
        "Узел старта (40; 0,50): "
        f"J = {_f(grid[START].J, 0)}, допустим: {'да' if grid[START].feasible else 'нет'}"
    )
    for name, ev, final, chosen in methods:
        path = " → ".join(
            f"({n.cycle:g}; {_f(n.share)}){'' if n.feasible else '*'}" for n in ev.nodes.values()
        )
        fn = ev.nodes[final]
        print(
            f"\n{name}: конечный узел ({fn.cycle:g}; {_f(fn.share)}), J = {_f(fn.J, 0)}. "
            f"Порядок вычисления узлов (* — недопустим):\n{path}"
        )

    write_csv(OUT, CSV_COLUMNS, csv_rows)
    print(f"\nСохранено: {OUT}")


if __name__ == "__main__":
    main()
