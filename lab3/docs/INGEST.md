# Приймання даних у чергу

## Схема

```
 Емулятор ──POST /v1/measurements──►  API Gateway (REST API)  ──SendMessage──►  SQS sensors-measurements
          x-api-key, JSON              1. ключ x-api-key + usage plan                  │ (+ DLQ)
          ◄── 202 {message_id} ──────  2. валідація тіла за JSON Schema → 400          ▼
                                       3. пряма AWS-інтеграція з SQS            Lambda sensors-processor
```

Приймач - **Amazon API Gateway (REST API) з прямою інтеграцією в Amazon SQS**. У приймачі немає жодного рядка коду: ключ, схему і відповідь перевіряє та формує сам шлюз, а тіло запиту без змін стає тілом SQS-повідомлення. Усе описано в [terraform/api_gateway.tf](../terraform/api_gateway.tf) і [terraform/sqs.tf](../terraform/sqs.tf).

REST API (v1), а не HTTP API (v2), обрано тому, що лише він має все потрібне одночасно: API-ключі в заголовку `x-api-key` з usage plan, валідацію тіла за JSON Schema і пряму інтеграцію з довільною дією SQS через шаблон запиту.

## Схема повідомлення

`POST {api_base_url}/measurements`, `Content-Type: application/json`, заголовок `x-api-key`.

| Поле | Тип | Обов'язкове | Обмеження |
|---|---|---|---|
| `sensor_id` | рядок | так | 1-64 символи `[A-Za-z0-9_.:-]` |
| `sensor_type` | рядок | так | одне з: `temperature`, `humidity`, `pressure` |
| `value` | число | так | будь-яке число (діапазон перевіряє обробник, див. [PROCESSING.md](PROCESSING.md)) |
| `unit` | рядок | так | 1-16 символів; обробник приймає `C`/`F`/`K`, `%`/`ratio`, `hPa`/`kPa`/`Pa`/`mmHg` |
| `location` | об'єкт | так | рівно два поля: `lat` (число, -90..90), `lon` (число, -180..180) |
| `measured_at` | рядок | так | ISO 8601 в UTC з суфіксом `Z`: `2026-12-10T18:00:00.150Z` (мілісекунди необов'язкові) |

Інші поля заборонені (`additionalProperties: false`): помилка в назві поля дає 400, а не тихо загублене значення.

JSON Schema (draft-04, у такому вигляді її розуміє API Gateway) задана в `local.measurement_schema` у [api_gateway.tf](../terraform/api_gateway.tf). Формат `date-time` API Gateway не перевіряє, тому для `measured_at` використано регулярний вираз.

Приклад тіла:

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

## Приклад запиту

```bash
cd lab3/terraform
URL=$(terraform output -raw ingest_url)
KEY=$(terraform output -raw api_key)

curl -i -X POST "$URL" \
  -H "x-api-key: $KEY" \
  -H "Content-Type: application/json" \
  -d '{"sensor_id":"temp-kyiv-001","sensor_type":"temperature","value":21.04,"unit":"C",
       "location":{"lat":50.4501,"lon":30.5234},"measured_at":"2026-12-10T18:00:00.150Z"}'
```

```
HTTP/2 202
content-type: application/json

{"message_id": "5f0c3b8e-8a3e-4a5e-9d0a-0f3c2a8d1b7e", "status": "queued", "request_id": "c1d2e3f4-..."}
```

`message_id` - ідентифікатор SQS-повідомлення: за ним повідомлення знаходиться в журналах обробника і в таблиці (`measurements.message_id`).

## Відповіді

| Код | Коли | Тіло |
|---|---|---|
| `202` | повідомлення в черзі | `{"message_id", "status": "queued", "request_id"}` |
| `400` | тіло не JSON або не відповідає схемі | `{"error": "validation_failed", "message", "details", "request_id"}` |
| `403` | немає або невірний `x-api-key` | `{"error": "forbidden", ...}` |
| `404` | неіснуючий шлях | `{"error": "not_found", ...}` |
| `415` | `Content-Type` не `application/json` | `{"error": "unsupported_media_type", ...}` |
| `429` | перевищено throttling (`api_rate_limit`/`api_burst_limit`) або денну квоту ключа | стандартна відповідь шлюзу |
| `502` | SQS відхилив `SendMessage` | `{"error": "queue_unavailable", ...}` |

Приклад 400 (немає `unit`, невідомий `sensor_type`):

```bash
curl -s -X POST "$URL" -H "x-api-key: $KEY" -H "Content-Type: application/json" \
  -d '{"sensor_id":"t1","sensor_type":"wind","value":1,"location":{"lat":1,"lon":2},"measured_at":"2026-12-10T18:00:00Z"}'
```

```json
{"error": "validation_failed", "message": "Invalid request body", "details": "[object has missing required properties ([\"unit\"]), instance value (\"wind\") not found in enum (possible values: [\"temperature\",\"humidity\",\"pressure\"])]", "request_id": "..."}
```

`details` - це рядок `$context.error.validationErrorString`, який формує сам API Gateway: перелік усіх порушень схеми (точне формулювання залежить від API Gateway, вище - типовий вигляд).

## Чому приймач не обробляє дані, а лише кладе їх у чергу

1. **Швидка й передбачувана відповідь датчику.** Датчик чекає лише на запис у SQS (одиниці-десятки мс), а не на перевірки, запит попереднього значення і запис у базу. Затримка приймання не залежить від стану бази.
2. **Дані не губляться, коли обробка або база недоступні.** Якщо база перезавантажується чи обробник падає, вимірювання лежать у черзі до 4 днів (`message_retention_seconds`) і будуть оброблені пізніше. Синхронний приймач у цій ситуації відповідав би 5xx, і дані пропали б (датчики зазвичай не мають великого буфера).
3. **Черга згладжує піки.** Приймач приймає стільки, скільки витримує шлюз (сотні-тисячі запитів/с), а обробник бере дані пачками до 100 повідомлень із обмеженою паралельністю (`processor_max_concurrency`). Так кількість з'єднань до бази лишається малою, хоч би скільки датчиків надсилали дані (див. [DATA.md](DATA.md#чому-кількість-зєднань-є-обмеженням-для-serverless)).
4. **Незалежне масштабування і зміна логіки.** Логіку обробки можна змінювати й розгортати, не торкаючись приймача і не зупиняючи приймання; новий споживач (наприклад, архів у S3) підключається до потоку, а датчики про це не дізнаються.
5. **Вартість і простота.** Пряма інтеграція не запускає функцію на кожен запит: оплачується лише виклик API Gateway і SQS, а Lambda викликається один раз на пачку до 100 повідомлень. Без коду в приймачі в ньому немає чого ламати.
6. **Повторні спроби без ризику для даних.** Обробка ідемпотентна (див. [PROCESSING.md](PROCESSING.md#ідемпотентність)), тому емулятор може повторити запит після тайм-ауту, а SQS може доставити повідомлення ще раз: дублів у базі не буде.

Приймач при цьому робить усе, що можна зробити без стану: перевіряє ключ, формат і обсяг (throttling і квота). Некоректні дані відкидаються ще до черги, а клієнт одразу отримує 400 з причиною.

## Що робить шаблон інтеграції

```
Action=SendMessage
&MessageBody=$util.urlEncode($input.body)                       # тіло запиту без змін
&MessageAttribute.1.Name=sensor_type&...StringValue=<sensor_type> # тип - в атрибуті повідомлення
&MessageAttribute.2.Name=api_request_id&...StringValue=$context.requestId
```

`sensor_type` в атрибуті дозволяє маршрутизувати або фільтрувати повідомлення, не розбираючи тіло (наприклад, фільтром event source mapping). `api_request_id` зв'язує запис у журналах API Gateway з повідомленням у черзі. `passthrough_behavior = NEVER`: запит з іншим `Content-Type` не потрапляє в чергу (415).

API Gateway звертається до SQS від імені ролі `sensors-apigw-sqs-role`, якій дозволено лише `sqs:SendMessage` в одну чергу.
