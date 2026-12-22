from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, FastAPI

from payments.api.deps import require_api_key
from payments.api.routes import router as payments_router
from payments.config import Settings, get_settings
from payments.db import create_async_db_engine, create_session_factory
from payments.logs import configure_logging
from payments.service import PaymentService


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_async_db_engine(settings.database_url)
        app.state.payment_service = PaymentService(create_session_factory(engine))
        try:
            yield
        finally:
            await engine.dispose()

    app = FastAPI(title="Payments Service", version="1.0.0", lifespan=lifespan)
    app.state.settings = settings

    api = APIRouter(prefix="/api/v1", dependencies=[Depends(require_api_key)])
    api.include_router(payments_router)
    app.include_router(api)
    return app
