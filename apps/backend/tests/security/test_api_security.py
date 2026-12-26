"""Contract and STRIDE security tests for Slice 1 FastAPI endpoints."""

from __future__ import annotations

import re
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from apps.backend.core.config import AppSettings
from apps.backend.core.logging import mask_sensitive_text
from apps.backend.main import create_app
from tests._helpers import load_openapi_spec

UTC_REGEX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

REQUIRED_SECURITY_HEADERS = (
    "content-security-policy",
    "cross-origin-resource-policy",
    "cross-origin-opener-policy",
    "x-content-type-options",
    "referrer-policy",
    "x-frame-options",
    "permissions-policy",
)

_OPENAPI_SPEC: dict[str, Any] = load_openapi_spec()


def _validate_openapi_schema(schema_name: str, payload: dict[str, Any]) -> None:
    schema = {
        "$ref": f"#/components/schemas/{schema_name}",
        "components": _OPENAPI_SPEC["components"],
    }
    validator = Draft202012Validator(schema)
    validator.validate(payload)


def _assert_security_headers(headers: Any) -> None:
    for header_name in REQUIRED_SECURITY_HEADERS:
        assert header_name in headers, f"Missing security header: {header_name}"
    assert headers["cross-origin-resource-policy"] == "same-origin"
    assert headers["cross-origin-opener-policy"] == "same-origin"
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "no-referrer"
    assert headers["x-frame-options"] == "DENY"
    assert headers["permissions-policy"] == "camera=(), microphone=(), geolocation=()"
    csp = headers["content-security-policy"]
    for directive in (
        "base-uri 'none'",
        "connect-src 'self'",
        "font-src 'self'",
        "frame-src 'none'",
        "form-action 'self'",
        "object-src 'none'",
        "frame-ancestors 'none'",
        "style-src 'self' 'unsafe-inline'",
    ):
        assert directive in csp, f"Missing CSP directive: {directive}"
    assert "x-request-id" in headers


def _make_settings(tmp_path: Path) -> AppSettings:
    return AppSettings(
        host="127.0.0.1",
        port=8000,
        launch_token="launch-secret-token-123",
        shutdown_token="shutdown-secret-token-456",
        db_path=tmp_path / "slice1.db",
    )


def test_health_live_and_ready_contract(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path), on_shutdown_request=lambda: None)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        live = client.get("/api/health/live")
        assert live.status_code == 200
        _assert_security_headers(live.headers)
        live_body = live.json()
        _validate_openapi_schema("HealthLiveResponse", live_body)
        assert live_body["status"] == "ALIVE"
        assert UTC_REGEX.match(live_body["server_time"])

        ready = client.get("/api/health/ready")
        assert ready.status_code == 200
        _assert_security_headers(ready.headers)
        ready_body = ready.json()
        _validate_openapi_schema("HealthReadyResponse", ready_body)
        assert ready_body["status"] == "READY"
        assert ready_body["db_ready"] is True
        assert ready_body["worker_status"] == "NO_CAMERAS"
        assert ready_body["active_cameras"] == 0
        assert ready_body["online_cameras"] == 0


def test_health_ready_returns_503_when_db_unavailable(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(settings=settings, on_shutdown_request=lambda: None)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        app.state.db.check_ready = lambda: (False, 0, 0)
        resp = client.get("/api/health/ready")
        assert resp.status_code == 503
        _assert_security_headers(resp.headers)
        body = resp.json()
        _validate_openapi_schema("ErrorResponse", body)
        assert body["error_code"] == "SERVICE_UNAVAILABLE"


def test_launch_token_validation_and_single_use(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(settings=settings, on_shutdown_request=lambda: None)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        missing = client.get("/__launch", follow_redirects=False)
        assert missing.status_code == 422
        _validate_openapi_schema("ErrorResponse", missing.json())
        assert missing.json()["error_code"] == "VALIDATION_ERROR"

        blank = client.get("/__launch", params={"t": "   "}, follow_redirects=False)
        assert blank.status_code == 422
        _validate_openapi_schema("ErrorResponse", blank.json())
        assert blank.json()["error_code"] == "VALIDATION_ERROR"

        wrong = client.get("/__launch", params={"t": "wrong"}, follow_redirects=False)
        assert wrong.status_code == 401
        _validate_openapi_schema("ErrorResponse", wrong.json())
        assert wrong.json()["error_code"] == "UNAUTHORIZED"

        first = client.get("/__launch", params={"t": settings.launch_token}, follow_redirects=False)
        assert first.status_code == 302
        _assert_security_headers(first.headers)
        assert first.headers["location"] == "/"
        set_cookie = first.headers["set-cookie"]
        set_cookie_lower = set_cookie.lower()
        assert "sp_session=" in set_cookie_lower
        assert "httponly" in set_cookie_lower
        assert "samesite=strict" in set_cookie_lower
        assert "path=/" in set_cookie_lower

        reused = client.get(
            "/__launch",
            params={"t": settings.launch_token},
            follow_redirects=False,
        )
        assert reused.status_code == 401
        _validate_openapi_schema("ErrorResponse", reused.json())
        assert reused.json()["error_code"] == "UNAUTHORIZED"


def test_shutdown_requires_valid_token_and_triggers_checkpoint(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    called: list[str] = []
    app = create_app(
        settings=settings,
        on_shutdown_request=lambda: called.append("shutdown"),
    )
    original_checkpoint = app.state.db.checkpoint_and_close

    def tracked_checkpoint() -> None:
        called.append("checkpoint")
        original_checkpoint()

    app.state.db.checkpoint_and_close = tracked_checkpoint

    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        missing = client.post("/__internal/shutdown")
        assert missing.status_code == 401
        _validate_openapi_schema("ErrorResponse", missing.json())
        assert missing.json()["error_code"] == "UNAUTHORIZED"

        wrong = client.post(
            "/__internal/shutdown",
            headers={"X-Shutdown-Token": "bad-token"},
        )
        assert wrong.status_code == 401
        _validate_openapi_schema("ErrorResponse", wrong.json())
        assert wrong.json()["error_code"] == "UNAUTHORIZED"

        ok = client.post(
            "/__internal/shutdown",
            headers={"X-Shutdown-Token": settings.shutdown_token},
        )
        assert ok.status_code == 202
        _assert_security_headers(ok.headers)
        body = ok.json()
        _validate_openapi_schema("ShutdownResponse", body)
        assert body["status"] == "SHUTTING_DOWN"
        assert "checkpoint" in called
        assert "shutdown" in called


def test_host_allowlist_blocks_dns_rebinding_on_get_and_post(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(settings=settings, on_shutdown_request=lambda: None)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        evil_get = client.get("/api/health/live", headers={"Host": "evil.example.com"})
        assert evil_get.status_code == 403
        _assert_security_headers(evil_get.headers)
        _validate_openapi_schema("ErrorResponse", evil_get.json())
        assert evil_get.json()["error_code"] == "FORBIDDEN_ORIGIN"

        evil_post = client.post(
            "/__internal/shutdown",
            headers={
                "Host": "evil.example.com",
                "X-Shutdown-Token": settings.shutdown_token,
            },
        )
        assert evil_post.status_code == 403
        _assert_security_headers(evil_post.headers)
        _validate_openapi_schema("ErrorResponse", evil_post.json())
        assert evil_post.json()["error_code"] == "FORBIDDEN_ORIGIN"


def test_mutating_api_v1_requires_session_cookie_and_same_origin(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(settings=settings, on_shutdown_request=lambda: None)

    @app.post("/api/v1/_test_write")
    async def test_write() -> dict[str, bool]:
        return {"ok": True}

    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        no_cookie = client.post(
            "/api/v1/_test_write",
            headers={"Origin": "http://127.0.0.1:8000"},
        )
        assert no_cookie.status_code == 401
        _validate_openapi_schema("ErrorResponse", no_cookie.json())
        assert no_cookie.json()["error_code"] == "UNAUTHORIZED"

        launch = client.get(
            "/__launch",
            params={"t": settings.launch_token},
            follow_redirects=False,
        )
        assert launch.status_code == 302

        no_origin = client.post("/api/v1/_test_write")
        assert no_origin.status_code == 403
        _validate_openapi_schema("ErrorResponse", no_origin.json())
        assert no_origin.json()["error_code"] == "FORBIDDEN_ORIGIN"

        bad_origin = client.post(
            "/api/v1/_test_write",
            headers={"Origin": "http://evil.example.com"},
        )
        assert bad_origin.status_code == 403
        _validate_openapi_schema("ErrorResponse", bad_origin.json())
        assert bad_origin.json()["error_code"] == "FORBIDDEN_ORIGIN"

        allowed = client.post(
            "/api/v1/_test_write",
            headers={"Origin": "http://127.0.0.1:8000"},
        )
        assert allowed.status_code == 200
        assert allowed.json() == {"ok": True}


def test_unhandled_exception_does_not_leak_details(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(settings=settings, on_shutdown_request=lambda: None)

    @app.get("/_test_boom")
    async def boom() -> None:
        raise RuntimeError("secret-internal-path rtsp://admin:superpass@10.0.0.1/cam")

    with TestClient(
        app,
        base_url="http://127.0.0.1:8000",
        raise_server_exceptions=False,
    ) as client:
        resp = client.get("/_test_boom")
        assert resp.status_code == 500
        _assert_security_headers(resp.headers)
        body = resp.json()
        _validate_openapi_schema("ErrorResponse", body)
        assert body["error_code"] == "INTERNAL_SERVER_ERROR"
        assert "secret-internal-path" not in resp.text
        assert "superpass" not in resp.text
        assert "Traceback" not in resp.text

    log_file = settings.log_dir / "backend.log"
    assert log_file.is_file()
    log_text = log_file.read_text(encoding="utf-8")
    assert "superpass" not in log_text
    assert settings.launch_token not in log_text
    assert settings.shutdown_token not in log_text


def test_mask_sensitive_text_masks_rtsp_and_tokens() -> None:
    raw = "rtsp://admin:p@ssword@192.168.1.5:554/stream token=abc123"
    masked = mask_sensitive_text(raw, secrets_to_mask=("abc123",))
    assert "p@ssword" not in masked
    assert "abc123" not in masked
    assert "rtsp://admin:***@192.168.1.5:554/stream" in masked

    assert mask_sensitive_text("rtsp://:secret@10.0.0.5/live") == "rtsp://:***@10.0.0.5/live"
    assert mask_sensitive_text("rtsp://user:p#ss@10.0.0.5/live") == "rtsp://user:***@10.0.0.5/live"
    assert mask_sensitive_text("rtsp://user:p?ss@10.0.0.5/live") == "rtsp://user:***@10.0.0.5/live"
    assert mask_sensitive_text("rtsp://10.0.0.5:554/live") == "rtsp://10.0.0.5:554/live"


def test_app_error_masks_rtsp_credentials_and_allows_ipv4_mapped_loopback(tmp_path: Path) -> None:
    from apps.backend.core.errors import AppError
    from apps.backend.core.security import LOOPBACK_CLIENTS

    assert "::ffff:127.0.0.1" in LOOPBACK_CLIENTS

    settings = _make_settings(tmp_path)
    app = create_app(settings=settings, on_shutdown_request=lambda: None)

    @app.get("/_test_app_err")
    async def app_err() -> None:
        raise AppError(
            status_code=400,
            error_code="BAD_REQUEST",
            message="Failed to open rtsp://:hiddenpass@10.0.0.8/stream",
        )

    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        resp = client.get("/_test_app_err")
        assert resp.status_code == 400
        body = resp.json()
        _validate_openapi_schema("ErrorResponse", body)
        assert "hiddenpass" not in body["message"]
        assert "rtsp://:***@10.0.0.8/stream" in body["message"]


def test_backend_logger_formats_utc_and_closes_handlers_on_shutdown(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    before_utc = datetime.now(UTC).replace(microsecond=0)
    app = create_app(settings=settings, on_shutdown_request=lambda: None)
    assert app.state.logger.handlers
    assert app.state.logger.handlers[0].formatter.converter is time.gmtime

    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert client.get("/api/health/live").status_code == 200
    after_utc = datetime.now(UTC).replace(microsecond=0)

    assert app.state.logger.handlers == []

    log_lines = (settings.log_dir / "backend.log").read_text(encoding="utf-8").splitlines()
    assert log_lines
    first_ts = log_lines[0].split(" ", 1)[0]
    assert UTC_REGEX.match(first_ts)
    logged_dt = datetime.strptime(first_ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    assert before_utc <= logged_dt <= after_utc


def test_middleware_rejects_duplicate_host_handles_multi_cookie_and_fail_closes_missing_client(
    tmp_path: Path,
) -> None:
    import asyncio
    import json

    settings = _make_settings(tmp_path)
    app = create_app(settings=settings, on_shutdown_request=lambda: None)

    @app.post("/api/v1/_test_multi_cookie")
    def test_multi_cookie() -> dict[str, bool]:
        return {"ok": True}

    async def _raw_asgi_call(
        *,
        method: str,
        path: str,
        headers: list[tuple[bytes, bytes]],
        client: tuple[str, int] | None,
    ) -> tuple[int, dict[str, str], dict[str, Any]]:
        status_code = 0
        resp_headers: dict[str, str] = {}
        body_chunks: list[bytes] = []

        async def receive() -> dict[str, Any]:
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message: dict[str, Any]) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                resp_headers.update(
                    {
                        k.decode("latin-1").lower(): v.decode("latin-1")
                        for k, v in message["headers"]
                    }
                )
            elif message["type"] == "http.response.body":
                body_chunks.append(message.get("body", b""))

        scope: dict[str, Any] = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": path,
            "raw_path": path.encode("ascii"),
            "query_string": b"",
            "headers": headers,
            "client": client,
            "server": ("127.0.0.1", 8000),
        }
        await app(scope, receive, send)
        payload = json.loads(b"".join(body_chunks).decode("utf-8"))
        return status_code, resp_headers, payload

    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        launch = client.get(
            "/__launch",
            params={"t": settings.launch_token},
            follow_redirects=False,
        )
        assert launch.status_code == 302
        session_cookie = client.cookies.get("sp_session")
        assert session_cookie

        async def _checks() -> None:
            # Duplicate Host headers must be rejected (403 FORBIDDEN_ORIGIN).
            dup_status, dup_headers, dup_body = await _raw_asgi_call(
                method="GET",
                path="/api/health/live",
                headers=[
                    (b"host", b"127.0.0.1:8000"),
                    (b"host", b"evil.example.com"),
                ],
                client=("127.0.0.1", 50000),
            )
            assert dup_status == 403
            assert dup_headers["cross-origin-resource-policy"] == "same-origin"
            assert dup_body["error_code"] == "FORBIDDEN_ORIGIN"

            # Missing scope["client"] must fail-closed (403 FORBIDDEN_ORIGIN).
            no_client_status, _, no_client_body = await _raw_asgi_call(
                method="GET",
                path="/api/health/live",
                headers=[(b"host", b"127.0.0.1:8000")],
                client=None,
            )
            assert no_client_status == 403
            assert no_client_body["error_code"] == "FORBIDDEN_ORIGIN"

            # Multiple Cookie headers (HTTP/2 style) must be concatenated and accepted.
            multi_status, _, multi_body = await _raw_asgi_call(
                method="POST",
                path="/api/v1/_test_multi_cookie",
                headers=[
                    (b"host", b"127.0.0.1:8000"),
                    (b"origin", b"http://127.0.0.1:8000"),
                    (b"cookie", b"other=1"),
                    (b"cookie", f"sp_session={session_cookie}".encode("latin-1")),
                ],
                client=("127.0.0.1", 50000),
            )
            assert multi_status == 200
            assert multi_body == {"ok": True}

        asyncio.run(_checks())


def test_app_error_masks_session_secrets_and_api_key(tmp_path: Path) -> None:
    from apps.backend.core.errors import AppError

    settings = AppSettings(
        host="127.0.0.1",
        port=8000,
        launch_token="launch-secret-xyz",
        shutdown_token="shutdown-secret-xyz",
        worker_token="worker-secret-xyz",
        external_api_key="external-api-key-secret-xyz",
        db_path=tmp_path / "secret_mask.db",
    )
    app = create_app(settings=settings, on_shutdown_request=lambda: None)

    @app.get("/_test_secret_err")
    def secret_err() -> None:
        raise AppError(
            status_code=400,
            error_code="BAD_REQUEST",
            message=(
                f"leaked {settings.launch_token} {settings.shutdown_token} "
                f"{settings.worker_token} {settings.external_api_key}"
            ),
            details=[{"field": "token", "reason": f"bad {settings.worker_token}"}],
        )

    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        resp = client.get("/_test_secret_err")
        assert resp.status_code == 400
        _assert_security_headers(resp.headers)
        body = resp.json()
        _validate_openapi_schema("ErrorResponse", body)
        for secret in (
            settings.launch_token,
            settings.shutdown_token,
            settings.worker_token,
            settings.external_api_key,
        ):
            assert secret not in resp.text


def test_supervisor_worker_env_strips_admin_secrets(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    import logging

    from apps.backend.core.db import DatabaseManager
    from apps.backend.core.event_bus import EventBus
    from apps.backend.core.frame_buffer import FrameBuffer
    from apps.backend.core.supervisor import WorkerSupervisor

    monkeypatch.setenv("APP_LAUNCH_TOKEN", "env-launch-secret")
    monkeypatch.setenv("APP_SHUTDOWN_TOKEN", "env-shutdown-secret")
    monkeypatch.setenv("APP_EXTERNAL_API_KEY", "env-api-key-secret")
    monkeypatch.setenv("app_launch_token", "env-launch-lower-secret")

    settings = _make_settings(tmp_path)
    supervisor = WorkerSupervisor(
        db=DatabaseManager(settings.db_path),
        settings=settings,
        frame_buffer=FrameBuffer(),
        event_bus=EventBus(),
        logger=logging.getLogger("test.worker_env_isolation"),
    )
    worker_env = supervisor._build_worker_env("wrk-sec-test")
    upper_keys = {k.upper() for k in worker_env}

    assert "APP_LAUNCH_TOKEN" not in upper_keys
    assert "APP_SHUTDOWN_TOKEN" not in upper_keys
    assert "APP_EXTERNAL_API_KEY" not in upper_keys
    assert worker_env["APP_WORKER_TOKEN"] == settings.worker_token
    assert worker_env["APP_WORKER_ID"] == "wrk-sec-test"
    assert worker_env["APP_BACKEND_URL"] == "http://127.0.0.1:8000"
    assert worker_env["APP_PARENT_PID"].isdigit()


def test_launch_token_expires_after_ttl(tmp_path: Path) -> None:
    from apps.backend.core.security import LocalSessionManager

    manager = LocalSessionManager(
        launch_token="ttl-launch-token",
        shutdown_token="ttl-shutdown-token",
        worker_token="ttl-worker-token",
        launch_token_ttl_sec=0.05,
    )
    time.sleep(0.08)
    assert manager.redeem_launch_token("ttl-launch-token") is None

    settings = _make_settings(tmp_path)
    app = create_app(settings=settings, on_shutdown_request=lambda: None)
    app.state.session_manager._launch_token_ttl_sec = 0.05
    app.state.session_manager._created_mono = time.monotonic() - 1.0
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        resp = client.get(
            "/__launch",
            params={"t": settings.launch_token},
            follow_redirects=False,
        )
        assert resp.status_code == 401
        _assert_security_headers(resp.headers)
        _validate_openapi_schema("ErrorResponse", resp.json())
        assert resp.json()["error_code"] == "UNAUTHORIZED"


def test_api_v1_mutating_body_size_limit_rejects_oversized_content_length_and_chunked(
    tmp_path: Path,
) -> None:
    import asyncio
    import json

    settings = _make_settings(tmp_path)
    app = create_app(settings=settings, on_shutdown_request=lambda: None)

    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        launch = client.get(
            "/__launch",
            params={"t": settings.launch_token},
            follow_redirects=False,
        )
        assert launch.status_code == 302
        session_cookie = client.cookies.get("sp_session")
        assert session_cookie

        oversized_payload = json.dumps(
            {
                "name": "Big Cam",
                "source_type": "VIDEO_FILE",
                "source_uri": "a.mp4",
                "pad": "x" * (257 * 1024),
            }
        ).encode("utf-8")

        resp = client.post(
            "/api/v1/cameras",
            headers={
                "Origin": "http://127.0.0.1:8000",
                "Content-Type": "application/json",
            },
            content=oversized_payload,
        )
        assert resp.status_code == 413
        _assert_security_headers(resp.headers)
        body = resp.json()
        _validate_openapi_schema("ErrorResponse", body)
        assert body["error_code"] == "PAYLOAD_TOO_LARGE"

        # Chunked body (no Content-Length header) exceeding 256 KB must also return 413.
        async def _send_chunked_oversized() -> tuple[int, dict[str, str], dict[str, Any]]:
            status_code = 0
            resp_headers: dict[str, str] = {}
            resp_chunks: list[bytes] = []
            chunks = [
                oversized_payload[: 128 * 1024],
                oversized_payload[128 * 1024 : 256 * 1024],
                oversized_payload[256 * 1024 :],
            ]
            idx = 0

            async def receive() -> dict[str, Any]:
                nonlocal idx
                if idx < len(chunks):
                    chunk = chunks[idx]
                    idx += 1
                    return {
                        "type": "http.request",
                        "body": chunk,
                        "more_body": idx < len(chunks),
                    }
                return {"type": "http.request", "body": b"", "more_body": False}

            async def send(message: dict[str, Any]) -> None:
                nonlocal status_code
                if message["type"] == "http.response.start":
                    status_code = int(message["status"])
                    resp_headers.update(
                        {
                            k.decode("latin-1").lower(): v.decode("latin-1")
                            for k, v in message["headers"]
                        }
                    )
                elif message["type"] == "http.response.body":
                    resp_chunks.append(message.get("body", b""))

            scope: dict[str, Any] = {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": "POST",
                "scheme": "http",
                "path": "/api/v1/cameras",
                "raw_path": b"/api/v1/cameras",
                "query_string": b"",
                "headers": [
                    (b"host", b"127.0.0.1:8000"),
                    (b"origin", b"http://127.0.0.1:8000"),
                    (b"content-type", b"application/json"),
                    (b"cookie", f"sp_session={session_cookie}".encode("latin-1")),
                ],
                "client": ("127.0.0.1", 50000),
                "server": ("127.0.0.1", 8000),
            }
            await app(scope, receive, send)
            return status_code, resp_headers, json.loads(b"".join(resp_chunks).decode("utf-8"))

        chunked_status, chunked_headers, chunked_body = asyncio.run(_send_chunked_oversized())
        assert chunked_status == 413
        _assert_security_headers(chunked_headers)
        _validate_openapi_schema("ErrorResponse", chunked_body)
        assert chunked_body["error_code"] == "PAYLOAD_TOO_LARGE"
