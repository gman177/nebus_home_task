from dataclasses import dataclass
from typing import Self

from payments.config import Settings
from payments.messaging.events import PAYMENTS_NEW_ROUTING_KEY


def retry_routing_key(attempt: int) -> str:
    return f"{PAYMENTS_NEW_ROUTING_KEY}.retry.{attempt}"


@dataclass(frozen=True, slots=True)
class Retry:
    routing_key: str
    next_attempt: int


@dataclass(frozen=True, slots=True)
class DeadLetter:
    pass


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_attempts: int
    base_delay_ms: int

    @classmethod
    def from_settings(cls, settings: Settings) -> Self:
        return cls(settings.retry_max_attempts, settings.retry_base_delay_ms)

    def retried_attempts(self) -> range:
        return range(1, self.max_attempts)

    def delay_ms(self, attempt: int) -> int:
        return self.base_delay_ms * 2 ** (attempt - 1)

    def next_step(self, attempt: int) -> Retry | DeadLetter:
        if attempt >= self.max_attempts:
            return DeadLetter()
        return Retry(retry_routing_key(attempt), attempt + 1)
