import asyncio
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select

from payments.api.app import create_app
from payments.config import Settings
from payments.db import SessionFactory
from payments.models import Outbox, Payment
from tests.conftest import API_KEY, count_rows

PAYMENTS_URL = "/api/v1/payments"
BODY: dict[str, Any] = {
    "amount": "1500.00",
    "currency": "RUB",
    "description": "Order #42",
    "metadata": {"order_id": 42, "customer": "c-1"},
    "webhook_url": "http://webhook-sink:9000/webhook",
}


@pytest.fixture
async def client(
    settings: Settings, sessions: SessionFactory
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"X-API-Key": API_KEY},
        ) as client:
            yield client


async def create(
    client: httpx.AsyncClient, key: str, body: dict[str, Any] | None = None
) -> httpx.Response:
    return await client.post(
        PAYMENTS_URL, json=body or BODY, headers={"Idempotency-Key": key}
    )


@pytest.mark.parametrize("api_key", [None, "wrong-key"])
async def test_requires_valid_api_key(
    client: httpx.AsyncClient, api_key: str | None
) -> None:
    headers = {"Idempotency-Key": "k1"}
    if api_key is not None:
        headers["X-API-Key"] = api_key
    client.headers.pop("X-API-Key")

    created = await client.post(PAYMENTS_URL, json=BODY, headers=headers)
    fetched = await client.get(f"{PAYMENTS_URL}/{uuid4()}", headers=headers)

    assert created.status_code == fetched.status_code == 401


async def test_requires_idempotency_key(client: httpx.AsyncClient) -> None:
    response = await client.post(PAYMENTS_URL, json=BODY)

    assert response.status_code == 422


@pytest.mark.parametrize(
    "override",
    [
        {"amount": "0"},
        {"amount": "1.001"},
        {"currency": "GBP"},
        {"description": ""},
        {"webhook_url": "not-a-url"},
    ],
)
async def test_rejects_invalid_body(
    client: httpx.AsyncClient, override: dict[str, Any]
) -> None:
    response = await create(client, "k1", BODY | override)

    assert response.status_code == 422


async def test_creates_pending_payment_with_outbox_event(
    client: httpx.AsyncClient, sessions: SessionFactory
) -> None:
    response = await create(client, "k1")

    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "pending"
    assert set(body) == {"payment_id", "status", "created_at"}
    assert response.headers["Location"] == f"{PAYMENTS_URL}/{body['payment_id']}"
    assert "Idempotent-Replayed" not in response.headers

    async with sessions() as session:
        event = (await session.scalars(select(Outbox))).one()
    assert event.routing_key == "payments.new"
    assert event.payload == {"payment_id": body["payment_id"]}
    assert event.published_at is None


async def test_replay_returns_same_payment(
    client: httpx.AsyncClient, sessions: SessionFactory
) -> None:
    first = await create(client, "k1")
    equivalent = BODY | {
        "amount": "1500",
        "metadata": {"customer": "c-1", "order_id": 42},
    }
    second = await create(client, "k1", equivalent)

    assert second.status_code == 202
    assert second.json()["payment_id"] == first.json()["payment_id"]
    assert second.headers["Idempotent-Replayed"] == "true"
    assert await count_rows(sessions, Payment) == 1
    assert await count_rows(sessions, Outbox) == 1


async def test_rejects_key_reuse_with_different_body(
    client: httpx.AsyncClient, sessions: SessionFactory
) -> None:
    await create(client, "k1")
    response = await create(client, "k1", BODY | {"amount": "99.99"})

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "idempotency_key_reused"
    assert await count_rows(sessions, Payment) == 1


async def test_concurrent_requests_with_same_key_create_one_payment(
    client: httpx.AsyncClient, sessions: SessionFactory
) -> None:
    responses = await asyncio.gather(*(create(client, "k1") for _ in range(10)))

    assert {r.status_code for r in responses} == {202}
    assert len({r.json()["payment_id"] for r in responses}) == 1
    assert sum(r.headers.get("Idempotent-Replayed") == "true" for r in responses) == 9
    assert await count_rows(sessions, Payment) == 1
    assert await count_rows(sessions, Outbox) == 1


async def test_get_payment_returns_details(client: httpx.AsyncClient) -> None:
    payment_id = (await create(client, "k1")).json()["payment_id"]

    response = await client.get(f"{PAYMENTS_URL}/{payment_id}")

    assert response.status_code == 200
    body = response.json()
    assert body["payment_id"] == payment_id
    assert body["amount"] == "1500.00"
    assert body["currency"] == "RUB"
    assert body["description"] == "Order #42"
    assert body["metadata"] == BODY["metadata"]
    assert body["status"] == "pending"
    assert body["idempotency_key"] == "k1"
    assert body["webhook_url"] == BODY["webhook_url"]
    assert body["processed_at"] is None
    assert body["webhook_delivered_at"] is None


async def test_get_unknown_payment(client: httpx.AsyncClient) -> None:
    assert (await client.get(f"{PAYMENTS_URL}/{uuid4()}")).status_code == 404
    assert (await client.get(f"{PAYMENTS_URL}/not-a-uuid")).status_code == 422
