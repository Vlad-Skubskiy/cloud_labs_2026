from datetime import datetime, timezone

import pytest

import sensors
from sensors.base import InvalidMessage, Measurement


def msg(**overrides) -> dict:
    data = {
        "sensor_id": "temp-1",
        "sensor_type": "temperature",
        "value": 21.5,
        "unit": "C",
        "location": {"lat": 50.45, "lon": 30.52},
        "measured_at": "2026-12-10T10:00:00.123Z",
    }
    data.update(overrides)
    return data


def test_parse_valid_message():
    m = Measurement.from_dict(msg())
    assert m.measured_at == datetime(2026, 12, 10, 10, 0, 0, 123000, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "bad",
    [
        {"sensor_type": "wind"},
        {"value": "21"},
        {"value": True},
        {"measured_at": "2026-12-10 10:00:00"},
        {"measured_at": "2026-12-10T10:00:00+02:00"},
        {"location": {"lat": 91, "lon": 0}},
        {"location": {"lat": 0}},
        {"sensor_id": ""},
    ],
)
def test_parse_rejects_invalid(bad):
    with pytest.raises(InvalidMessage):
        Measurement.from_dict(msg(**bad))


def test_temperature_converts_fahrenheit_and_kelvin():
    f = sensors.process(Measurement.from_dict(msg(value=212, unit="F")), None)
    k = sensors.process(Measurement.from_dict(msg(value=273.15, unit="K")), None)
    assert f.value_norm == pytest.approx(100) and f.unit_norm == "C"
    assert k.value_norm == pytest.approx(0)
    assert f.delta is None and k.status == "ok"


def test_temperature_spike_is_anomaly():
    p = sensors.process(Measurement.from_dict(msg(value=30)), previous=21.0)
    assert p.status == "anomaly" and p.delta == pytest.approx(9)


def test_temperature_out_of_range():
    p = sensors.process(Measurement.from_dict(msg(value=120)), previous=21.0)
    assert p.status == "out_of_range"


def test_temperature_unknown_unit():
    with pytest.raises(InvalidMessage):
        sensors.process(Measurement.from_dict(msg(unit="R")), None)


def test_humidity():
    base = {"sensor_id": "hum-1", "sensor_type": "humidity"}
    ok = sensors.process(Measurement.from_dict(msg(**base, value=0.45, unit="ratio")), previous=44.0)
    assert ok.value_norm == pytest.approx(45) and ok.status == "ok" and ok.extra == {"comfort": "comfortable"}
    bad = sensors.process(Measurement.from_dict(msg(**base, value=120, unit="%")), previous=45.0)
    assert bad.status == "out_of_range"


def test_pressure():
    base = {"sensor_id": "press-1", "sensor_type": "pressure"}
    mm = sensors.process(Measurement.from_dict(msg(**base, value=760, unit="mmHg")), None)
    assert mm.value_norm == pytest.approx(1013.25, abs=0.01) and mm.unit_norm == "hPa"
    assert mm.extra == {"mmHg": 760.0, "level": "normal"}
    kpa = sensors.process(Measurement.from_dict(msg(**base, value=98, unit="kPa")), previous=980.5)
    assert kpa.value_norm == pytest.approx(980) and kpa.status == "ok" and kpa.extra["level"] == "low"
    low = sensors.process(Measurement.from_dict(msg(**base, value=500, unit="hPa")), previous=1013)
    assert low.status == "out_of_range" and low.extra == {}
    jump = sensors.process(Measurement.from_dict(msg(**base, value=1020, unit="hPa")), previous=1013)
    assert jump.status == "anomaly" and jump.delta == pytest.approx(7)


def test_pressure_unknown_unit():
    with pytest.raises(InvalidMessage):
        sensors.process(Measurement.from_dict(msg(sensor_type="pressure", value=1, unit="atm")), None)
