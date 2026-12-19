"""T-62: секундный ряд и график очередей фиксированного плана при пике."""

import argparse
from pathlib import Path

from batch_runs import Plan, TIMESERIES_COLUMNS, simulate, write_csv
from simulation import SIDES
from scripts.holdout import pick_top_plans


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", nargs=4, type=float, metavar=("CYCLE", "NS", "EW", "CLEARANCE"))
    parser.add_argument("--seed", type=int, default=301)
    parser.add_argument("--output", type=Path, help="Путь без расширения для CSV и PNG")
    args = parser.parse_args(argv)
    from matplotlib.figure import Figure

    plan = Plan(*args.plan) if args.plan else pick_top_plans(count=1)[0]
    plan_label = "Фиксированный план" if args.plan else "Выбранный план З4"
    peak = {"peak_approach": "E", "peak_start": 1200, "peak_end": 2100, "peak_multiplier": 1.5}
    result = simulate(plan, args.seed, 3600, 300, options=peak, timeseries=True)
    output = args.output or Path("results/t62_plan")
    csv_path = output.with_suffix(".csv")
    png_path = output.with_suffix(".png")
    write_csv(csv_path, TIMESERIES_COLUMNS, result.timeseries)

    figure = Figure(figsize=(10, 6), layout="constrained")
    figure.suptitle(f"{plan_label} · SEED {args.seed}\n{plan.plan_id}")
    axes = figure.subplots(4, 1, sharex=True, sharey=True)
    seconds = [row["t"] for row in result.timeseries]
    for axis, side in zip(axes, SIDES):
        axis.axvspan(1200, 2100, color="#f2bd61", alpha=0.35)
        axis.plot(seconds, [row[f"queue_{side}"] for row in result.timeseries], color="#175d84", linewidth=0.7)
        axis.set_ylabel(side, rotation=0, labelpad=12)
        axis.set_xlim(0, 3600)
        axis.set_ylim(bottom=0)
        axis.grid(axis="y", alpha=0.25)
    axes[0].text(1650, 0.94, "Пик на E ×1,5", ha="center", va="top", transform=axes[0].get_xaxis_transform())
    axes[-1].set_xlabel("Модельное время, с")
    figure.supylabel("Очередь, машин")
    figure.savefig(png_path, dpi=160)
    print(csv_path)
    print(png_path)


if __name__ == "__main__":
    main()
