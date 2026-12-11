# Збереження і читання історії

## База даних

Amazon RDS for PostgreSQL 16, `db.t4g.micro` (безкоштовний рівень), у двох приватних підмережах окремої VPC без доступу з інтернету ([terraform/rds.tf](../terraform/rds.tf)). Схема - [functions/src/schema.sql](../functions/src/schema.sql). Її застосовує функція `sensors-migrate`, яку Terraform викликає при кожній зміні схеми (`aws_lambda_invocation`): база недоступна ззовні VPC, тож мігрувати її з ноутбука не вийде.

## Таблиця `measurements`

```sql
CREATE TABLE measurements (
    sensor_id    text             NOT NULL,
    measured_at  timestamptz      NOT NULL,
    sensor_type  text             NOT NULL CHECK (sensor_type IN ('temperature', 'humidity', 'pressure')),
    value        double precision NOT NULL,   -- як надіслав датчик
    unit         text             NOT NULL,
    value_norm   double precision NOT NULL,   -- у канонічній одиниці типу
    unit_norm    text             NOT NULL,   -- C | % | hPa
    lat          double precision NOT NULL CHECK (lat BETWEEN -90 AND 90),
    lon          double precision NOT NULL CHECK (lon BETWEEN -180 AND 180),
    delta        double precision,            -- відхилення від попереднього нормального значення
    status       text             NOT NULL CHECK (status IN ('ok', 'anomaly', 'out_of_range')),
    reason       text,                        -- пояснення для anomaly / out_of_range
    extra        jsonb            NOT NULL DEFAULT '{}',  -- поля, специфічні для типу
    message_id   text             NOT NULL,   -- SQS messageId першої доставки
    processed_at timestamptz      NOT NULL DEFAULT now(),
    CONSTRAINT measurements_pkey PRIMARY KEY (sensor_id, measured_at)
);

CREATE INDEX measurements_anomalies_idx ON measurements (measured_at DESC) WHERE status <> 'ok';
```

### Одна таблиця з полем типу, а не таблиця на тип

- **У всіх типів однакова структура.** Це одне число з одиницею, координати і час. Відмінності між типами - лише в додаткових похідних полях (`fahrenheit`, `comfort`, `mmHg`, `level`), і вони вміщаються в `jsonb extra`. Окремі таблиці мали б однакові колонки.
- **Основний запит - історія одного датчика** - не залежить від типу. З окремими таблицями функції історії треба було б спочатку з'ясувати, в якій таблиці шукати датчик (окремий довідник або `UNION ALL` трьох таблиць).
- **Один шлях запису.** Диспетчер ([PROCESSING.md](PROCESSING.md#обраний-дизайн-одна-функція-диспетчер)) пише одним `INSERT`; новий тип датчика не потребує міграції схеми, лише значення в `CHECK` і модуль обробника.
- **Запити між типами** (усі аномалії за годину, всі датчики в радіусі) - звичайний `SELECT` по одній таблиці.
- **Цілісність** забезпечують обмеження: `CHECK` для `sensor_type` і `status`, діапазони координат, `NOT NULL`.

Окремі таблиці варто розглядати, якщо типи мають принципово різні дані (наприклад, датчик видає вектор або зображення) або дуже різні вимоги до зберігання. Тоді також можна зробити загальну таблицю, розділену на партиції за `sensor_type`.

### Індекс для запитів за датчиком і часовим діапазоном

Первинний ключ **`(sensor_id, measured_at)`** - B-дерево, впорядковане спершу за датчиком, потім за часом. Він виконує дві ролі:

1. **ідемпотентність** запису (`ON CONFLICT (sensor_id, measured_at) DO NOTHING`, [PROCESSING.md](PROCESSING.md#ідемпотентність));
2. **індекс для історії**: усі вимірювання одного датчика лежать в індексі поспіль і відсортовані за часом. Тому `WHERE sensor_id = ? AND measured_at BETWEEN ? AND ? ORDER BY measured_at DESC LIMIT n` - це спуск до кінця діапазону і зворотне читання рівно `n` записів, без сортування і без читання зайвих рядків.

План запиту на 99 000 рядках (3 датчики, локальний PostgreSQL 16):

```
Limit (actual rows=100 loops=1)
  ->  Index Scan Backward using measurements_pkey on measurements (actual rows=100 loops=1)
        Index Cond: ((sensor_id = 'temp-kyiv-001'::text) AND (measured_at >= (now() - '01:00:00'::interval)) AND (measured_at <= now()))
```

Порядок колонок важливий: індекс `(measured_at, sensor_id)` змусив би читати вимірювання всіх датчиків за діапазон часу. Окремий індекс на `sensor_type` не потрібен: такого запиту в API немає. Частковий індекс `measurements_anomalies_idx` містить лише рядки зі статусом, відмінним від `ok` (їх мало), і майже нічого не коштує при записі, але дає змогу швидко переглянути останні аномалії.

При реальних обсягах (місяці даних) наступний крок - партиціювання `measurements` за `measured_at` (наприклад, щомісячне). Старі партиції тоді видаляються цілком (`DROP` замість масового `DELETE`), а індекси кожної партиції лишаються малими.

## Запит історії

`GET {api_base_url}/sensors/{sensor_id}/history?from=&to=&limit=` - той самий API Gateway і той самий `x-api-key`. Інтеграція Lambda proxy з функцією `sensors-history` ([functions/src/history.py](../functions/src/history.py)).

| Параметр | Формат | За замовчуванням |
|---|---|---|
| `from` | ISO 8601 (`2026-12-10T18:00:00Z`, `2026-12-10T20:00:00+02:00`; без зони - UTC) | `to` мінус 24 години |
| `to` | ISO 8601 | зараз |
| `limit` | ціле 1..1000 | 100 |

Межі включні. Відповідь - JSON-масив вимірювань **від найновішого до найстарішого**. Невідомий датчик повертає порожній масив, а некоректні параметри (`from > to`, `limit=0`, невідомий параметр, неправильний формат часу) - `400 {"error": "bad_request", "message": "..."}`.

```bash
cd lab3/terraform
BASE=$(terraform output -raw api_base_url)
KEY=$(terraform output -raw api_key)

curl -s -H "x-api-key: $KEY" \
  "$BASE/sensors/temp-kyiv-001/history?from=2026-12-10T18:00:00Z&to=2026-12-10T18:00:01Z&limit=3"
```

```json
[
  {
    "sensor_id": "temp-kyiv-001",
    "sensor_type": "temperature",
    "measured_at": "2026-12-10T18:00:00.200Z",
    "value": 21.05,
    "unit": "C",
    "normalized": { "value": 21.05, "unit": "C" },
    "location": { "lat": 50.4501, "lon": 30.5234 },
    "delta": 0.02,
    "status": "ok",
    "reason": null,
    "extra": { "fahrenheit": 69.89 },
    "processed_at": "2026-12-10T20:14:06.753Z"
  },
  {
    "sensor_id": "temp-kyiv-001",
    "sensor_type": "temperature",
    "measured_at": "2026-12-10T18:00:00.150Z",
    "value": 33.2,
    "unit": "C",
    "normalized": { "value": 33.2, "unit": "C" },
    "location": { "lat": 50.4501, "lon": 30.5234 },
    "delta": 12.17,
    "status": "anomaly",
    "reason": "jump of +12.17 C exceeds 5",
    "extra": { "fahrenheit": 91.76 },
    "processed_at": "2026-12-10T20:14:06.752Z"
  },
  {
    "sensor_id": "temp-kyiv-001",
    "sensor_type": "temperature",
    "measured_at": "2026-12-10T18:00:00.100Z",
    "value": 21.03,
    "unit": "C",
    "normalized": { "value": 21.03, "unit": "C" },
    "location": { "lat": 50.4501, "lon": 30.5234 },
    "delta": -0.04,
    "status": "ok",
    "reason": null,
    "extra": { "fahrenheit": 69.85 },
    "processed_at": "2026-12-10T20:14:06.751Z"
  }
]
```

(Відповідь отримано від того самого коду функції з локальним PostgreSQL. Друге вимірювання - викид, який позначено аномалією. Третє порівнюється з останнім нормальним значенням, тому не позначене.)

## Як функція підключається до бази

```
 Lambda (ENI у приватних підмережах, SG sensors-lambda-sg)
   │ 1. при холодному старті: GetSecretValue ──► VPC endpoint Secrets Manager (HTTPS, SG sensors-endpoints-sg)
   │ 2. TCP 5432 + TLS (CA-бандл RDS із шару) ──► RDS PostgreSQL (SG sensors-rds-sg: лише з sensors-lambda-sg)
```

- **Мережа.** Функції підключені до VPC (`vpc_config`): у кожній підмережі для них створюється ENI. База приймає з'єднання на 5432 лише від групи безпеки функцій. NAT Gateway немає: функціям потрібні тільки база і Secrets Manager, а до Secrets Manager веде інтерфейсний VPC endpoint з private DNS. Чергу SQS опитує сервіс Lambda за межами VPC, тож функції до неї не звертаються.
- **Облікові дані.** Пароль майстер-користувача генерує і ротує сам RDS (`manage_master_user_password = true`) і зберігає в Secrets Manager. Його немає ні в репозиторії, ні в Terraform state, ні в змінних середовища функцій: там лише `DB_SECRET_ARN`. Роль кожної функції має `secretsmanager:GetSecretValue` лише на цей секрет. Якщо пароль ротували, а екземпляр функції ще має старий, вхід завершується помилкою автентифікації (`28P01`), і функція перечитує секрет ([db.py](../functions/src/db.py)).
- **TLS.** Драйвер `pg8000` підключається з перевіркою сертифіката RDS. Глобальний CA-бандл AWS лежить у шарі Lambda (`/opt/rds-ca/global-bundle.pem`).
- **Перевикористання з'єднання.** З'єднання відкривається при першому виклику і зберігається в глобальній змінній модуля. Наступні виклики того самого «теплого» екземпляра (а для обробника це сотні пачок за хвилину) використовують його без нового TCP+TLS-рукостискання. Якщо з'єднання розірвалося, поки екземпляр був «заморожений», функція відкриває нове і повторює операцію (`run_with_reconnect`).

## Чому кількість з'єднань є обмеженням для serverless

У звичайного сервісу кількість з'єднань до бази визначає пул фіксованого розміру в кількох довгоживучих процесах. У Lambda **кожен паралельний екземпляр функції - окремий процес зі своїм з'єднанням**, і екземпляри не можуть ділити пул між собою. Кількість з'єднань дорівнює кількості одночасних екземплярів, а її визначає навантаження, не розробник:

- Lambda масштабується до 1000 одночасних виконань на акаунт (і більше за запитом), а при потоці з SQS сам додає паралельні виклики, поки в черзі є повідомлення.
- PostgreSQL на `db.t4g.micro` (1 ГіБ RAM) має `max_connections` близько 80-110 (за формулою RDS `DBInstanceClassMemory / 9531392`). Кожне з'єднання - окремий процес бекенда, що займає кілька МБ пам'яті, тож навіть до межі база почне деградувати.
- З'єднання від «заморожених» екземплярів лишаються відкритими, доки Lambda не прибере екземпляр (хвилини), тому вони займають слоти, навіть коли нічого не роблять.
- Коли з'єднань не вистачає, нові екземпляри отримують `too many connections`, повідомлення повертаються в чергу і повторюються, ще більше навантажуючи базу (зворотний зв'язок, а не самовідновлення).

Як це враховано тут:

| Захід | Де |
|---|---|
| Обробник має не більше 3 одночасних екземплярів, тобто не більше 3 з'єднань, незалежно від довжини черги. Черга накопичує піки, і вони обробляються з затримкою, а не перевантажують базу | `scaling_config.maximum_concurrency = var.processor_max_concurrency` в [lambda.tf](../terraform/lambda.tf) |
| Пачки до 100 повідомлень: один виклик - одне з'єднання - 100 записів | `batch_size`, `maximum_batching_window_in_seconds` |
| Одне з'єднання на екземпляр, перевикористовується між викликами | [db.py](../functions/src/db.py) |
| Частоту запитів на читання (`sensors-history`) обмежують throttling стадії і usage plan API Gateway (200 запитів/с) | [api_gateway.tf](../terraform/api_gateway.tf) |
| Метрика `DatabaseConnections` поруч із `ConcurrentExecutions` на дашборді | [monitoring.tf](../terraform/monitoring.tf) |

Інші варіанти для більшого навантаження:

- **RDS Proxy** - керований пул з'єднань між функціями і базою: тисячі з'єднань від Lambda мультиплексуються в десятки з'єднань до PostgreSQL, а при ротації пароля чи failover з'єднання не рвуться. Платний (погодинно за vCPU бази) і не входить у безкоштовний рівень, тому тут не використаний.
- **Reserved concurrency** для функції історії, як жорстка межа з'єднань від читання. На нових акаунтах загальний ліміт паралельності часто дорівнює 10, і резервування неможливе (AWS вимагає лишити 10 нерезервованих), тому тут цю межу задає throttling шлюзу.
- **Aurora Serverless v2 з Data API**: запити йдуть по HTTPS через API, без постійних з'єднань від функцій.
