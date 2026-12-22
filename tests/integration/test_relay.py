import asyncio
from uuid import uuid4

from sqlalchemy import select

from payments.db import SessionFactory
from payments.messaging.events import PAYMENTS_NEW_ROUTING_KEY
from payments.models import Outbox
from payments.relay.worker import BatchResult, OutboxRelay
from payments.repository import OutboxRepository


class RecordingPublisher:
    def __init__(self, fail_on: set[int] | None = None, delay_s: float = 0) -> None:
        self.published: list[int] = []
        self._fail_on = fail_on or set()
        self._delay_s = delay_s

    async def publish(self, entry: Outbox) -> None:
        await asyncio.sleep(self._delay_s)
        if entry.id in self._fail_on:
            raise ConnectionError("broker unavailable")
        self.published.append(entry.id)


async def add_entries(sessions: SessionFactory, count: int) -> None:
    async with sessions.begin() as session:
        outbox = OutboxRepository(session)
        for _ in range(count):
            outbox.add(
                aggregate_id=uuid4(),
                routing_key=PAYMENTS_NEW_ROUTING_KEY,
                payload={},
            )


async def load_entries(sessions: SessionFactory) -> list[Outbox]:
    async with sessions() as session:
        return list(await session.scalars(select(Outbox).order_by(Outbox.id)))


def relay(
    sessions: SessionFactory, publisher: RecordingPublisher, batch_size: int = 10
) -> OutboxRelay:
    return OutboxRelay(sessions, publisher, batch_size=batch_size, poll_interval_s=0.01)


async def test_publishes_in_order_and_marks_published(
    sessions: SessionFactory,
) -> None:
    await add_entries(sessions, 3)
    publisher = RecordingPublisher()

    first = await relay(sessions, publisher).publish_batch()
    second = await relay(sessions, publisher).publish_batch()

    assert first == BatchResult(published=3, failed=False)
    assert second == BatchResult(published=0, failed=False)
    assert publisher.published == [1, 2, 3]
    assert all(e.published_at is not None for e in await load_entries(sessions))


async def test_stops_batch_on_failure_and_records_error(
    sessions: SessionFactory,
) -> None:
    await add_entries(sessions, 3)
    publisher = RecordingPublisher(fail_on={2})

    result = await relay(sessions, publisher).publish_batch()

    assert result == BatchResult(published=1, failed=True)
    first, second, third = await load_entries(sessions)
    assert first.published_at is not None
    assert second.published_at is None
    assert second.publish_attempts == 1
    assert second.last_error is not None and "broker unavailable" in second.last_error
    assert third.published_at is None and third.publish_attempts == 0


async def test_parallel_relays_publish_each_entry_once(
    sessions: SessionFactory,
) -> None:
    await add_entries(sessions, 20)
    publisher = RecordingPublisher(delay_s=0.01)
    relays = [relay(sessions, publisher, batch_size=5) for _ in range(3)]

    first_round = await asyncio.gather(*(r.publish_batch() for r in relays))
    second_round = await asyncio.gather(*(r.publish_batch() for r in relays))

    assert [r.published for r in first_round] == [5, 5, 5]
    assert sorted(r.published for r in second_round) == [0, 0, 5]
    assert sorted(publisher.published) == list(range(1, 21))


async def test_run_stops_on_event(sessions: SessionFactory) -> None:
    await add_entries(sessions, 2)
    publisher = RecordingPublisher()
    stop = asyncio.Event()

    task = asyncio.create_task(relay(sessions, publisher).run(stop))
    await asyncio.sleep(0.1)
    stop.set()
    await asyncio.wait_for(task, timeout=1)

    assert publisher.published == [1, 2]
