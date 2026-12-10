"""Освітленість: перерахунок у люкси, діапазон 0-120 000 лк, рівень освітлення, різкий стрибок."""

from .base import InvalidMessage, Measurement, Processed, evaluate

LUX_PER_FOOTCANDLE = 10.7639
VALID_RANGE_LX = (0.0, 120_000.0)  # пряме сонячне світло ~100 000 лк
SPIKE_LX = 2_000.0


def to_lux(value: float, unit: str) -> float:
    if unit == "lx":
        return value
    if unit == "fc":
        return value * LUX_PER_FOOTCANDLE
    raise InvalidMessage(f"light: unsupported unit {unit!r} (expected lx or fc)")


def level(lux: float) -> str:
    if lux < 10:
        return "dark"
    if lux < 200:
        return "dim"
    if lux < 2_000:
        return "indoor"
    return "daylight"


def process(m: Measurement, previous: float | None) -> Processed:
    lux = to_lux(m.value, m.unit)
    result = evaluate(lux, "lx", previous, VALID_RANGE_LX, SPIKE_LX)
    result.extra = {"level": level(lux)} if result.status != "out_of_range" else {}
    return result
