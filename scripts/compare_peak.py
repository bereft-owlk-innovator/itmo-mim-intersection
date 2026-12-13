"""T-64: сравнение выгрузок фиксированного и адаптивного управления при пике."""

import argparse
import csv
from itertools import accumulate
import math
from pathlib import Path

from batch_runs import write_csv
from simulation import SIDES
from stats import confidence_interval


HORIZON = 3600
WARMUP = 300
PEAK_START = 1200
PEAK_END = 2100
PEAK_APPROACH = "E"
PEAK_FACTOR = 1.5
WINDOW = 60
POLICIES = ("fixed", "adaptive")
METRICS = {
    "accumulated_delay_machine_sec": "Накопленная задержка, машино-с",
    "peak_max_queue": "Максимальная очередь E, машин",
    "peak_recovery_time_sec": "Время восстановления E, с",
}


def recovery_time(queues):
    """Секунды от конца пика до устойчивого восстановления или None к концу прогона."""
    totals = list(accumulate(queues, initial=0))
    before = totals[PEAK_START - 1] - totals[PEAK_START - 1 - WINDOW]
    last_above = next(
        (t for t in range(HORIZON, PEAK_END, -1) if 10 * (totals[t] - totals[t - WINDOW]) > 11 * before),
        PEAK_END,
    )
    return None if last_above == HORIZON else last_above + 1 - PEAK_END


def read_policy(directory, policy):
    """Сопоставить строки прогонов с их секундными рядами и журналом спроса."""
    runs = {}
    settings = None
    with (directory / "runs.csv").open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            seed = int(row["seed"])
            if seed in runs or not 301 <= seed <= 399:
                raise ValueError(f"{policy}: нужен один прогон для каждого указанного SEED из 301–399")
            # В T-62 пустое поле controller означает штатный фиксированный план.
            if (row["controller"] or "fixed") != policy or row["physics"]:
                raise ValueError(f"{policy}, SEED {seed}: неверный режим управления или физики")
            peak = (row["peak_approach"], float(row["peak_start"]),
                    float(row["peak_end"]), float(row["peak_multiplier"]))
            if (
                (int(row["T"]), int(row["W"])) != (HORIZON, WARMUP)
                or row["peak_enabled"].lower() not in ("true", "1")
                or peak != (PEAK_APPROACH, PEAK_START, PEAK_END, PEAK_FACTOR)
            ):
                raise ValueError(f"{policy}, SEED {seed}: требуется T=3600, W=300, пик E ×1,5 на [1200, 2100)")
            signature = tuple(
                row[key] for key in ("plan_id", "cycle", "ns_green", "ew_green", "clearance", "phase_scheme")
            ) + (float(row["demand_scale"]),)
            if settings is not None and settings != signature:
                raise ValueError(f"{policy}: все прогоны должны иметь один план, схему фаз и множитель спроса")
            settings = signature
            runs[seed] = row
    if not runs:
        raise ValueError(f"{policy}: нет прогонов")

    series = {seed: [] for seed in runs}
    with (directory / "timeseries.csv").open(newline="", encoding="utf-8") as stream:
        for sample in csv.DictReader(stream):
            seed = int(sample["seed"])
            run = runs.get(seed)
            if run is None or any(sample[key] != run[key] for key in ("run_id", "plan_id")):
                raise ValueError(f"{policy}: ряд SEED {seed} не соответствует файлу прогонов")
            t = int(sample["t"])
            queues = tuple(int(sample[f"queue_{side}"]) for side in SIDES)
            if t != len(series[seed]) + 1 or min(queues) < 0:
                raise ValueError(f"{policy}, SEED {seed}: ожидаются последовательные секундные отсчёты и неотрицательные очереди")
            series[seed].append(queues)
    if any(len(samples) != HORIZON for samples in series.values()):
        raise ValueError(f"{policy}: для каждого SEED нужны отсчёты за все {HORIZON} с")

    demand = (directory / "demand.csv").read_bytes()
    lines = demand.splitlines()
    starts = [i for i, line in enumerate(lines) if line.startswith(b"Launch ")]
    if (
        starts[:1] != [1]
        or [lines[i] for i in starts] != [f"Launch {i}".encode() for i in range(1, len(runs) + 1)]
        or any(end - start < 2 for start, end in zip(starts, starts[1:] + [len(lines)]))
    ):
        raise ValueError(f"{policy}: demand.csv должен содержать один непустой блок Launch на каждый SEED")
    return settings, runs, series, demand


def experiment_rows(fixed, adaptive):
    settings, fixed_runs, fixed_series, fixed_demand = read_policy(fixed, "fixed")
    other_settings, adaptive_runs, adaptive_series, adaptive_demand = read_policy(adaptive, "adaptive")
    if settings != other_settings:
        raise ValueError("Различаются план, схема фаз или множитель спроса")
    if list(fixed_runs) != list(adaptive_runs) or fixed_demand != adaptive_demand:
        raise ValueError("SEED должны идти в одном порядке, журналы спроса должны побайтно совпасть")

    per_policy = {}
    all_series = (fixed_series, adaptive_series)
    for policy, runs, series in zip(POLICIES, (fixed_runs, adaptive_runs), all_series):
        rows = []
        for seed, row in runs.items():
            delay = float(row["accumulated_delay_machine_sec"])
            if not math.isfinite(delay) or delay < 0:
                raise ValueError(f"{policy}, SEED {seed}: некорректная накопленная задержка")
            east = [sample[SIDES.index(PEAK_APPROACH)] for sample in series[seed]]
            rows.append(dict(
                controller=policy,
                seed=seed,
                accumulated_delay_machine_sec=delay,
                peak_max_queue=max(east[PEAK_START - 1:]),
                peak_recovery_time_sec=recovery_time(east),
            ))
        per_policy[policy] = rows
    return settings[0], per_policy, all_series


def summaries(per_policy):
    """Средние, 95%-е ДИ и парные разности «адаптивное − фиксированное»."""
    fixed, adaptive = (per_policy[policy] for policy in POLICIES)
    result = []
    for metric in METRICS:
        base = [row[metric] for row in fixed]
        changed = [row[metric] for row in adaptive]
        paired = [b - a for a, b in zip(base, changed) if a is not None and b is not None]
        row = dict(metric=metric, n_seeds=len(fixed))
        for group, values in zip((*POLICIES, "difference"), (base, changed, paired)):
            sample = [v for v in values if v is not None]
            ci = confidence_interval(sample) if sample else None
            row.update({
                f"{group}_n": len(sample),
                f"{group}_mean": ci.mean if ci else None,
                f"{group}_ci95_low": ci.low if ci else None,
                f"{group}_ci95_high": ci.high if ci else None,
            })
        result.append(row)
    return result


def figure_for(plan_id, series):
    from matplotlib.figure import Figure

    figure = Figure(figsize=(10, 6), layout="constrained")
    figure.suptitle(f"Средняя очередь по {len(series[0])} общим SEED · {plan_id}")
    axes = figure.subplots(4, 1, sharex=True)
    seconds = range(1, HORIZON + 1)
    for index, (axis, side) in enumerate(zip(axes, SIDES)):
        axis.axvspan(PEAK_START, PEAK_END, color="#eabe67", alpha=0.32, label="Пик на E ×1,5")
        for runs, label, color, style in zip(
            series, ("Фиксированное", "Адаптивное"), ("#175d84", "#a13b49"), ("-", "--")
        ):
            mean_queue = [
                sum(sample[index] for sample in samples) / len(samples)
                for samples in zip(*runs.values())
            ]
            axis.plot(seconds, mean_queue, color=color, label=label, linewidth=0.8, linestyle=style)
        axis.set_ylabel(side, rotation=0)
        axis.set_ylim(bottom=0)
        axis.grid(axis="y", alpha=0.25)
    axes[0].legend(loc="upper left")
    axes[-1].set_xlabel("Модельное время, с")
    axes[-1].set_xlim(0, HORIZON)
    figure.supylabel("Очередь, машин")
    return figure


def tex_value(row, group):
    mean = row[f"{group}_mean"]
    if mean is None:
        return "—"
    low, high = (row[f"{group}_ci95_{edge}"] for edge in ("low", "high"))
    interval = "" if low is None else rf"\pm{(high - low) / 2:.2f}"
    value = f"{mean:.2f}{interval}".replace(".", "{,}")
    return "$" + value + "$"


def write_report(output, summary, seeds):
    table = [
        r"\begin{tabularx}{\linewidth}{@{}Xrrr@{}}",
        r"Показатель & Фиксир. & Адаптив. & Адаптив. $-$ фиксир. \\",
    ]
    for row in summary:
        cells = [METRICS[row["metric"]], *(tex_value(row, g) for g in (*POLICIES, "difference"))]
        table.append(" & ".join(cells) + r" \\")
    recovery = summary[-1]
    table.extend([
        r"\end{tabularx}",
        r"\par Среднее $\pm$ полуширина 95\% ДИ. SEED: " + ", ".join(map(str, seeds)) + ".",
        f"Восстановились {recovery['fixed_n']} из {len(seeds)} фиксированных и "
        f"{recovery['adaptive_n']} из {len(seeds)} адаптивных прогонов. "
        f"Парная разность времени рассчитана по {recovery['difference_n']} парам с восстановлением в обоих режимах.",
    ])
    (output / "comparison.tex").write_text("\n".join(table) + "\n", encoding="utf-8")
    (output / "table6.tex").write_text(
        f"Пик на E, {len(seeds)} общих SEED. Парная разность адаптивного и фиксированного: "
        f"{tex_value(summary[0], 'difference')} машино-с накопленной задержки, "
        f"{tex_value(summary[1], 'difference')} маш. максимальной очереди E, "
        f"{tex_value(recovery, 'difference')} с восстановления по {recovery['difference_n']} парам.\n",
        encoding="utf-8",
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixed", type=Path, default=Path("results/t64_fixed"))
    parser.add_argument("--adaptive", type=Path, default=Path("results/t64_adaptive"))
    parser.add_argument("--output", type=Path, default=Path("results/t64"))
    args = parser.parse_args(argv)
    try:
        plan_id, per_policy, series = experiment_rows(args.fixed, args.adaptive)
        summary = summaries(per_policy)
        plot = figure_for(plan_id, series)
        args.output.mkdir(parents=True, exist_ok=True)
        plot.savefig(args.output / "queues.png", dpi=160)
        runs = [row for rows in per_policy.values() for row in rows]
        write_csv(args.output / "runs.csv", runs[0], runs)
        write_csv(args.output / "summary.csv", summary[0], summary)
        write_report(args.output, summary, [row["seed"] for row in per_policy["fixed"]])
    except (OSError, ValueError, KeyError, ImportError) as error:
        parser.error(str(error))
    print(args.output)


if __name__ == "__main__":
    main()
