"""Модель без веб-зависимостей: геометрия, очереди, движение, метрики."""

from collections import deque
from dataclasses import dataclass
import math
import random

from pet import PostEncroachment, crossing_distances

SIDES = "NESW"
TURNS = ("left", "straight", "right")
STOP = 364.0
CHANGE = 150.0
STAGE_ORDER = {"approach": 0, "crossing": 1, "exit": 2}
DISTANCE_EPS = 1e-9
EXIT_LENGTH = 364.0
CONFLICT_RADIUS = 15.0  # расстояние между центрами, меньше которого пара считается конфликтом
# Пологается, что порядок жестко зафиксирован...
GREEN_PHASES = {
    "two_phase": ("NS", "EW"),
    "four_phase": ("N", "E", "S", "W")
}


class _StoredRandom:
    def __init__(self, values):
        self._values = iter(values)

    def random(self):
        try:
            return next(self._values)
        except StopIteration as exc:
            raise RuntimeError(
                "Для выбора полосы заранее не хватило случайных значений"
            ) from exc


def rotate(x, y, side):
    for _ in range(SIDES.index(side)):
        x, y = -y, x
    return [500 + x, 500 + y]


def node(side, lane, incoming=True):
    return rotate((-1 if incoming else 1) * (16 + 32 * lane), -96, side)


def destination(side, turn):
    return SIDES[(SIDES.index(side) + {"left": 1, "straight": 2, "right": 3}[turn]) % 4]


def turn_for(source, target):
    return {1: "left", 2: "straight", 3: "right"}.get(
        (SIDES.index(target) - SIDES.index(source)) % 4
    )


def default_connections():
    return [
        [s, lane, destination(s, turn), lane]
        for s in SIDES
        for lane, turn in enumerate(TURNS)
    ]


def validate_connections(connections):
    if not isinstance(connections, list) or len(connections) > 108:
        raise ValueError("Ожидается список, не более 108 связей")
    result = []
    for item in connections:
        if not isinstance(item, list) or len(item) != 4:
            raise ValueError("Связь: [сторона, полоса, сторона, полоса]")
        a, i, b, j = item
        if (
            a not in SIDES
            or b not in SIDES
            or a == b
            or type(i) is not int
            or type(j) is not int
            or i not in range(3)
            or j not in range(3)
        ):
            raise ValueError("Недопустимые вершины графа")
        if item not in result:
            result.append(item)
    return result


class Route:
    def __init__(self, connection):
        self.key = tuple(connection)
        a, i, b, j = connection
        p, q = node(a, i), node(b, j, False)
        # Касательные направлены вдоль входящей и выходящей полос.
        inward = rotate(0, 1, a)
        outward = rotate(0, -1, b)
        control = min(135, math.dist(p, q) * 0.6)
        c = [p[k] + (inward[k] - 500) * control for k in range(2)]
        d = [q[k] - (outward[k] - 500) * control for k in range(2)]
        self.points, self.lengths = [], [0.0]
        for n in range(81):
            u, v = n / 80, 1 - n / 80
            point = [
                v**3 * p[k] + 3 * v * v * u * c[k] + 3 * v * u * u * d[k] + u**3 * q[k]
                for k in range(2)
            ]
            if self.points:
                self.lengths.append(
                    self.lengths[-1] + math.dist(point, self.points[-1])
                )
            self.points.append(point)
        self.length = self.lengths[-1]

    def position(self, distance):
        import bisect

        index = min(79, max(0, bisect.bisect_right(self.lengths, distance) - 1))
        a, b = self.points[index : index + 2]
        portion = max(
            0,
            min(
                1,
                (distance - self.lengths[index])
                / (self.lengths[index + 1] - self.lengths[index]),
            ),
        )
        return [a[k] + (b[k] - a[k]) * portion for k in range(2)], math.atan2(
            b[1] - a[1], b[0] - a[0]
        )

    def distance(self, route):
        def segments(points): return zip(points, points[1:])
        def segment_distance_squared(a1, a2, b1, b2):
            eps = 1e-12

            ux = a2[0] - a1[0]
            uy = a2[1] - a1[1]

            vx = b2[0] - b1[0]
            vy = b2[1] - b1[1]

            wx = a1[0] - b1[0]
            wy = a1[1] - b1[1]

            a = ux * ux + uy * uy
            b = ux * vx + uy * vy
            c = vx * vx + vy * vy
            d = ux * wx + uy * wy
            e = vx * wx + vy * wy

            if a <= eps:
                # Первый отрезок вырожден в точку
                s = 0.0
                t = e / c if c > eps else 0.0

                if t < 0.0:
                    t = 0.0
                elif t > 1.0:
                    t = 1.0

            elif c <= eps:
                # Второй отрезок вырожден в точку
                t = 0.0
                s = -d / a

                if s < 0.0:
                    s = 0.0
                elif s > 1.0:
                    s = 1.0

            else:
                denom = a * c - b * b

                if denom > eps:
                    s = (b * e - c * d) / denom

                    if s < 0.0:
                        s = 0.0
                    elif s > 1.0:
                        s = 1.0
                else:
                    # Почти параллельны
                    s = 0.0

                t = b * s + e

                if t < 0.0:
                    t = 0.0
                    s = -d / a

                    if s < 0.0:
                        s = 0.0
                    elif s > 1.0:
                        s = 1.0

                elif t > c:
                    t = 1.0
                    s = (b - d) / a

                    if s < 0.0:
                        s = 0.0
                    elif s > 1.0:
                        s = 1.0

                else:
                    t /= c

            dx = wx + s * ux - t * vx
            dy = wy + s * uy - t * vy

            return dx * dx + dy * dy

        best = float('inf')
        for a1, a2 in segments(self.points):
            for b1, b2 in segments(route.points):
                d = segment_distance_squared(a1, a2, b1, b2)
                if d < best:
                    best = d
                    if best <= 1e-12:
                        return 0.0

        return math.sqrt(best)


@dataclass
class Car:
    id: int
    side: str
    turn: str
    born: float
    lane: int = 1
    chosen: bool = False
    stage: str = "approach"
    s: float = 0.0
    speed: float = 0.0
    delay: float = 0.0
    route: Route | None = None
    lane_tiebreakers: tuple = ()
    trajectory_pick: float = 0.0


class Simulation:
    def __init__(self, config, connections=None):
        if not math.isfinite(config.SPEED) or config.SPEED <= 0:
            raise ValueError("SPEED должен быть положительным")
        if not math.isfinite(config.MIN_GAP) or config.MIN_GAP < 20:
            raise ValueError("MIN_GAP должен быть не меньше 20")
        self.acceleration = None
        if getattr(config, "PHYSICS", None) == "acceleration":
            self.acceleration = config.ACCELERATION
            if not math.isfinite(self.acceleration) or self.acceleration <= 0:
                raise ValueError("ACCELERATION должно быть конечным и положительным")
        self.config = config
        self.arrival_rngs = {
            side: random.Random(config.SEED * 1000 + index)
            for index, side in enumerate(SIDES)
        }
        self.maneuver_rng = random.Random(config.SEED * 1000 + 4)
        self.lane_rng = random.Random(config.SEED * 1000 + 5)
        self.trajectory_rng = random.Random(config.SEED * 1000 + 6)
        self.time = 0.0
        self.phase = GREEN_PHASES[getattr(config, "PHASE_SCHEME", "two_phase")][0]
        self.phase_started_at = self.time
        self.cars = []
        self.pending = {s: deque() for s in SIDES}
        self.next_arrival = {s: self.interval(s, self.time) for s in SIDES}
        self.generated = self.completed = self.conflicts = 0
        self.total_delay = self.total_travel = 0.0
        # Завершившие поездку: (въезд, момент появления, задержка); только при config.RECORD_FINISHED.
        self.finished = []
        self.contact_pairs = set()
        self.colliding = set()
        self.history = deque(maxlen=900)
        # Для прогонов длиннее ~10 мин лимит снимается через config.DEMAND_LOG_LIMIT = None.
        self.demand_log = deque(maxlen=getattr(config, "DEMAND_LOG_LIMIT", 900))
        self.next_sample = 0.0
        self.set_connections(
            getattr(config, "INITIAL_CONNECTIONS", default_connections())
            if connections is None
            else connections
        )
        # Проверяем сигналы сразу, чтобы ошибка показывалась при загрузке.
        self.signals()

    def interval(self, side, t=None):
        if t is None:
            t = self.time
        value = float(self.config.ARRIVALS[side](self.arrival_rngs[side], t))
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"Интервал {side} должен быть конечным и > 0")
        return max(0.05, value)

    def get_conflicting_connections(self):
        config = self.config
        routes_by_side = {s: [] for s in SIDES}
        for (s, _, _, _), r in self.routes.items():
            routes_by_side[s].append(r)

        scheme = getattr(config, "PHASE_SCHEME", "two_phase")
        n = 1 if config.SIGNAL_MODE == "off" else 2 if scheme == "two_phase" else 4 if scheme == "four_phase" else None
        if n is None:
            raise ValueError(
                f"Неизвестная PHASE_SCHEME: {scheme!r}; допустимо {config.PHASE_SCHEMES}"
            )
        conflicts_sides = [(SIDES[i1], SIDES[i2]) for i1 in range(len(SIDES)) for i2 in range(i1, len(SIDES)) if i1 % n == i2 % n]

        result = []
        for s1, s2 in conflicts_sides:
            result += [(r1.key, r2.key) for r1 in routes_by_side[s1] for r2 in routes_by_side[s2] if (s1 != s2 or r1.key < r2.key) and r1.distance(r2) < 15]

        return result

    def set_connections(self, connections):
        self.connections = validate_connections(connections)
        self.routes = {tuple(c): Route(c) for c in self.connections}
        physics = getattr(self.config, "PHYSICS", None)
        self.pet = PostEncroachment(self.routes.values()) if physics == "pet" else None
        self.permissive_left = physics == "permissive_left"
        self._crossings = {}

    def green(self, side, lane, turn):
        """Без функции светофора движение ничем не регулируется."""
        controller = getattr(self.config, "CONTROLLER", "fixed")

        if controller == "fixed":
            signal = getattr(self.config, "green", None)
            return True if signal is None else bool(signal(side, lane, turn, self.time))

        elif controller == "adaptive":
            phases = GREEN_PHASES[self.config.PHASE_SCHEME]
            return self.phase in phases and side in self.phase
        else:
            raise ValueError(f"Неизвестный контроллер светофора: {controller}")

    def available(self, car, lane=None):
        return [
            r
            for key, r in self.routes.items()
            if key[0] == car.side
            and key[2] == destination(car.side, car.turn)
            and (lane is None or key[1] == lane)
        ]

    def left_must_yield(self, car, route):
        """B-1: есть ли во встречном прямом потоке машина, которая достигнет точки конфликта
        с маршрутом `route` за критический интервал или ещё не покинула её окрестность."""
        horizon = self.config.SPEED * getattr(self.config, "LEFT_CRITICAL_GAP", 4.5)
        oncoming = SIDES[(SIDES.index(car.side) + 2) % 4]
        for other in self.cars:
            if other.side != oncoming or other.turn != "straight":
                continue
            if other.stage == "crossing":
                routes, position = [other.route], other.s
            elif (
                other.stage == "approach"
                and other.chosen
                and self.green(oncoming, other.lane, other.turn)
            ):
                # У стоп-линии координата маршрута равна нулю.
                routes, position = self.available(other, other.lane), other.s - STOP
            else:
                continue
            for r in routes:
                key = (route.key, r.key)
                if key not in self._crossings:
                    self._crossings[key] = crossing_distances(route, r)
                if any(
                    -CONFLICT_RADIUS <= along - position <= horizon
                    for _, along in self._crossings[key]
                ):
                    return True
        return False

    def position(self, car):
        if car.stage == "crossing":
            return car.route.position(car.s)
        if car.stage == "exit":
            side, lane = car.route.key[2:]
            p = rotate(16 + lane * 32, -96 - car.s, side)
            v = rotate(0, -1, side)
        else:
            # Перестроение — дискретное решение в точке CHANGE.
            p = rotate(-16 - car.lane * 32, -460 + car.s, car.side)
            v = rotate(0, 1, car.side)
        return p, math.atan2(v[1] - 500, v[0] - 500)

    def update_adaptive_phase(self):
        """
        Обновляет фазу при адаптивном контроллере, учитывает фазность режима, порядки определяются кортежами GREEN_PHASES
        """
        cfg = self.config
        elapsed = self.time - self.phase_started_at + 1e-9

        phases = GREEN_PHASES[cfg.PHASE_SCHEME]
        if self.phase in phases:
            if elapsed < cfg.G_MIN:
                return

            open_sides = tuple(self.phase)
            has_cars = any(
                car.side in open_sides
                and car.stage == "approach"
                and 0 <= STOP - car.s <= cfg.DETECTOR_LENGTH
                for car in self.cars
            )

            if has_cars and elapsed < cfg.G_MAX:
                return

            next_phase = phases[(phases.index(self.phase) + 1) % len(phases)]
            self.phase = f"red_before_{next_phase}" if cfg.CLEARANCE > 0 else next_phase

        elif self.phase.startswith("red_before_"):
            next_phase = self.phase.removeprefix("red_before_")
            if next_phase not in phases:
                raise ValueError(f"Неизвестная следующая фаза: {next_phase}")

            if elapsed < cfg.CLEARANCE:
                return

            self.phase = next_phase

        else:
            raise ValueError(f"Неизвестная фаза светофора: {self.phase}")

        self.phase_started_at = self.time

    def _accelerate(self, speed, dt):
        """Скорость в конце шага и путь при свободном разгоне до SPEED."""
        cap = self.config.SPEED
        if speed >= cap:
            return cap, cap * dt
        end = min(cap, speed + self.acceleration * dt)
        # Разгон может закончиться внутри шага. Остаток едем со скоростью end.
        ramp_time = (end - speed) / self.acceleration
        distance = end * dt - 0.5 * (end - speed) * ramp_time
        return end, distance

    def step(self, dt=0.05):
        self.time += dt
        cfg = self.config
        for side in SIDES:
            while self.next_arrival[side] <= self.time:
                born = self.next_arrival[side]
                turn = (
                    cfg.desired_turn(side, self.maneuver_rng)
                    if hasattr(cfg, "desired_turn")
                    else "straight"
                )
                if turn not in TURNS:
                    raise ValueError(
                        "desired_turn должен вернуть left, straight или right"
                    )
                self.generated += 1
                car = Car(
                    self.generated,
                    side,
                    turn,
                    born,
                    lane_tiebreakers=tuple(self.lane_rng.random() for _ in range(3)),
                    trajectory_pick=self.trajectory_rng.random(),
                )
                self.pending[side].append(car)
                self.demand_log.append(
                    {
                        "vehice_id": car.id,
                        "t_born": car.born,
                        "entry_side": car.side,
                        "turn": car.turn,
                    }
                )
                self.next_arrival[side] += self.interval(side, born)
            if self.pending[side] and not any(
                c.side == side
                and c.stage == "approach"
                and c.lane == 1
                and c.s < cfg.MIN_GAP
                for c in self.cars
            ):
                car = self.pending[side].popleft()
                if getattr(cfg, "COLLECT_STATS", False):
                    car.delay = self.time - car.born
                self.cars.append(car)

        if getattr(cfg, "CONTROLLER", "fixed") == "adaptive":
            self.update_adaptive_phase()
        # Впереди идущие машины обновляются первыми в пределах каждой стадии.
        if self.acceleration is None:
            ordered = sorted(self.cars, key=lambda c: c.s, reverse=True)
            entry_gap = cfg.MIN_GAP
        else:
            # Координата s обнуляется на границах участков. Сначала перемещаем
            # лидера на следующем участке, иначе очередь тормозит на каждом въезде.
            ordered = sorted(self.cars, key=lambda c: (STAGE_ORDER[c.stage], c.s), reverse=True)
            entry_gap = cfg.MIN_GAP - DISTANCE_EPS  # погрешность вычитания координат
        for car in ordered:
            old_s = car.s
            if self.acceleration is None:
                distance = cfg.SPEED * dt
            else:
                end_speed, distance = self._accelerate(car.speed, dt)
            limit = math.inf
            if car.stage == "approach":
                if not car.chosen and car.s >= CHANGE:
                    candidates = sorted({r.key[1] for r in self.available(car)})
                    if candidates:
                        queues = {
                            lane: sum(
                                c.side == car.side
                                and c.stage == "approach"
                                and c.lane == lane
                                and c.s >= car.s
                                for c in self.cars
                                if c is not car
                            )
                            for lane in range(3)
                        }
                        lane = (
                            cfg.choose_lane(
                                car.side,
                                car.turn,
                                candidates,
                                queues,
                                _StoredRandom(car.lane_tiebreakers),
                            )
                            if hasattr(cfg, "choose_lane")
                            else candidates[0]
                        )
                        if lane not in candidates:
                            raise ValueError("choose_lane вернул недопустимую полосу")
                        if not any(
                            c is not car
                            and c.stage == "approach"
                            and c.side == car.side
                            and c.lane == lane
                            and abs(c.s - car.s) < cfg.MIN_GAP
                            for c in self.cars
                        ):
                            car.lane, car.chosen = lane, True
                    if not car.chosen:
                        limit = CHANGE
                if not car.chosen:
                    limit = min(limit, CHANGE)
                routes = self.available(car, car.lane) if car.chosen else []
                allowed = bool(routes) and self.green(car.side, car.lane, car.turn)
                limit = min(limit, STOP)
                for other in self.cars:
                    if (
                        other is not car
                        and other.stage == "approach"
                        and other.side == car.side
                        and other.lane == car.lane
                        and other.s > car.s
                    ):
                        limit = min(limit, other.s - cfg.MIN_GAP)
                    elif (
                        self.acceleration is not None and other.stage == "crossing"
                        and other.s < entry_gap and len(routes) == 1 and other.route is routes[0]
                    ):
                        limit = min(limit, STOP + other.s - cfg.MIN_GAP)
                car.s = max(car.s, min(car.s + distance, limit))
                if car.s >= STOP and allowed:
                    # Не входить вплотную за машиной на той же траектории.
                    free = [
                        r
                        for r in routes
                        if not any(
                            o.stage == "crossing"
                            and o.route.key == r.key
                            and o.s < entry_gap
                            for o in self.cars
                        )
                    ]
                    if self.permissive_left and car.turn == "left":
                        free = [r for r in free if not self.left_must_yield(car, r)]
                    if free:
                        index = min(int(car.trajectory_pick * len(free)), len(free) - 1)
                        car.route = free[index]
                        car.stage, car.s = "crossing", 0.0
                        old_s = -max(0, STOP - old_s)
                        if self.acceleration is not None:
                            # На зелёный можно тронуться с самой линии уже в этом шаге.
                            # Остаток пути ограничен зазором на выбранной траектории.
                            car.s = max(0.0, old_s + distance)
                            for other in self.cars:
                                if (
                                    other is not car and other.stage == "crossing"
                                    and other.route is car.route
                                ):
                                    car.s = min(car.s, max(0.0, other.s - cfg.MIN_GAP))
            elif car.stage == "crossing":
                if self.acceleration is None:
                    limit = car.route.length
                for other in self.cars:
                    if other is car:
                        continue
                    if other.stage == "crossing" and other.route.key == car.route.key and other.s > car.s:
                        limit = min(limit, other.s-cfg.MIN_GAP)
                    if other.stage == "exit" and other.route.key[2:] == car.route.key[2:]:
                        limit = min(limit, car.route.length+other.s-cfg.MIN_GAP)
                car.s = max(car.s, min(car.s + distance, limit))
                if self.pet is not None:
                    self.pet.advance(car.route.key, old_s, car.s, self.time, dt)
                if car.s >= car.route.length:
                    old_s -= car.route.length
                    car.stage = "exit"
                    car.s = 0.0 if self.acceleration is None else car.s - car.route.length
            else:
                for other in self.cars:
                    if (
                        other is not car
                        and other.stage == "exit"
                        and other.route.key[2:] == car.route.key[2:]
                        and other.s > car.s
                    ):
                        limit = min(limit, other.s - cfg.MIN_GAP)
                car.s = max(car.s, min(car.s + distance, limit))
            moved = car.s - old_s
            mean_speed = max(0, moved / dt)
            if self.acceleration is None:
                car.speed = mean_speed
            elif car.stage == "approach" and car.s == STOP:
                # Осталась на линии из-за красного или занятой траектории.
                car.speed = 0.0
            elif car.stage == "approach" and not car.chosen and old_s < CHANGE and car.s == CHANGE:
                # Округление координаты в точке выбора полосы не означает торможения.
                car.speed = end_speed
            elif moved + DISTANCE_EPS < distance:
                # Препятствие ограничило путь. Не накапливаем скорость в очереди.
                car.speed = min(end_speed, mean_speed)
            else:
                car.speed = end_speed
            if getattr(cfg, "COLLECT_STATS", False):
                car.delay += dt * max(0, 1 - mean_speed / cfg.SPEED)

        for car in self.cars[:]:
            if car.stage == "exit" and car.s >= EXIT_LENGTH:
                self.completed += 1
                if getattr(cfg, "COLLECT_STATS", False):
                    self.total_delay += car.delay
                    self.total_travel += self.time-car.born
                    if getattr(cfg, "RECORD_FINISHED", False):
                        self.finished.append((car.side, car.born, car.delay))
                self.cars.remove(car)
        # Учебный критерий конфликта: расстояние между центрами < 15.
        crossing = (
            [(c, self.position(c)[0]) for c in self.cars if c.stage == "crossing"]
            if getattr(cfg, "COUNT_CONFLICTS", False)
            else []
        )
        pairs = set()
        for i, (a, p) in enumerate(crossing):
            for b, q in crossing[i + 1 :]:
                if math.dist(p, q) < 15:
                    pairs.add(tuple(sorted((a.id, b.id))))
        self.conflicts += len(pairs - self.contact_pairs)
        self.contact_pairs = pairs
        self.colliding = {i for pair in pairs for i in pair}
        if self.pet is not None:
            self.pet.finish_step()
        if getattr(cfg, "COLLECT_STATS", False) and self.time >= self.next_sample:
            self.history.append({"t": round(self.time, 1), **self.metrics()})
            self.next_sample = self.time + 1

    def metrics(self):
        pending = sum(map(len, self.pending.values()))
        return {
            "active": len(self.cars),
            "pending": pending,
            "queue": pending + sum(c.speed < 1 for c in self.cars),
            "generated": self.generated,
            "completed": self.completed,
            "conflicts": self.conflicts,
            "delay": round(self.total_delay / self.completed, 2)
            if self.completed
            else 0,
            "travel": round(self.total_travel / self.completed, 2)
            if self.completed
            else 0,
            "flow": round(self.completed * 3600 / self.time, 1) if self.time else 0,
        }

    def signals(self):
        return {
            s: [[self.green(s, lane, turn) for turn in TURNS] for lane in range(3)]
            for s in SIDES
        }

    def snapshot(self):
        cars = []
        for car in self.cars:
            p, angle = self.position(car)
            cars.append(
                {
                    "id": car.id,
                    "x": p[0],
                    "y": p[1],
                    "angle": angle,
                    "side": car.side,
                    "turn": car.turn,
                    "speed": round(car.speed, 1),
                    "conflict": car.id in self.colliding,
                }
            )
        return {
            "time": round(self.time, 2),
            "cars": cars,
            "metrics": self.metrics(),
            "features": {
                "signals": hasattr(self.config, "green"),
                "conflicts": getattr(self.config, "COUNT_CONFLICTS", False),
                "stats": getattr(self.config, "COLLECT_STATS", False),
            },
            "signals": self.signals(),
            "history": list(self.history),
            "pending": {s: len(q) for s, q in self.pending.items()},
            "connections": self.connections,
            "routes": [
                {"key": list(r.key), "points": r.points} for r in self.routes.values()
            ],
        }
