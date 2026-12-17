"""Конфликты по времени проезда общей точки двух траекторий."""

from collections import defaultdict, deque
from itertools import combinations
import math


THRESHOLD_SEC = 1.0
EPSILON = 1e-8


def _cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _segments(route):
    for a, b, start, end in zip(route.points, route.points[1:], route.lengths, route.lengths[1:]):
        vector = b[0] - a[0], b[1] - a[1]
        yield a, vector, start, end - start


def _intersection_distances(first, second):
    found = []
    for a, direction_a, s_a, length_a in first:
        for b, direction_b, s_b, length_b in second:
            determinant = _cross(direction_a, direction_b)
            if abs(determinant) <= EPSILON:
                continue
            offset = b[0] - a[0], b[1] - a[1]
            u = _cross(offset, direction_b) / determinant
            v = _cross(offset, direction_a) / determinant
            if -EPSILON <= u <= 1 + EPSILON and -EPSILON <= v <= 1 + EPSILON:
                distances = (s_a + u * length_a, s_b + v * length_b)
                if not any(math.dist(distances, previous) <= EPSILON for previous in found):
                    found.append(distances)
    return found


def crossing_distances(first, second):
    """Пары (s на first, s на second) для внутренних точек пересечения двух траекторий."""
    return [
        (a, b)
        for a, b in _intersection_distances(list(_segments(first)), list(_segments(second)))
        if EPSILON < a < first.length - EPSILON and EPSILON < b < second.length - EPSILON
    ]


class PostEncroachment:
    def __init__(self, routes):
        self.points = defaultdict(list)
        self.recent = []
        self.events = []
        self.count = 0
        routes_with_segments = [(route, list(_segments(route))) for route in routes]
        for (first, segments_a), (second, segments_b) in combinations(routes_with_segments, 2):
            for a, b in _intersection_distances(segments_a, segments_b):
                if not (EPSILON < a < first.length - EPSILON and EPSILON < b < second.length - EPSILON):
                    continue
                point = len(self.recent)
                self.recent.append(deque())
                self.points[first.key].append((a, point))
                self.points[second.key].append((b, point))

    def advance(self, route_key, old_s, new_s, t, dt):
        for distance, point in self.points.get(route_key, ()):
            if old_s < distance <= new_s:
                time = t - dt + dt * (distance - old_s) / (new_s - old_s)
                self.events.append((time, point, route_key))

    def finish_step(self):
        for time, point, route_key in sorted(self.events):
            recent = self.recent[point]
            while recent and (
                time - recent[0][0] >= THRESHOLD_SEC
                or math.isclose(time - recent[0][0], THRESHOLD_SEC, rel_tol=0.0, abs_tol=EPSILON)
            ):
                recent.popleft()
            self.count += sum(previous_route != route_key for _, previous_route in recent)
            recent.append((time, route_key))
        self.events.clear()
