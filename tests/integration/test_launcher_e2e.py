"""Unit and end-to-end tests for Desktop Shell Seam launcher (Slice 1)."""

from __future__ import annotations

import inspect
import json
import os
import secrets
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from apps.desktop.launcher import (
    DESKTOP_SEAM_ENV_VARS,
    ENV_APP_ENV_FILE,
    FORBIDDEN_DOTENV_KEYS,
    build_backend_env,
    find_free_port,
    is_early_browser_exit,
    load_launcher_env,
    parse_env_file,
    request_backend_shutdown,
    resolve_host_and_local_host,
    resolve_port,
    resolve_repo_path,
    stop_backend_process,
    wait_for_ready,
)
from tests._helpers import REPO_ROOT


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


def test_parse_env_file_handles_bom_quotes_comments_and_blocks_tokens(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    env_file = tmp_path / "sample.env"
    env_content = "\n".join(
        [
            "# top comment",
            "",
            "APP_HOST=0.0.0.0 # inline comment",
            "export APP_PORT=8123   # port comment",
            'APP_MODEL_PATH="D:\\models\\yolo#v11.onnx" # keep hash inside double quotes',
            "APP_ALLOWED_HOSTS='192.168.0.107,parking#local' # keep hash inside single quotes",
            "APP_WORKER_INPUT_SIZE=   # empty with comment",
            "APP_LAUNCH_TOKEN=secret-launch-do-not-leak",
            "APP_SHUTDOWN_TOKEN=secret-shutdown-do-not-leak",
            "APP_WORKER_TOKEN=secret-worker-do-not-leak",
        ]
    )
    env_file.write_bytes(b"\xef\xbb\xbf" + env_content.encode("utf-8"))

    parsed = parse_env_file(env_file)
    captured = capsys.readouterr()

    assert parsed == {
        "APP_HOST": "0.0.0.0",
        "APP_PORT": "8123",
        "APP_MODEL_PATH": r"D:\models\yolo#v11.onnx",
        "APP_ALLOWED_HOSTS": "192.168.0.107,parking#local",
        "APP_WORKER_INPUT_SIZE": "",
    }
    for forbidden in FORBIDDEN_DOTENV_KEYS:
        assert forbidden not in parsed
        assert forbidden in captured.err
    assert "secret-launch-do-not-leak" not in captured.err
    assert "secret-shutdown-do-not-leak" not in captured.err
    assert "secret-worker-do-not-leak" not in captured.err


def test_load_launcher_env_precedence_missing_files_and_immutability(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "APP_HOST=0.0.0.0",
                "APP_PORT=8100",
                "APP_DB_PATH=data/from_dotenv.db",
                "APP_LAUNCH_TOKEN=blocked",
            ]
        ),
        encoding="utf-8",
    )

    os_env_before = dict(os.environ)
    merged = load_launcher_env(
        base_env={"APP_HOST": "127.0.0.1"},
        default_env_path=env_file,
    )
    assert merged["APP_HOST"] == "127.0.0.1"
    assert merged["APP_PORT"] == "8100"
    assert merged["APP_DB_PATH"] == "data/from_dotenv.db"
    assert "APP_LAUNCH_TOKEN" not in merged
    assert dict(os.environ) == os_env_before

    missing_default = load_launcher_env(
        base_env={"APP_HOST": "127.0.0.1"},
        default_env_path=tmp_path / "does_not_exist.env",
    )
    assert missing_default == {"APP_HOST": "127.0.0.1"}

    explicit_file = tmp_path / "custom.env"
    explicit_file.write_text("APP_PORT=8200\n", encoding="utf-8")
    loaded_explicit = load_launcher_env(
        base_env={ENV_APP_ENV_FILE: str(explicit_file)},
        default_env_path=env_file,
    )
    assert loaded_explicit["APP_PORT"] == "8200"
    assert "APP_DB_PATH" not in loaded_explicit

    with pytest.raises(FileNotFoundError):
        load_launcher_env(
            base_env={ENV_APP_ENV_FILE: str(tmp_path / "missing.env")},
            default_env_path=env_file,
        )


def test_resolve_host_port_and_repo_path(tmp_path: Path) -> None:
    assert resolve_host_and_local_host({}) == ("127.0.0.1", "127.0.0.1")
    assert resolve_host_and_local_host({"APP_HOST": "0.0.0.0"}) == ("0.0.0.0", "127.0.0.1")
    assert resolve_host_and_local_host({"APP_HOST": "*"}) == ("0.0.0.0", "127.0.0.1")
    assert resolve_host_and_local_host({"APP_HOST": "::"}) == ("::", "[::1]")
    assert resolve_host_and_local_host({"APP_HOST": "[::]"}) == ("::", "[::1]")
    assert resolve_host_and_local_host({"APP_HOST": "::1"}) == ("::1", "[::1]")
    assert resolve_host_and_local_host({"APP_HOST": "192.168.0.107"}) == (
        "192.168.0.107",
        "192.168.0.107",
    )

    auto_port = resolve_port({}, "127.0.0.1")
    assert 1 <= auto_port <= 65535
    assert resolve_port({"APP_PORT": "8123"}, "127.0.0.1") == 8123

    for bad_port in ("0", "70000", "-1", "abc", "8000.5"):
        with pytest.raises(ValueError):
            resolve_port({"APP_PORT": bad_port}, "127.0.0.1")

    default_path = REPO_ROOT / "data" / "parking.db"
    assert resolve_repo_path("", default_path) == default_path
    assert (
        resolve_repo_path("data/custom.db", default_path)
        == (REPO_ROOT / "data" / "custom.db").resolve()
    )
    abs_target = (tmp_path / "abs.db").resolve()
    assert resolve_repo_path(str(abs_target), default_path) == abs_target


def test_wait_for_ready_succeeds_with_db_ready_response() -> None:
    proc = MagicMock()
    proc.poll.return_value = None

    mock_resp = MagicMock()
    mock_resp.status = 200
    mock_resp.read.return_value = json.dumps({"db_ready": True}).encode("utf-8")
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = False

    with patch("urllib.request.OpenerDirector.open", return_value=mock_resp):
        assert wait_for_ready("http://127.0.0.1:8000", proc, timeout_sec=1.0) is True


def test_wait_for_ready_returns_false_immediately_when_backend_exits() -> None:
    proc = MagicMock()
    proc.poll.return_value = 1

    with patch("urllib.request.OpenerDirector.open") as mock_open:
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

    def fake_open(_self: Any, req: urllib.request.Request, timeout: float = 8.0) -> MagicMock:
        seen_headers.update({k.lower(): v for k, v in req.header_items()})
        resp = MagicMock()
        resp.status = 202
        resp.__enter__.return_value = resp
        resp.__exit__.return_value = False
        return resp

    with patch("urllib.request.OpenerDirector.open", new=fake_open):
        stop_backend_process(
            proc,
            "http://127.0.0.1:8000",
            "shut-tok-123",
            graceful_timeout_sec=0.1,
        )

    assert seen_headers["x-shutdown-token"] == "shut-tok-123"
    proc.terminate.assert_called_once()
    proc.kill.assert_called_once()


def test_parse_env_file_blocks_lowercase_tokens_and_handles_escaped_backslashes(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    env_file = tmp_path / "win.env"
    env_file.write_text(
        "\n".join(
            [
                r'APP_DATA_DIR="C:\\data\\"',
                r'APP_TRAILING="abc\\\\"',
                r'APP_QUOTED="say \"hi\""',
                "app_launch_token=lower-launch-secret",
                "app_shutdown_token=lower-shutdown-secret",
                "app_worker_token=lower-worker-secret",
                "app_host=0.0.0.0",
            ]
        ),
        encoding="utf-8",
    )

    parsed = parse_env_file(env_file)
    captured = capsys.readouterr()

    assert parsed["APP_DATA_DIR"] == "C:\\data\\"
    assert parsed["APP_TRAILING"] == "abc\\\\"
    assert parsed["APP_QUOTED"] == 'say "hi"'
    assert "app_launch_token" not in parsed
    assert "app_shutdown_token" not in parsed
    assert "app_worker_token" not in parsed
    assert "lower-launch-secret" not in captured.err
    assert "lower-shutdown-secret" not in captured.err
    assert "lower-worker-secret" not in captured.err

    merged = load_launcher_env(
        base_env={
            "APP_HOST": "127.0.0.1",
            "app_worker_token": "env-worker-secret",
            "app_launch_token": "env-launch-secret",
        },
        default_env_path=env_file,
    )
    assert merged["APP_HOST"] == "127.0.0.1"
    assert "app_host" not in merged
    assert all(k.upper() not in FORBIDDEN_DOTENV_KEYS for k in merged)


def test_launcher_loopback_requests_bypass_proxy_and_use_8s_shutdown_timeout() -> None:
    sig = inspect.signature(request_backend_shutdown)
    assert sig.parameters["timeout_sec"].default == 8.0

    built_handlers: list[Any] = []
    real_build_opener = urllib.request.build_opener

    def _spy_build_opener(*handlers: Any) -> urllib.request.OpenerDirector:
        built_handlers.extend(handlers)
        opener = real_build_opener(*handlers)
        mock_resp = MagicMock()
        mock_resp.status = 202
        mock_resp.__enter__.return_value = mock_resp
        mock_resp.__exit__.return_value = False
        opener.open = MagicMock(return_value=mock_resp)  # type: ignore[method-assign]
        return opener

    with patch("urllib.request.build_opener", side_effect=_spy_build_opener):
        assert request_backend_shutdown("http://127.0.0.1:8000", "tok-1") is True

    proxy_handlers = [h for h in built_handlers if isinstance(h, urllib.request.ProxyHandler)]
    assert len(proxy_handlers) == 1
    assert proxy_handlers[0].proxies == {}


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
