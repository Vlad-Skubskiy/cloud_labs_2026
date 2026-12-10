from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

SENSOR_TYPES = ("temperature", "humidity", "light")
_ISO_UTC = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?Z$")
_SENSOR_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")

STATUS_OK = "ok"
STATUS_ANOMALY = "anomaly"
STATUS_OUT_OF_RANGE = "out_of_range"


class InvalidMessage(ValueError):
    """Повідомлення неможливо обробити ніколи (повтор не допоможе)."""


@dataclass(frozen=True)
class Measurement:
    sensor_id: str
    sensor_type: str
    value: float
    unit: str
    lat: float
    lon: float
    measured_at: datetime

    @classmethod
    def from_dict(cls, data: object) -> "Measurement":
        """Повторна перевірка контракту: у чергу теоретично можна покласти що завгодно в обхід шлюзу."""
        if not isinstance(data, dict):
            raise InvalidMessage("message body is not a JSON object")
        try:
            sensor_id = data["sensor_id"]
            sensor_type = data["sensor_type"]
            value = data["value"]
            unit = data["unit"]
            lat = data["location"]["lat"]
            lon = data["location"]["lon"]
            measured_at_raw = data["measured_at"]
        except (KeyError, TypeError) as exc:
            raise InvalidMessage(f"missing field: {exc}") from exc

        if not isinstance(sensor_id, str) or not _SENSOR_ID.match(sensor_id):
            raise InvalidMessage("invalid sensor_id")
        if sensor_type not in SENSOR_TYPES:
            raise InvalidMessage(f"unknown sensor_type {sensor_type!r}")
        for name, num in (("value", value), ("lat", lat), ("lon", lon)):
            if not isinstance(num, (int, float)) or isinstance(num, bool):
                raise InvalidMessage(f"{name} must be a number")
        if not -90 <= lat <= 90 or not -180 <= lon <= 180:
            raise InvalidMessage("location out of range")
        if not isinstance(unit, str) or not unit:
            raise InvalidMessage("invalid unit")
        if not isinstance(measured_at_raw, str) or not _ISO_UTC.match(measured_at_raw):
            raise InvalidMessage("measured_at must be ISO 8601 UTC")
        measured_at = datetime.fromisoformat(measured_at_raw.replace("Z", "+00:00")).astimezone(timezone.utc)

        return cls(sensor_id, sensor_type, float(value), unit, float(lat), float(lon), measured_at)


@dataclass
class Processed:
    """Результат обробки, який іде в базу поряд з оригінальним вимірюванням."""

    value_norm: float
    unit_norm: str
    status: str = STATUS_OK
    reason: str | None = None
    delta: float | None = None
    extra: dict = field(default_factory=dict)


def evaluate(
    value_norm: float,
    unit_norm: str,
    previous: float | None,
    valid_range: tuple[float, float],
    spike_threshold: float,
) -> Processed:
    """Спільні кроки для всіх типів: перевірка діапазону, відхилення від попереднього, позначення аномалії."""
    result = Processed(value_norm=round(value_norm, 4), unit_norm=unit_norm)
    low, high = valid_range
    if previous is not None:
        result.delta = round(value_norm - previous, 4)

    if not low <= value_norm <= high:
        result.status = STATUS_OUT_OF_RANGE
        result.reason = f"value {value_norm:g} {unit_norm} outside [{low:g}, {high:g}]"
    elif result.delta is not None and abs(result.delta) > spike_threshold:
        result.status = STATUS_ANOMALY
        result.reason = f"jump of {result.delta:+g} {unit_norm} exceeds {spike_threshold:g}"
    return result
