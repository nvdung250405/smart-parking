"""FastAPI application factory for Smart Parking backend."""

from __future__ import annotations

import signal
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, FastAPI, Header, Query
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse

from .core.config import AppSettings
from .core.db import DatabaseManager
from .core.errors import AppError, register_exception_handlers
from .core.event_bus import EventBus
from .core.frame_buffer import FrameBuffer
from .core.logging import close_logging_handlers, configure_logging
from .core.security import (
    SESSION_COOKIE_NAME,
    SHUTDOWN_TOKEN_HEADER,
    LocalSecurityMiddleware,
    LocalSessionManager,
)
from .core.snapshot_storage import SnapshotStorage
from .core.supervisor import WorkerSupervisor
from .core.time_utils import utc_now_iso
from .domains.cameras.router import router as cameras_router
from .domains.monitoring.router import router as monitoring_router
from .domains.settings.router import router as settings_router
from .domains.system.router import router as system_router
from .domains.violations.router import router as violations_router
from .domains.worker_bridge.router import router as worker_bridge_router
from .domains.worker_bridge.service import WorkerBridgeService
from .domains.zones.router import router as zones_router

APP_TITLE = "Smart Parking Local API"
_CLEANUP_INTERVAL_SEC = 300.0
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


def _prune_camera_status_logs(
    db: DatabaseManager,
    *,
    max_rows: int = 10_000,
    max_age_days: int = 30,
    now_utc: str | None = None,
) -> int:
    """Prune camera_status_logs older than max_age_days or exceeding max_rows newest rows."""
    if not db.db_path.is_file():
        return 0
    current_utc = utc_now_iso() if now_utc is None else now_utc
    cutoff_dt = datetime.strptime(current_utc, "%Y-%m-%dT%H:%M:%SZ") - timedelta(
        days=max(1, max_age_days)
    )
    cutoff_utc = cutoff_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    safe_max_rows = max(0, int(max_rows))

    with db.connection() as conn:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS total_rows,
                COALESCE(SUM(CASE WHEN occurred_at < ? THEN 1 ELSE 0 END), 0) AS expired_rows
            FROM camera_status_logs
            """,
            (cutoff_utc,),
        ).fetchone()
    if row is None:
        return 0
    if int(row["expired_rows"]) == 0 and int(row["total_rows"]) <= safe_max_rows:
        return 0

    with db.write_transaction() as conn:
        deleted = conn.execute(
            """
            DELETE FROM camera_status_logs
            WHERE occurred_at < ?
               OR log_id NOT IN (
                   SELECT log_id
                   FROM camera_status_logs
                   ORDER BY occurred_at DESC, log_id DESC
                   LIMIT ?
               )
            """,
            (cutoff_utc, safe_max_rows),
        ).rowcount
    return max(0, int(deleted))


def _run_storage_cleanup(
    db: DatabaseManager,
    snapshot_storage: SnapshotStorage,
    logger: Any,
) -> None:
    now_utc = utc_now_iso()
    snapshot_storage.enforce_ttl(db, now_utc)
    if not db.db_path.is_file():
        return
    with db.connection() as conn:
        row = conn.execute("SELECT snapshot_quota_mb FROM system_settings WHERE id = 1").fetchone()
    quota_mb = int(row["snapshot_quota_mb"]) if row is not None else 500
    snapshot_storage.enforce_quota(db, quota_mb, now_utc, logger)
    snapshot_storage.sweep_orphan_files(db)
    _prune_camera_status_logs(db, now_utc=now_utc)


def _resolve_static_asset(dist_dir: Path, requested_path: str) -> Path | None:
    if not requested_path or "\x00" in requested_path or "\\" in requested_path:
        return None
    dist_root = dist_dir.resolve()
    if not dist_root.is_dir():
        return None
    candidate = (dist_root / requested_path).resolve()
    try:
        candidate.relative_to(dist_root)
    except ValueError:
        return None
    if candidate.is_file():
        return candidate
    return None


def create_app(
    settings: AppSettings | None = None,
    on_shutdown_request: Callable[[], None] | None = None,
) -> FastAPI:
    """Create the FastAPI application configured for Desktop Shell Seam."""
    resolved_settings = settings if settings is not None else AppSettings.from_env()
    secrets_to_mask = [
        resolved_settings.launch_token,
        resolved_settings.shutdown_token,
        resolved_settings.worker_token,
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
        worker_token=resolved_settings.worker_token,
    )
    frame_buffer = FrameBuffer()
    event_bus = EventBus()
    snapshot_storage = SnapshotStorage(resolved_settings.snapshot_dir)
    supervisor = WorkerSupervisor(
        db=db,
        settings=resolved_settings,
        frame_buffer=frame_buffer,
        event_bus=event_bus,
        logger=logger,
    )
    worker_bridge = WorkerBridgeService(
        db=db,
        frame_buffer=frame_buffer,
        event_bus=event_bus,
        snapshot_storage=snapshot_storage,
        supervisor=supervisor,
        logger=logger,
    )
    shutdown_event = threading.Event()
    cleanup_thread: threading.Thread | None = None

    def _cleanup_loop() -> None:
        while not shutdown_event.wait(_CLEANUP_INTERVAL_SEC):
            try:
                _run_storage_cleanup(db, snapshot_storage, logger)
            except Exception as exc:
                logger.error("Storage cleanup failed type=%s", type(exc).__name__, exc_info=exc)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        nonlocal cleanup_thread
        db.initialize()
        _run_storage_cleanup(db, snapshot_storage, logger)
        supervisor.start()
        cleanup_thread = threading.Thread(
            target=_cleanup_loop,
            name="snapshot-cleanup",
            daemon=True,
        )
        cleanup_thread.start()
        logger.info("Backend initialized db_file=%s", resolved_settings.db_path.name)
        try:
            yield
        finally:
            shutdown_event.set()
            supervisor.shutdown()
            if cleanup_thread is not None and cleanup_thread.is_alive():
                cleanup_thread.join(timeout=2.0)
            db.checkpoint_and_close()
            logger.info("Backend shutdown completed")
            close_logging_handlers(logger)

    app = FastAPI(title=APP_TITLE, version="1.0.0", lifespan=lifespan)
    app.state.settings = resolved_settings
    app.state.db = db
    app.state.session_manager = session_manager
    app.state.logger = logger
    app.state.frame_buffer = frame_buffer
    app.state.event_bus = event_bus
    app.state.snapshot_storage = snapshot_storage
    app.state.supervisor = supervisor
    app.state.worker_bridge = worker_bridge
    app.state.shutdown_event = shutdown_event

    register_exception_handlers(app, logger, secrets_to_mask=tuple(secrets_to_mask))
    app.add_middleware(
        LocalSecurityMiddleware,
        settings=resolved_settings,
        session_manager=session_manager,
        is_lan_readonly_enabled=db.is_lan_readonly_enabled,
    )

    app.include_router(cameras_router)
    app.include_router(zones_router)
    app.include_router(monitoring_router)
    app.include_router(violations_router)
    app.include_router(system_router)
    app.include_router(settings_router)
    app.include_router(worker_bridge_router)

    @app.get("/", include_in_schema=False)
    @app.get("/zones", include_in_schema=False)
    @app.get("/violations", include_in_schema=False)
    @app.get("/health", include_in_schema=False)
    def spa_index_page() -> Any:
        dist_index = resolved_settings.frontend_dist_dir / "index.html"
        if dist_index.is_file():
            return FileResponse(dist_index, headers={"Cache-Control": "no-cache"})
        return HTMLResponse(
            content=_PLACEHOLDER_HTML,
            status_code=200,
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/assets/{asset_path:path}", include_in_schema=False)
    def spa_asset_file(asset_path: str) -> FileResponse:
        resolved = _resolve_static_asset(
            resolved_settings.frontend_dist_dir,
            f"assets/{asset_path}",
        )
        if resolved is None:
            raise AppError(
                status_code=404,
                error_code="NOT_FOUND",
                message="Static asset not found.",
            )
        return FileResponse(
            resolved,
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )

    @app.get("/favicon.svg", include_in_schema=False)
    def spa_favicon() -> FileResponse:
        resolved = _resolve_static_asset(resolved_settings.frontend_dist_dir, "favicon.svg")
        if resolved is None:
            raise AppError(
                status_code=404,
                error_code="NOT_FOUND",
                message="Static asset not found.",
            )
        return FileResponse(resolved, headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/api/health/live", operation_id="get_health_live")
    def get_health_live() -> dict[str, Any]:
        return {
            "status": "ALIVE",
            "server_time": utc_now_iso(),
        }

    @app.get("/api/health/ready", operation_id="get_health_ready")
    def get_health_ready() -> dict[str, Any]:
        db_ready, active_cameras, online_cameras = db.check_ready()
        if not db_ready:
            raise AppError(
                status_code=503,
                error_code="SERVICE_UNAVAILABLE",
                message="Database is not ready.",
            )
        worker_status = app.state.supervisor.get_worker_status(active_cameras)
        return {
            "status": "READY",
            "db_ready": True,
            "worker_status": worker_status,
            "active_cameras": active_cameras,
            "online_cameras": online_cameras,
            "server_time": utc_now_iso(),
        }

    @app.get("/__launch", operation_id="launch_desktop_session")
    def launch_desktop_session(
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
    def shutdown_backend(
        background_tasks: BackgroundTasks,
        x_shutdown_token: str | None = Header(default=None, alias=SHUTDOWN_TOKEN_HEADER),
    ) -> JSONResponse:
        if not session_manager.verify_shutdown_token(x_shutdown_token):
            raise AppError(
                status_code=401,
                error_code="UNAUTHORIZED",
                message="Invalid or missing shutdown token.",
            )
        shutdown_event.set()
        supervisor.shutdown()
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
