"""Unit and end-to-end tests for Desktop Shell Seam launcher (Slice 1)."""

from __future__ import annotations

import json
import secrets
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path
from unittest.mock import MagicMock, patch

from apps.desktop.launcher import (
    DESKTOP_SEAM_ENV_VARS,
    build_backend_env,
    find_free_port,
    is_early_browser_exit,
    request_backend_shutdown,
    stop_backend_process,
    wait_for_ready,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_find_free_port_returns_bindable_port() -> None:
    port = find_free_port("127.0.0.1")
    assert 1024 <= port <= 65535
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", port))


def test_build_backend_env_sets_all_seam_vars(tmp_path: Path) -> None:
    env = build_backend_env(
        host="127.0.0.1",
        port=9123,
        launch_token="launch-tok",
        shutdown_token="shut-tok",
        db_path=tmp_path / "app.db",
        base_env={"PATH": "dummy"},
    )
    for var in DESKTOP_SEAM_ENV_VARS:
        assert var in env
        assert env[var]
    assert env["APP_HOST"] == "127.0.0.1"
    assert env["APP_PORT"] == "9123"
    assert env["APP_LAUNCH_TOKEN"] == "launch-tok"
    assert env["APP_SHUTDOWN_TOKEN"] == "shut-tok"
    assert env["APP_DB_PATH"] == str(tmp_path / "app.db")


def test_is_early_browser_exit_thresholds() -> None:
    assert is_early_browser_exit(0.5) is True
    assert is_early_browser_exit(3.5) is False


def test_wait_for_ready_succeeds_with_db_ready_response() -> None:
    proc = MagicMock()
    proc.poll.return_value = None

    mock_resp = MagicMock()
    mock_resp.status = 200
    mock_resp.read.return_value = json.dumps({"db_ready": True}).encode("utf-8")
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = False

    with patch("urllib.request.urlopen", return_value=mock_resp):
        assert wait_for_ready("http://127.0.0.1:8000", proc, timeout_sec=1.0) is True


def test_wait_for_ready_returns_false_immediately_when_backend_exits() -> None:
    proc = MagicMock()
    proc.poll.return_value = 1

    with patch("urllib.request.urlopen") as mock_open:
        assert wait_for_ready("http://127.0.0.1:8000", proc, timeout_sec=5.0) is False
        mock_open.assert_not_called()


def test_stop_backend_process_requests_shutdown_and_escalates_on_timeout() -> None:
    proc = MagicMock()
    proc.poll.return_value = None
    proc.wait.side_effect = [
        subprocess.TimeoutExpired(cmd="backend", timeout=4.0),
        subprocess.TimeoutExpired(cmd="backend", timeout=2.0),
        None,
    ]

    seen_headers: dict[str, str] = {}

    def fake_urlopen(req: urllib.request.Request, timeout: float = 3.0) -> MagicMock:
        seen_headers.update({k.lower(): v for k, v in req.header_items()})
        resp = MagicMock()
        resp.status = 202
        resp.__enter__.return_value = resp
        resp.__exit__.return_value = False
        return resp

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        stop_backend_process(
            proc,
            "http://127.0.0.1:8000",
            "shut-tok-123",
            graceful_timeout_sec=0.1,
        )

    assert seen_headers["x-shutdown-token"] == "shut-tok-123"
    proc.terminate.assert_called_once()
    proc.kill.assert_called_once()


def test_backend_subprocess_e2e_ready_and_clean_shutdown(tmp_path: Path) -> None:
    host = "127.0.0.1"
    port = find_free_port(host)
    base_url = f"http://{host}:{port}"
    launch_token = secrets.token_urlsafe(24)
    shutdown_token = secrets.token_urlsafe(24)
    db_path = tmp_path / "e2e.db"

    env = build_backend_env(
        host=host,
        port=port,
        launch_token=launch_token,
        shutdown_token=shutdown_token,
        db_path=db_path,
    )
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "apps.backend.main:create_app",
            "--factory",
            "--host",
            host,
            "--port",
            str(port),
        ],
        cwd=str(REPO_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        assert wait_for_ready(base_url, proc, timeout_sec=15.0) is True
        assert db_path.is_file()
        assert request_backend_shutdown(base_url, shutdown_token, timeout_sec=3.0) is True
        exit_code = proc.wait(timeout=10.0)
        assert exit_code == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5.0)
