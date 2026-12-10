-- Одна таблиця для всіх типів датчиків; специфічні для типу поля - у jsonb extra.
-- Первинний ключ (sensor_id, measured_at) одночасно:
--   * забезпечує ідемпотентність (INSERT ... ON CONFLICT DO NOTHING),
--   * є індексом для GET /sensors/{id}/history?from&to (зворотне сканування B-дерева).
CREATE TABLE IF NOT EXISTS measurements (
    sensor_id    text             NOT NULL,
    measured_at  timestamptz      NOT NULL,
    sensor_type  text             NOT NULL CHECK (sensor_type IN ('temperature', 'humidity', 'light')),
    value        double precision NOT NULL,
    unit         text             NOT NULL,
    value_norm   double precision NOT NULL,
    unit_norm    text             NOT NULL,
    lat          double precision NOT NULL CHECK (lat BETWEEN -90 AND 90),
    lon          double precision NOT NULL CHECK (lon BETWEEN -180 AND 180),
    delta        double precision,
    status       text             NOT NULL CHECK (status IN ('ok', 'anomaly', 'out_of_range')),
    reason       text,
    extra        jsonb            NOT NULL DEFAULT '{}'::jsonb,
    message_id   text             NOT NULL,
    processed_at timestamptz      NOT NULL DEFAULT now(),
    CONSTRAINT measurements_pkey PRIMARY KEY (sensor_id, measured_at)
);

-- Аномалії переглядають окремо і їх мало: частковий індекс майже нічого не коштує при записі.
CREATE INDEX IF NOT EXISTS measurements_anomalies_idx
    ON measurements (measured_at DESC)
    WHERE status <> 'ok';
