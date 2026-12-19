"""Повторный расчёт лабораторной. Запуск из корня через python -m scripts.recheck."""

import argparse
import subprocess
import sys

from scripts.accelerated_search import GRID_RUNS, load_grid, top_plans
from scripts.holdout import ROOT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--reuse-grid", action="store_true", help="использовать готовые 900 прогонов")
    parser.add_argument("--reuse-stats", action="store_true", help="пропустить уже выполненный T-33")
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("число процессов должно быть положительным")
    out = GRID_RUNS.parent
    out.mkdir(parents=True, exist_ok=True)
    workers = ["--workers", str(args.workers)]

    def run(module, *options, output=None):
        cmd = [sys.executable, "-m", module, *map(str, options)]
        print(" ".join(cmd), flush=True)
        if output:
            with (out / output).open("w", encoding="utf-8") as stream:
                subprocess.run(cmd, cwd=ROOT, check=True, stdout=stream)
        else:
            subprocess.run(cmd, cwd=ROOT, check=True)

    if not args.reuse_stats:
        run("scripts.stats_report", *workers)
    if not args.reuse_grid:
        run("batch_runs", "--grid", "--seconds", 3600, "--warmup", 300, "--seeds", "201-210",
            "--demand-scale", 0.95, "--no-demand-log", "--out", GRID_RUNS,
            "--summary", out / "grid_summary.csv", *workers)
    plans = top_plans(load_grid(GRID_RUNS))
    print("Выбраны", *plans, flush=True)
    run("scripts.accelerated_search", "--reuse-grid")
    run("scripts.heatmap_objective", *workers)
    run("scripts.holdout", *workers, "--markdown", out / "holdout.md")
    run("scripts.peak_experiment", *workers)
    run("scripts.fixed_peak", "--output", out / "t62")
    run("scripts.phase_search", "--out", out / "t53", "--resume", *workers)
    run("scripts.webster", output="webster.csv")
    for physics in ("acceleration", "pet", "permissive_left"):
        run("scripts.holdout", "--physics", physics, *workers,
            "--markdown", out / f"holdout-{physics}.md")
    run("scripts.compare_acceleration", output="acceleration.txt")


if __name__ == "__main__":
    main()
