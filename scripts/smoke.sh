#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

API="${API_URL:-http://localhost:8000/api/v1/payments}"
SINK="${SINK_URL:-http://localhost:9000}"
RABBIT="${RABBIT_API_URL:-http://localhost:15672/api}"
KEY="${API_KEY:-dev-secret-key}"
RUN="smoke-$(date +%s)-$$"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

pass() { echo "ok    $*"; }
fail() { echo "FAIL  $*" >&2; exit 1; }
field() { docker compose exec -T api python -c "import json, sys; print(json.load(sys.stdin)$1)"; }

body() {
  printf '{"amount":"%s","currency":"RUB","description":"smoke","metadata":{"run":"%s"},"webhook_url":"http://webhook-sink:9000/webhook"}' "$1" "$RUN"
}

create() {
  curl -s -D "$TMP/headers" -o "$TMP/body" -w '%{http_code}' -X POST "$API" \
    -H "X-API-Key: $KEY" -H "Idempotency-Key: $1" -H "Content-Type: application/json" \
    -d "$(body "$2")"
}

header() { grep -i "^$1:" "$TMP/headers" | cut -d' ' -f2- | tr -d '\r'; }

get_payment() { curl -s -H "X-API-Key: $KEY" "$API/$1"; }

wait_until() {
  local timeout=$1; shift
  for _ in $(seq "$timeout"); do
    if "$@"; then return 0; fi
    sleep 1
  done
  return 1
}

api_ready() {
  [ "$(curl -s -o /dev/null -w '%{http_code}' -H "X-API-Key: $KEY" "$API/00000000-0000-0000-0000-000000000000")" = 404 ]
}
sink_ready() { curl -sf -o /dev/null "$SINK/received"; }
webhook_delivered() { [ "$(get_payment "$1" | field '["webhook_delivered_at"]')" != None ]; }
dlq_size() { curl -s -u guest:guest "$RABBIT/queues/%2F/payments.new.dlq" | field '.get("messages", 0)'; }
dlq_grew() { [ "$(dlq_size)" -gt "$1" ]; }
webhook_attempts() {
  docker compose exec -T postgres psql -U payments -d payments -tAc \
    "SELECT webhook_attempts FROM payments WHERE id = '$1'"
}

wait_until 60 api_ready || fail "API is not ready"

code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$API" -H "Idempotency-Key: $RUN" -d "$(body 10)")
[ "$code" = 401 ] || fail "no X-API-Key: expected 401, got $code"
pass "missing X-API-Key -> 401"

code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$API" -H "X-API-Key: $KEY" \
  -H "Content-Type: application/json" -d "$(body 10)")
[ "$code" = 422 ] || fail "no Idempotency-Key: expected 422, got $code"
pass "missing Idempotency-Key -> 422"

code=$(create "$RUN-1" 1500.00)
[ "$code" = 202 ] || fail "create: expected 202, got $code"
payment_id=$(field '["payment_id"]' < "$TMP/body")
[ "$(field '["status"]' < "$TMP/body")" = pending ] || fail "create: status is not pending"
[ "$(header Location)" = "/api/v1/payments/$payment_id" ] || fail "create: bad Location header"
pass "create -> 202 pending, payment $payment_id"

code=$(create "$RUN-1" 1500)
[ "$code" = 202 ] || fail "replay: expected 202, got $code"
[ "$(field '["payment_id"]' < "$TMP/body")" = "$payment_id" ] || fail "replay: different payment_id"
[ "$(header Idempotent-Replayed)" = true ] || fail "replay: no Idempotent-Replayed header"
pass "replay with the same key and body -> same payment"

code=$(create "$RUN-1" 99.99)
[ "$code" = 422 ] || fail "key reuse: expected 422, got $code"
[ "$(field '["detail"]["code"]' < "$TMP/body")" = idempotency_key_reused ] || fail "key reuse: wrong error code"
pass "same key, different body -> 422 idempotency_key_reused"

code=$(curl -s -o /dev/null -w '%{http_code}' -H "X-API-Key: $KEY" "$API/00000000-0000-0000-0000-000000000000")
[ "$code" = 404 ] || fail "unknown payment: expected 404, got $code"
pass "unknown payment -> 404"

wait_until 30 webhook_delivered "$payment_id" || fail "payment $payment_id was not processed and notified"
status=$(get_payment "$payment_id" | field '["status"]')
pass "payment processed: $status, webhook delivered"

curl -s "$SINK/received" | grep -q "$payment_id" || fail "webhook-sink did not receive the event"
pass "webhook-sink received the event"

if [ "${SKIP_DLQ:-0}" = 1 ]; then
  echo "skipped retry/DLQ scenario"
  exit 0
fi

restore_sink() { docker compose up -d --no-deps webhook-sink >/dev/null 2>&1; }
trap 'restore_sink; rm -rf "$TMP"' EXIT
SINK_FAIL_RATE=1 docker compose up -d --no-deps webhook-sink >/dev/null 2>&1
wait_until 30 sink_ready || fail "webhook-sink did not restart"

dlq_before=$(dlq_size)
create "$RUN-dlq" 42.00 >/dev/null
dlq_payment=$(field '["payment_id"]' < "$TMP/body")
wait_until 60 dlq_grew "$dlq_before" || fail "message for $dlq_payment did not reach payments.new.dlq"
attempts=$(webhook_attempts "$dlq_payment")
[ "$attempts" = 3 ] || fail "expected 3 webhook attempts, got $attempts"
dlq_status=$(get_payment "$dlq_payment" | field '["status"]')
[ "$dlq_status" != pending ] || fail "dead-lettered payment is still pending"
pass "webhook always failing -> 3 attempts, message in payments.new.dlq, status $dlq_status"

echo "all checks passed"
