"""MC/DC and On/Off boundary tests for apps/backend/core/security.py."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from starlette.requests import ClientDisconnect

from apps.backend.core import security as security_mod
from apps.backend.core.config import AppSettings
from apps.backend.core.security import MAX_API_BODY_BYTES, LocalSessionManager
from apps.backend.main import create_app

LAN_HOST = "192.168.1.50:8000"
LAN_HOST_NO_PORT = "192.168.1.50"
LAN_API_KEY = "mcdc-lan-api-key"


def _make_app(
    tmp_path: Path,
    *,
    external_api_key: str | None = LAN_API_KEY,
    extra_allowed_hosts: frozenset[str] = frozenset({LAN_HOST_NO_PORT}),
) -> Any:
    settings = AppSettings(
        host="127.0.0.1",
        port=8000,
        launch_token="mcdc-launch-token",
        shutdown_token="mcdc-shutdown-token",
        worker_token="mcdc-worker-token",
        db_path=tmp_path / "mcdc.db",
        external_api_key=external_api_key,
        extra_allowed_hosts=extra_allowed_hosts,
    )
    app = create_app(settings=settings, on_shutdown_request=lambda: None)

    @app.post("/api/v1/_mcdc_echo")
    async def mcdc_post_echo(request: Request) -> dict[str, int]:
        body = await request.body()
        return {"size": len(body)}

    @app.patch("/api/v1/_mcdc_echo")
    async def mcdc_patch_echo() -> dict[str, bool]:
        return {"ok": True}

    @app.delete("/api/v1/_mcdc_echo")
    async def mcdc_delete_echo() -> dict[str, bool]:
        return {"ok": True}

    return app


async def _raw_asgi_request(
    app: Any,
    *,
    method: str,
    path: str,
    headers: list[tuple[bytes, bytes]],
    client: tuple[str, int] | None = ("127.0.0.1", 50000),
    chunks: list[bytes] | None = None,
    disconnect_mid_body: bool = False,
) -> tuple[int, dict[str, Any]]:
    status_code = 0
    resp_chunks: list[bytes] = []
    body_parts = chunks if chunks is not None else [b""]
    idx = 0

    async def receive() -> dict[str, Any]:
        nonlocal idx
        if disconnect_mid_body and idx == 1:
            idx += 1
            return {"type": "http.disconnect"}
        if idx < len(body_parts):
            part = body_parts[idx]
            idx += 1
            more = idx < len(body_parts) or disconnect_mid_body
            return {"type": "http.request", "body": part, "more_body": more}
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = int(message["status"])
        elif message["type"] == "http.response.body":
            resp_chunks.append(message.get("body", b""))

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
    raw_body = b"".join(resp_chunks).decode("utf-8")
    payload = json.loads(raw_body) if raw_body else {}
    return status_code, payload


@pytest.mark.parametrize(
    ("host_header", "extra_hosts", "expected_status"),
    [
        ("127.0.0.1", frozenset(), 200),
        ("127.0.0.1:8000", frozenset(), 200),
        ("localhost", frozenset(), 200),
        ("localhost:8000", frozenset(), 200),
        ("[::1]", frozenset(), 200),
        ("[::1]:8000", frozenset(), 200),
        ("192.168.1.50", frozenset({"192.168.1.50"}), 200),
        ("192.168.1.50:8000", frozenset({"192.168.1.50"}), 200),
        ("192.168.1.50:8000", frozenset(), 403),
        ("evil.example.com", frozenset({"192.168.1.50"}), 403),
        ("evil.example.com:8000", frozenset({"192.168.1.50"}), 403),
        ("127.0.0.1:9999", frozenset(), 403),
        ("", frozenset(), 403),
    ],
)
def test_host_allowlist_mcdc_matrix(
    tmp_path: Path,
    host_header: str,
    extra_hosts: frozenset[str],
    expected_status: int,
) -> None:
    app = _make_app(tmp_path, extra_allowed_hosts=extra_hosts)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        resp = client.get("/api/health/live", headers={"Host": host_header})
        assert resp.status_code == expected_status
        if expected_status == 403:
            assert resp.json()["error_code"] == "FORBIDDEN_ORIGIN"


@pytest.mark.parametrize("method", ["POST", "PATCH", "DELETE"])
def test_loopback_mutating_mcdc_cookie_and_origin_conditions(
    tmp_path: Path,
    method: str,
) -> None:
    """MC/DC for (valid_cookie AND valid_origin) on POST/PATCH/DELETE /api/v1/*."""
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        launch = client.get(
            "/__launch",
            params={"t": app.state.settings.launch_token},
            follow_redirects=False,
        )
        assert launch.status_code == 302
        valid_cookie = client.cookies.get("sp_session")
        assert valid_cookie

        async def _run_cases() -> None:
            # (True, True): valid cookie AND matching Origin -> 200
            status, _ = await _raw_asgi_request(
                app,
                method=method,
                path="/api/v1/_mcdc_echo",
                headers=[
                    (b"host", b"127.0.0.1:8000"),
                    (b"origin", b"http://127.0.0.1:8000"),
                    (b"sec-fetch-site", b"same-origin"),
                    (b"cookie", f"sp_session={valid_cookie}".encode("latin-1")),
                ],
            )
            assert status == 200

            # Flip cookie -> False (missing, wrong, or unparseable) while Origin stays True -> 401
            for bad_cookie_headers in (
                [],
                [(b"cookie", b"sp_session=forged-token")],
                [(b"cookie", b"sp_session=\x00bad")],
            ):
                status, body = await _raw_asgi_request(
                    app,
                    method=method,
                    path="/api/v1/_mcdc_echo",
                    headers=[
                        (b"host", b"127.0.0.1:8000"),
                        (b"origin", b"http://127.0.0.1:8000"),
                        *bad_cookie_headers,
                    ],
                )
                assert status == 401
                assert body["error_code"] == "UNAUTHORIZED"

            # Flip Origin -> False (missing/wrong host/scheme/port) with valid cookie -> 403
            for bad_origin_headers in (
                [],
                [(b"origin", b"http://evil.example.com"), (b"sec-fetch-site", b"cross-site")],
                [(b"origin", b"https://127.0.0.1:8000")],
                [(b"origin", b"http://127.0.0.1:9999")],
            ):
                status, body = await _raw_asgi_request(
                    app,
                    method=method,
                    path="/api/v1/_mcdc_echo",
                    headers=[
                        (b"host", b"127.0.0.1:8000"),
                        (b"cookie", f"sp_session={valid_cookie}".encode("latin-1")),
                        *bad_origin_headers,
                    ],
                )
                assert status == 403
                assert body["error_code"] == "FORBIDDEN_ORIGIN"

        asyncio.run(_run_cases())


def test_lan_readonly_fr05_mcdc_single_condition_flips(tmp_path: Path) -> None:
    """MC/DC for LAN FR-05: (LAN) AND (enabled) AND (GET) AND (FR-05 path) AND (valid key)."""
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8000") as local_client:
        assert (
            local_client.get(
                "/__launch",
                params={"t": app.state.settings.launch_token},
                follow_redirects=False,
            ).status_code
            == 302
        )
        cam_id = local_client.post(
            "/api/v1/cameras",
            headers={"Origin": "http://127.0.0.1:8000"},
            json={"name": "MC/DC Cam", "source_type": "VIDEO_FILE", "source_uri": "a.mp4"},
        ).json()["camera_id"]

        fr05_routes = (
            "/api/v1/lots/default-lot/summary",
            "/api/v1/lots/default-lot/slots",
            f"/api/v1/cameras/{cam_id}/slots",
        )

        async def _call_lan(
            method: str,
            path: str,
            *,
            api_key: str | None = LAN_API_KEY,
            client_ip: str = "192.168.1.99",
        ) -> httpx.Response:
            headers: dict[str, str] = {}
            if api_key is not None:
                headers["X-API-Key"] = api_key
            transport = httpx.ASGITransport(app=app, client=(client_ip, 51000))
            async with httpx.AsyncClient(
                transport=transport,
                base_url=f"http://{LAN_HOST}",
            ) as client:
                return await client.request(method, path, headers=headers)

        # Condition 1 flipped: lan_readonly_enabled = False (all other conditions True) -> 403
        for route in fr05_routes:
            resp = asyncio.run(_call_lan("GET", route))
            assert resp.status_code == 403
            assert resp.json()["error_code"] == "FORBIDDEN_ORIGIN"

        # Enable LAN read-only mode -> all-True baseline returns 200 on all 3 FR-05 routes.
        assert (
            local_client.patch(
                "/api/v1/system/settings",
                headers={"Origin": "http://127.0.0.1:8000"},
                json={"lan_readonly_enabled": True},
            ).status_code
            == 200
        )
        for route in fr05_routes:
            resp = asyncio.run(_call_lan("GET", route))
            assert resp.status_code == 200

        # Condition 2 flipped: method != GET on FR-05 path -> 403
        post_on_fr05 = asyncio.run(_call_lan("POST", fr05_routes[0]))
        assert post_on_fr05.status_code == 403
        assert post_on_fr05.json()["error_code"] == "FORBIDDEN_ORIGIN"

        # Condition 3 flipped: path outside the 3 FR-05 routes -> 403
        for forbidden_path in ("/api/v1/cameras", "/api/v1/violations", "/api/v1/system/health"):
            denied = asyncio.run(_call_lan("GET", forbidden_path))
            assert denied.status_code == 403
            assert denied.json()["error_code"] == "FORBIDDEN_ORIGIN"

        # Condition 4 flipped: missing or wrong X-API-Key on FR-05 path -> 401
        for bad_key in (None, "", "wrong-key"):
            unauth = asyncio.run(_call_lan("GET", fr05_routes[0], api_key=bad_key))
            assert unauth.status_code == 401
            assert unauth.json()["error_code"] == "UNAUTHORIZED"

        # Condition 5 flipped: loopback client (::1) accesses FR-05 without X-API-Key -> 200
        loopback_ok = asyncio.run(_call_lan("GET", fr05_routes[0], api_key=None, client_ip="::1"))
        assert loopback_ok.status_code == 200

    # Server configured without external_api_key must still reject LAN requests with 401.
    app_no_key = _make_app(tmp_path / "nokey", external_api_key=None)
    with TestClient(app_no_key, base_url="http://127.0.0.1:8000") as local_client:
        local_client.get(
            "/__launch",
            params={"t": app_no_key.state.settings.launch_token},
            follow_redirects=False,
        )
        local_client.patch(
            "/api/v1/system/settings",
            headers={"Origin": "http://127.0.0.1:8000"},
            json={"lan_readonly_enabled": True},
        )

        async def _check_no_server_key() -> int:
            transport = httpx.ASGITransport(app=app_no_key, client=("192.168.1.99", 51001))
            async with httpx.AsyncClient(
                transport=transport,
                base_url=f"http://{LAN_HOST}",
            ) as client:
                r = await client.get(
                    "/api/v1/lots/default-lot/summary",
                    headers={"X-API-Key": "any-key"},
                )
                return r.status_code

        assert asyncio.run(_check_no_server_key()) == 401


def test_max_api_body_bytes_exact_on_off_boundaries(tmp_path: Path) -> None:
    """On/Off boundary at MAX_API_BODY_BYTES (256 KiB accepted vs 256 KiB + 1 -> 413)."""
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert (
            client.get(
                "/__launch",
                params={"t": app.state.settings.launch_token},
                follow_redirects=False,
            ).status_code
            == 302
        )
        session_cookie = client.cookies.get("sp_session")
        assert session_cookie

        exact_on_body = b"a" * MAX_API_BODY_BYTES
        exact_off_body = b"a" * (MAX_API_BODY_BYTES + 1)

        # With explicit Content-Length header
        on_resp = client.post(
            "/api/v1/_mcdc_echo",
            headers={"Origin": "http://127.0.0.1:8000"},
            content=exact_on_body,
        )
        assert on_resp.status_code == 200
        assert on_resp.json() == {"size": MAX_API_BODY_BYTES}

        off_resp = client.post(
            "/api/v1/_mcdc_echo",
            headers={"Origin": "http://127.0.0.1:8000"},
            content=exact_off_body,
        )
        assert off_resp.status_code == 413
        assert off_resp.json()["error_code"] == "PAYLOAD_TOO_LARGE"

        # Chunked (no Content-Length) + malformed Content-Length + mid-body disconnect
        async def _chunked_checks() -> None:
            base_headers = [
                (b"host", b"127.0.0.1:8000"),
                (b"origin", b"http://127.0.0.1:8000"),
                (b"cookie", f"sp_session={session_cookie}".encode("latin-1")),
            ]

            on_status, on_payload = await _raw_asgi_request(
                app,
                method="POST",
                path="/api/v1/_mcdc_echo",
                headers=base_headers,
                chunks=[exact_on_body[: 128 * 1024], exact_on_body[128 * 1024 :]],
            )
            assert on_status == 200
            assert on_payload == {"size": MAX_API_BODY_BYTES}

            off_status, off_payload = await _raw_asgi_request(
                app,
                method="POST",
                path="/api/v1/_mcdc_echo",
                headers=base_headers,
                chunks=[exact_on_body, b"x"],
            )
            assert off_status == 413
            assert off_payload["error_code"] == "PAYLOAD_TOO_LARGE"

            # Non-numeric Content-Length falls through to actual byte counting safely.
            bad_cl_status, bad_cl_payload = await _raw_asgi_request(
                app,
                method="POST",
                path="/api/v1/_mcdc_echo",
                headers=[*base_headers, (b"content-length", b"not-a-number")],
                chunks=[b"hello"],
            )
            assert bad_cl_status == 200
            assert bad_cl_payload == {"size": 5}

            # Mid-body disconnect replays http.disconnect so Starlette raises ClientDisconnect.
            with pytest.raises(ClientDisconnect):
                await _raw_asgi_request(
                    app,
                    method="POST",
                    path="/api/v1/_mcdc_echo",
                    headers=base_headers,
                    chunks=[b"partial"],
                    disconnect_mid_body=True,
                )

        asyncio.run(_chunked_checks())


def test_local_session_manager_ttl_on_off_boundary_and_replay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """On/Off boundary at elapsed == ttl (accepted) vs elapsed > ttl (rejected) and replay."""
    fake_now = [1000.0]
    monkeypatch.setattr(security_mod.time, "monotonic", lambda: fake_now[0])

    # Exact ON point: elapsed == ttl (120.0 <= 120.0) -> redeemed once, replay rejected.
    mgr_on = LocalSessionManager(
        launch_token="launch-tok",
        shutdown_token="shut-tok",
        worker_token="work-tok",
        launch_token_ttl_sec=120.0,
    )
    fake_now[0] = 1120.0
    session = mgr_on.redeem_launch_token("launch-tok")
    assert session is not None
    assert mgr_on.verify_session_cookie(session) is True
    # Replay immediately at same timestamp must fail.
    assert mgr_on.redeem_launch_token("launch-tok") is None

    # Exact OFF point: elapsed == ttl + 1e-6 (> 120.0) -> rejected.
    fake_now[0] = 2000.0
    mgr_off = LocalSessionManager(
        launch_token="launch-tok",
        shutdown_token="shut-tok",
        worker_token="",
        launch_token_ttl_sec=120.0,
    )
    fake_now[0] = 2120.000001
    assert mgr_off.redeem_launch_token("launch-tok") is None

    # Empty / None token guard branches
    assert mgr_off.redeem_launch_token(None) is None
    assert mgr_off.redeem_launch_token("") is None
    assert mgr_off.verify_session_cookie(None) is False
    assert mgr_off.verify_session_cookie("unknown-session") is False
    assert mgr_off.verify_shutdown_token(None) is False
    assert mgr_off.verify_worker_token("any") is False

    # Malformed Cookie parser failure fails closed cleanly (returns None)
    def _boom_load(_self: Any, _raw: str) -> None:
        raise ValueError("corrupt cookie header")

    monkeypatch.setattr(security_mod.SimpleCookie, "load", _boom_load)
    assert security_mod._get_cookie([(b"cookie", b"sp_session=abc")], "sp_session") is None
