"""Internal HTTP reporter for sending CV worker batches and JPEG frames."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote
from uuid import uuid4

import httpx

WORKER_TOKEN_HEADER = "X-Worker-Token"


class WorkerReporter:
    """Thin synchronous HTTP client targeting backend /__internal/worker/* endpoints."""

    def __init__(
        self,
        *,
        backend_url: str,
        worker_token: str,
        worker_id: str,
        timeout_sec: float = 5.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._worker_id = worker_id
        self._client = httpx.Client(
            base_url=backend_url.rstrip("/"),
            headers={WORKER_TOKEN_HEADER: worker_token},
            timeout=timeout_sec,
            transport=transport,
            trust_env=False,
        )

    def fetch_config(self) -> dict[str, Any]:
        """Fetch latest camera, zone, and runtime settings from the backend."""
        response = self._client.get("/__internal/worker/config")
        response.raise_for_status()
        return dict(response.json())

    def send_event_batch(
        self,
        *,
        camera_id: str,
        sequence_no: int,
        sent_at: str,
        metrics: dict[str, Any],
        events: list[dict[str, Any]],
        batch_id: str | None = None,
    ) -> dict[str, Any]:
        """Post a schema-compliant WorkerEventBatchRequest to the backend."""
        payload: dict[str, Any] = {
            "schema_version": 1,
            "message_type": "WORKER_EVENT_BATCH_REQUEST",
            "batch_id": batch_id or f"bat-{uuid4().hex[:12]}",
            "worker_id": self._worker_id,
            "camera_id": camera_id,
            "sequence_no": sequence_no,
            "sent_at": sent_at,
            "metrics": metrics,
            "events": events,
        }
        response = self._client.post("/__internal/worker/events", json=payload)
        response.raise_for_status()
        return dict(response.json())

    def upload_frame(self, camera_id: str, jpeg_bytes: bytes) -> bool:
        """Upload latest preview JPEG bytes for camera_id; return True on 2xx."""
        encoded_camera_id = quote(camera_id, safe="")
        response = self._client.put(
            f"/__internal/worker/cameras/{encoded_camera_id}/frame",
            content=jpeg_bytes,
            headers={"Content-Type": "image/jpeg"},
        )
        return 200 <= response.status_code < 300

    def close(self) -> None:
        """Close the underlying HTTP client connection pool."""
        self._client.close()
