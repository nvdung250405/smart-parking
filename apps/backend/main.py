"""FastAPI application factory for Smart Parking backend (Slice 1)."""

from __future__ import annotations

import signal
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import BackgroundTasks, FastAPI, Header, Query
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse

from .core.config import DEFAULT_FRONTEND_DIST_DIR, AppSettings
from .core.db import DatabaseManager
from .core.errors import AppError, register_exception_handlers
from .core.logging import close_logging_handlers, configure_logging
from .core.security import (
    SESSION_COOKIE_NAME,
    SHUTDOWN_TOKEN_HEADER,
    LocalSecurityMiddleware,
    LocalSessionManager,
)
from .core.time_utils import utc_now_iso
from .domains.cameras.router import router as cameras_router
from .domains.monitoring.router import router as monitoring_router
from .domains.settings.router import router as settings_router
from .domains.zones.router import router as zones_router

APP_TITLE = "Smart Parking Local API"
_PLACEHOLDER_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Smart Parking</title>
</head>
<body>
  <main>
    <h1>Smart Parking — Walking Skeleton Ready</h1>
    <p>Local backend and SQLite WAL storage are ready.</p>
  </main>
</body>
</html>
"""


def _schedule_soft_shutdown() -> None:
    def _raise_sigint() -> None:
        # Use raise_signal so Windows does not broadcast CTRL_C_EVENT to the parent process group.
        signal.raise_signal(signal.SIGINT)

    timer = threading.Timer(0.1, _raise_sigint)
    timer.daemon = True
    timer.start()


def create_app(
    settings: AppSettings | None = None,
    on_shutdown_request: Callable[[], None] | None = None,
) -> FastAPI:
    """Create the FastAPI application configured for Desktop Shell Seam."""
    resolved_settings = settings if settings is not None else AppSettings.from_env()
    secrets_to_mask = [
        resolved_settings.launch_token,
        resolved_settings.shutdown_token,
    ]
    if resolved_settings.external_api_key:
        secrets_to_mask.append(resolved_settings.external_api_key)
    logger = configure_logging(
        resolved_settings.log_dir,
        secrets_to_mask=tuple(secrets_to_mask),
    )
    db = DatabaseManager(resolved_settings.db_path, resolved_settings.schema_path)
    session_manager = LocalSessionManager(
        launch_token=resolved_settings.launch_token,
        shutdown_token=resolved_settings.shutdown_token,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        db.initialize()
        logger.info("Backend initialized db_file=%s", resolved_settings.db_path.name)
        try:
            yield
        finally:
            db.checkpoint_and_close()
            logger.info("Backend shutdown completed")
            close_logging_handlers(logger)

    app = FastAPI(title=APP_TITLE, version="1.0.0", lifespan=lifespan)
    app.state.settings = resolved_settings
    app.state.db = db
    app.state.session_manager = session_manager
    app.state.logger = logger

    register_exception_handlers(app, logger)
    app.add_middleware(
        LocalSecurityMiddleware,
        settings=resolved_settings,
        session_manager=session_manager,
        is_lan_readonly_enabled=db.is_lan_readonly_enabled,
    )

    app.include_router(cameras_router)
    app.include_router(zones_router)
    app.include_router(monitoring_router)
    app.include_router(settings_router)

    @app.get("/", include_in_schema=False)
    async def index_page() -> Any:
        dist_index = DEFAULT_FRONTEND_DIST_DIR / "index.html"
        if dist_index.is_file():
            return FileResponse(dist_index)
        return HTMLResponse(content=_PLACEHOLDER_HTML, status_code=200)

    @app.get("/api/health/live", operation_id="get_health_live")
    async def get_health_live() -> dict[str, Any]:
        return {
            "status": "ALIVE",
            "server_time": utc_now_iso(),
        }

    @app.get("/api/health/ready", operation_id="get_health_ready")
    async def get_health_ready() -> dict[str, Any]:
        db_ready, active_cameras, online_cameras = db.check_ready()
        if not db_ready:
            raise AppError(
                status_code=503,
                error_code="SERVICE_UNAVAILABLE",
                message="Database is not ready.",
            )
        worker_status = "NO_CAMERAS" if active_cameras == 0 else "DEGRADED"
        return {
            "status": "READY",
            "db_ready": True,
            "worker_status": worker_status,
            "active_cameras": active_cameras,
            "online_cameras": online_cameras,
            "server_time": utc_now_iso(),
        }

    @app.get("/__launch", operation_id="launch_desktop_session")
    async def launch_desktop_session(
        t: str = Query(..., min_length=1, pattern=r"\S"),
    ) -> RedirectResponse:
        session_token = session_manager.redeem_launch_token(t)
        if session_token is None:
            raise AppError(
                status_code=401,
                error_code="UNAUTHORIZED",
                message="Invalid or already used launch token.",
            )
        response = RedirectResponse(url="/", status_code=302)
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=session_token,
            httponly=True,
            samesite="strict",
            path="/",
        )
        return response

    @app.post("/__internal/shutdown", operation_id="shutdown_backend", status_code=202)
    async def shutdown_backend(
        background_tasks: BackgroundTasks,
        x_shutdown_token: str | None = Header(default=None, alias=SHUTDOWN_TOKEN_HEADER),
    ) -> JSONResponse:
        if not session_manager.verify_shutdown_token(x_shutdown_token):
            raise AppError(
                status_code=401,
                error_code="UNAUTHORIZED",
                message="Invalid or missing shutdown token.",
            )
        db.checkpoint_and_close()
        logger.info("Graceful shutdown requested via internal endpoint")

        def _trigger_shutdown() -> None:
            if on_shutdown_request is not None:
                on_shutdown_request()
                return
            _schedule_soft_shutdown()

        background_tasks.add_task(_trigger_shutdown)
        return JSONResponse(
            status_code=202,
            content={
                "status": "SHUTTING_DOWN",
                "server_time": utc_now_iso(),
            },
        )

    return app
