"""Інтеграційні тести з реальним PostgreSQL: міграція, ідемпотентність, часткові збої, історія.

Запуск (див. README): DB_HOST=localhost DB_PORT=5434 DB_USER=test DB_PASSWORD=test DB_NAME=test DB_SSL=disable pytest
Без DB_HOST тести пропускаються.
"""

import json
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("DB_HOST"), reason="DB_HOST is not set")


@pytest.fixture(scope="module", autouse=True)
def close_connection():
    """db тримає глобальне з'єднання (як у Lambda); закриваємо його явно, поки БД ще працює."""
    yield
    import db

    db.reset()


@pytest.fixture()
def conn():
    import db
    import migrate

    migrate.handler()
    migrate.handler()  # повторна міграція безпечна
    connection = db.get_connection()
    connection.run("TRUNCATE measurements")
    yield connection
    connection.run("TRUNCATE measurements")


def record(body, message_id=None) -> dict:
    return {
        "messageId": message_id or str(uuid.uuid4()),
        "body": body if isinstance(body, str) else json.dumps(body),
        "attributes": {"ApproximateReceiveCount": "1"},
    }


def measurement(sensor_id="temp-1", sensor_type="temperature", value=21.0, unit="C", at=None) -> dict:
    at = at or datetime.now(timezone.utc)
    return {
        "sensor_id": sensor_id,
        "sensor_type": sensor_type,
        "value": value,
        "unit": unit,
        "location": {"lat": 50.45, "lon": 30.52},
        "measured_at": at.strftime("%Y-%m-%dT%H:%M:%S.") + f"{at.microsecond // 1000:03d}Z",
    }


def count(conn) -> int:
    return conn.run("SELECT count(*) FROM measurements")[0][0]


def test_redelivery_does_not_duplicate(conn):
    import processor

    body = measurement()
    first = processor.handler({"Records": [record(body, "m-1")]}, None)
    # та сама доставка ще раз + той самий вимір як нове SQS-повідомлення (повтор POST емулятором)
    second = processor.handler({"Records": [record(body, "m-1"), record(body, "m-2")]}, None)
    assert first == second == {"batchItemFailures": []}
    assert count(conn) == 1


def test_partial_batch_failure_and_delta(conn):
    import processor

    t0 = datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)
    good = [
        record(measurement(value=20.0, at=t0)),
        record(measurement(value=20.5, at=t0 + timedelta(milliseconds=50))),
        record(measurement(value=35.0, at=t0 + timedelta(milliseconds=100))),
        record(measurement(value=20.6, at=t0 + timedelta(milliseconds=150))),
        record(measurement(sensor_id="hum-1", sensor_type="humidity", value=150, unit="%", at=t0)),
    ]
    bad = [record("{not json", "bad-json"), record(measurement(unit="R"), "bad-unit")]
    result = processor.handler({"Records": list(reversed(good)) + bad}, None)

    assert sorted(f["itemIdentifier"] for f in result["batchItemFailures"]) == ["bad-json", "bad-unit"]
    rows = conn.run(
        "SELECT sensor_id, value_norm, delta, status FROM measurements ORDER BY sensor_id, measured_at"
    )
    assert rows[0] == ["hum-1", 150.0, None, "out_of_range"]
    assert [r[3] for r in rows[1:]] == ["ok", "ok", "anomaly", "ok"]
    assert rows[2][2] == pytest.approx(0.5)
    assert rows[3][2] == pytest.approx(14.5)
    # після одиночного викиду відхилення рахується від останнього нормального значення (20.5)
    assert rows[4][2] == pytest.approx(0.1)


def test_history_endpoint(conn):
    import history
    import processor

    t0 = datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)
    processor.handler(
        {"Records": [record(measurement(value=20 + i * 0.1, at=t0 + timedelta(seconds=i))) for i in range(10)]},
        None,
    )
    event = {
        "pathParameters": {"sensor_id": "temp-1"},
        "queryStringParameters": {"from": "2026-12-10T10:00:02Z", "to": "2026-12-10T10:00:07Z", "limit": "3"},
    }
    response = history.handler(event, None)
    assert response["statusCode"] == 200
    items = json.loads(response["body"])
    assert [i["measured_at"] for i in items] == [
        "2026-12-10T10:00:07.000Z",
        "2026-12-10T10:00:06.000Z",
        "2026-12-10T10:00:05.000Z",
    ]
    assert items[0]["normalized"] == {"value": pytest.approx(20.7), "unit": "C"}
    assert items[0]["extra"]["fahrenheit"] == pytest.approx(69.26)

    bad = history.handler({"pathParameters": {"sensor_id": "temp-1"}, "queryStringParameters": {"limit": "x"}}, None)
    assert bad["statusCode"] == 400

    empty = history.handler({"pathParameters": {"sensor_id": "nobody"}, "queryStringParameters": None}, None)
    assert json.loads(empty["body"]) == []
