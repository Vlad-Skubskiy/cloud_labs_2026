CREATE TABLE IF NOT EXISTS measurements (
    sensor_id    text             NOT NULL,
    measured_at  timestamptz      NOT NULL,
    sensor_type  text             NOT NULL,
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

ALTER TABLE measurements DROP CONSTRAINT IF EXISTS measurements_sensor_type_check;

ALTER TABLE measurements ADD CONSTRAINT measurements_sensor_type_check
    CHECK (sensor_type IN ('temperature', 'humidity', 'pressure')) NOT VALID;

CREATE INDEX IF NOT EXISTS measurements_anomalies_idx
    ON measurements (measured_at DESC)
    WHERE status <> 'ok';
