"""Перекрёсток - сценарий лабораторной работы.

Меняйте параметры в ЭТОМ файле и сохраняйте Ctrl+S.
Python автоматически начнёт новый опыт; статистику можно скачать из браузера.
Все расстояния условные. N/E/S/W - сторона, ОТКУДА едет машина.
"""

from functools import lru_cache          # З5: кэш расписания четырёх фаз

SEED = 7
SPEED = 42.0
MIN_GAP = 27.0

# B-2, только --physics acceleration. Разгон 0 → 42 за 3 с.
ACCELERATION = 14.0  # условные единицы расстояния / с²

# 0: внутренняя полоса (налево), 1: средняя (прямо), 2: внешняя (направо).
SIDES = "NESW"
INITIAL_CONNECTIONS = [
    [side, lane, SIDES[(SIDES.index(side) + lane + 1) % 4], lane]
    for side in SIDES
    for lane in range(3)
]

# Средние интервалы поступления (с). Не меняйте до сравнения светофоров.
MEAN_ARRIVAL_SECONDS = {"N": 2.4, "E": 3.2, "S": 2.4, "W": 3.2}
ARRIVALS = {
    side: (lambda rng, t=None, mean=mean: rng.expovariate(1 / mean))
    for side, mean in MEAN_ARRIVAL_SECONDS.items()
}


# Множитель интенсивности спроса (вариант команды 2): интервалы прибытия делятся на него.
demand_scale = 0.95


# B-1: критический интервал (с) для левого поворота при `--physics permissive_left`.
LEFT_CRITICAL_GAP = 4.5

TURN_SHARES = {"left": 0.25, "straight": 0.60, "right": 0.15}


def desired_turn(side, rng):
    """Разыграть желаемый манёвр по долям из сценария."""
    return rng.choices(tuple(TURN_SHARES), weights=tuple(TURN_SHARES.values()))[0]


def choose_lane(side, turn, candidates, queues, rng):
    """Выбрать самую короткую из допустимых очередей."""
    return min(candidates, key=lambda lane: (queues[lane], rng.random()))


# Базовый план. В сериях экспериментов параметры можно переопределять через CLI.
CYCLE = 42
CLEARANCE = 3
G_MIN = 6
G_MAX = 30
DETECTOR_LENGTH = 40
CONTROLLER = "fixed"
NS_GREEN = 18
EW_GREEN = CYCLE - 2 * CLEARANCE - NS_GREEN

# Не разрешаем накладываться основным фазам и убираем нулевые фазы.
assert NS_GREEN > 0 and EW_GREEN > 0 and CLEARANCE >= 0
SIGNAL_MODE = "cycle"  # "cycle" или "off"
LANE_SIGNALS = {}  # например {("N", 0): lambda t: 4 <= t % 42 < 12}
EXTRA_SECTIONS = {}  # например {("E", "right"): lambda t: True}

# З5: схема фаз.
#   two_phase  — исходный цикл NS → всем красный → EW → всем красный;
#   four_phase — у каждого въезда собственная фаза, между фазами CLEARANCE.
PHASE_SCHEMES = ("two_phase", "four_phase")
PHASE_SCHEME = "two_phase"


# З5: расписание четырёх фаз. Доли N:S и E:W делят CYCLE - 4·CLEARANCE
# пропорционально NS_GREEN и EW_GREEN, чтобы длина цикла сохранялась и
# сравнение с двухфазным планом было честным.
@lru_cache(maxsize=64)
def _four_phase_timings_cached(cycle, clearance, ns_green, ew_green):
    usable = cycle - 4 * clearance
    if usable <= 0:
        raise ValueError(
            f"four_phase требует CYCLE > 4*CLEARANCE: CYCLE={cycle}, CLEARANCE={clearance}"
        )
    total = ns_green + ew_green
    if total <= 0:
        raise ValueError("four_phase требует NS_GREEN + EW_GREEN > 0")
    ns_share = ns_green / total
    ns_each = usable * ns_share / 2
    ew_each = usable * (1 - ns_share) / 2
    if ns_each < 6 or ew_each < 6:
        raise ValueError(
            f"four_phase: слишком короткая фаза (N/S {ns_each:.2f} с, "
            f"E/W {ew_each:.2f} с); нужно ≥ 6 с — увеличьте CYCLE или уменьшите CLEARANCE"
        )
    timings, t = [], 0.0
    for side, green_time in (("N", ns_each), ("E", ew_each),
                             ("S", ns_each), ("W", ew_each)):
        timings.append((side, t, t + green_time))
        t += green_time + clearance
    return tuple(timings)


def four_phase_timings(config):
    """Публичное расписание фаз для отчёта и тестов.

    Возвращает кортеж (side, t_start, t_end) в порядке N → E → S → W.
    """
    return _four_phase_timings_cached(
        float(config.CYCLE), float(config.CLEARANCE),
        float(config.NS_GREEN), float(config.EW_GREEN),
    )


def road_green(side, t):
    """Три стадии: NS -> всем красный -> EW -> всем красный (legacy)."""
    phase = t % CYCLE
    if side in ("N", "S"):
        return phase < NS_GREEN
    return NS_GREEN + CLEARANCE <= phase < NS_GREEN + CLEARANCE + EW_GREEN


def signal_for(config, side, lane, turn, t):
    """Общий закон управления для браузера и пакетных экспериментов.

    Все значения берутся из переданной конфигурации, а не из глобальных
    констант. Схема фаз задаётся config.PHASE_SCHEME ("two_phase" |
    "four_phase"). Благодаря этому серия прогонов может менять и план,
    и схему без правки файла.
    """
    if config.SIGNAL_MODE == "off":
        return True

    scheme = getattr(config, "PHASE_SCHEME", "two_phase")
    phase = t % config.CYCLE

    if scheme == "two_phase":
        if side in ("N", "S"):
            road_open = phase < config.NS_GREEN
        else:
            road_open = (config.NS_GREEN + config.CLEARANCE <= phase
                         < config.NS_GREEN + config.CLEARANCE + config.EW_GREEN)
    elif scheme == "four_phase":
        road_open = False
        for s, start, end in four_phase_timings(config):
            if s == side and start <= phase < end:
                road_open = True
                break
    else:
        raise ValueError(
            f"Неизвестная PHASE_SCHEME: {scheme!r}; допустимо {PHASE_SCHEMES}"
        )

    lane_rule = config.LANE_SIGNALS.get((side, lane))
    main = lane_rule(t) if lane_rule else road_open
    extra = config.EXTRA_SECTIONS.get((side, turn))
    return bool(main or (extra(t) if extra else False))

class _ModuleConfig:
    """Ленивый адаптер: атрибуты - текущие значения глобальных имён модуля.

    Нужен, потому что GUI (app.py) загружает scenario.py через exec() в
    отдельный ModuleType без регистрации в sys.modules, поэтому
    sys.modules[__name__] недоступен. globals() всегда указывает на
    module.__dict__ этого файла — и при обычном import, и при exec().
    """

    def __getattr__(self, name):
        try:
            return globals()[name]
        except KeyError:
            raise AttributeError(name) from None


_MODULE_CONFIG = _ModuleConfig()


def green(side, lane, turn, t):
    """GUI-версия общего закона: тот же signal_for, конфигурация — этот модуль."""
    return signal_for(_MODULE_CONFIG, side, lane, turn, t)


# Метрики обязательно нужны для исследования.
COUNT_CONFLICTS = True
COLLECT_STATS = True
