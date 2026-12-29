"""Limits that depend on the model's size, all in metres of the game. `length` = longest side of the whole model."""
import math

MAX_CORNER = 179.0      # degrees: a flatter corner fails
WARN_RATIO = 20.0       # longest side : height, only listed


def scale(length):
    return min(max(length / 17.0, 0.1), 1.0)


def sliver_height(length):
    """2 * area / longest edge: 6 mm at 17 m, less on smaller models, never under 0.5 mm"""
    return max(0.006 * scale(length), 0.0005)


def small(length):
    """1 from 1 m up; below that the fixed distances shrink with the model"""
    return min(max(length, 1e-3), 1.0)


def widest_corner(a, b, c):
    """largest corner in degrees, from the three side lengths"""
    a, b, c = sorted((a, b, c))
    if a < 1e-12:
        return 180.0
    return math.degrees(math.acos(min(1.0, max(-1.0, (a * a + b * b - c * c) / (2 * a * b)))))
