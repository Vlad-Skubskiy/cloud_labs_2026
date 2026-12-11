from .base import InvalidMessage, Measurement, Processed, evaluate

HPA_PER_MMHG = 1.333224
VALID_RANGE_HPA = (870.0, 1085.0)
SPIKE_HPA = 2.0


def to_hpa(value: float, unit: str) -> float:
    if unit == "hPa":
        return value
    if unit == "kPa":
        return value * 10
    if unit == "Pa":
        return value / 100
    if unit == "mmHg":
        return value * HPA_PER_MMHG
    raise InvalidMessage(f"pressure: unsupported unit {unit!r} (expected hPa, kPa, Pa or mmHg)")


def level(hpa: float) -> str:
    if hpa < 1000:
        return "low"
    if hpa <= 1025:
        return "normal"
    return "high"


def process(m: Measurement, previous: float | None) -> Processed:
    hpa = to_hpa(m.value, m.unit)
    result = evaluate(hpa, "hPa", previous, VALID_RANGE_HPA, SPIKE_HPA)
    if result.status != "out_of_range":
        result.extra = {"mmHg": round(hpa / HPA_PER_MMHG, 1), "level": level(hpa)}
    return result
