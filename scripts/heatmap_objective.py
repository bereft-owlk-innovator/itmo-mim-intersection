#!/usr/bin/env python3
"""Тепловая карта целевой функции задания 4.

Целевая функция:
    минимизировать среднюю накопленную задержку
    accumulated_delay_machine_sec по прогонам серии.

Ограничение (интерпретация команды):
    для каждого въезда СРЕДНЯЯ (по SEED) очередь в последней четверти прогона
    не должна превышать СРЕДНЮЮ очередь во второй четверти:
        queue_mean_last_quarter_<side> <= queue_mean_second_quarter_<side>.
    Проверка выполняется по агрегированным значениям, а не по каждому SEED
    отдельно — это допущение зафиксировано в отчёте.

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

import scenario  # noqa: E402
from batch_runs import (  # noqa: E402
    evaluate,
    evaluate_grid,
    grid_plans,
    make_plan,
    parse_seeds,
)

SIDES = "NESW"


# ---------------------------------------------------------------------------
# агрегация и проверки
# ---------------------------------------------------------------------------
def mean_or_none(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def aggregate(rows):
    """Средние показатели по серии прогонов одного плана."""
    keys = [
        "accumulated_delay_machine_sec",
        "mean_queue_after_warmup",
        "max_queue_after_warmup",
        "delay_completed_sec",
        "conflicts",
        "queue_mean_second_quarter",
        "queue_mean_last_quarter",
    ]
    for side in SIDES:
        keys += [
            f"queue_mean_second_quarter_{side}",
            f"queue_mean_last_quarter_{side}",
            f"mean_queue_{side}",
            f"max_queue_{side}",
            f"accumulated_delay_{side}_machine_sec",
        ]
    return {key: mean_or_none([r[key] for r in rows]) for key in keys}


def plan_share(plan):
    usable = plan.cycle - 2 * plan.clearance
    return plan.ns_green / usable if usable > 0 else float("nan")


def violations_for(agg):
    """Проверка ограничения по очередям. Возвращает список сторон с нарушением."""
    bad = []
    for side in SIDES:
        last = agg[f"queue_mean_last_quarter_{side}"]
        second = agg[f"queue_mean_second_quarter_{side}"]
        if last is not None and second is not None and last > second + 1e-9:
            bad.append(side)
    return bad


def build_results(plans, rows):
    by_plan = {}
    for row in rows:
        by_plan.setdefault(row["plan_id"], []).append(row)

    results = []
    for plan in plans:
        plan_rows = by_plan.get(plan.plan_id, [])
        agg = aggregate(plan_rows)
        bad = violations_for(agg)
        results.append(
            {
                "plan": plan,
                "cycle": plan.cycle,
                "share": round(plan_share(plan), 6),
                "ns_green": plan.ns_green,
                "ew_green": plan.ew_green,
                "clearance": plan.clearance,
                "objective": agg["accumulated_delay_machine_sec"],
                "valid": not bad,
                "violations": bad,
                "agg": agg,
                "rank": None,
            }
        )
    return results


# ---------------------------------------------------------------------------
# безопасный поиск ближайшего индекса (вместо shares.index(round(...)))
# ---------------------------------------------------------------------------
def nearest_index(values, target):
    """Индекс элемента values, ближайшего к target (по модулю)."""
    return min(range(len(values)), key=lambda k: abs(values[k] - target))


# ---------------------------------------------------------------------------
# визуализация
# ---------------------------------------------------------------------------
def make_plot(results, base_plan, base_agg, base_bad, args, out_png, out_pdf):
    cycles = sorted({r["cycle"] for r in results})
    shares = sorted({round(r["share"], 2) for r in results})

    z = np.full((len(shares), len(cycles)), np.nan)
    valid_mask = np.zeros_like(z, dtype=bool)

    for r in results:
        i = nearest_index(shares, round(r["share"], 2))
        j = cycles.index(r["cycle"])
        if r["objective"] is not None:
            z[i, j] = r["objective"]
            valid_mask[i, j] = bool(r["valid"])

    # границы ячеек pcolormesh
    dx = (cycles[1] - cycles[0]) / 2 if len(cycles) > 1 else 5
    x_edges = (
        [cycles[0] - dx]
        + [(cycles[i] + cycles[i + 1]) / 2 for i in range(len(cycles) - 1)]
        + [cycles[-1] + dx]
    )
    dy = (shares[1] - shares[0]) / 2 if len(shares) > 1 else 0.025
    y_edges = (
        [shares[0] - dy]
        + [(shares[i] + shares[i + 1]) / 2 for i in range(len(shares) - 1)]
        + [shares[-1] + dy]
    )

    masked = np.ma.masked_where(~valid_mask, z)

    fig, ax = plt.subplots(figsize=(10.5, 6.4), dpi=160)
    ax.set_facecolor("#d9d9d9")

    mesh = ax.pcolormesh(x_edges, y_edges, masked, shading="flat", cmap="viridis")

    # контурные линии с подписями уровней — для читаемости «оврага» минимума
    if len(cycles) >= 2 and len(shares) >= 2:
        X, Y = np.meshgrid(cycles, shares)
        valid_z = np.where(valid_mask, z, np.nan)
        try:
            cs = ax.contour(
                X, Y, valid_z, levels=8,
                colors="white", linewidths=0.6, alpha=0.75,
            )
            ax.clabel(cs, inline=True, fontsize=8, fmt="%g")
        except ValueError:
            # недостаточно различных значений для 8 уровней — пропускаем
            pass

    cbar = fig.colorbar(mesh, ax=ax)
    cbar.set_label("Накопленная задержка, маш.-с\n(меньше — лучше)")

    # отметка значения базового плана на colorbar
    base_value = base_agg["accumulated_delay_machine_sec"]
    if base_value is not None:
        cbar.ax.axhline(
            base_value,
            color="black",
            linestyle="--",
            linewidth=1.5,
        )
        cbar.ax.text(
            cbar.ax.get_xlim()[1],
            base_value,
            f"  базовый: {base_value:.0f}",
            va="center",
            ha="left",
            fontsize=8,
            color="black",
        )

    # недопустимые точки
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

    # базовый план (звезда)
    base_share = plan_share(base_plan)
    ax.scatter(
        [base_plan.cycle],
        [base_share],
        marker="*",
        s=320,
        c="white",
        edgecolors="black",
        linewidths=1.4,
        label="базовый план (вне сетки)",
        zorder=6,
    )

    # топ-3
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
        f"seeds={args.seeds}, demand_scale={args.demand_scale}"
    )
    ax.set_xticks(cycles)
    ax.set_yticks([round(s, 2) for s in shares])
    ax.grid(True, color="white", linewidth=0.5, alpha=0.6)
    ax.legend(loc="best", framealpha=0.95)

    fig.tight_layout()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, bbox_inches="tight")
    fig.savefig(out_pdf, bbox_inches="tight")
    plt.close(fig)

    return top, base_share


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------
def write_csv(path, results, base_plan, base_agg, base_bad, base_share, top):
    top_ids = {r["plan"].plan_id: r["rank"] for r in top}
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "is_base",
        "on_grid",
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
                    "on_grid": True,
                    "cycle": r["cycle"],
                    "share_ns": r["share"],
                    "ns_green": r["ns_green"],
                    "ew_green": r["ew_green"],
                    "clearance": r["clearance"],
                    "objective_accumulated_delay_machine_sec": r["objective"],
                    "valid": r["valid"],
                    "violations": ",".join(r["violations"]),
                    "rank": top_ids.get(r["plan"].plan_id, ""),
                    "plan_id": r["plan"].plan_id,
                }
            )
        writer.writerow(
            {
                "is_base": True,
                "on_grid": False,  # базовый план CYCLE=42 не кратен 10
                "cycle": base_plan.cycle,
                "share_ns": round(base_share, 6),
                "ns_green": base_plan.ns_green,
                "ew_green": base_plan.ew_green,
                "clearance": base_plan.clearance,
                "objective_accumulated_delay_machine_sec": base_agg[
                    "accumulated_delay_machine_sec"
                ],
                "valid": not base_bad,
                "violations": ",".join(base_bad),
                "rank": "",
                "plan_id": base_plan.plan_id,
            }
        )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seconds", type=int, default=3600, help="T, модельные секунды")
    p.add_argument("--warmup", type=int, default=300, help="W, модельные секунды")
    p.add_argument(
        "--seeds", default="201-203",
        help="SEED или диапазон, например 201-203",
    )
    p.add_argument(
        "--demand-scale", type=float, default=0.95,
        help="множитель спроса варианта команды; для варианта 2 — 0.95",
    )
    p.add_argument("--workers", type=int, default=None, help="число процессов")
    args = p.parse_args()

    seeds = parse_seeds(args.seeds)
    base_plan = make_plan()
    plans = grid_plans(clearance=base_plan.clearance)

    print(f"Планов в сетке: {len(plans)}")
    print(f"SEED: {seeds}")
    print(f"T={args.seconds}, W={args.warmup}, demand_scale={args.demand_scale}")

    rows = evaluate_grid(
        plans,
        seeds,
        T=args.seconds,
        W=args.warmup,
        demand_scale=args.demand_scale,
        workers=args.workers,
    )
    base_rows = evaluate(
        base_plan,
        seeds,
        T=args.seconds,
        W=args.warmup,
        demand_scale=args.demand_scale,
        workers=args.workers,
    )

    results = build_results(plans, rows)
    valid = sorted(
        [r for r in results if r["valid"] and r["objective"] is not None],
        key=lambda r: r["objective"],
    )
    for rank, r in enumerate(valid[:3], 1):
        r["rank"] = rank

    base_agg = aggregate(base_rows)
    base_bad = violations_for(base_agg)

    out_png = ROOT / "report" / "fig" / "heatmap_objective_cycle_share.png"
    out_pdf = ROOT / "report" / "fig" / "heatmap_objective_cycle_share.pdf"
    out_csv = ROOT / "results" / "heatmap_grid.csv"

    top, base_share = make_plot(
        results, base_plan, base_agg, base_bad, args, out_png, out_pdf
    )
    write_csv(out_csv, results, base_plan, base_agg, base_bad, base_share, top)

    print(f"\nСохранено: {out_png}")
    print(f"Сохранено: {out_pdf}")
    print(f"Сохранено: {out_csv}")

    print("\nБазовый план:")
    print(
        f"  CYCLE={base_plan.cycle}, NS_GREEN={base_plan.ns_green}, "
        f"EW_GREEN={base_plan.ew_green}, CLEARANCE={base_plan.clearance}, "
        f"доля NS={base_share:.3f}"
    )
    print(
        f"  задержка={base_agg['accumulated_delay_machine_sec']:.3f} маш.-с, "
        f"допустим={not base_bad}"
    )
    print(
        "  примечание: CYCLE=42 не кратен шагу сетки 10, поэтому базовый план "
        "находится ВНЕ узлов перебора — это учтено в CSV (on_grid=False) и в легенде рисунка."
    )
    if base_bad:
        print(f"  нарушения ограничения: {', '.join(base_bad)}")

    print("\nТоп-3 допустимых планов:")
    for r in top:
        print(
            f"  {r['rank']}. CYCLE={r['cycle']}, NS_GREEN={r['ns_green']}, "
            f"EW_GREEN={r['ew_green']}, доля NS={r['share']:.3f}, "
            f"задержка={r['objective']:.3f} маш.-с"
        )


if __name__ == "__main__":
    main()
