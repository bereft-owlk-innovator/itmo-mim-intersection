"""Тепловая карта целевой функции задания 4.

Целевая функция:
    минимизировать среднюю накопленную задержку
    accumulated_delay_machine_sec по прогонам серии.

Ограничение (согласно report/task4_preregistration.md:82–86):
    только минимальный зелёный MIN_GREEN = 6 с для каждого направления.
    Оно уже гарантируется конструктором batch_runs.Plan, поэтому все
    90 точек сетки допустимы. Ограничение на рост очереди снято поправкой
    к предрегистрации и здесь не применяется.

Сетка:
    CYCLE = 30..120 с шагом 10
    доля NS = 0.30..0.70 с шагом 0.05 от CYCLE - 2*CLEARANCE

По умолчанию:
    T = 3600 с, W = 300 с, 3 SEED на точку (201-203), demand_scale = 0.95.
"""

import argparse
import csv
import sys
from pathlib import Path

import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from batch_runs import (  # noqa: E402
    MIN_GREEN,
    evaluate,
    evaluate_grid,
    grid_plans,
    make_plan,
    parse_seeds,
)

SIDES = "NESW"


def mean_or_none(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def aggregate(rows):
    keys = [
        "accumulated_delay_machine_sec",
        "mean_queue_after_warmup",
        "max_queue_after_warmup",
        "delay_completed_sec",
        "conflicts",
    ]
    for side in SIDES:
        keys += [
            f"mean_queue_{side}",
            f"max_queue_{side}",
            f"accumulated_delay_{side}_machine_sec",
        ]
    return {key: mean_or_none([r[key] for r in rows]) for key in keys}


def plan_share(plan):
    usable = plan.cycle - 2 * plan.clearance
    return plan.ns_green / usable


def plan_is_admissible(plan):
    """Единственное ограничение — минимальный зелёный, уже проверяемый Plan."""
    return plan.ns_green >= MIN_GREEN and plan.ew_green >= MIN_GREEN


def build_results(plans, rows):
    by_plan = {}
    for row in rows:
        by_plan.setdefault(row["plan_id"], []).append(row)

    results = []
    for plan in plans:
        plan_rows = by_plan.get(plan.plan_id, [])
        agg = aggregate(plan_rows)
        results.append(
            {
                "plan": plan,
                "cycle": plan.cycle,
                "share": round(plan_share(plan), 6),
                "ns_green": plan.ns_green,
                "ew_green": plan.ew_green,
                "clearance": plan.clearance,
                "objective": agg["accumulated_delay_machine_sec"],
                "valid": plan_is_admissible(plan),
                "agg": agg,
                "rank": None,
            }
        )
    return results


def make_plot(results, base_plan, args, out_png, out_pdf):
    cycles = sorted({r["cycle"] for r in results})
    shares = sorted({round(r["share"], 2) for r in results})

    z = np.full((len(shares), len(cycles)), np.nan)
    for r in results:
        i = shares.index(round(r["share"], 2))
        j = cycles.index(r["cycle"])
        z[i, j] = r["objective"] if r["objective"] is not None else np.nan

    dx = (cycles[1] - cycles[0]) / 2 if len(cycles) > 1 else 5
    x_edges = [cycles[0] - dx] + [
        (cycles[i] + cycles[i + 1]) / 2 for i in range(len(cycles) - 1)
    ] + [cycles[-1] + dx]

    dy = (shares[1] - shares[0]) / 2 if len(shares) > 1 else 0.025
    y_edges = [shares[0] - dy] + [
        (shares[i] + shares[i + 1]) / 2 for i in range(len(shares) - 1)
    ] + [shares[-1] + dy]

    fig, ax = plt.subplots(figsize=(10.5, 6.2), dpi=160)
    mesh = ax.pcolormesh(x_edges, y_edges, z, shading="flat", cmap="viridis")
    cbar = fig.colorbar(mesh, ax=ax)
    cbar.set_label("Накопленная задержка, маш.-с")

    # Недопустимых точек нет: ограничение MIN_GREEN выполняется для всей сетки.
    invalid = [r for r in results if not r["valid"]]
    if invalid:
        ax.scatter(
            [r["cycle"] for r in invalid],
            [r["share"] for r in invalid],
            marker="x",
            c="red",
            s=55,
            linewidths=1.4,
            label="недопустимые точки",
            zorder=4,
        )

    base_share = plan_share(base_plan)
    ax.scatter(
        [base_plan.cycle],
        [base_share],
        marker="*",
        s=320,
        c="white",
        edgecolors="black",
        linewidths=1.4,
        label="базовый план",
        zorder=6,
    )

    top = sorted(
        [r for r in results if r["valid"] and r["objective"] is not None],
        key=lambda r: r["objective"],
    )[:3]

    if top:
        ax.scatter(
            [r["cycle"] for r in top],
            [r["share"] for r in top],
            s=190,
            facecolors="none",
            edgecolors="red",
            linewidths=2.0,
            label="топ-3",
            zorder=7,
        )
        for rank, r in enumerate(top, 1):
            ax.annotate(
                str(rank),
                (r["cycle"], r["share"]),
                textcoords="offset points",
                xytext=(7, 7),
                fontsize=11,
                fontweight="bold",
                color="red",
                zorder=8,
            )

    ax.set_xlabel("CYCLE, с")
    ax.set_ylabel("Доля зелёного NS от CYCLE − 2·CLEARANCE")
    ax.set_title(
        "Целевая функция: накопленная задержка\n"
        f"T={args.seconds} с, W={args.warmup} с, "
        f"seeds={args.seeds}, demand_scale={args.demand_scale}\n"
        f"ограничение: только min-green = {MIN_GREEN} с"
    )
    ax.set_xticks(cycles)
    ax.set_yticks([round(s, 2) for s in shares])
    ax.grid(True, color="white", linewidth=0.5, alpha=0.6)
    ax.legend(loc="upper right", framealpha=0.95)

    fig.tight_layout()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, bbox_inches="tight")
    fig.savefig(out_pdf, bbox_inches="tight")
    plt.close(fig)

    return top, base_share


def write_csv(path, results, base_plan, base_agg, base_share, top):
    top_ids = {r["plan"].plan_id: r["rank"] for r in top}
    path.parent.mkdir(parents=True, exist_ok=True)

    fields = [
        "is_base",
        "cycle",
        "share_ns",
        "ns_green",
        "ew_green",
        "clearance",
        "objective_accumulated_delay_machine_sec",
        "valid",
        "violations",
        "rank",
        "plan_id",
    ]

    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()

        for r in results:
            writer.writerow(
                {
                    "is_base": False,
                    "cycle": r["cycle"],
                    "share_ns": r["share"],
                    "ns_green": r["ns_green"],
                    "ew_green": r["ew_green"],
                    "clearance": r["clearance"],
                    "objective_accumulated_delay_machine_sec": r["objective"],
                    "valid": r["valid"],
                    "violations": "",
                    "rank": top_ids.get(r["plan"].plan_id, ""),
                    "plan_id": r["plan"].plan_id,
                }
            )

        writer.writerow(
            {
                "is_base": True,
                "cycle": base_plan.cycle,
                "share_ns": round(base_share, 6),
                "ns_green": base_plan.ns_green,
                "ew_green": base_plan.ew_green,
                "clearance": base_plan.clearance,
                "objective_accumulated_delay_machine_sec": base_agg[
                    "accumulated_delay_machine_sec"
                ],
                "valid": plan_is_admissible(base_plan),
                "violations": "",
                "rank": "",
                "plan_id": base_plan.plan_id,
            }
        )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seconds", type=int, default=3600)
    p.add_argument("--warmup", type=int, default=300)
    p.add_argument("--seeds", default="201-203")
    p.add_argument("--demand-scale", type=float, default=0.95)
    p.add_argument("--workers", type=int, default=None)
    args = p.parse_args()

    seeds = parse_seeds(args.seeds)
    base_plan = make_plan()
    plans = grid_plans(clearance=base_plan.clearance)

    print(f"Планов в сетке: {len(plans)}")
    print(f"SEED: {seeds}")
    print(f"T={args.seconds}, W={args.warmup}, demand_scale={args.demand_scale}")
    print(f"Ограничение: только MIN_GREEN={MIN_GREEN} с")

    rows = evaluate_grid(
        plans, seeds, T=args.seconds, W=args.warmup,
        demand_scale=args.demand_scale, workers=args.workers,
    )
    base_rows = evaluate(
        base_plan, seeds, T=args.seconds, W=args.warmup,
        demand_scale=args.demand_scale, workers=args.workers,
    )

    results = build_results(plans, rows)

    valid = sorted(
        [r for r in results if r["valid"] and r["objective"] is not None],
        key=lambda r: r["objective"],
    )
    for rank, r in enumerate(valid[:3], 1):
        r["rank"] = rank

    base_agg = aggregate(base_rows)

    out_png = ROOT / "report" / "fig" / "heatmap_objective_cycle_share.png"
    out_pdf = ROOT / "report" / "fig" / "heatmap_objective_cycle_share.pdf"
    out_csv = ROOT / "results" / "heatmap_grid.csv"

    top, base_share = make_plot(results, base_plan, args, out_png, out_pdf)
    write_csv(out_csv, results, base_plan, base_agg, base_share, top)

    print(f"\nСохранено: {out_png}")
    print(f"Сохранено: {out_pdf}")
    print(f"Сохранено: {out_csv}")
    print(f"Допустимых точек: {sum(r['valid'] for r in results)} из {len(results)}")

    print("\nБазовый план:")
    print(
        f"  CYCLE={base_plan.cycle}, NS_GREEN={base_plan.ns_green}, "
        f"EW_GREEN={base_plan.ew_green}, CLEARANCE={base_plan.clearance}, "
        f"доля NS={base_share:.3f}"
    )
    print(
        f"  задержка={base_agg['accumulated_delay_machine_sec']:.3f} маш.-с, "
        f"допустим={plan_is_admissible(base_plan)}"
    )

    print("\nТоп-3 допустимых планов:")
    for r in top:
        print(
            f"  {r['rank']}. CYCLE={r['cycle']}, NS_GREEN={r['ns_green']}, "
            f"EW_GREEN={r['ew_green']}, доля NS={r['share']:.3f}, "
            f"задержка={r['objective']:.3f} маш.-с"
        )


if __name__ == "__main__":
    main()
