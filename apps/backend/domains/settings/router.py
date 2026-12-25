"""FastAPI router for global system settings endpoints (FR-06)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, BackgroundTasks, Request

from .repository import SettingsRepository
from .schemas import SystemSettingsResponse, SystemSettingsUpdateRequest

router = APIRouter(prefix="/api/v1/system/settings", tags=["System Health & Settings"])


def _repo(request: Request) -> SettingsRepository:
    return SettingsRepository(request.app.state.db)


@router.get("", operation_id="get_system_settings", response_model=SystemSettingsResponse)
def get_system_settings(request: Request) -> dict[str, Any]:
    return _repo(request).get_settings()


@router.patch("", operation_id="update_system_settings", response_model=SystemSettingsResponse)
def update_system_settings(
    request: Request,
    payload: SystemSettingsUpdateRequest,
    background_tasks: BackgroundTasks,
) -> dict[str, Any]:
    updated = _repo(request).update_settings(payload)
    if "snapshot_quota_mb" in payload.model_fields_set:
        background_tasks.add_task(
            request.app.state.snapshot_storage.enforce_quota,
            request.app.state.db,
            updated["snapshot_quota_mb"],
            updated["updated_at"],
            request.app.state.logger,
        )
    return updated
