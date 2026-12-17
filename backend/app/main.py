from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1 import assets, auth, export, review, submissions
from app.config import get_settings
from app.db import close_pool, get_conn, init_pool, run_migrations
from app.services.canaries import ensure_default_canaries
from app.services.r2 import get_r2_service

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("streetlight.api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    if not settings.skip_startup_migrations:
        run_migrations(settings.database_url)
    init_pool(settings.database_url)
    try:
        r2 = get_r2_service()
        r2.ensure_private_bucket()
        with get_conn() as conn:
            ensure_default_canaries(conn, r2)
    except Exception as exc:
        logger.warning("Startup storage/canary bootstrap deferred: %s", exc)
    yield
    close_pool()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Streetlight.nyc Civic Ground-Truth Suite API",
        version="0.2.0",
        description="Streetlight.nyc Suite: App 01 Transit & Accessibility + App 02 Curb & Alternate Side Parking",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Requested-With"],
    )

    @app.middleware("http")
    async def security_headers_middleware(request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return resp

    app.include_router(auth.router, prefix="/api/v1")
    app.include_router(assets.router, prefix="/api/v1")
    app.include_router(submissions.router, prefix="/api/v1")
    app.include_router(review.router, prefix="/api/v1")
    app.include_router(export.router, prefix="/api/v1")

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "service": "streetlight-nyc-api"}

    return app


app = create_app()
