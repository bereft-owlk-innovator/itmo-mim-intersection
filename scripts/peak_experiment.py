"""T-62/64. Парные пиковые прогоны выбранного плана без ручного ввода параметров."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from batch_runs import TIMESERIES_COLUMNS, run_batch, write_csv, write_demand_log
from scripts import compare_peak
from scripts.holdout import pick_top_plans


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--output", type=Path, default=Path("results/recheck/t64"))
    args = parser.parse_args()
    plan = pick_top_plans(count=1)[0]
    peak = dict(peak_approach=compare_peak.PEAK_APPROACH, peak_start=compare_peak.PEAK_START,
                peak_end=compare_peak.PEAK_END, peak_multiplier=compare_peak.PEAK_FACTOR)
    with TemporaryDirectory() as tmp:
        for policy in compare_peak.POLICIES:
            folder = Path(tmp) / policy
            outputs = run_batch([plan], range(301, 311), compare_peak.HORIZON, compare_peak.WARMUP,
                                options=dict(peak, controller=policy), workers=args.workers,
                                timeseries=True, demand_log=True)
            rows = [out.row for out in outputs]
            write_csv(folder / "runs.csv", rows[0], rows)
            write_csv(args.output / f"{policy}.csv", rows[0], rows)
            write_csv(folder / "timeseries.csv", TIMESERIES_COLUMNS,
                      (row for out in outputs for row in out.timeseries))
            write_demand_log(folder / "demand.csv", [out.demand_log for out in outputs])
        compare_peak.main(["--fixed", str(Path(tmp) / "fixed"),
                           "--adaptive", str(Path(tmp) / "adaptive"), "--output", str(args.output)])


if __name__ == "__main__":
    main()
