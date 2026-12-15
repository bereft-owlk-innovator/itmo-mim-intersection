"""T-34: оценка размера серии и проверка на независимых прогонах."""

import argparse
import csv
from pathlib import Path

from stats import confidence_interval, t_critical


TARGET_HALF_WIDTH_SEC = 1.0


def delays(path):
    values = {}
    with path.open(newline="", encoding="utf-8") as source:
        for row in csv.DictReader(source):
            seed = int(row["seed"])
            if seed in values:
                raise ValueError(f"{path}: повторный SEED {seed}")
            values[seed] = float(row["accumulated_delay_machine_sec"]) / int(row["generated"])
    return values


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pilot", type=Path)
    parser.add_argument("validation", type=Path)
    args = parser.parse_args(argv)
    try:
        pilot_values = delays(args.pilot)
        validation_values = delays(args.validation)
    except (OSError, KeyError, ValueError, ZeroDivisionError) as error:
        parser.error(str(error))
    if len(pilot_values) < 2:
        parser.error("Для оценки разброса нужно хотя бы два пилотных прогона")
    if pilot_values.keys() & validation_values.keys():
        parser.error("Пилотная и проверочная серии должны использовать разные SEED")
    pilot = confidence_interval(pilot_values.values())
    n = 2
    while n < (t_critical(n - 1) * pilot.std / TARGET_HALF_WIDTH_SEC) ** 2:
        n += 1
    validation = [validation_values[seed] for seed in sorted(validation_values)]
    if len(validation) < n:
        parser.error(f"Для проверки нужно {n} независимых прогонов")
    verified = confidence_interval(validation[:n])
    full_validation = confidence_interval(validation)
    for label, interval in (("pilot", pilot), ("validation", verified), ("full validation", full_validation)):
        print(f"{label}: n={interval.n}, mean={interval.mean:.3f}, s={interval.std:.3f}, "
              f"95% CI [{interval.low:.3f}, {interval.high:.3f}], half-width={interval.half_width:.3f} s")
    outcome = "цель достигнута" if verified.half_width <= TARGET_HALF_WIDTH_SEC else "цель не достигнута"
    print(f"n={n}: {outcome}")


if __name__ == "__main__":
    main()
