"""Статистика серий прогонов: среднее, s, 95% ДИ по Стьюденту, ДИ парной разности.

ДИ среднего: x̄ ± t(0,975; n−1) · s/√n, где s — выборочное стандартное
отклонение с делителем n − 1. ДИ парной разности — тот же ДИ, построенный по
разностям dᵢ = aᵢ − bᵢ прогонов, выполненных на общих SEED (оба ряда
упорядочены по SEED). Для n < 2 разброс и границы не определены и равны None.
"""

import math
from typing import NamedTuple, Optional, Sequence

# Двусторонний 95% квантиль Стьюдента t(0,975; df) для df = 1..30.
_T975 = (
    12.7062, 4.3027, 3.1824, 2.7764, 2.5706, 2.4469, 2.3646, 2.3060, 2.2622,
    2.2281, 2.2010, 2.1788, 2.1604, 2.1448, 2.1314, 2.1199, 2.1098, 2.1009,
    2.0930, 2.0860, 2.0796, 2.0739, 2.0687, 2.0639, 2.0595, 2.0555, 2.0518,
    2.0484, 2.0452, 2.0423,
)
_Z975 = 1.959964


class Interval(NamedTuple):
    n: int
    mean: float
    std: Optional[float]
    low: Optional[float]
    high: Optional[float]

    @property
    def half_width(self):
        return None if self.low is None else (self.high - self.low) / 2

    def excludes_zero(self):
        """True, если ДИ определён и не содержит 0 (разность значима на уровне 5%)."""
        return self.low is not None and (self.low > 0 or self.high < 0)


def t_critical(df):
    """t(0,975; df): таблица для df <= 30, далее разложение Корниша–Фишера."""
    if df < 1:
        raise ValueError("число степеней свободы должно быть >= 1")
    if df <= len(_T975):
        return _T975[df - 1]
    z = _Z975
    return z + (z**3 + z) / (4 * df) + (5 * z**5 + 16 * z**3 + 3 * z) / (96 * df**2)


def mean(values):
    values = list(values)
    if not values:
        raise ValueError("пустая выборка")
    return math.fsum(values) / len(values)


def stdev(values):
    """Выборочное стандартное отклонение s (делитель n − 1); при n < 2 — None."""
    values = list(values)
    n = len(values)
    if n < 2:
        return None
    m = mean(values)
    return math.sqrt(math.fsum((v - m) ** 2 for v in values) / (n - 1))


def confidence_interval(values) -> Interval:
    """Среднее, s и 95% ДИ x̄ ± t(0,975; n−1)·s/√n."""
    values = list(values)
    n, m = len(values), mean(values)
    s = stdev(values)
    if s is None:
        return Interval(n, m, None, None, None)
    half = t_critical(n - 1) * s / math.sqrt(n)
    return Interval(n, m, s, m - half, m + half)


def differences(a: Sequence[float], b: Sequence[float]):
    """Попарные разности aᵢ − bᵢ; ряды должны быть согласованы по SEED."""
    a, b = list(a), list(b)
    if len(a) != len(b):
        raise ValueError(f"длины рядов различаются: {len(a)} и {len(b)}")
    return [x - y for x, y in zip(a, b)]


def paired_difference_interval(a: Sequence[float], b: Sequence[float]) -> Interval:
    """95% ДИ среднего парной разности a − b."""
    return confidence_interval(differences(a, b))


def metric_values(rows, metric):
    """Значения показателя по строкам run_once; пустое значение — ошибка, а не пропуск."""
    values = [r[metric] for r in rows]
    if any(v is None for v in values):
        raise ValueError(f"показатель {metric!r} не заполнен в части строк")
    return values


def paired_metric_interval(rows_a, rows_b, metric) -> Interval:
    """ДИ разности показателя между планами; строки сопоставляются по SEED."""
    by_seed_b = {r["seed"]: r for r in rows_b}
    seeds = [r["seed"] for r in rows_a]
    if len(set(seeds)) != len(seeds) or set(seeds) != set(by_seed_b):
        raise ValueError("наборы SEED планов не совпадают")
    return paired_difference_interval(
        metric_values(rows_a, metric),
        metric_values([by_seed_b[s] for s in seeds], metric),
    )
