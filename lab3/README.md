# Lab 3: Serverless sensor event pipeline on AWS

A sensor emulator sends measurements over REST to an API Gateway endpoint that puts them, unprocessed, into an SQS queue. A Lambda function triggered by the queue validates and processes each measurement according to its sensor type and stores the result in RDS PostgreSQL. A second Lambda behind the same API Gateway returns the measurement history of a sensor. No containers run permanently: the only long-running process is the emulator, which runs for 5-10 minutes for a demo.

```
 emulator ──POST /measurements──► API Gateway ──SendMessage──► SQS ──► Lambda processor ──► RDS PostgreSQL
 (3 sensors)   x-api-key, JSON     (REST API,                   │        (dispatcher by          ▲
                                    schema validation)          ▼         sensor_type)           │
 client ──GET /sensors/{id}/history──► API Gateway ──► Lambda history ───────────────────────────┘
                                                                DLQ ──► CloudWatch alarm ──► SNS email
```

## Tech stack

| Component | Technology |
| --- | --- |
| Emulator | Python 3.12, asyncio + aiohttp, Docker |
| Ingest | Amazon API Gateway REST API: API key, JSON Schema validation, direct SQS integration |
| Queue | Amazon SQS standard queue + dead-letter queue |
| Processing and reads | AWS Lambda, Python 3.12, arm64; `pg8000` in a Lambda layer |
| Database | Amazon RDS for PostgreSQL 16 (`db.t4g.micro`), password managed by RDS in Secrets Manager |
| Monitoring | CloudWatch dashboard, DLQ alarm → SNS |
| Infrastructure as code | Terraform >= 1.5 |

## Documentation

| Topic | File |
| --- | --- |
| Emulator: configuration, logs, running | [emulator/README.md](emulator/README.md) |
| Ingest: message schema, curl example, why the receiver only queues | [docs/INGEST.md](docs/INGEST.md) |
| Processing: data flow, dispatcher design, idempotency, failed messages | [docs/PROCESSING.md](docs/PROCESSING.md) |
| Storage and history: tables, index, history API, DB connections | [docs/DATA.md](docs/DATA.md) |

## Project structure

```
lab3/
├── emulator/                 # task 1: sensor emulator (the only non-serverless part)
│   ├── emulator.py
│   ├── sensors.json          # sensor definitions: id, type, unit, location, interval
│   ├── local_receiver.py     # local stand-in for the cloud receiver
│   ├── compose.yaml          # receiver + emulator, no cloud needed
│   ├── Dockerfile
│   ├── .env.example
│   └── tests/
├── functions/                # tasks 3-4: Lambda code
│   ├── src/
│   │   ├── processor.py      # SQS-triggered dispatcher
│   │   ├── sensors/          # per-type processing: temperature, humidity, pressure
│   │   ├── history.py        # GET /sensors/{sensor_id}/history
│   │   ├── migrate.py        # applies schema.sql (invoked by Terraform)
│   │   ├── schema.sql
│   │   └── db.py             # connection: Secrets Manager, TLS, reuse
│   ├── build_layer.sh        # builds the dependency layer (called by Terraform)
│   ├── requirements.txt
│   └── tests/
├── terraform/
│   ├── api_gateway.tf        # REST API, schema, SQS integration, API key, usage plan
│   ├── sqs.tf                # queue + DLQ
│   ├── lambda.tf             # functions, IAM, SQS trigger, schema migration
│   ├── build.tf              # layer and code packaging
│   ├── rds.tf
│   ├── network.tf            # private VPC, security groups, Secrets Manager endpoint
│   ├── monitoring.tf         # dashboard, DLQ alarm
│   ├── variables.tf
│   ├── outputs.tf
│   └── terraform.tfvars.example
└── docs/
```

## Deploying to AWS

### Requirements

- Terraform >= 1.5, AWS CLI with credentials (`aws configure`)
- `python3` with `pip` and `curl` on the machine that runs Terraform (they build the Lambda layer)
- The account budget with an email alert from lab 2

### Steps

```bash
cd lab3/terraform
cp terraform.tfvars.example terraform.tfvars   # set aws_region and alert_email
terraform init
terraform apply                                # ~10 minutes, mostly RDS
```

Confirm the SNS subscription from the first AWS email, otherwise DLQ alerts are not delivered.

During `apply` Terraform packs `functions/src` and the dependency layer, creates the infrastructure, then invokes `sensors-migrate` to create the table. Only after that does it enable the SQS trigger.

### Demo

The quickest way to try the API is the Swagger UI: open `terraform output -raw docs_url` (`.../v1/docs`) in a browser, press **Authorize** and paste `terraform output -raw api_key`. `POST /measurements` has ready-made examples in the dropdown: each sensor type, an anomaly, an unknown unit that ends up in the DLQ, and an invalid body (400). The page and `/openapi.json` are served by API Gateway itself (MOCK integrations in [terraform/docs.tf](terraform/docs.tf)), so no extra Lambda is involved and no key is needed to open them.

The same from the command line:

```bash
cd lab3/terraform
URL=$(terraform output -raw ingest_url)
BASE=$(terraform output -raw api_base_url)
KEY=$(terraform output -raw api_key)

# 1. a single measurement
curl -i -X POST "$URL" -H "x-api-key: $KEY" -H "Content-Type: application/json" \
  -d "{\"sensor_id\":\"temp-kyiv-001\",\"sensor_type\":\"temperature\",\"value\":21.5,\"unit\":\"C\",\"location\":{\"lat\":50.45,\"lon\":30.52},\"measured_at\":\"$(date -u +%Y-%m-%dT%H:%M:%S.000Z)\"}"

# 2. validation error -> 400
curl -s -X POST "$URL" -H "x-api-key: $KEY" -H "Content-Type: application/json" -d '{"sensor_id":"x"}'

# 3. the emulator for 5 minutes
cd ../emulator
printf 'TARGET_URL=%s\nAPI_KEY=%s\nDURATION_SECONDS=300\n' "$URL" "$KEY" > .env
docker build -t sensors-emulator . && docker run --rm --env-file .env sensors-emulator

# 4. history, newest first
curl -s -H "x-api-key: $KEY" "$BASE/sensors/temp-kyiv-001/history?limit=5"
curl -s -H "x-api-key: $KEY" "$BASE/sensors/hum-lviv-001/history?from=$(date -u -v-10M +%Y-%m-%dT%H:%M:%SZ)&limit=3"
```

(`date -v-10M` is the macOS syntax; on Linux use `date -u -d '-10 min' ...`.)

Monitoring: `terraform output dashboard_url` shows API requests and errors, queue depth, Lambda invocations and concurrency, and RDS connections. Function logs are in `/aws/lambda/sensors-processor` and `/aws/lambda/sensors-history`.

### Cost and cleanup

During a demo everything fits in the free tier, except for the Secrets Manager VPC endpoint (about $0.011 per hour) and the RDS-managed secret (about $0.40 per month). When an emulator run ends:

```bash
terraform apply -var processing_enabled=false   # stop SQS polling between demos
terraform destroy                               # remove everything after the lab
```

Even an empty queue is polled by Lambda continuously, and these requests count towards the SQS free tier. Deleting Lambda network interfaces can take 20-30 minutes during `destroy`; this is normal.

## Running tests locally

One-time setup (Docker must be running):

```bash
cd lab3
python3 -m venv .venv
.venv/bin/pip install -r emulator/requirements.txt -r functions/requirements-dev.txt
```

Then all tests with one command:

```bash
./test.sh          # extra arguments go to pytest: ./test.sh -v, ./test.sh -k history
```

The script runs the emulator tests, then starts a temporary PostgreSQL container, waits until it is ready, runs the function tests (unit + integration: migration, idempotency, partial batch failure, history) and removes the container.

Quick run without Docker: `cd functions && python -m pytest`. Without `DB_HOST` the integration tests are skipped.
