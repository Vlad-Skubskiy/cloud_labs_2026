"""Функція-диспетчер: тригер - нові повідомлення в SQS, обробка за sensor_type, запис у PostgreSQL.

Повертає batchItemFailures (ReportBatchItemFailures): у чергу повертаються лише ті
повідомлення пачки, які не вдалося обробити; після queue_max_receive_count спроб SQS
перекладає їх у DLQ.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from itertools import groupby

from pg8000.exceptions import DatabaseError

import db
import sensors
from sensors.base import STATUS_OK, InvalidMessage, Measurement, Processed

log = logging.getLogger()
log.setLevel(os.environ.get("LOG_LEVEL", "INFO"))

PREVIOUS_SQL = """
SELECT value_norm FROM measurements
WHERE sensor_id = :sensor_id AND measured_at < :measured_at AND status = 'ok'
ORDER BY measured_at DESC
LIMIT 1
"""

INSERT_SQL = """
INSERT INTO measurements (
    sensor_id, measured_at, sensor_type, value, unit, value_norm, unit_norm,
    lat, lon, delta, status, reason, extra, message_id
) VALUES (
    :sensor_id, :measured_at, :sensor_type, :value, :unit, :value_norm, :unit_norm,
    :lat, :lon, :delta, :status, :reason, CAST(:extra AS jsonb), :message_id
)
ON CONFLICT (sensor_id, measured_at) DO NOTHING
RETURNING 1
"""


def _previous_value(conn, sensor_id: str, measured_at: datetime) -> float | None:
    rows = conn.run(PREVIOUS_SQL, sensor_id=sensor_id, measured_at=measured_at)
    return rows[0][0] if rows else None


def _insert(conn, message_id: str, m: Measurement, p: Processed) -> bool:
    rows = conn.run(
        INSERT_SQL,
        sensor_id=m.sensor_id,
        measured_at=m.measured_at,
        sensor_type=m.sensor_type,
        value=m.value,
        unit=m.unit,
        value_norm=p.value_norm,
        unit_norm=p.unit_norm,
        lat=m.lat,
        lon=m.lon,
        delta=p.delta,
        status=p.status,
        reason=p.reason,
        extra=json.dumps(p.extra),
        message_id=message_id,
    )
    return bool(rows)  # порожньо => такий запис уже є (повторна доставка)


def _process_parsed(conn, parsed: list[tuple[str, Measurement]], stats: dict) -> list[str]:
    """Обробити валідні повідомлення. Помилки мережі/з'єднання прокидаються нагору (тоді повторюється вся пачка)."""
    failures: list[str] = []
    ordered = sorted(parsed, key=lambda item: (item[1].sensor_id, item[1].measured_at))
    for sensor_id, group in groupby(ordered, key=lambda item: item[1].sensor_id):
        items = list(group)
        # один запит «попереднього» на датчик у пачці, далі - по ланцюжку в пам'яті
        previous = _previous_value(conn, sensor_id, items[0][1].measured_at)
        for message_id, m in items:
            try:
                result = sensors.process(m, previous)
                inserted = _insert(conn, message_id, m, result)
            except (InvalidMessage, DatabaseError) as exc:
                log.error("failed message_id=%s sensor_id=%s: %s", message_id, sensor_id, exc)
                failures.append(message_id)
                continue
            # база для відхилення - останнє нормальне значення: одиночний викид не робить
            # «аномалією» наступне нормальне вимірювання
            if result.status == STATUS_OK:
                previous = result.value_norm
            stats["inserted" if inserted else "duplicates"] += 1
            if inserted and result.status != "ok":
                stats[result.status] += 1
                log.info("%s sensor_id=%s value=%s %s: %s", result.status, sensor_id, m.value, m.unit, result.reason)
    return failures


def handler(event, context):
    records = event.get("Records", [])
    stats = {"received": len(records), "inserted": 0, "duplicates": 0, "anomaly": 0, "out_of_range": 0}
    failures: list[str] = []
    parsed: list[tuple[str, Measurement]] = []
    max_lag_ms = 0

    now = datetime.now(timezone.utc)
    for record in records:
        message_id = record["messageId"]
        try:
            m = Measurement.from_dict(json.loads(record["body"]))
        except (json.JSONDecodeError, InvalidMessage) as exc:
            # повтор не допоможе: після maxReceiveCount повідомлення опиниться в DLQ для розбору
            log.error("invalid message_id=%s receive_count=%s: %s", message_id,
                      record.get("attributes", {}).get("ApproximateReceiveCount"), exc)
            failures.append(message_id)
            continue
        parsed.append((message_id, m))
        max_lag_ms = max(max_lag_ms, int((now - m.measured_at).total_seconds() * 1000))

    if parsed:
        failures += db.run_with_reconnect(lambda conn: _process_parsed(conn, parsed, stats))

    stats["failed"] = len(failures)
    stats["max_lag_ms"] = max_lag_ms
    log.info("batch %s", json.dumps(stats))
    return {"batchItemFailures": [{"itemIdentifier": message_id} for message_id in failures]}
