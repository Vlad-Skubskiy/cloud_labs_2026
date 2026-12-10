from datetime import datetime, timedelta, timezone

import pytest

from history import BadRequest, parse_params

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)


def test_defaults():
    p = parse_params({"sensor_id": "temp-1"}, None, now=NOW)
    assert p == {"sensor_id": "temp-1", "from_ts": NOW - timedelta(hours=24), "to_ts": NOW, "limit": 100}


def test_explicit_range_and_offsets():
    p = parse_params(
        {"sensor_id": "temp-1"},
        {"from": "2026-12-10T10:00:00Z", "to": "2026-12-10T13:30:00 02:00", "limit": "5"},
        now=NOW,
    )
    assert p["from_ts"] == datetime(2026, 12, 10, 10, tzinfo=timezone.utc)
    assert p["to_ts"] == datetime(2026, 12, 10, 11, 30, tzinfo=timezone.utc)
    assert p["limit"] == 5


@pytest.mark.parametrize(
    "query",
    [
        {"from": "yesterday"},
        {"from": "2026-12-10T12:00:00Z", "to": "2026-12-10T11:00:00Z"},
        {"limit": "0"},
        {"limit": "1001"},
        {"limit": "-1"},
        {"limt": "5"},
    ],
)
def test_bad_params(query):
    with pytest.raises(BadRequest):
        parse_params({"sensor_id": "temp-1"}, query, now=NOW)


def test_bad_sensor_id():
    with pytest.raises(BadRequest):
        parse_params({"sensor_id": "x" * 65}, None, now=NOW)
