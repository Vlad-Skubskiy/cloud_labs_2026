"""GET /sensors/{sensor_id}/history?from=&to=&limit= (інтеграція Lambda proxy з API Gateway)."""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone

import db

log = logging.getLogger()
log.setLevel(os.environ.get("LOG_LEVEL", "INFO"))

DEFAULT_LIMIT = 100
MAX_LIMIT = 1000
DEFAULT_WINDOW = timedelta(hours=24)
_SENSOR_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")

HISTORY_SQL = """
SELECT sensor_id, sensor_type, measured_at, value, unit, value_norm, unit_norm,
       lat, lon, delta, status, reason, extra, processed_at
FROM measurements
WHERE sensor_id = :sensor_id AND measured_at >= :from_ts AND measured_at <= :to_ts
ORDER BY measured_at DESC
LIMIT :limit
"""


class BadRequest(ValueError):
    pass


def _iso(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_time(name: str, raw: str) -> datetime:
    # «+» у query string без URL-кодування перетворюється на пробіл: 2026-12-10T10:00:00 02:00
    candidate = raw.strip().replace(" ", "+")
    try:
        ts = datetime.fromisoformat(candidate.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError as exc:
        raise BadRequest(f"{name} must be an ISO 8601 timestamp, e.g. 2026-12-10T12:00:00Z") from exc
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)  # без зони - вважаємо UTC
    return ts.astimezone(timezone.utc)


def parse_params(path: dict | None, query: dict | None, now: datetime | None = None) -> dict:
    path = path or {}
    query = query or {}
    now = now or datetime.now(timezone.utc)

    sensor_id = path.get("sensor_id", "")
    if not _SENSOR_ID.match(sensor_id):
        raise BadRequest("sensor_id must be 1-64 chars [A-Za-z0-9_.:-]")

    unknown = set(query) - {"from", "to", "limit"}
    if unknown:
        raise BadRequest(f"unknown query parameters: {', '.join(sorted(unknown))}")

    to_ts = parse_time("to", query["to"]) if query.get("to") else now
    from_ts = parse_time("from", query["from"]) if query.get("from") else to_ts - DEFAULT_WINDOW
    if from_ts > to_ts:
        raise BadRequest("from must not be later than to")

    raw_limit = query.get("limit") or str(DEFAULT_LIMIT)
    if not raw_limit.isdigit() or not 1 <= int(raw_limit) <= MAX_LIMIT:
        raise BadRequest(f"limit must be an integer in [1, {MAX_LIMIT}]")

    return {"sensor_id": sensor_id, "from_ts": from_ts, "to_ts": to_ts, "limit": int(raw_limit)}


def row_to_dict(row: list) -> dict:
    (sensor_id, sensor_type, measured_at, value, unit, value_norm, unit_norm,
     lat, lon, delta, status, reason, extra, processed_at) = row
    return {
        "sensor_id": sensor_id,
        "sensor_type": sensor_type,
        "measured_at": _iso(measured_at),
        "value": value,
        "unit": unit,
        "normalized": {"value": value_norm, "unit": unit_norm},
        "location": {"lat": lat, "lon": lon},
        "delta": delta,
        "status": status,
        "reason": reason,
        "extra": extra if isinstance(extra, dict) else json.loads(extra or "{}"),
        "processed_at": _iso(processed_at),
    }


def _response(status: int, body) -> dict:
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json"},
        "body": json.dumps(body, ensure_ascii=False),
    }


def handler(event, context):
    try:
        params = parse_params(event.get("pathParameters"), event.get("queryStringParameters"))
    except BadRequest as exc:
        return _response(400, {"error": "bad_request", "message": str(exc)})

    try:
        rows = db.run_with_reconnect(lambda conn: conn.run(HISTORY_SQL, **params))
    except Exception:  # noqa: BLE001 - клієнту не віддаємо деталі помилки БД
        log.exception("history query failed")
        db.reset()
        return _response(500, {"error": "internal_error"})

    log.info("history sensor_id=%s rows=%d limit=%d", params["sensor_id"], len(rows), params["limit"])
    return _response(200, [row_to_dict(r) for r in rows])
