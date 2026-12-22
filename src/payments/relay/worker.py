import asyncio
import contextlib
import logging
from dataclasses import dataclass
from typing import Protocol

from payments.db import SessionFactory
from payments.models import Outbox
from payments.repository import OutboxRepository

logger = logging.getLogger(__name__)


class OutboxPublisher(Protocol):
    async def publish(self, entry: Outbox) -> None: ...


@dataclass(frozen=True, slots=True)
class BatchResult:
    published: int
    failed: bool


class OutboxRelay:
    def __init__(
        self,
        sessions: SessionFactory,
        publisher: OutboxPublisher,
        batch_size: int,
        poll_interval_s: float,
        max_backoff_s: float = 30.0,
    ) -> None:
        self._sessions = sessions
        self._publisher = publisher
        self._batch_size = batch_size
        self._poll_interval_s = poll_interval_s
        self._max_backoff_s = max_backoff_s

    async def publish_batch(self) -> BatchResult:
        async with self._sessions.begin() as session:
            entries = await OutboxRepository(session).lock_unpublished(self._batch_size)
            for published, entry in enumerate(entries):
                try:
                    await self._publisher.publish(entry)
                except Exception as exc:
                    logger.warning(
                        "Failed to publish outbox entry %s: %r", entry.id, exc
                    )
                    entry.record_failure(repr(exc))
                    return BatchResult(published, failed=True)
                entry.mark_published()
        return BatchResult(len(entries), failed=False)

    async def run(self, stop: asyncio.Event) -> None:
        backoff_s = self._poll_interval_s
        while not stop.is_set():
            try:
                result = await self.publish_batch()
            except Exception:
                logger.exception("Outbox relay iteration failed")
                result = BatchResult(0, failed=True)

            if result.failed:
                delay_s, backoff_s = backoff_s, min(backoff_s * 2, self._max_backoff_s)
            else:
                backoff_s = self._poll_interval_s
                batch_full = result.published == self._batch_size
                delay_s = 0 if batch_full else self._poll_interval_s

            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=delay_s)
