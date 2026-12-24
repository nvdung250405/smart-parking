"""Local session token management and STRIDE ASGI security middleware."""

from __future__ import annotations

import hmac
import secrets
import threading
from http.cookies import SimpleCookie
from uuid import uuid4

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .config import AppSettings
from .errors import apply_security_headers, build_error_response

SESSION_COOKIE_NAME = "sp_session"
SHUTDOWN_TOKEN_HEADER = "X-Shutdown-Token"
LOOPBACK_CLIENTS = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


class LocalSessionManager:
    """Thread-safe one-time launch token exchange and in-memory session registry."""

    def __init__(self, launch_token: str, shutdown_token: str) -> None:
        self._launch_token = launch_token
        self._shutdown_token = shutdown_token
        self._launch_token_redeemed = False
        self._sessions: set[str] = set()
        self._lock = threading.Lock()

    def redeem_launch_token(self, token: str | None) -> str | None:
        """Exchange the one-time launch token for a session cookie token."""
        if not token:
            return None
        with self._lock:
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


def _get_header(raw_headers: list[tuple[bytes, bytes]], name: str) -> str | None:
    target = name.lower().encode("latin-1")
    for key, value in raw_headers:
        if key.lower() == target:
            return value.decode("latin-1")
    return None


def _get_cookie(raw_headers: list[tuple[bytes, bytes]], cookie_name: str) -> str | None:
    cookie_header = _get_header(raw_headers, "cookie")
    if not cookie_header:
        return None
    jar = SimpleCookie()
    try:
        jar.load(cookie_header)
    except Exception:
        return None
    morsel = jar.get(cookie_name)
    return morsel.value if morsel is not None else None


def _is_api_v1_path(path: str) -> bool:
    return path == "/api/v1" or path.startswith("/api/v1/")


class LocalSecurityMiddleware:
    """Enforces Host allowlist, loopback-only client check, CSRF controls, and security headers."""

    def __init__(
        self,
        app: ASGIApp,
        settings: AppSettings,
        session_manager: LocalSessionManager,
    ) -> None:
        self.app = app
        self.settings = settings
        self.session_manager = session_manager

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

        host_header = (_get_header(raw_headers, "host") or "").strip().lower()
        if not host_header or host_header not in self.settings.allowed_hosts:
            await reject(403, "FORBIDDEN_ORIGIN", "Invalid or disallowed Host header.")
            return

        client = scope.get("client")
        if client is not None:
            client_host = str(client[0]).strip().lower().strip("[]")
            if client_host not in LOOPBACK_CLIENTS:
                await reject(403, "FORBIDDEN_ORIGIN", "Client address is not allowed.")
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

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                apply_security_headers(headers, request_id)
            await send(message)

        await self.app(scope, receive, send_with_headers)
