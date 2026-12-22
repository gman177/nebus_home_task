# Payments Service

Async payment processing on FastAPI, PostgreSQL and RabbitMQ (FastStream). A client creates a payment over REST. A consumer processes it through an emulated gateway and sends the result to the payment's webhook URL. Events are published through a transactional outbox, failed processing is retried with exponential backoff, and messages that keep failing go to a dead letter queue.

## Run

Requirements: Docker with Compose v2, plus `make` and `curl` for the commands below. No local Python is needed: everything, including lint and tests, runs in containers on Python 3.12.

```bash
docker compose up --build
```

Or `make up` to start it in the background. Run `make` with no arguments to list every command.

| Service | What it does |
|---|---|
| `postgres` | Stores `payments` and `outbox` |
| `rabbitmq` | Message broker; management UI on port 15672 |
| `migrate` | Applies Alembic migrations, then exits |
| `api` | REST API |
| `relay` | Publishes outbox events to RabbitMQ |
| `consumer` | Processes payments, sends webhooks, retries, dead-letters |
| `webhook-sink` | Demo webhook receiver |

- API docs (Swagger): http://localhost:8000/docs
- RabbitMQ UI: http://localhost:15672 (guest / guest)
- Webhooks received by the demo sink: http://localhost:9000/received

Every API endpoint requires the `X-API-Key` header. The default key is `dev-secret-key` (set it with `API_KEY`).

## API

### Create a payment

```bash
curl -i -X POST http://localhost:8000/api/v1/payments \
  -H "X-API-Key: dev-secret-key" \
  -H "Idempotency-Key: demo-001" \
  -H "Content-Type: application/json" \
  -d '{"amount": "1500.00", "currency": "RUB", "description": "Order #42",
       "metadata": {"order_id": 42}, "webhook_url": "http://webhook-sink:9000/webhook"}'
```

```
HTTP/1.1 202 Accepted
location: /api/v1/payments/0b9f3c3e-...

{"payment_id": "0b9f3c3e-...", "status": "pending", "created_at": "2026-12-20T15:40:12.123456Z"}
```

`webhook_url` must be reachable from the consumer container, so use the compose service name (`webhook-sink`), not `localhost`.

| Case | Response |
|---|---|
| New payment | `202`, `status: pending`, `Location` header |
| Same `Idempotency-Key`, same body | `202` with the same `payment_id` and its current status, `Idempotent-Replayed: true` |
| Same `Idempotency-Key`, different body | `422`, `detail.code: idempotency_key_reused` |
| Missing `Idempotency-Key` or invalid body | `422` |
| Missing or wrong `X-API-Key` | `401` |

`amount` is a decimal with at most 2 decimal places and must be positive. `currency` is `RUB`, `USD` or `EUR`. Two bodies count as the same if they differ only in amount formatting (`"1500"` and `"1500.00"`) or in the order of `metadata` keys.

### Get a payment

```bash
curl http://localhost:8000/api/v1/payments/<payment_id> -H "X-API-Key: dev-secret-key"
```

```json
{
  "payment_id": "0b9f3c3e-...",
  "amount": "1500.00",
  "currency": "RUB",
  "description": "Order #42",
  "metadata": {"order_id": 42},
  "status": "succeeded",
  "idempotency_key": "demo-001",
  "webhook_url": "http://webhook-sink:9000/webhook",
  "webhook_delivered_at": "2026-12-20T15:40:16.002Z",
  "created_at": "2026-12-20T15:40:12.123Z",
  "processed_at": "2026-12-20T15:40:15.871Z"
}
```

After 2–5 seconds the status becomes `succeeded` (about 90% of payments) or `failed`. An unknown id returns `404`; an id that is not a UUID returns `422`.

### Webhook

When a payment is processed, the consumer sends:

```http
POST {webhook_url}
Content-Type: application/json
X-Event-Id: {payment_id}

{"event_id": "{payment_id}", "type": "payment.succeeded", "payment_id": "{payment_id}",
 "status": "succeeded", "amount": "1500.00", "currency": "RUB",
 "metadata": {"order_id": 42}, "processed_at": "2026-12-20T15:40:15.871Z"}
```

`type` is `payment.succeeded` or `payment.failed`. Delivery is at-least-once, so receivers should deduplicate by `event_id`. Any non-2xx response, timeout or network error counts as a failed delivery.

## Architecture

```mermaid
flowchart LR
    client([Client]) -->|POST / GET| api
    api -->|one transaction: payment + outbox event| pg[(PostgreSQL)]
    relay -->|SELECT ... FOR UPDATE SKIP LOCKED| pg
    relay -->|publish, publisher confirms| ex{{exchange: payments}}
    ex --> q[[payments.new]]
    q --> consumer
    consumer -->|status, webhook state| pg
    consumer -->|POST| hook([webhook_url])
    consumer -.->|failure: retry| rx{{payments.retry}}
    rx --> r1[[payments.new.retry.1<br/>TTL 2 s]]
    rx --> r2[[payments.new.retry.2<br/>TTL 4 s]]
    r1 -.->|TTL expired| ex
    r2 -.->|TTL expired| ex
    q -.->|reject| dlx{{payments.dlx}}
    dlx --> dlq[[payments.new.dlq]]
```

### Flow

1. The API inserts the payment and an `outbox` row in one transaction and returns `202`. It never talks to RabbitMQ, so it keeps accepting payments while the broker is down.
2. The relay polls unpublished outbox rows, publishes each one with publisher confirms, and only then marks it published. Several relays can run side by side, because `FOR UPDATE SKIP LOCKED` keeps them off each other's rows.
3. The consumer reads the payment and emulates the gateway (2–5 s, 90% success). It then finalizes the status with a compare-and-set (`UPDATE ... WHERE status = 'pending'`) and sends the webhook.
4. If anything fails (the webhook, the database, the network), the consumer republishes the message to a retry queue with the `attempt` header incremented, then acks the original. The retry queue's TTL expires and RabbitMQ routes the message back to `payments.new`. Attempt 1 is immediate; attempt 2 comes after 2 s and attempt 3 after another 4 s.
5. If attempt 3 fails, the message is rejected and RabbitMQ dead-letters it into `payments.new.dlq`. Messages that can never succeed (invalid payload, unknown payment) are rejected right away, without retries.

### Design decisions

- **Separate relay service.** Publishing is not tied to the HTTP process or the consumer, and it scales on its own.
- **Thin events.** A message carries only `{"payment_id": ...}`, and the consumer always reads the current state from the database. The database is the single source of truth.
- **A gateway decline is a result, not an error.** It sets `status: failed` and sends a webhook. Retries and the DLQ only handle technical failures.
- **Retries happen in the broker.** Instead of sleeping in the handler, failed messages wait in TTL queues, one queue per delay. Nothing is held in memory or lost if the consumer crashes, and it runs on stock RabbitMQ with no plugins. Each queue has a single TTL, so messages expire in FIFO order.
- **Unroutable publishes fail.** The relay and the consumer publish with `mandatory` and `on_return_raises`. A message that no queue accepts raises an error, so it is never counted as published or acked and lost.
- **Final failures use standard dead-lettering.** `payments.new` has `x-dead-letter-exchange`, and a reject moves the message to the DLQ with an `x-death` header. There is no hand-written "publish to DLQ, then ack" step that could lose or duplicate messages.
- **The consumer is idempotent.**
  - The status changes exactly once, through compare-and-set.
  - A redelivered message skips the gateway if the payment is already final.
  - `webhook_delivered_at` stops a second webhook after a successful delivery.
- **Idempotency-Key.** The key is unique, and a sha256 fingerprint of the normalized body tells a replay from a reused key. Postgres resolves concurrent requests with the same key through `INSERT ... ON CONFLICT DO NOTHING`.
- **No transactions during I/O.** The gateway call and the webhook run outside database transactions.
- **Status and currency are `VARCHAR` with `CHECK` constraints**, not PostgreSQL enums, which are awkward to change in migrations.

| Property | Guarantee |
|---|---|
| Payment creation under repeated requests | Exactly one payment per key |
| Event publication after commit | At-least-once (duplicates only if the relay crashes between publish and commit) |
| Status finalization | Exactly once |
| Webhook | At-least-once, or the message ends up in the DLQ after 3 attempts |

## Demo scenarios

### Retries and the DLQ

Make the demo receiver fail every request, then create a payment with a new `Idempotency-Key`:

```bash
SINK_FAIL_RATE=1 docker compose up -d --no-deps webhook-sink
docker compose logs -f consumer
```

The consumer makes 3 attempts, about 2 s and 4 s apart. The message then appears in `payments.new.dlq` (RabbitMQ UI → Queues). The payment keeps its final status, and `webhook_attempts` is 3. Restore the receiver with `docker compose up -d --no-deps webhook-sink`.

### Outbox while the broker is down

```bash
docker compose stop rabbitmq
# create a payment: still 202; the outbox row has published_at = NULL
docker compose start rabbitmq
# the relay publishes it, the payment is processed and the webhook arrives
```

### Inspecting the database

`make psql` opens a psql session in the `payments` database.

```sql
SELECT status, count(*), count(webhook_delivered_at) AS notified FROM payments GROUP BY status;
SELECT id, status, amount, webhook_attempts, webhook_last_error, webhook_delivered_at
  FROM payments ORDER BY created_at DESC LIMIT 10;
SELECT id, aggregate_id, published_at, publish_attempts, last_error
  FROM outbox ORDER BY id DESC LIMIT 10;
```

Any SQL client works too: `localhost:5432`, database, user and password `payments`. The `payments_test*` databases belong to the test suite.

## Configuration

All settings are environment variables (see `.env.example`). Compose sets the container hostnames itself, so a local `.env` with `localhost` URLs does not affect it.

| Variable | Default | Used by |
|---|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://payments:payments@localhost:5432/payments` | all |
| `RABBIT_URL` | `amqp://guest:guest@localhost:5672/` | relay, consumer |
| `API_KEY` | `dev-secret-key` | api |
| `LOG_LEVEL` | `INFO` | all |
| `GATEWAY_MIN_DELAY_S` / `GATEWAY_MAX_DELAY_S` | `2` / `5` | consumer |
| `GATEWAY_SUCCESS_RATE` | `0.9` | consumer |
| `RETRY_MAX_ATTEMPTS` | `3` (total attempts, including the first) | consumer, relay |
| `RETRY_BASE_DELAY_MS` | `2000` (doubles for each next retry) | consumer, relay |
| `WEBHOOK_TIMEOUT_S` | `5` | consumer |
| `CONSUMER_PREFETCH` | `10` | consumer |
| `RELAY_BATCH_SIZE` | `100` | relay |
| `RELAY_POLL_INTERVAL_S` | `0.5` | relay |
| `SINK_FAIL_RATE` | `0` | webhook-sink |

RabbitMQ does not allow changing a queue's arguments, so after changing `RETRY_MAX_ATTEMPTS` or `RETRY_BASE_DELAY_MS`, recreate the broker data with `make reset` (`docker compose down -v`).

## Tests

Lint and tests run in the `dev` compose service: the `dev` stage of the Dockerfile, which has the same Python 3.12 and runtime dependencies as the application image, plus the test and lint tools. The project folder is mounted into it, so code changes need no rebuild and `make format` writes fixes back. Tests run against Postgres from compose. Each run uses its own `payments_test*` databases. RabbitMQ is not needed: the handler tests use FastStream's in-memory `TestRabbitBroker`.

The end-to-end check runs against the full stack. It covers the API cases, processing, webhook delivery and the retry/DLQ path; `SKIP_DLQ=1` skips the last one.

| Command | What it does |
|---|---|
| `make test` | Unit and integration tests; starts Postgres if needed |
| `make test-unit` / `make test-integration` | One of the two suites |
| `make smoke` | Builds and starts the stack, then runs `scripts/smoke.sh` |
| `make lint` | `ruff check`, `ruff format --check` and `mypy` |
| `make format` | Applies ruff autofixes and formatting |
| `make test-all` | `lint`, `test` and `smoke` |
| `make clean` | Removes caches and build artifacts left by local tools |

## Project layout

```
src/payments/
├── config.py              settings from the environment
├── db.py, models.py       SQLAlchemy engine, sessions, Payment and Outbox
├── schemas.py             API request and response models
├── repository.py          data access for payments and outbox
├── service.py             idempotent payment creation with outbox event
├── api/                   FastAPI app, auth, routes
├── messaging/             event contract, retry policy, RabbitMQ topology
├── relay/                 outbox relay worker and RabbitMQ publisher
├── consumer/              processing, gateway emulation, webhook, handler
└── demo_sink.py           demo webhook receiver
migrations/                Alembic (async)
tests/unit, tests/integration
scripts/smoke.sh           end-to-end check
Makefile                   setup, lint, tests, compose shortcuts
requirements.txt           pinned runtime dependencies (also read by pyproject.toml)
requirements-dev.txt       runtime + test and lint tools
```