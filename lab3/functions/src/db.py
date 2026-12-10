"""Підключення до PostgreSQL із Lambda.

* Одне з'єднання на екземпляр функції: створюється при першому виклику і
  перевикористовується наступними викликами того ж «теплого» екземпляра.
* Логін/пароль - із секрету, яким керує RDS (Secrets Manager, ротація). Секрет
  читається один раз і кешується; при помилці автентифікації (пароль щойно
  ротували) читається повторно.
* TLS з перевіркою сертифіката RDS (CA-бандл лежить у шарі Lambda).

Локально (тести) замість секрету використовуються DB_USER/DB_PASSWORD, DB_SSL=disable.
"""

from __future__ import annotations

import json
import logging
import os
import ssl

import pg8000.native
from pg8000.exceptions import DatabaseError, InterfaceError

log = logging.getLogger(__name__)

_connection: pg8000.native.Connection | None = None
_credentials: tuple[str, str] | None = None

AUTH_FAILED = {"28P01", "28000"}


def _load_credentials(refresh: bool = False) -> tuple[str, str]:
    global _credentials
    if _credentials is not None and not refresh:
        return _credentials
    secret_arn = os.environ.get("DB_SECRET_ARN")
    if secret_arn:
        import boto3  # є в середовищі виконання Lambda
        from botocore.config import Config

        # короткі тайм-аути: без них неправильно налаштований VPC endpoint «підвісить» функцію на хвилину
        client = boto3.client(
            "secretsmanager",
            config=Config(connect_timeout=3, read_timeout=5, retries={"max_attempts": 2}),
        )
        secret = client.get_secret_value(SecretId=secret_arn)
        data = json.loads(secret["SecretString"])
        _credentials = (data["username"], data["password"])
    else:
        _credentials = (os.environ["DB_USER"], os.environ["DB_PASSWORD"])
    return _credentials


def _ssl_context() -> ssl.SSLContext | None:
    if os.environ.get("DB_SSL", "require") == "disable":
        return None
    ca_file = os.environ.get("DB_SSL_CA")
    context = ssl.create_default_context(cafile=ca_file) if ca_file else ssl.create_default_context()
    return context


def _connect(user: str, password: str) -> pg8000.native.Connection:
    return pg8000.native.Connection(
        user=user,
        password=password,
        host=os.environ["DB_HOST"],
        port=int(os.environ.get("DB_PORT", "5432")),
        database=os.environ.get("DB_NAME", "sensors"),
        ssl_context=_ssl_context(),
        timeout=10,
        application_name=os.environ.get("AWS_LAMBDA_FUNCTION_NAME", "sensors-local"),
    )


def get_connection() -> pg8000.native.Connection:
    global _connection
    if _connection is not None:
        return _connection
    user, password = _load_credentials()
    try:
        _connection = _connect(user, password)
    except DatabaseError as exc:
        code = exc.args[0].get("C") if exc.args and isinstance(exc.args[0], dict) else None
        if code not in AUTH_FAILED:
            raise
        log.warning("authentication failed, re-reading the secret (password may have been rotated)")
        user, password = _load_credentials(refresh=True)
        _connection = _connect(user, password)
    log.info("opened a new database connection")
    return _connection


def reset() -> None:
    """Закрити з'єднання після мережевої помилки: наступний get_connection() відкриє нове."""
    global _connection
    if _connection is not None:
        try:
            _connection.close()
        except Exception:  # noqa: BLE001 - з'єднання вже може бути розірване
            pass
    _connection = None


def run_with_reconnect(fn):
    """Виконати fn(conn); якщо з'єднання «протухло» між викликами - перепідключитися один раз."""
    try:
        return fn(get_connection())
    except InterfaceError:
        log.warning("connection lost, reconnecting")
        reset()
        return fn(get_connection())
