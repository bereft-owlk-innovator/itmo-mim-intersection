"""T-53. Запуск из корня репозитория: python -m scripts.phase_search --out results/t53."""
import argparse
import csv
import hashlib
import math
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from functools import lru_cache

from batch_runs import GRID_CYCLES, GRID_SHARES, grid_plans, make_plan, simulate, write_csv
from scenario import four_phase_timings
from scripts.accelerated_search import Node, select
from scripts.holdout import pick_top_plans
from stats import confidence_interval

T, W, SCALE = 3600, 300, 0.95
SEARCH_SEEDS = range(301, 311)
CHECK_SEEDS = range(311, 321)
FOUR, TWO = "four_phase", "two_phase"
METRICS = (
    "accumulated_delay_machine_sec", "delay_completed_sec", "mean_queue_after_warmup", "max_queue_after_warmup",
    *(f"mean_queue_{side}" for side in "NESW"), "conflicts",
    *(f"queue_gap_{side}" for side in "NESW"), "final_queue",
)


def run(task):
    """Выполняет один прогон симуляции
    """
    plan, seed, scheme, log = task
    result = simulate(plan, seed, T, W, SCALE, {"phase_scheme": scheme}, demand_log=log)
    row = result.row
    for side in "NESW":
        row[f"queue_gap_{side}"] = (
            row[f"queue_mean_last_quarter_{side}"] - row[f"queue_mean_second_quarter_{side}"]
        )
    if log:
        row["demand_sha256"] = hashlib.sha256(repr(result.demand_log).encode()).hexdigest()
    row["model_fingerprint"] = model_fingerprint()
    return row


def timings(plan):
    """Проверяет возможность существования 4-х фазного плана с заданными параметрами
    """
    return four_phase_timings(SimpleNamespace(
        CYCLE=plan.cycle, CLEARANCE=plan.clearance,
        NS_GREEN=plan.ns_green, EW_GREEN=plan.ew_green,
    ))


def eligible_grid():
    """Подбор сетки для 4-х фазного плана.
    Не все точки исходной сетки двухфазного плана удовлетворяют ограничениям.
    """
    plans = {}
    for i, cycle in enumerate(GRID_CYCLES):
        for j, share in enumerate(GRID_SHARES):
            plan = grid_plans([cycle], [share], clearance=3)[0]
            try:
                timings(plan)
            except ValueError:
                continue
            plans[i, j] = plan
    return plans


def atomic_csv(path, rows):
    tmp = path.with_suffix(path.suffix + ".tmp")
    write_csv(tmp, tuple(rows[0]), rows)
    tmp.replace(path)


def load_search_cache(path, plans):
    """Explicit resume: only rows matching this experiment and unique plan/SEED keys."""
    fingerprint = model_fingerprint()
    by_id = {p.plan_id: idx for idx, p in plans.items()}
    cached = {}
    with path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row.get("model_fingerprint") != fingerprint:
                raise ValueError("Кэш получен другой версией модели")
            idx = by_id.get(row["plan_id"])
            seed = int(row["seed"])
            if (idx is None or seed not in SEARCH_SEEDS or
                    (int(row["T"]), int(row["W"]), float(row["demand_scale"])) != (T, W, SCALE) or
                    row["phase_scheme"] != FOUR or row["controller"] != "fixed" or
                    row.get("peak_enabled") or row.get("physics")):
                raise ValueError(f"Несовместимая строка кэша: {row['run_id']}")
            plan = plans[idx]
            if tuple(float(row[k]) for k in ("cycle", "ns_green", "ew_green", "clearance")) != (
                    plan.cycle, plan.ns_green, plan.ew_green, plan.clearance):
                raise ValueError(f"Несовместимые параметры плана: {row['run_id']}")
            for metric in ("accumulated_delay_machine_sec", *(
                    f"queue_mean_{quarter}_quarter_{side}"
                    for quarter in ("second", "last") for side in "NESW")):
                if not math.isfinite(float(row[metric])):
                    raise ValueError(f"Некорректная метрика {metric}: {row['run_id']}")
            key = idx, seed
            if key in cached:
                raise ValueError(f"Повтор плана/SEED: {key}")
            cached[key] = row
    return cached


@lru_cache(maxsize=1)
def model_fingerprint():
    root = Path(__file__).resolve().parents[1]
    digest = hashlib.sha256()

    for name in ("simulation.py", "scenario.py", "batch_runs.py"):
        digest.update(name.encode())
        digest.update((root / name).read_bytes())

    return digest.hexdigest()


def fit(pool, out, resume=False):
    """Оптимизация
    """
    plans = eligible_grid()
    nodes = {}
    path = out / "search_runs.csv"
    cached = load_search_cache(path, plans) if resume and path.exists() else {}

    def evaluate(indices):
        pending = [idx for idx in indices if idx in plans and idx not in nodes]
        keys = [(idx, seed) for idx in pending for seed in SEARCH_SEEDS
                if (idx, seed) not in cached]
        tasks = [(plans[idx], seed, FOUR, False) for idx, seed in keys]
        for key, row in zip(keys, pool.map(run, tasks)):
            cached[key] = row
            atomic_csv(path, list(cached.values()))
        for idx in pending:
            group = [cached[idx, seed] for seed in SEARCH_SEEDS]
            node = Node(idx, plans[idx], group)
            nodes[idx] = node
            print(f"fit {node.cycle:g} {node.share:.2f}: J={node.J:.2f}, v={node.max_queue_gap:.4f}", flush=True)

    cur = (1, 4)
    evaluate([cur])
    while True:
        before = cur
        for axis in (0, 1):
            neighbours = [
                tuple(value + (step if k == axis else 0) for k, value in enumerate(cur))
                for step in (-1, 1)
            ]
            evaluate(neighbours)
            cur = min(
                [cur, *(idx for idx in neighbours if idx in nodes)],
                key=lambda idx: nodes[idx].key,
            )
        if cur == before:
            break

    chosen, tie = select(nodes.values())
    best = min(nodes.values(), key=lambda node: node.J)
    summary = [
        dict(
            cycle=n.cycle, share=n.share, green_ns=timings(n.plan)[0][2] - timings(n.plan)[0][1],
            green_ew=timings(n.plan)[1][2] - timings(n.plan)[1][1],
            J_mean=n.J, J_low=n.ci.low, J_high=n.ci.high, max_queue_gap=n.max_queue_gap,
            overlaps_best_ci=n.idx in tie, min_J=n is best, selected=n is chosen,
        )
        for n in nodes.values()
    ]
    atomic_csv(out / "search_summary.csv", summary)
    print(f"Selected {chosen.plan}; evaluated {len(nodes)} of {len(plans)}", flush=True)
    return chosen.plan


def compare(pool, out, selected, best_plan):
    tasks = [
        (plan, seed, scheme, True)
        for seed in CHECK_SEEDS
        for plan, scheme in ((best_plan, TWO), (selected, FOUR))
    ]
    rows = list(pool.map(run, tasks))
    pairs = list(zip(rows[::2], rows[1::2]))
    for base, four in pairs:
        if base["seed"] != four["seed"] or base["demand_sha256"] != four["demand_sha256"]:
            raise RuntimeError(f"Разные журналы спроса для SEED {base['seed']}")
    atomic_csv(out / "comparison_runs.csv", rows)

    summary = []
    for metric in METRICS:
        baseline, candidate = zip(*[(b[metric], f[metric]) for b, f in pairs])
        for group, values in (
            (TWO, baseline),
            (FOUR, candidate),
            ("four_minus_two", [f - b for b, f in zip(baseline, candidate)]),
        ):
            ci = confidence_interval(values)
            summary.append(
                dict(metric=metric, group=group, n=len(values),
                     mean=ci.mean, ci95_low=ci.low, ci95_high=ci.high)
            )
    atomic_csv(out / "comparison_summary.csv", summary)
    schedule = []
    for side, start, end in timings(selected):
        schedule.append(dict(start=start, end=end, green=side))
        schedule.append(dict(start=end, end=end + selected.clearance, green="all_red"))
    atomic_csv(out / "schedule.csv", schedule)
    return summary


LABELS = {
    "accumulated_delay_machine_sec": "Накопленная задержка, маш·с",
    "delay_completed_sec": "Средняя задержка завершивших поездку, с",
    "mean_queue_after_warmup": "Средняя суммарная очередь, машин",
    "max_queue_after_warmup": "Максимальная суммарная очередь, машин",
    **{f"mean_queue_{s}": f"Средняя очередь {s}, машин" for s in "NESW"},
    "conflicts": "Конфликты",
    **{f"queue_gap_{s}": f"Рост очереди {s}, машин" for s in "NESW"},
    "final_queue": "Очередь к T, машин",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("results/t53"))
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--resume", action="store_true", help="использовать сохранённые прогоны поиска той же версии модели")
    parser.add_argument("--compare-plan", type=float, nargs=4, metavar=("CYCLE", "NS", "EW", "CLEARANCE"),
                        help="только сравнить явно заданный план; не считать его результатом поиска")
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("--workers must be positive")
    if args.compare_plan and args.resume:
        parser.error("--compare-plan and --resume are mutually exclusive")
    best_plan = pick_top_plans(count=1)[0]
    args.out.mkdir(parents=True, exist_ok=True)
    if args.compare_plan and (args.out / "search_runs.csv").exists():
        parser.error("для отдельного сравнения укажите другой --out")
    if not args.compare_plan and not args.resume and (args.out / "search_runs.csv").exists():
        parser.error("результаты поиска уже есть: используйте --resume или другой --out")
    # Не оставлять прежнюю сводку как будто она относится к новому запуску.
    for name in ("comparison_runs.csv", "comparison_summary.csv", "comparison.md", "comparison.tex"):
        (args.out / name).unlink(missing_ok=True)
    if not args.compare_plan:
        (args.out / "search_summary.csv").unlink(missing_ok=True)
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        if args.compare_plan:
            selected = make_plan(*args.compare_plan)
            timings(selected)
        else:
            selected = fit(pool, args.out, resume=args.resume)
        compare(pool, args.out, selected, best_plan)


if __name__ == "__main__":
    main()
