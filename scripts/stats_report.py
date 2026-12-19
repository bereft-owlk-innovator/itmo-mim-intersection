"""T-33: таблицы «среднее, s, ДИ» для базового плана и ДИ парной разности «база − план B».

Базовый план — scenario.py (42/18/18/3), план B из T-14 — 42/22/14/3. Оба плана
считаются на SEED 101–110 (набор З3), поэтому прогоны образуют пары по SEED.

Запуск из корня репозитория:
    uv run python -m scripts.stats_report [--workers N]

Результат: таблицы в Markdown на stdout и results/recheck/stats_t33.csv.
"""

import argparse
import csv
from pathlib import Path

from batch_runs import Plan, evaluate, write_csv
from stats import confidence_interval, metric_values, paired_metric_interval

BASE = Plan(cycle=42, ns_green=18, ew_green=18, clearance=3)
PLAN_B = Plan(cycle=42, ns_green=22, ew_green=14, clearance=3)
SEEDS = range(101, 111)
T, W = 3600, 300

METRICS = (
    ("accumulated_delay_machine_sec", "Накопленная задержка, маш·с", 2),
    ("generated", "Появилось автомобилей", 1),
    ("completed", "Завершили поездку", 1),
    ("mean_queue_after_warmup", "Средняя суммарная очередь", 2),
    ("max_queue_after_warmup", "Максимальная суммарная очередь", 1),
    ("delay_completed_sec", "Задержка завершивших, с", 3),
    ("flow_completed_per_hour", "Поток завершивших, авто/ч", 0),
    ("conflicts", "Конфликты", 1),
    ("conflicts_per_100_completed", "Конфликты на 100 завершивших", 2),
)
CSV_COLUMNS = ("table", "metric", "n", "mean", "std", "ci95_low", "ci95_high")
OUT = Path(__file__).resolve().parent.parent / "results" / "recheck" / "stats_t33.csv"


def _fmt(x, digits):
    return f"{x:.{digits}f}".replace(".", ",")


def _row(ci, digits):
    return (
        f"{_fmt(ci.mean, digits)} | {_fmt(ci.std, digits + 1)} | "
        f"[{_fmt(ci.low, digits)}; {_fmt(ci.high, digits)}]"
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--workers", type=int, default=None)
    args = parser.parse_args(argv)

    rows_a = evaluate(BASE, SEEDS, T=T, W=W, workers=args.workers)
    rows_b = evaluate(PLAN_B, SEEDS, T=T, W=W, workers=args.workers)

    write_csv(OUT.with_name("runs_t33.csv"), rows_a[0], rows_a + rows_b)
    base, diff, csv_rows = [], [], []
    for key, title, digits in METRICS:
        ci = confidence_interval(metric_values(rows_a, key))
        d = paired_metric_interval(rows_a, rows_b, key)
        base.append(f"| {title} | {_row(ci, digits)} |")
        diff.append(f"| {title} | {_row(d, digits)} | {'да' if d.excludes_zero() else 'нет'} |")
        for table, v in (("base", ci), ("paired_base_minus_B", d)):
            csv_rows.append(dict(zip(CSV_COLUMNS, (table, key, *v))))

    print(f"Базовый план, SEED {SEEDS.start}–{SEEDS[-1]}, T = {T}, W = {W}\n")
    print("| Показатель | Среднее | s | 95% ДИ |\n| --- | ---: | ---: | ---: |")
    print("\n".join(base))
    print("\nПарная разность «базовый план − план B» (общие SEED)\n")
    print("| Показатель | Средняя разность | s | 95% ДИ | 0 вне ДИ |\n| --- | ---: | ---: | ---: | :---: |")
    print("\n".join(diff))

    OUT.parent.mkdir(exist_ok=True)
    with OUT.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        writer.writerows(csv_rows)


if __name__ == "__main__":
    main()
