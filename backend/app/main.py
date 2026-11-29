"""DataPort API.

    uvicorn app.main:app --reload          (from the backend folder, venv active)
    -> http://localhost:8000/docs
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .ai import service as chat_service
from .api import admin, auth, catalog, chat, insights, query, requests
from .core import db
from .core.config import get_settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("dataport")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    db.open_pool(settings.database_url, settings.db_pool_max, settings.reader_database_url)
    log.info("Database pool open")
    chat_service.open_checkpointer(settings.checkpoint_database_url)
    log.info("LangGraph checkpointer ready")
    yield
    chat_service.close_checkpointer()
    db.close_pool()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="DataPort API",
        version="1.0.0",
        description="Self-service data extracts: natural language -> Query Spec -> governed SQL -> emailed extract.",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,          # bearer tokens in headers, no cookies
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
        expose_headers=["Content-Disposition"],
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        # Log the details server-side; never leak stack traces or SQL to the client.
        log.exception("Unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(status_code=500, content={"detail": "Internal server error"})

    @app.get("/api/health", tags=["health"], summary="Liveness + database check")
    def health():
        with db._pool.connection() as conn:          # noqa: SLF001
            conn.execute("SELECT 1")
        return {"status": "ok"}

    app.include_router(auth.router)
    app.include_router(catalog.router)
    app.include_router(query.router)
    app.include_router(chat.router)
    app.include_router(requests.router)
    app.include_router(insights.router)
    app.include_router(admin.router)
    return app


app = create_app()
