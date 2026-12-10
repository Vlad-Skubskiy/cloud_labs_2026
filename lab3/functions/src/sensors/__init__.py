"""Реєстр обробників за sensor_type. Новий тип = новий модуль + рядок тут + значення в enum схеми."""

from typing import Callable

from . import humidity, light, temperature
from .base import SENSOR_TYPES, InvalidMessage, Measurement, Processed

Handler = Callable[[Measurement, "float | None"], Processed]

HANDLERS: dict[str, Handler] = {
    "temperature": temperature.process,
    "humidity": humidity.process,
    "light": light.process,
}

assert set(HANDLERS) == set(SENSOR_TYPES)


def process(m: Measurement, previous: float | None) -> Processed:
    try:
        handler = HANDLERS[m.sensor_type]
    except KeyError as exc:
        raise InvalidMessage(f"no handler for sensor_type {m.sensor_type!r}") from exc
    return handler(m, previous)


__all__ = ["HANDLERS", "InvalidMessage", "Measurement", "Processed", "process"]
