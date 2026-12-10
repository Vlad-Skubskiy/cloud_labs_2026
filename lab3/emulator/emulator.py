"""Емулятор трьох датчиків (температура, вологість, освітленість).

Кожен датчик надсилає вимірювання окремим POST-запитом зі своєю частотою.
Конфігурація: sensors.json (опис датчиків) + змінні середовища (адреса, ключ,
тривалість, перевизначення інтервалів). Див. README.md.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import random
import signal
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import aiohttp

MIN_INTERVAL_MS = 20
MAX_INTERVAL_MS = 100
MAX_DURATION_SECONDS = 600
SENSOR_TYPES = ("temperature", "humidity", "light")
RETRYABLE_STATUSES = {429, 500, 502, 503, 504}

log = logging.getLogger("emulator")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class SensorConfig:
    sensor_id: str
    sensor_type: str
    interval_ms: int
    lat: float
    lon: float
    unit: str


@dataclass(frozen=True)
class Config:
    target_url: str
    api_key: str
    duration_seconds: int
    log_interval_seconds: int
    max_in_flight: int
    max_retries: int
    request_timeout_seconds: float
    anomaly_rate: float
    sensors: tuple[SensorConfig, ...]


def _env_int(env: dict[str, str], name: str, default: int) -> int:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc


def _env_float(env: dict[str, str], name: str, default: float) -> float:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from exc


def load_config(env: dict[str, str] | None = None) -> Config:
    """Читає sensors.json і змінні середовища, перевіряє обмеження."""
    env = dict(os.environ if env is None else env)

    config_path = Path(env.get("SENSORS_CONFIG", Path(__file__).with_name("sensors.json")))
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"sensors config not found: {config_path}") from exc

    target_url = env.get("TARGET_URL") or raw.get("target_url") or ""
    api_key = env.get("API_KEY") or ""
    if not target_url:
        raise ConfigError("TARGET_URL is required (ingest endpoint, e.g. https://.../v1/measurements)")
    if not api_key:
        raise ConfigError("API_KEY is required (value for the x-api-key header)")

    sensors: list[SensorConfig] = []
    seen_ids: set[str] = set()
    for item in raw.get("sensors", []):
        sensor_type = item["sensor_type"]
        if sensor_type not in SENSOR_TYPES:
            raise ConfigError(f"unknown sensor_type {sensor_type!r}, expected one of {SENSOR_TYPES}")

        interval_ms = _env_int(env, f"{sensor_type.upper()}_INTERVAL_MS", int(item["interval_ms"]))
        if not MIN_INTERVAL_MS <= interval_ms <= MAX_INTERVAL_MS:
            raise ConfigError(
                f"{item['sensor_id']}: interval_ms={interval_ms} is outside "
                f"[{MIN_INTERVAL_MS}, {MAX_INTERVAL_MS}]"
            )
        if item["sensor_id"] in seen_ids:
            raise ConfigError(f"duplicate sensor_id {item['sensor_id']!r}")
        seen_ids.add(item["sensor_id"])
        sensors.append(
            SensorConfig(
                sensor_id=item["sensor_id"],
                sensor_type=sensor_type,
                interval_ms=interval_ms,
                lat=float(item["location"]["lat"]),
                lon=float(item["location"]["lon"]),
                unit=item["unit"],
            )
        )
    if {s.sensor_type for s in sensors} != set(SENSOR_TYPES):
        raise ConfigError(f"sensors.json must describe one sensor of each type: {SENSOR_TYPES}")

    duration = _env_int(env, "DURATION_SECONDS", 300)
    if not 1 <= duration <= MAX_DURATION_SECONDS:
        raise ConfigError(f"DURATION_SECONDS must be in [1, {MAX_DURATION_SECONDS}]")

    return Config(
        target_url=target_url,
        api_key=api_key,
        duration_seconds=duration,
        log_interval_seconds=max(1, _env_int(env, "LOG_INTERVAL_SECONDS", 10)),
        max_in_flight=max(1, _env_int(env, "MAX_IN_FLIGHT", 20)),
        max_retries=max(0, _env_int(env, "MAX_RETRIES", 2)),
        request_timeout_seconds=_env_float(env, "REQUEST_TIMEOUT_SECONDS", 5.0),
        anomaly_rate=_env_float(env, "ANOMALY_RATE", 0.002),
        sensors=tuple(sensors),
    )

class ValueGenerator:
    """Випадкове блукання навколо базового значення + рідкісні аномалії."""

    def __init__(self, sensor: SensorConfig, anomaly_rate: float, rng: random.Random | None = None):
        self.sensor = sensor
        self.anomaly_rate = anomaly_rate
        self.rng = rng or random.Random()
        self.current = self.baseline()

    def baseline(self) -> float:
        return 0.0

    def step(self) -> float:
        return 0.0

    def anomaly(self) -> float:
        return self.current

    def next_value(self) -> float:
        if self.rng.random() < self.anomaly_rate:
            return round(self.anomaly(), 2)

        self.current += self.step() + (self.baseline() - self.current) * 0.01
        return round(self.current, 2)


class TemperatureGenerator(ValueGenerator):
    def baseline(self) -> float:
        celsius = 21.0
        if self.sensor.unit == "F":
            return celsius * 9 / 5 + 32
        if self.sensor.unit == "K":
            return celsius + 273.15
        return celsius

    def step(self) -> float:
        return self.rng.gauss(0, 0.05)

    def anomaly(self) -> float:
        return self.current + self.rng.choice((-1, 1)) * self.rng.uniform(8, 15)


class HumidityGenerator(ValueGenerator):
    def baseline(self) -> float:
        return 45.0

    def step(self) -> float:
        return self.rng.gauss(0, 0.2)

    def next_value(self) -> float:
        value = super().next_value()
        return value if value > 100 else max(0.0, value)

    def anomaly(self) -> float:
        return self.rng.uniform(101, 130)


class LightGenerator(ValueGenerator):
    def baseline(self) -> float:

        now = datetime.now(timezone.utc)
        hours = now.hour + now.minute / 60
        daylight = max(0.0, math.sin((hours - 6) / 12 * math.pi))
        return 50 + 750 * daylight

    def step(self) -> float:
        return self.rng.gauss(0, 3)

    def next_value(self) -> float:
        value = super().next_value()
        return value if value < 0 else max(0.0, value)

    def anomaly(self) -> float:
        return self.rng.choice((-25.0, self.current * 20 + 1000))


GENERATORS = {
    "temperature": TemperatureGenerator,
    "humidity": HumidityGenerator,
    "light": LightGenerator,
}


def iso_utc(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{ts.microsecond // 1000:03d}Z"


def build_message(sensor: SensorConfig, value: float, measured_at: datetime) -> dict:
    return {
        "sensor_id": sensor.sensor_id,
        "sensor_type": sensor.sensor_type,
        "value": value,
        "unit": sensor.unit,
        "location": {"lat": sensor.lat, "lon": sensor.lon},
        "measured_at": iso_utc(measured_at),
    }


# --------------------------------------------------------------------------
# Надсилання
# --------------------------------------------------------------------------


@dataclass
class Stats:
    sent: int = 0
    errors: int = 0
    retries: int = 0
    by_status: dict[str, int] = field(default_factory=dict)

    def record_status(self, status: str) -> None:
        self.by_status[status] = self.by_status.get(status, 0) + 1


class Emulator:
    def __init__(self, config: Config):
        self.config = config
        self.stats = {s.sensor_id: Stats() for s in config.sensors}
        self.stop_event = asyncio.Event()
        self._error_samples_logged = 0

    async def run(self) -> dict[str, Stats]:
        cfg = self.config
        log.info(
            "starting: target=%s duration=%ss sensors=%s",
            cfg.target_url,
            cfg.duration_seconds,
            ", ".join(f"{s.sensor_id}({s.sensor_type}, every {s.interval_ms}ms)" for s in cfg.sensors),
        )
        timeout = aiohttp.ClientTimeout(total=cfg.request_timeout_seconds)
        connector = aiohttp.TCPConnector(limit=cfg.max_in_flight * len(cfg.sensors))
        headers = {"x-api-key": cfg.api_key, "content-type": "application/json"}
        async with aiohttp.ClientSession(timeout=timeout, connector=connector, headers=headers) as session:
            reporter = asyncio.create_task(self._report_loop())
            producers = [asyncio.create_task(self._sensor_loop(session, s)) for s in cfg.sensors]
            try:
                await asyncio.wait_for(self.stop_event.wait(), timeout=cfg.duration_seconds)
                log.info("stop requested")
            except asyncio.TimeoutError:
                log.info("duration of %ss reached", cfg.duration_seconds)
            self.stop_event.set()
            await asyncio.gather(*producers)
            reporter.cancel()
        self._log_stats(final=True)
        return self.stats

    async def _sensor_loop(self, session: aiohttp.ClientSession, sensor: SensorConfig) -> None:
        loop = asyncio.get_running_loop()
        generator = GENERATORS[sensor.sensor_type](sensor, self.config.anomaly_rate)
        in_flight = asyncio.Semaphore(self.config.max_in_flight)
        tasks: set[asyncio.Task] = set()
        interval = sensor.interval_ms / 1000
        next_tick = loop.time()
        while not self.stop_event.is_set():
            # обмеження одночасних запитів = зворотний тиск, частота не перевищує задану
            await in_flight.acquire()
            message = build_message(sensor, generator.next_value(), datetime.now(timezone.utc))
            task = asyncio.create_task(self._send(session, sensor, message))
            tasks.add(task)
            task.add_done_callback(lambda t: (tasks.discard(t), in_flight.release()))
            next_tick += interval
            delay = next_tick - loop.time()
            if delay < 0:
                next_tick = loop.time()  # не «доганяємо» пропущені такти пачкою
                delay = 0
            try:
                await asyncio.wait_for(self.stop_event.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _send(self, session: aiohttp.ClientSession, sensor: SensorConfig, message: dict) -> None:
        stats = self.stats[sensor.sensor_id]
        body = json.dumps(message)
        for attempt in range(self.config.max_retries + 1):
            status_label: str
            detail = ""
            try:
                async with session.post(self.config.target_url, data=body) as resp:
                    status_label = str(resp.status)
                    if resp.status == 202:
                        await resp.read()
                        stats.sent += 1
                        stats.record_status(status_label)
                        return
                    detail = (await resp.text())[:300]
                    retryable = resp.status in RETRYABLE_STATUSES
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                status_label = type(exc).__name__
                detail = str(exc)[:300]
                retryable = True

            if retryable and attempt < self.config.max_retries:
                stats.retries += 1
                await asyncio.sleep(0.1 * 2**attempt + random.uniform(0, 0.05))
                continue

            stats.errors += 1
            stats.record_status(status_label)
            if self._error_samples_logged < 10:
                self._error_samples_logged += 1
                log.warning("send failed: sensor=%s status=%s body=%s", sensor.sensor_id, status_label, detail)
            return

    async def _report_loop(self) -> None:
        while True:
            await asyncio.sleep(self.config.log_interval_seconds)
            self._log_stats()

    def _log_stats(self, final: bool = False) -> None:
        prefix = "FINAL" if final else "progress"
        total_sent = sum(s.sent for s in self.stats.values())
        total_errors = sum(s.errors for s in self.stats.values())
        for sensor_id, s in self.stats.items():
            log.info(
                "%s sensor=%s sent=%d errors=%d retries=%d statuses=%s",
                prefix, sensor_id, s.sent, s.errors, s.retries, s.by_status,
            )
        log.info("%s total sent=%d errors=%d", prefix, total_sent, total_errors)


def main() -> int:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stdout,
    )
    try:
        config = load_config()
    except ConfigError as exc:
        log.error("configuration error: %s", exc)
        return 2

    async def runner() -> dict[str, Stats]:
        emulator = Emulator(config)
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, emulator.stop_event.set)
        return await emulator.run()

    started = time.monotonic()
    stats = asyncio.run(runner())
    log.info("finished in %.1fs", time.monotonic() - started)
    return 1 if sum(s.sent for s in stats.values()) == 0 else 0


if __name__ == "__main__":
    sys.exit(main())
