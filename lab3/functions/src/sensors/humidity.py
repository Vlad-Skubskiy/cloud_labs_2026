"""Відносна вологість: 0-100 %, частка 0-1 перераховується у відсотки, клас комфорту, стрибок понад 10 п.п."""

from .base import InvalidMessage, Measurement, Processed, evaluate

VALID_RANGE_PCT = (0.0, 100.0)
SPIKE_PCT = 10.0


def to_percent(value: float, unit: str) -> float:
    if unit == "%":
        return value
    if unit == "ratio":
        return value * 100
    raise InvalidMessage(f"humidity: unsupported unit {unit!r} (expected % or ratio)")


def comfort(percent: float) -> str:
    if percent < 30:
        return "dry"
    if percent <= 60:
        return "comfortable"
    return "humid"


def process(m: Measurement, previous: float | None) -> Processed:
    percent = to_percent(m.value, m.unit)
    result = evaluate(percent, "%", previous, VALID_RANGE_PCT, SPIKE_PCT)
    result.extra = {"comfort": comfort(percent)} if result.status != "out_of_range" else {}
    return result
