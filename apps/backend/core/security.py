"""Local session token management and STRIDE ASGI security middleware."""

from __future__ import annotations

import hmac
import re
import secrets
import threading
import time
from collections.abc import Callable
from http.cookies import SimpleCookie
from uuid import uuid4

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .config import AppSettings
from .errors import apply_security_headers, build_error_response

SESSION_COOKIE_NAME = "sp_session"
SHUTDOWN_TOKEN_HEADER = "X-Shutdown-Token"
WORKER_TOKEN_HEADER = "X-Worker-Token"
EXTERNAL_API_KEY_HEADER = "X-API-Key"
LOOPBACK_CLIENTS = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1", "localhost", "testclient"})
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
MAX_API_BODY_BYTES = 256 * 1024
MAX_WORKER_EVENTS_BODY_BYTES = 16 * 1024 * 1024
DEFAULT_LAUNCH_TOKEN_TTL_SEC = 120.0

_LAN_READONLY_PATH_PATTERNS = (
    re.compile(r"^/api/v1/lots/[^/]+/summary$"),
    re.compile(r"^/api/v1/lots/[^/]+/slots$"),
    re.compile(r"^/api/v1/cameras/[^/]+/slots$"),
)


class LocalSessionManager:
    """Thread-safe one-time launch token exchange and in-memory session registry."""

    def __init__(
        self,
        launch_token: str,
        shutdown_token: str,
        worker_token: str = "",
        launch_token_ttl_sec: float = DEFAULT_LAUNCH_TOKEN_TTL_SEC,
    ) -> None:
        self._launch_token = launch_token
        self._shutdown_token = shutdown_token
        self._worker_token = worker_token
        self._launch_token_ttl_sec = float(launch_token_ttl_sec)
        self._created_mono = time.monotonic()
        self._launch_token_redeemed = False
        self._sessions: set[str] = set()
        self._lock = threading.Lock()

    def redeem_launch_token(self, token: str | None) -> str | None:
        """Exchange the one-time launch token for a session cookie token."""
        if not token:
            return None
        with self._lock:
            if (
                self._launch_token_ttl_sec > 0.0
                and (time.monotonic() - self._created_mono) > self._launch_token_ttl_sec
            ):
                return None
            matches = hmac.compare_digest(token, self._launch_token)
            if not matches or self._launch_token_redeemed:
                return None
            self._launch_token_redeemed = True
            session_token = secrets.token_urlsafe(32)
            self._sessions.add(session_token)
            return session_token

    def verify_session_cookie(self, token: str | None) -> bool:
        """Verify session cookie value against active in-memory sessions."""
        if not token:
            return False
        with self._lock:
            matched = False
            for existing in self._sessions:
                if hmac.compare_digest(token, existing):
                    matched = True
            return matched

    def verify_shutdown_token(self, token: str | None) -> bool:
        """Verify X-Shutdown-Token using constant-time comparison."""
        if not token:
            return False
        return hmac.compare_digest(token, self._shutdown_token)

    def verify_worker_token(self, token: str | None) -> bool:
        """Verify X-Worker-Token using constant-time comparison."""
        if not token or not self._worker_token:
            return False
        return hmac.compare_digest(token, self._worker_token)


def _get_headers(raw_headers: list[tuple[bytes, bytes]], name: str) -> list[str]:
    target = name.lower().encode("latin-1")
    return [value.decode("latin-1") for key, value in raw_headers if key.lower() == target]


def _get_header(raw_headers: list[tuple[bytes, bytes]], name: str) -> str | None:
    values = _get_headers(raw_headers, name)
    return values[0] if values else None


def _get_cookie(raw_headers: list[tuple[bytes, bytes]], cookie_name: str) -> str | None:
    cookie_headers = [header for header in _get_headers(raw_headers, "cookie") if header]
    if not cookie_headers:
        return None
    jar = SimpleCookie()
    try:
        jar.load("; ".join(cookie_headers))
    except Exception:
        return None
    morsel = jar.get(cookie_name)
    return morsel.value if morsel is not None else None


def _is_api_v1_path(path: str) -> bool:
    return path == "/api/v1" or path.startswith("/api/v1/")


def _is_lan_readonly_path(path: str) -> bool:
    return any(pattern.match(path) for pattern in _LAN_READONLY_PATH_PATTERNS)


def _is_internal_worker_path(path: str) -> bool:
    return path == "/__internal/worker" or path.startswith("/__internal/worker/")


def _resolve_max_body_bytes(method: str, path: str) -> int | None:
    if method not in MUTATING_METHODS:
        return None
    if _is_api_v1_path(path):
        return MAX_API_BODY_BYTES
    if path == "/__internal/worker/events":
        return MAX_WORKER_EVENTS_BODY_BYTES
    return None


class LocalSecurityMiddleware:
    """Enforces Host allowlist, loopback/LAN FR-05 controls, CSRF checks, and security headers."""

    def __init__(
        self,
        app: ASGIApp,
        settings: AppSettings,
        session_manager: LocalSessionManager,
        is_lan_readonly_enabled: Callable[[], bool] | None = None,
    ) -> None:
        self.app = app
        self.settings = settings
        self.session_manager = session_manager
        self._is_lan_readonly_enabled = (
            is_lan_readonly_enabled if is_lan_readonly_enabled is not None else lambda: False
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        raw_headers = scope.get("headers", [])
        method = scope.get("method", "GET").upper()
        path = scope.get("path", "")

        async def reject(status_code: int, error_code: str, message: str) -> None:
            response = build_error_response(
                status_code=status_code,
                error_code=error_code,
                message=message,
                request_id=request_id,
            )
            await response(scope, receive, send)

        host_headers = _get_headers(raw_headers, "host")
        if len(host_headers) != 1:
            await reject(403, "FORBIDDEN_ORIGIN", "Invalid or disallowed Host header.")
            return
        host_header = host_headers[0].strip().lower()
        if not host_header or host_header not in self.settings.allowed_hosts:
            await reject(403, "FORBIDDEN_ORIGIN", "Invalid or disallowed Host header.")
            return

        client = scope.get("client")
        client_host = (
            str(client[0]).strip().lower().strip("[]")
            if client is not None and len(client) > 0 and client[0]
            else ""
        )
        if not client_host or client_host not in LOOPBACK_CLIENTS:
            if (
                not self._is_lan_readonly_enabled()
                or method != "GET"
                or not _is_lan_readonly_path(path)
            ):
                await reject(403, "FORBIDDEN_ORIGIN", "Client address is not allowed.")
                return

            expected_key = self.settings.external_api_key
            api_key = _get_header(raw_headers, EXTERNAL_API_KEY_HEADER)
            if (
                not expected_key
                or not api_key
                or not hmac.compare_digest(api_key, expected_key)
            ):
                await reject(
                    401,
                    "UNAUTHORIZED",
                    "Valid X-API-Key header required for LAN access.",
                )
                return

        if _is_internal_worker_path(path):
            worker_token = _get_header(raw_headers, WORKER_TOKEN_HEADER)
            if not self.session_manager.verify_worker_token(worker_token):
                await reject(401, "UNAUTHORIZED", "Invalid or missing worker token.")
                return

        if method in MUTATING_METHODS and _is_api_v1_path(path):
            session_cookie = _get_cookie(raw_headers, SESSION_COOKIE_NAME)
            if not self.session_manager.verify_session_cookie(session_cookie):
                await reject(401, "UNAUTHORIZED", "Valid local session cookie required.")
                return

            origin_header = (_get_header(raw_headers, "origin") or "").strip().lower()
            expected_origin = f"http://{host_header}"
            if not origin_header or not hmac.compare_digest(origin_header, expected_origin):
                await reject(403, "FORBIDDEN_ORIGIN", "Origin header does not match local host.")
                return

        max_body_bytes = _resolve_max_body_bytes(method, path)
        effective_receive: Receive = receive
        if max_body_bytes is not None:
            raw_content_length = _get_header(raw_headers, "content-length")
            if raw_content_length is not None:
                try:
                    declared_length = int(raw_content_length.strip())
                except ValueError:
                    declared_length = -1
                if declared_length > max_body_bytes:
                    await reject(
                        413,
                        "PAYLOAD_TOO_LARGE",
                        f"Request body exceeds {max_body_bytes} bytes limit.",
                    )
                    return

            chunks: list[bytes] = []
            received_bytes = 0
            disconnected = False
            while True:
                message = await receive()
                msg_type = message["type"]
                if msg_type == "http.disconnect":
                    disconnected = True
                    break
                if msg_type == "http.request":
                    chunk = message.get("body", b"")
                    if chunk:
                        received_bytes += len(chunk)
                        if received_bytes > max_body_bytes:
                            await reject(
                                413,
                                "PAYLOAD_TOO_LARGE",
                                f"Request body exceeds {max_body_bytes} bytes limit.",
                            )
                            return
                        chunks.append(chunk)
                    if not message.get("more_body", False):
                        break

            buffered_body = b"".join(chunks)
            body_sent = False

            async def replay_receive() -> Message:
                nonlocal body_sent
                if not body_sent:
                    body_sent = True
                    if disconnected:
                        return {"type": "http.disconnect"}
                    return {
                        "type": "http.request",
                        "body": buffered_body,
                        "more_body": False,
                    }
                return await receive()

            effective_receive = replay_receive

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                apply_security_headers(headers, request_id)
            await send(message)

        await self.app(scope, effective_receive, send_with_headers)
