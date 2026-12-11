from __future__ import annotations

import logging
from pathlib import Path

import db

log = logging.getLogger()
log.setLevel(logging.INFO)

SCHEMA = Path(__file__).with_name("schema.sql")


def statements(sql: str) -> list[str]:
    lines = [line for line in sql.splitlines() if not line.strip().startswith("--")]
    return [stmt.strip() for stmt in "\n".join(lines).split(";") if stmt.strip()]


def handler(event=None, context=None):
    conn = db.get_connection()
    applied = 0
    conn.run("BEGIN")
    try:
        conn.run("SELECT pg_advisory_xact_lock(424242)")
        for stmt in statements(SCHEMA.read_text(encoding="utf-8")):
            conn.run(stmt)
            applied += 1
        conn.run("COMMIT")
    except Exception:
        conn.run("ROLLBACK")
        raise
    log.info("schema applied: %d statements", applied)
    return {"status": "ok", "statements": applied}
