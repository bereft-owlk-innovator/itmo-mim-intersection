"""T-53. Запуск из корня репозитория: python -m scripts.t53 --out results/t53."""
import argparse
import hashlib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from batch_runs import GRID_CYCLES, GRID_SHARES, grid_plans, make_plan, simulate, write_csv
from scripts.accelerated_search import Node, select
from stats import confidence_interval

T, W, SCALE = 3600, 300, 0.95
SEARCH_SEEDS = range(301, 311)
CHECK_SEEDS = range(311, 321)
BEST_PLAN = make_plan(30, 13.2, 10.8, 3)
FOUR, TWO = "four_phase", "two_phase"
METRICS = (
    "accumulated_delay_machine_sec", "delay_completed_sec", "mean_queue_after_warmup",
    *(f"mean_queue_{side}" for side in "NESW"), "conflicts",
    *(f"queue_gap_{side}" for side in "NESW"), "final_queue",
)


def run(task):
    plan, seed, scheme, log = task
    result = simulate(plan, seed, T, W, SCALE, {"phase_scheme": scheme}, demand_log=log)
    row = result.row
    for side in "NESW":
        row[f"queue_gap_{side}"] = (
            row[f"queue_mean_last_quarter_{side}"] - row[f"queue_mean_second_quarter_{side}"]
        )
    if log:
        row["demand_sha256"] = hashlib.sha256(repr(result.demand_log).encode()).hexdigest()
    return row


def eligible_grid():
    plans = {}
    for i, cycle in enumerate(GRID_CYCLES):
        for j, share in enumerate(GRID_SHARES):
            plan = grid_plans([cycle], [share], clearance=3)[0]
            min_green = (cycle - 12) * min(share, 1 - share) / 2
            if min_green >= 6:
                plans[i, j] = plan
    return plans


def fit(pool, out):
    plans = eligible_grid()
    nodes, raw = {}, []

    def evaluate(indices):
        pending = [idx for idx in indices if idx in plans and idx not in nodes]
        tasks = [(plans[idx], seed, FOUR, False) for idx in pending for seed in SEARCH_SEEDS]
        rows = list(pool.map(run, tasks))
        for position, idx in enumerate(pending):
            start = position * len(SEARCH_SEEDS)
            group = rows[start:start + len(SEARCH_SEEDS)]
            node = Node(idx, plans[idx], group)
            # T-41, отклонение 1. Node сохраняет диагностическую величину роста очереди.
            node.feasible = True
            nodes[idx] = node
            print(f"fit {node.cycle:g} {node.share:.2f}: J={node.J:.2f}, v={node.violation:.4f}", flush=True)
        raw.extend(rows)
        if rows:
            write_csv(out / "search_runs.csv", tuple(raw[0]), raw)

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
            cycle=n.cycle, share=n.share, green_ns=(n.cycle - 12) * n.share / 2,
            green_ew=(n.cycle - 12) * (1 - n.share) / 2,
            J_mean=n.J, J_low=n.ci.low, J_high=n.ci.high, max_queue_gap=n.violation,
            overlaps_best_ci=n.idx in tie, min_J=n is best, selected=n is chosen,
        )
        for n in nodes.values()
    ]
    write_csv(out / "search_summary.csv", tuple(summary[0]), summary)
    print(f"Selected {chosen.plan}; evaluated {len(nodes)} of {len(plans)}", flush=True)
    return chosen.plan


def compare(pool, out, selected):
    tasks = [
        (plan, seed, scheme, True)
        for seed in CHECK_SEEDS
        for plan, scheme in ((BEST_PLAN, TWO), (selected, FOUR))
    ]
    rows = list(pool.map(run, tasks))
    pairs = list(zip(rows[::2], rows[1::2]))
    for base, four in pairs:
        if base["seed"] != four["seed"] or base["demand_sha256"] != four["demand_sha256"]:
            raise RuntimeError(f"Разные журналы спроса для SEED {base['seed']}")
    write_csv(out / "comparison_runs.csv", tuple(rows[0]), rows)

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
    write_csv(out / "comparison_summary.csv", tuple(summary[0]), summary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("results/t53"))
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        compare(pool, args.out, fit(pool, args.out))


if __name__ == "__main__":
    main()
