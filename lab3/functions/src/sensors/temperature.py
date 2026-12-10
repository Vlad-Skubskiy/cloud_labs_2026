"""Температура: перерахунок у °C, діапазон датчика, стрибок понад 5 °C між сусідніми вимірюваннями."""

from .base import InvalidMessage, Measurement, Processed, evaluate

VALID_RANGE_C = (-40.0, 85.0)  # робочий діапазон типового цифрового датчика
SPIKE_C = 5.0  # за 20-100 мс реальна температура так не змінюється


def to_celsius(value: float, unit: str) -> float:
    if unit == "C":
        return value
    if unit == "F":
        return (value - 32) * 5 / 9
    if unit == "K":
        return value - 273.15
    raise InvalidMessage(f"temperature: unsupported unit {unit!r} (expected C, F or K)")


def process(m: Measurement, previous: float | None) -> Processed:
    celsius = to_celsius(m.value, m.unit)
    result = evaluate(celsius, "C", previous, VALID_RANGE_C, SPIKE_C)
    result.extra = {"fahrenheit": round(celsius * 9 / 5 + 32, 2)}
    return result
