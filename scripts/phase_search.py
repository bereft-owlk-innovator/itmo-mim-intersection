"""T-53. Запуск из корня репозитория: python -m scripts.phase_search --out results/t53."""
import argparse
import csv
import hashlib
import math
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from types import SimpleNamespace

from batch_runs import GRID_CYCLES, GRID_SHARES, grid_plans, make_plan, simulate, write_csv
from scenario import four_phase_timings
from scripts.accelerated_search import Node, select
from stats import confidence_interval

T, W, SCALE = 3600, 300, 0.95
SEARCH_SEEDS = range(301, 311)
CHECK_SEEDS = range(311, 321)
BEST_PLAN = make_plan(30, 13.2, 10.8, 3)
FOUR, TWO = "four_phase", "two_phase"
METRICS = (
    "accumulated_delay_machine_sec", "delay_completed_sec", "mean_queue_after_warmup", "max_queue_after_warmup",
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


def timings(plan):
    return four_phase_timings(SimpleNamespace(
        CYCLE=plan.cycle, CLEARANCE=plan.clearance,
        NS_GREEN=plan.ns_green, EW_GREEN=plan.ew_green,
    ))


def eligible_grid():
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
    by_id = {p.plan_id: idx for idx, p in plans.items()}
    cached = {}
    with path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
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


def fit(pool, out, resume=False):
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
            # T-41, отклонение 1: рост очереди только диагностический показатель.
            node.feasible = True
            nodes[idx] = node
            print(f"fit {node.cycle:g} {node.share:.2f}: J={node.J:.2f}, v={node.violation:.4f}", flush=True)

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
            J_mean=n.J, J_low=n.ci.low, J_high=n.ci.high, max_queue_gap=n.violation,
            overlaps_best_ci=n.idx in tie, min_J=n is best, selected=n is chosen,
        )
        for n in nodes.values()
    ]
    atomic_csv(out / "search_summary.csv", summary)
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


def write_report(out, plan, summary, provisional=False):
    by_key = {(r["metric"], r["group"]): r for r in summary}
    def cell(metric, group):
        r = by_key[metric, group]
        return f'{r["mean"]:.2f} ± {(r["ci95_high"] - r["ci95_low"]) / 2:.2f}'
    def direction(metric):
        r = by_key[metric, "four_minus_two"]
        if r["ci95_low"] > 0:
            return "выше"
        if r["ci95_high"] < 0:
            return "ниже"
        return "не имеет статистически подтверждённого отличия"
    lines = ["# T-53 — сравнение фазовых схем", "",
             ("**Промежуточное сравнение явно заданного плана; поиск не завершён.**" if provisional else
              "План выбран координатным спуском на SEED 301–310 по T-41 с отклонением 1 и правилом ничьих T-44."),
             "", f"BEST_PLAN: цикл {BEST_PLAN.cycle} с, NS/EW {BEST_PLAN.ns_green}/{BEST_PLAN.ew_green} с, красный {BEST_PLAN.clearance} с.",
             f"Четыре фазы: цикл {plan.cycle} с; " + ", ".join(f"{s}: {end-start:.4g} с" for s,start,end in timings(plan)) + f"; красный после каждой фазы {plan.clearance} с.",
             f"T={T}, W={W}, спрос={SCALE}, фиксированный контроллер; парные SEED {min(CHECK_SEEDS)}–{max(CHECK_SEEDS)}, n={len(CHECK_SEEDS)}. Полные журналы спроса совпадают (SHA-256).",
             "", "Среднее ± полуширина двустороннего 95% ДИ Стьюдента; разность = четыре минус две фазы.", "",
             "| Показатель | BEST_PLAN | Четыре фазы | Парная разность |", "|---|---:|---:|---:|"]
    for metric in METRICS:
        lines.append("| " + " | ".join([LABELS[metric], *(cell(metric, group) for group in (TWO, FOUR, "four_minus_two"))]) + " |")
    lines += ["", "## Вывод", "", f"У четырёхфазного плана накопленная задержка {direction('accumulated_delay_machine_sec')}, а средняя суммарная очередь {direction('mean_queue_after_warmup')} относительно BEST_PLAN. Число конфликтов {direction('conflicts')} по парным 95% ДИ; вывод относится к исследованным планам и спросу.", ""]
    (out / "comparison.md").write_text("\n".join(lines), encoding="utf-8")
    # Компактная таблица для раздела З5 основного отчёта.
    def tex_cell(metric, group):
        r = by_key[metric, group]
        half = (r["ci95_high"] - r["ci95_low"]) / 2
        digits = 0 if metric == "accumulated_delay_machine_sec" else 2
        return f"${r['mean']:.{digits}f}\\pm{half:.{digits}f}$".replace(".", "{,}")
    tex = [r"\textbf{Сравнение планов (T-53).}", lines[2].replace("**", ""),
           lines[4].replace("BEST_PLAN", r"\texttt{BEST\_PLAN}"), lines[5], lines[6],
           r"Средние и полуширины 95\% ДИ Стьюдента; $\Delta$ = четыре минус две фазы.",
           r"{\small", r"\begin{tabularx}{\linewidth}{@{}Xrrr@{}}",
           r"Показатель & Две фазы & Четыре фазы & $\Delta$ \\"]
    for metric in ("accumulated_delay_machine_sec", "delay_completed_sec", "mean_queue_after_warmup",
                   "max_queue_after_warmup", *(f"mean_queue_{s}" for s in "NESW"), "conflicts"):
        tex.append(" & ".join([LABELS[metric], *(tex_cell(metric, group)
                   for group in (TWO, FOUR, "four_minus_two"))]) + r" \\")
    tex += [r"\end{tabularx}}", lines[-2].replace("BEST_PLAN", r"\texttt{BEST\_PLAN}").replace("95%", r"95\%")]
    (out / "comparison.tex").write_text("\n".join(tex) + "\n", encoding="utf-8")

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
        summary = compare(pool, args.out, selected)
    write_report(args.out, selected, summary, provisional=bool(args.compare_plan))


if __name__ == "__main__":
    main()
