import logging
import random
from collections import deque
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, Request, Response

from payments.config import Settings, get_settings
from payments.logs import configure_logging

HISTORY_SIZE = 100

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    fail_rate = settings.sink_fail_rate
    received: deque[dict[str, Any]] = deque(maxlen=HISTORY_SIZE)

    app = FastAPI(title="Webhook sink (demo)")

    @app.post("/webhook")
    async def receive(request: Request) -> Response:
        status_code = 500 if random.random() < fail_rate else 200
        event_id = request.headers.get("X-Event-Id")
        received.appendleft(
            {
                "received_at": datetime.now(UTC).isoformat(),
                "event_id": event_id,
                "responded": status_code,
                "body": await request.json(),
            }
        )
        logger.info("Webhook %s answered with %d", event_id, status_code)
        return Response(status_code=status_code)

    @app.get("/received")
    async def list_received() -> list[dict[str, Any]]:
        return list(received)

    return app
