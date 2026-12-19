"""Парные сравнения J по двум готовым сериям T-45 с одинаковым спросом."""

import csv
from pathlib import Path

import scenario
from batch_runs import make_plan
from scripts.holdout import HOLDOUT_SEEDS, OBJECTIVE, ROOT, T, W, pick_top_plans
from stats import differences, confidence_interval



def read_series(path: Path, physics, plans):
    runs = {plan.plan_id: {} for plan in plans}
    generated = {}
    with path.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            plan_id, seed = row["plan_id"], int(row["seed"])
            if (row["physics"] != physics or int(row["T"]) != T or int(row["W"]) != W
                    or row["controller"] != "fixed" or row["phase_scheme"] != "two_phase"
                    or row["peak_approach"] or float(row["demand_scale"]) != scenario.demand_scale):
                raise ValueError(f"{path}: неверная конфигурация T-45")
            if plan_id not in runs or seed in runs[plan_id]:
                raise ValueError(f"{path}: неизвестный план или повтор {plan_id}, SEED {seed}")
            runs[plan_id][seed] = float(row[OBJECTIVE])
            count = int(row["generated"])
            if generated.setdefault(seed, count) != count:
                raise ValueError(f"{path}: разный входной спрос при SEED {seed}")
    if any(set(group) != set(HOLDOUT_SEEDS) for group in runs.values()):
        raise ValueError(f"{path}: ожидалось по одной строке на каждый план и SEED 931–960")
    return [[runs[p.plan_id][s] for s in HOLDOUT_SEEDS] for p in plans], generated


def interval(series):
    ci = confidence_interval(series)
    return f"{ci.mean:.0f} [{ci.low:.0f}; {ci.high:.0f}]"


def main():
    plans = (make_plan(), *pick_top_plans())
    original, demand0 = read_series(ROOT / "results/recheck/runs_holdout.csv", "", plans)
    bonus, demand1 = read_series(ROOT / "results/recheck/runs_holdout-acceleration.csv", "acceleration", plans)
    if demand0 != demand1:
        raise ValueError("Число прибывших на общих SEED различается")
    print("J, маш·с. Среднее и 95% ДИ по 30 парным разностям.")
    shifts = [differences(b, a) for a, b in zip(original, bonus)]
    for i, plan in enumerate(plans):
        print(plan.plan_id)
        print("  С разгоном минус без разгона", interval(shifts[i]))
        if i:
            print("  Изменение разности с базовым", interval(differences(shifts[i], shifts[0])))
        if i > 1:
            print("  План минус BEST_PLAN без разгона", interval(differences(original[i], original[1])))
            print("  План минус BEST_PLAN с разгоном", interval(differences(bonus[i], bonus[1])))


if __name__ == "__main__":
    main()
