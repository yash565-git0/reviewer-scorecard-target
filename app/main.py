"""LedgerFlow API - Multi-Tenant Invoice & Wallet Ledger Service."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.core.config import get_settings
from app.core.exceptions import LedgerFlowError
from app.db.session import dispose_engine
from app.routers import audit, auth, health, invoices, ledger, reports, users, wallets


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
    """Manage startup and graceful shutdown resources."""
    yield
    await dispose_engine()


def create_app() -> FastAPI:
    """Construct and configure the FastAPI application instance."""
    settings = get_settings()

    application = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        description="Multi-Tenant Invoice & Wallet Ledger Service backed by PostgreSQL RLS.",
        lifespan=lifespan,
    )

    if settings.CORS_ORIGINS:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=settings.CORS_ORIGINS,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
        )

    @application.exception_handler(LedgerFlowError)
    async def handle_domain_error(_: Request, exc: LedgerFlowError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})

    application.include_router(health.router)
    application.include_router(auth.router)
    application.include_router(users.router)
    application.include_router(wallets.router)
    application.include_router(invoices.router)
    application.include_router(ledger.router)
    application.include_router(audit.router)
    application.include_router(reports.router)

    return application


app = create_app()
