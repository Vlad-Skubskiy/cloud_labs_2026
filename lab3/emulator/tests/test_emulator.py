import asyncio
import json
import random
import socket
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import emulator  # noqa: E402
import local_receiver  # noqa: E402

BASE_ENV = {"TARGET_URL": "http://localhost:1/measurements", "API_KEY": "k"}


def test_default_config_is_valid():
    cfg = emulator.load_config(BASE_ENV)
    assert {s.sensor_type for s in cfg.sensors} == {"temperature", "humidity", "light"}
    assert all(20 <= s.interval_ms <= 100 for s in cfg.sensors)


@pytest.mark.parametrize("interval", ["19", "101", "5"])
def test_interval_out_of_range_rejected(interval):
    with pytest.raises(emulator.ConfigError):
        emulator.load_config({**BASE_ENV, "TEMPERATURE_INTERVAL_MS": interval})


def test_interval_override_from_env():
    cfg = emulator.load_config({**BASE_ENV, "HUMIDITY_INTERVAL_MS": "20"})
    assert next(s for s in cfg.sensors if s.sensor_type == "humidity").interval_ms == 20


@pytest.mark.parametrize("missing", ["TARGET_URL", "API_KEY"])
def test_target_and_key_required(missing):
    env = dict(BASE_ENV)
    del env[missing]
    with pytest.raises(emulator.ConfigError):
        emulator.load_config(env)


def test_duration_capped():
    with pytest.raises(emulator.ConfigError):
        emulator.load_config({**BASE_ENV, "DURATION_SECONDS": "601"})


def test_message_matches_ingest_contract():
    cfg = emulator.load_config(BASE_ENV)
    for sensor in cfg.sensors:
        gen = emulator.GENERATORS[sensor.sensor_type](sensor, anomaly_rate=0.5, rng=random.Random(1))
        for _ in range(200):
            msg = emulator.build_message(sensor, gen.next_value(), datetime.now(timezone.utc))
            assert local_receiver.validate(json.loads(json.dumps(msg))) == []


def test_iso_utc_format():
    ts = datetime(2026, 12, 10, 8, 5, 3, 7000, tzinfo=timezone.utc)
    assert emulator.iso_utc(ts) == "2026-12-10T08:05:03.007Z"


def test_receiver_validation_errors():
    errors = local_receiver.validate({"sensor_id": "x", "sensor_type": "wind", "value": "1", "extra": 1})
    text = " ".join(errors)
    for needle in ("unit", "location", "measured_at", "sensor_type", "value must be a number", "unexpected field"):
        assert needle in text


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_end_to_end_against_local_receiver():
    async def scenario():
        port = _free_port()
        runner = web.AppRunner(local_receiver.make_app("secret"))
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", port).start()
        try:
            cfg = emulator.load_config(
                {"TARGET_URL": f"http://127.0.0.1:{port}/measurements", "API_KEY": "secret", "DURATION_SECONDS": "2"}
            )
            stats = await emulator.Emulator(cfg).run()

            bad_cfg = emulator.load_config(
                {"TARGET_URL": f"http://127.0.0.1:{port}/measurements", "API_KEY": "wrong", "DURATION_SECONDS": "1"}
            )
            bad_stats = await emulator.Emulator(bad_cfg).run()
        finally:
            await runner.cleanup()
        return cfg, stats, bad_stats

    local_receiver.counters.clear()
    cfg, stats, bad_stats = asyncio.run(scenario())
    for sensor in cfg.sensors:
        s = stats[sensor.sensor_id]
        assert s.errors == 0
        expected = 2000 / sensor.interval_ms
        assert expected * 0.6 <= s.sent <= expected + 2, (sensor.sensor_id, s.sent)
    assert all(s.sent == 0 and s.errors > 0 for s in bad_stats.values())
    assert local_receiver.counters["403"] > 0
