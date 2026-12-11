# Емулятор датчиків

Емулює три датчики різного типу. Кожен надсилає вимірювання окремим `POST`-запитом зі своєю частотою:

| sensor_id | Тип | Параметр | Одиниця | Інтервал за замовчуванням |
|---|---|---|---|---|
| `temp-kyiv-001` | `temperature` | температура повітря | `C` | 50 мс |
| `hum-lviv-001` | `humidity` | відносна вологість | `%` | 80 мс |
| `light-odesa-001` | `light` | освітленість | `lx` | 100 мс |

Повідомлення (контракт приймача - [docs/INGEST.md](../docs/INGEST.md)):

```json
{
  "sensor_id": "temp-kyiv-001",
  "sensor_type": "temperature",
  "value": 21.04,
  "unit": "C",
  "location": { "lat": 50.4501, "lon": 30.5234 },
  "measured_at": "2026-12-10T18:00:00.150Z"
}
```

Значення - випадкове блукання навколо реалістичного рівня (для освітленості - з денним циклом). З імовірністю `ANOMALY_RATE` датчик видає викид (стрибок температури, вологість > 100 %, від'ємна освітленість), щоб обробку аномалій було видно в історії.

## Конфігурація

Опис датчиків (ідентифікатор, тип, одиниця, координати, інтервал) - у [sensors.json](sensors.json). Адреса, ключ і параметри запуску задаються змінними середовища (зразок - [.env.example](.env.example)):

| Змінна | Обов'язкова | Опис |
|---|---|---|
| `TARGET_URL` | так | адреса приймача, `terraform output -raw ingest_url` |
| `API_KEY` | так | ключ для заголовка `x-api-key`, `terraform output -raw api_key` |
| `DURATION_SECONDS` | ні (300) | тривалість роботи, 1..600 с; потім емулятор зупиняється сам |
| `TEMPERATURE_INTERVAL_MS`, `HUMIDITY_INTERVAL_MS`, `LIGHT_INTERVAL_MS` | ні | перевизначають `interval_ms` із `sensors.json`; допустимо 20..100 |
| `SENSORS_CONFIG` | ні | шлях до іншого файлу опису датчиків |
| `LOG_INTERVAL_SECONDS` | ні (10) | як часто писати статистику в журнал |
| `ANOMALY_RATE` | ні (0.002) | частка навмисних викидів |
| `MAX_IN_FLIGHT` | ні (20) | максимум одночасних запитів на датчик |
| `MAX_RETRIES` | ні (2) | повтори при 429/5xx/мережевій помилці (безпечно: обробка ідемпотентна) |
| `REQUEST_TIMEOUT_SECONDS` | ні (5) | тайм-аут запиту |

Інтервал поза межами 20..100 мс, тривалість понад 10 хвилин або відсутні адреса чи ключ - помилка конфігурації (код виходу 2), емулятор не стартує.

Ключ не зберігається в репозиторії: `.env` у `.gitignore`.

## Журнал

Кожні `LOG_INTERVAL_SECONDS` і в кінці емулятор пише кількість надісланих повідомлень і помилок для кожного датчика і загалом:

```
2026-12-10 20:13:43,654 INFO emulator: FINAL sensor=temp-kyiv-001 sent=400 errors=0 retries=0 statuses={'202': 400}
2026-12-10 20:13:43,655 INFO emulator: FINAL sensor=hum-lviv-001 sent=250 errors=0 retries=0 statuses={'202': 250}
2026-12-10 20:13:43,655 INFO emulator: FINAL sensor=light-odesa-001 sent=200 errors=0 retries=0 statuses={'202': 200}
2026-12-10 20:13:43,655 INFO emulator: FINAL total sent=850 errors=0
```

`sent` - відповіді `202`. `errors` - запити, що не вдалися після всіх повторів. `statuses` - розподіл за HTTP-кодом або типом мережевої помилки. Перші 10 помилок виводяться з тілом відповіді.

Частоту витримує планувальник із фіксованим кроком: наступне вимірювання робиться через `interval_ms` після попереднього, незалежно від того, скільки триває запит. Запити йдуть паралельно, не більше `MAX_IN_FLIGHT` на датчик.

## Запуск локально без хмари

У комплекті є локальний приймач [local_receiver.py](local_receiver.py) з тим самим контрактом, що й хмарний (перевірка `x-api-key`, валідація, `202`/`400`/`403`).

```bash
cd lab3/emulator
docker compose up --build --exit-code-from emulator   # приймач + емулятор на 60 с
DURATION_SECONDS=20 docker compose up --build --exit-code-from emulator; echo "exit=$?"   # exit=0
TEMPERATURE_INTERVAL_MS=10 docker compose up --exit-code-from emulator; echo "exit=$?"    # exit=2, інтервал поза 20..100
docker compose down
```

`--exit-code-from emulator` зупиняє приймач, коли емулятор завершився, і повертає код виходу емулятора: `0` - надіслано хоча б одне повідомлення, `1` - жодного (наприклад, неправильний ключ), `2` - помилка конфігурації.

Без Docker:

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
RECEIVER_API_KEY=dev python local_receiver.py &        # http://localhost:8080/measurements, статистика: GET /stats
TARGET_URL=http://localhost:8080/measurements API_KEY=dev DURATION_SECONDS=30 python emulator.py
```

## Запуск проти хмари

```bash
cd lab3/emulator
cp .env.example .env
# заповнити TARGET_URL і API_KEY:
#   terraform -chdir=../terraform output -raw ingest_url
#   terraform -chdir=../terraform output -raw api_key

docker build -t sensors-emulator .
docker run --rm --env-file .env sensors-emulator
```

або без Docker: `set -a; . ./.env; set +a; python emulator.py`.

Для демонстрації запускайте на 5-10 хвилин (`DURATION_SECONDS=300..600`). Емулятор зупиняється сам; `Ctrl+C` зупиняє його раніше і виводить підсумок. При інтервалах за замовчуванням це ~42 запити/с, тобто ~13 000 повідомлень за 5 хвилин. При мінімальних 20 мс - 150 запитів/с (~90 000 за 10 хвилин), у межах безкоштовних лімітів SQS і Lambda.

## Тести

```bash
pip install -r requirements.txt pytest
python -m pytest -q
```

Перевіряють обмеження конфігурації, відповідність повідомлень контракту і наскрізний запуск проти локального приймача (кількість надісланих відповідає частоті, з неправильним ключем - лише помилки).
