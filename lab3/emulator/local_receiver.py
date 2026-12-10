"""Локальний приймач для перевірки емулятора без хмари.

Повторює контракт хмарного приймача (docs/INGEST.md): перевіряє x-api-key,
валідує тіло, відповідає 202 {"message_id": ...} або 400 з описом помилки.
Повідомлення не зберігає: лише рахує прийняті й відхилені.
"""

from __future__ import annotations

import json
import logging
import os
import re
import uuid
from collections import Counter

from aiohttp import web

SENSOR_TYPES = {"temperature", "humidity", "light"}
ISO_UTC = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?Z$")
SENSOR_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
REQUIRED = ("sensor_id", "sensor_type", "value", "unit", "location", "measured_at")

log = logging.getLogger("receiver")
counters: Counter[str] = Counter()
API_KEY = web.AppKey("api_key", str)


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate(body: object) -> list[str]:
    if not isinstance(body, dict):
        return ["body must be a JSON object"]
    errors = [f"missing required field: {name}" for name in REQUIRED if name not in body]
    errors += [f"unexpected field: {name}" for name in body if name not in REQUIRED]
    if "sensor_id" in body and not (isinstance(body["sensor_id"], str) and SENSOR_ID.match(body["sensor_id"])):
        errors.append("sensor_id must be a string of 1-64 chars [A-Za-z0-9_.:-]")
    if "sensor_type" in body and body["sensor_type"] not in SENSOR_TYPES:
        errors.append(f"sensor_type must be one of {sorted(SENSOR_TYPES)}")
    if "value" in body and not _is_number(body["value"]):
        errors.append("value must be a number")
    if "unit" in body and not (isinstance(body["unit"], str) and 1 <= len(body["unit"]) <= 16):
        errors.append("unit must be a string of 1-16 chars")
    if "location" in body:
        loc = body["location"]
        if not isinstance(loc, dict) or set(loc) != {"lat", "lon"}:
            errors.append("location must be an object with exactly lat and lon")
        else:
            if not (_is_number(loc["lat"]) and -90 <= loc["lat"] <= 90):
                errors.append("location.lat must be a number in [-90, 90]")
            if not (_is_number(loc["lon"]) and -180 <= loc["lon"] <= 180):
                errors.append("location.lon must be a number in [-180, 180]")
    if "measured_at" in body and not (isinstance(body["measured_at"], str) and ISO_UTC.match(body["measured_at"])):
        errors.append("measured_at must be ISO 8601 UTC, e.g. 2026-12-10T12:00:00.000Z")
    return errors


async def ingest(request: web.Request) -> web.Response:
    if request.headers.get("x-api-key") != request.app[API_KEY]:
        counters["403"] += 1
        return web.json_response({"error": "forbidden", "message": "missing or invalid x-api-key"}, status=403)
    try:
        body = await request.json()
    except json.JSONDecodeError:
        counters["400"] += 1
        return web.json_response({"error": "validation_failed", "details": ["body is not valid JSON"]}, status=400)
    errors = validate(body)
    if errors:
        counters["400"] += 1
        return web.json_response({"error": "validation_failed", "details": errors}, status=400)
    counters["202"] += 1
    counters[f"type:{body['sensor_type']}"] += 1
    if counters["202"] % 500 == 0:
        log.info("accepted so far: %s", dict(counters))
    return web.json_response({"message_id": str(uuid.uuid4())}, status=202)


async def stats(_: web.Request) -> web.Response:
    return web.json_response(dict(counters))


def make_app(api_key: str) -> web.Application:
    app = web.Application()
    app[API_KEY] = api_key
    app.router.add_post("/measurements", ingest)
    app.router.add_get("/stats", stats)
    return app


if __name__ == "__main__":
    logging.basicConfig(level="INFO", format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    key = os.environ.get("RECEIVER_API_KEY")
    if not key:
        raise SystemExit("RECEIVER_API_KEY is required")
    web.run_app(make_app(key), host="0.0.0.0", port=int(os.environ.get("PORT", "8080")), access_log=None)
