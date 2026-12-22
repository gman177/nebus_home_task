from functools import lru_cache
from typing import Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://payments:payments@localhost:5432/payments"
    rabbit_url: str = "amqp://guest:guest@localhost:5672/"
    api_key: SecretStr = SecretStr("dev-secret-key")
    log_level: str = "INFO"

    gateway_min_delay_s: float = Field(default=2.0, ge=0)
    gateway_max_delay_s: float = Field(default=5.0, ge=0)
    gateway_success_rate: float = Field(default=0.9, ge=0, le=1)

    retry_max_attempts: int = Field(default=3, ge=1)
    retry_base_delay_ms: int = Field(default=2000, gt=0)

    webhook_timeout_s: float = Field(default=5.0, gt=0)
    consumer_prefetch: int = Field(default=10, ge=1)

    relay_batch_size: int = Field(default=100, ge=1)
    relay_poll_interval_s: float = Field(default=0.5, gt=0)

    sink_fail_rate: float = Field(default=0.0, ge=0, le=1)

    @model_validator(mode="after")
    def _check_gateway_delays(self) -> Self:
        if self.gateway_min_delay_s > self.gateway_max_delay_s:
            raise ValueError("GATEWAY_MIN_DELAY_S must not exceed GATEWAY_MAX_DELAY_S")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
