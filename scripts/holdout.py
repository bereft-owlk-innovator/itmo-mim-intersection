"""T-45: отложенная проверка базового плана и трёх лучших планов З4 на holdout SEED 931–960.

Три плана выбираются из полного перебора (results/recheck/grid.csv) по правилу
report/task4_preregistration.md, раздел 6, с учётом отклонения 1 (допустимы все планы сетки):
лучший по J, множество T(b) неотличимых по 95% ДИ, ничья — расстояние до базового плана;
выбранный план удаляется, и правило применяется ещё дважды. Базовый план проверяется
дополнительно. Все планы идут на одних и тех же SEED, поэтому разности с базовым парные.

Запуск из корня репозитория:
    uv run python -m scripts.holdout [--workers N] [--tag TAG]

Для бонусов повторите ту же проверку с другой физикой:
    uv run python -m scripts.holdout --physics NAME
Значение уходит в `options["physics"]` и в столбец `physics`; допустимы `pet`, `permissive_left` и `acceleration`
(batch_runs.PHYSICS_VARIANTS), неизвестное имя завершает прогон ошибкой, а не молча идёт на исходной физике.

Все режимы используют одну исправленную сетку.
Можно явно передать --plans или заново выбрать планы по --grid-runs PATH.

Результат: таблицы в Markdown на stdout (и в --markdown), results/recheck/runs_<tag>.csv,
results/recheck/summary_<tag>.csv (парные поля — по J) и results/recheck/holdout_pairs_<tag>.csv.
"""

import argparse
import re
import sys
from pathlib import Path

import scenario
from batch_runs import (
    _RUN_ONCE_RESULT_KEYS,
    PHYSICS_VARIANTS,
    SUMMARY_COLUMNS,
    Plan,
    evaluate_grid,
    make_plan,
    parse_seeds,
    summarize,
    write_csv,
)
from scripts.accelerated_search import GRID_RUNS, load_grid, top_plans
from stats import confidence_interval, paired_metric_interval

ROOT = Path(__file__).resolve().parent.parent

HOLDOUT_SEEDS = tuple(range(931, 961))
T, W = 3600, 300
SIDES = ("N", "E", "S", "W")
OBJECTIVE = "accumulated_delay_machine_sec"
PAIR_COLUMNS = (
    "plan_id", "paired_with_plan_id", "physics", "metric", "n",
    "mean", "std", "ci95_low", "ci95_high",
)


def _f(x, digits=2):
    return f"{x:.{digits}f}".replace(".", ",")


def _interval(ci, digits):
    return f"{_f(ci.mean, digits)} [{_f(ci.low, digits)}; {_f(ci.high, digits)}]"


def pick_top_plans(grid_runs=GRID_RUNS, count=3):
    return top_plans(load_grid(Path(grid_runs)), count)


def parse_plan(text):
    parts = text.split(",")
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("план: CYCLE,NS_GREEN,EW_GREEN,CLEARANCE")
    try:
        return Plan(*(float(p) for p in parts))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def build_parser():
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument(
        "--seeds", type=parse_seeds, default=list(HOLDOUT_SEEDS), metavar="SEED",
        help="SEED (по умолчанию holdout 931-960; другие значения — только для отладки)",
    )
    p.add_argument("--seconds", type=int, default=T, help=f"горизонт T, с ({T})")
    p.add_argument("--warmup", type=int, default=W, help=f"прогрев W, с ({W})")
    p.add_argument(
        "--demand-scale", type=float, default=scenario.demand_scale,
        help="множитель спроса (scenario.py: demand_scale)",
    )
    p.add_argument(
        "--physics", choices=PHYSICS_VARIANTS, default=None,
        help="вариант физических допущений для бонусов; по умолчанию — исходная физика",
    )
    p.add_argument(
        "--plans", nargs="+", type=parse_plan, default=None, metavar="C,NS,EW,CL",
        help="вместо выбора из перебора: проверяемые планы (CYCLE,NS,EW,CLEARANCE)",
    )
    p.add_argument(
        "--base", type=parse_plan, default=None, metavar="C,NS,EW,CL",
        help="базовый план для парных разностей (по умолчанию scenario.py: 42/18/18/3)",
    )
    p.add_argument("--grid-runs", type=Path, help="CSV перебора З4 для повторного выбора планов")
    p.add_argument("--workers", type=int, default=None, help="число процессов (по умолчанию — ядра)")
    p.add_argument("--tag", default=None, help="суффикс файлов (holdout или holdout-<physics>)")
    p.add_argument("--markdown", type=Path, default=None, metavar="PATH", help="сохранить таблицы")
    return p


def _by_plan(rows):
    result = {}
    for r in rows:
        result.setdefault(r["plan_id"], []).append(r)
    return result


def build_tables(base, plans, grouped):
    """Таблица уровней и таблица парных разностей (план − базовый); строки CSV пар."""
    metrics = [("J", OBJECTIVE, 0)]
    metrics += [(f"очередь {s}", f"mean_queue_{s}", 2) for s in SIDES]
    metrics += [("конфликты", "conflicts", 1)]
    if grouped[base.plan_id][0]["physics"] == "pet":
        metrics.append(("PET < 1 с", "pet_conflicts", 1))
    ordered = [base, *plans]
    levels = [
        "| План | " + " | ".join(label for label, _, _ in metrics) + " |",
        "| --- |" + " ---: |" * len(metrics),
    ]
    pairs = [
        "| План | " + " | ".join(
            f"Δ{label}" if label != "J" else "ΔJ" for label, _, _ in metrics
        ) + " |",
        "| --- |" + " ---: |" * len(metrics),
    ]
    pair_rows = []
    for plan in ordered:
        rows = grouped[plan.plan_id]
        name = f"{plan.cycle:g} / {plan.ns_green:g} / {plan.ew_green:g}" + (
            " (базовый)" if plan is base else ""
        )
        levels.append(
            f"| {name} | "
            + " | ".join(
                _interval(confidence_interval([r[key] for r in rows]), d) for _, key, d in metrics
            )
            + " |"
        )
        if plan is base:
            continue
        cells = []
        for label, key, d in metrics:
            ci = paired_metric_interval(rows, grouped[base.plan_id], key)
            mark = "\\*" if ci.excludes_zero() else ""
            cells.append(f"{_interval(ci, d)}{mark}")
            pair_rows.append(
                dict(
                    zip(
                        PAIR_COLUMNS,
                        (
                            plan.plan_id, base.plan_id, rows[0]["physics"], key, ci.n,
                            *(None if v is None else round(v, 6) for v in ci[1:]),
                        ),
                    )
                )
            )
        pairs.append(f"| {name} | " + " | ".join(cells) + " |")
    return levels, pairs, pair_rows


def fill_summary(summary, base, grouped):
    """Парные поля сводки по целевой функции: план − базовый на общих SEED."""
    for row in summary:
        row["objective_name"] = OBJECTIVE
        row["objective_value"] = row[f"{OBJECTIVE}_mean"]
        if row["plan_id"] == base.plan_id:
            continue
        ci = paired_metric_interval(grouped[row["plan_id"]], grouped[base.plan_id], OBJECTIVE)
        row["paired_with_plan_id"] = base.plan_id
        row["paired_n"] = ci.n
        row.update(
            zip(
                (
                    "paired_difference_mean", "paired_difference_std",
                    "paired_difference_ci95_low", "paired_difference_ci95_high",
                ),
                (None if v is None else round(v, 6) for v in ci[1:]),
            )
        )


def main(argv=None):
    p = build_parser()
    a = p.parse_args(argv)
    seeds = a.seeds
    tag = a.tag or ("holdout" if a.physics is None else f"holdout-{a.physics}")
    if not re.fullmatch(r"[\w.-]+", tag):
        p.error("tag может содержать только буквы, цифры, '_', '.', '-'")

    base = a.base or make_plan()
    if a.plans:
        plans = a.plans
    else:
        plans = pick_top_plans(a.grid_runs or GRID_RUNS)
    plans = [pl for pl in plans if pl != base]
    options = None if a.physics is None else {"physics": a.physics}

    print(f"Базовый план: {base.plan_id}", file=sys.stderr)
    print("Проверяемые планы: " + ", ".join(pl.plan_id for pl in plans), file=sys.stderr)
    print(
        f"SEED {seeds[0]}–{seeds[-1]} (n = {len(seeds)}), T = {a.seconds}, W = {a.warmup}, "
        f"demand-scale = {a.demand_scale}, physics = {a.physics or 'исходная'}",
        file=sys.stderr,
    )
    try:
        rows = evaluate_grid(
            [base, *plans], seeds, T=a.seconds, W=a.warmup,
            demand_scale=a.demand_scale, options=options, workers=a.workers,
        )
    except ValueError as exc:
        p.error(str(exc))
    for r in rows:
        r["physics"] = r["physics"] if r["physics"] is not None else a.physics
    grouped = _by_plan(rows)

    levels, pairs, pair_rows = build_tables(base, plans, grouped)
    summary = summarize(rows)
    fill_summary(summary, base, grouped)

    runs_path = ROOT / "results" / "recheck" / f"runs_{tag}.csv"
    summary_path = ROOT / "results" / "recheck" / f"summary_{tag}.csv"
    pairs_path = ROOT / "results" / "recheck" / f"holdout_pairs_{tag}.csv"
    write_csv(runs_path, _RUN_ONCE_RESULT_KEYS, rows)
    write_csv(summary_path, SUMMARY_COLUMNS, summary)
    write_csv(pairs_path, PAIR_COLUMNS, pair_rows)

    text = (
        f"Среднее и 95% ДИ по SEED {seeds[0]}–{seeds[-1]} (n = {len(seeds)}); "
        "J — накопленная задержка, маш·с; очереди — средние на [W, T], машин.\n\n"
        + "\n".join(levels)
        + "\n\nПарные разности «план − базовый» на общих SEED; \\* — ДИ не содержит 0.\n\n"
        + "\n".join(pairs)
        + "\n"
    )
    print(text)
    if a.markdown:
        a.markdown.write_text(text, encoding="utf-8")
    for path in (runs_path, summary_path, pairs_path):
        print(f"Сохранено: {path}", file=sys.stderr)


if __name__ == "__main__":
    main()
