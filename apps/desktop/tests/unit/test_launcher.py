"""Unit tests for Desktop Shell Seam launcher (`apps/desktop/launcher.py`)."""

from __future__ import annotations

import inspect
import json
import os
import signal
import socket
import subprocess
import urllib.request
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from apps.desktop import launcher
from apps.desktop.launcher import (
    DESKTOP_SEAM_ENV_VARS,
    ENV_APP_ENV_FILE,
    FORBIDDEN_DOTENV_KEYS,
    build_backend_env,
    cleanup_stale_profile_dirs,
    ensure_port_available,
    find_free_port,
    is_early_browser_exit,
    load_launcher_env,
    main,
    parse_env_file,
    request_backend_shutdown,
    resolve_host_and_local_host,
    resolve_port,
    resolve_repo_path,
    stop_backend_process,
    wait_for_ready,
    warn_if_model_missing,
)
from tests._helpers import REPO_ROOT


def test_find_free_port_returns_bindable_port() -> None:
    port = find_free_port("127.0.0.1")
    assert 1024 <= port <= 65535
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", port))


def test_ensure_port_available_passes_when_free_and_fails_when_occupied() -> None:
    free_port = find_free_port("127.0.0.1")
    ensure_port_available("127.0.0.1", free_port)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen(1)
        busy_port = int(occupied.getsockname()[1])
        with pytest.raises(OSError, match=str(busy_port)):
            ensure_port_available("127.0.0.1", busy_port)


def test_cleanup_stale_profile_dirs_removes_only_expired_profile_dirs(tmp_path: Path) -> None:
    now = 10_000.0
    stale_dir = tmp_path / "smart-parking-profile-old123"
    fresh_dir = tmp_path / "smart-parking-profile-new456"
    other_dir = tmp_path / "other-temp-dir"
    stale_file = tmp_path / "smart-parking-profile-notadir.txt"

    stale_dir.mkdir()
    (stale_dir / "nested.txt").write_text("old", encoding="utf-8")
    fresh_dir.mkdir()
    other_dir.mkdir()
    stale_file.write_text("file", encoding="utf-8")

    os.utime(stale_dir, (now - 7200.0, now - 7200.0))
    os.utime(fresh_dir, (now - 120.0, now - 120.0))
    os.utime(other_dir, (now - 7200.0, now - 7200.0))
    os.utime(stale_file, (now - 7200.0, now - 7200.0))

    removed = cleanup_stale_profile_dirs(tmp_path, max_age_sec=3600.0, now_epoch=now)

    assert removed == 1
    assert not stale_dir.exists()
    assert fresh_dir.is_dir()
    assert other_dir.is_dir()
    assert stale_file.is_file()


def test_warn_if_model_missing_respects_file_presence_and_spawn_flag(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    missing_model = tmp_path / "missing.onnx"
    existing_model = tmp_path / "yolo.onnx"
    existing_model.write_bytes(b"onnx")

    warn_if_model_missing({}, missing_model)
    captured = capsys.readouterr()
    assert "Warning: ONNX model not found" in captured.err
    assert str(missing_model) in captured.err

    warn_if_model_missing({}, existing_model)
    assert capsys.readouterr().err == ""

    for disabled_val in ("false", "0", "no", "off", "FALSE"):
        warn_if_model_missing({"APP_WORKER_SPAWN_ENABLED": disabled_val}, missing_model)
        assert capsys.readouterr().err == ""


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


def test_parse_env_file_blocks_lowercase_tokens_and_normalizes_app_keys(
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
                "app_allowed_hosts=192.168.0.10",
                "custom_flag=keep_case",
            ]
        ),
        encoding="utf-8",
    )

    parsed = parse_env_file(env_file)
    captured = capsys.readouterr()

    assert parsed["APP_DATA_DIR"] == "C:\\data\\"
    assert parsed["APP_TRAILING"] == "abc\\\\"
    assert parsed["APP_QUOTED"] == 'say "hi"'
    assert parsed["APP_HOST"] == "0.0.0.0"
    assert parsed["APP_ALLOWED_HOSTS"] == "192.168.0.10"
    assert parsed["custom_flag"] == "keep_case"
    assert "app_host" not in parsed
    assert "app_allowed_hosts" not in parsed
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
    assert merged["APP_ALLOWED_HOSTS"] == "192.168.0.10"
    assert "app_host" not in merged
    assert "app_allowed_hosts" not in merged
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


def test_main_returns_1_on_configuration_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    missing_env = tmp_path / "nonexistent.env"
    monkeypatch.setattr(
        launcher,
        "load_launcher_env",
        lambda: load_launcher_env(base_env={ENV_APP_ENV_FILE: str(missing_env)}),
    )
    with patch("apps.desktop.launcher.subprocess.Popen") as mock_popen:
        assert main() == 1
        mock_popen.assert_not_called()
    assert "Configuration error" in capsys.readouterr().err

    monkeypatch.setattr(launcher, "load_launcher_env", lambda: {"APP_PORT": "abc"})
    with patch("apps.desktop.launcher.subprocess.Popen") as mock_popen:
        assert main() == 1
        mock_popen.assert_not_called()
    assert "Configuration error" in capsys.readouterr().err


def test_main_fails_fast_when_explicit_port_is_occupied(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen(1)
        busy_port = int(occupied.getsockname()[1])

        monkeypatch.setattr(
            launcher,
            "load_launcher_env",
            lambda: {
                "APP_HOST": "127.0.0.1",
                "APP_PORT": str(busy_port),
                "APP_WORKER_SPAWN_ENABLED": "false",
            },
        )
        with patch("apps.desktop.launcher.subprocess.Popen") as mock_popen:
            assert main() == 1
            mock_popen.assert_not_called()

    err = capsys.readouterr().err
    assert str(busy_port) in err


def test_main_distinguishes_early_backend_exit_vs_ready_timeout(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        launcher,
        "load_launcher_env",
        lambda: {"APP_HOST": "127.0.0.1", "APP_WORKER_SPAWN_ENABLED": "false"},
    )

    exited_proc = MagicMock()
    exited_proc.poll.return_value = 2
    with (
        patch("apps.desktop.launcher.subprocess.Popen", return_value=exited_proc),
        patch("apps.desktop.launcher.wait_for_ready", return_value=False),
        patch("apps.desktop.launcher.stop_backend_process") as mock_stop,
    ):
        assert main() == 1
        mock_stop.assert_called_once()
    assert "Backend exited early with code 2." in capsys.readouterr().err

    hanging_proc = MagicMock()
    hanging_proc.poll.return_value = None
    with (
        patch("apps.desktop.launcher.subprocess.Popen", return_value=hanging_proc),
        patch("apps.desktop.launcher.wait_for_ready", return_value=False),
        patch("apps.desktop.launcher.stop_backend_process") as mock_stop,
    ):
        assert main() == 1
        mock_stop.assert_called_once()
    assert "Backend failed to become ready in time." in capsys.readouterr().err


def test_main_falls_back_to_manual_url_when_browser_missing_or_popen_oserror(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        launcher,
        "load_launcher_env",
        lambda: {"APP_HOST": "127.0.0.1", "APP_WORKER_SPAWN_ENABLED": "false"},
    )

    backend_proc = MagicMock()
    backend_proc.poll.return_value = None

    with (
        patch("apps.desktop.launcher.subprocess.Popen", return_value=backend_proc),
        patch("apps.desktop.launcher.wait_for_ready", return_value=True),
        patch("apps.desktop.launcher.find_browser_executable", return_value=None),
        patch("apps.desktop.launcher._wait_for_interrupt", side_effect=KeyboardInterrupt),
        patch("apps.desktop.launcher.stop_backend_process") as mock_stop,
    ):
        assert main() == 0
        mock_stop.assert_called_once()
    out = capsys.readouterr().out
    assert "/__launch?t=" in out

    created_profiles: list[Path] = []

    def _fake_mkdtemp(*, prefix: str) -> str:
        p = tmp_path / f"{prefix}test"
        p.mkdir()
        created_profiles.append(p)
        return str(p)

    def _popen_fail_second(cmd: list[str], **_kwargs: Any) -> MagicMock:
        if "uvicorn" in cmd:
            return backend_proc
        raise OSError("browser binary cannot execute")

    with (
        patch("apps.desktop.launcher.subprocess.Popen", side_effect=_popen_fail_second),
        patch("apps.desktop.launcher.wait_for_ready", return_value=True),
        patch(
            "apps.desktop.launcher.find_browser_executable",
            return_value=tmp_path / "msedge.exe",
        ),
        patch("apps.desktop.launcher.cleanup_stale_profile_dirs", return_value=0) as mock_cleanup,
        patch("apps.desktop.launcher.tempfile.mkdtemp", side_effect=_fake_mkdtemp),
        patch("apps.desktop.launcher._wait_for_interrupt", side_effect=KeyboardInterrupt),
        patch("apps.desktop.launcher.stop_backend_process") as mock_stop,
    ):
        assert main() == 0
        mock_cleanup.assert_called_once()
        mock_stop.assert_called_once()

    captured = capsys.readouterr()
    assert "OSError" in captured.err
    assert "/__launch?t=" in captured.out
    assert len(created_profiles) == 1
    assert not created_profiles[0].exists()


def test_main_keeps_backend_alive_on_edge_startup_boost_early_exit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        launcher,
        "load_launcher_env",
        lambda: {"APP_HOST": "127.0.0.1", "APP_WORKER_SPAWN_ENABLED": "false"},
    )

    backend_proc = MagicMock()
    backend_proc.poll.return_value = None
    browser_proc = MagicMock()
    browser_proc.poll.return_value = 0

    seen_browser_cmds: list[list[str]] = []

    def _popen_pair(cmd: list[str], **_kwargs: Any) -> MagicMock:
        if "uvicorn" in cmd:
            return backend_proc
        seen_browser_cmds.append(list(cmd))
        return browser_proc

    profile_path = tmp_path / "smart-parking-profile-boost"

    def _fake_mkdtemp(*, prefix: str) -> str:
        assert prefix == "smart-parking-profile-"
        profile_path.mkdir()
        return str(profile_path)

    with (
        patch("apps.desktop.launcher.subprocess.Popen", side_effect=_popen_pair),
        patch("apps.desktop.launcher.wait_for_ready", return_value=True),
        patch(
            "apps.desktop.launcher.find_browser_executable",
            return_value=tmp_path / "msedge.exe",
        ),
        patch("apps.desktop.launcher.cleanup_stale_profile_dirs", return_value=1) as mock_cleanup,
        patch("apps.desktop.launcher.tempfile.mkdtemp", side_effect=_fake_mkdtemp),
        patch("apps.desktop.launcher.time.monotonic", side_effect=[100.0, 100.4]),
        patch(
            "apps.desktop.launcher._wait_for_interrupt",
            side_effect=KeyboardInterrupt,
        ) as mock_wait,
        patch("apps.desktop.launcher.stop_backend_process") as mock_stop,
    ):
        assert main() == 0
        mock_cleanup.assert_called_once()
        mock_wait.assert_called_once()
        mock_stop.assert_called_once()

    assert "Startup Boost" in capsys.readouterr().out
    assert len(seen_browser_cmds) == 1
    assert "--disable-extensions" in seen_browser_cmds[0]
    assert "--disable-background-networking" in seen_browser_cmds[0]
    assert "--disable-component-update" in seen_browser_cmds[0]
    assert not profile_path.exists()


def test_main_installs_handles_and_restores_sigterm_handler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if not hasattr(signal, "SIGTERM"):
        return

    monkeypatch.setattr(
        launcher,
        "load_launcher_env",
        lambda: {"APP_HOST": "127.0.0.1", "APP_WORKER_SPAWN_ENABLED": "false"},
    )

    backend_proc = MagicMock()
    backend_proc.poll.return_value = None

    original_handler = signal.getsignal(signal.SIGTERM)
    installed_handlers: list[Any] = []
    real_signal = signal.signal

    def _spy_signal(signum: int, handler: Any) -> Any:
        if signum == signal.SIGTERM:
            installed_handlers.append(handler)
        return real_signal(signum, handler)

    def _trigger_sigterm_while_waiting(
        proc: Any,
        *,
        stop_event: Any = None,
    ) -> None:
        assert len(installed_handlers) >= 1
        assert callable(installed_handlers[0])
        installed_handlers[0](signal.SIGTERM, None)
        assert stop_event is not None and stop_event.is_set()

    with (
        patch("apps.desktop.launcher.signal.signal", side_effect=_spy_signal),
        patch("apps.desktop.launcher.subprocess.Popen", return_value=backend_proc),
        patch("apps.desktop.launcher.wait_for_ready", return_value=True),
        patch("apps.desktop.launcher.find_browser_executable", return_value=None),
        patch(
            "apps.desktop.launcher._wait_for_interrupt",
            side_effect=_trigger_sigterm_while_waiting,
        ),
        patch("apps.desktop.launcher.stop_backend_process") as mock_stop,
    ):
        assert main() == 0
        mock_stop.assert_called_once()

    assert signal.getsignal(signal.SIGTERM) == original_handler
    assert len(installed_handlers) == 2
    assert installed_handlers[1] == original_handler


def test_parse_env_file_rejects_malformed_quotes_and_syntax(tmp_path: Path) -> None:
    bad_cases = [
        "NO_EQUALS_SIGN\n",
        "123BAD=val\n",
        "APP_HOST='unclosed\n",
        "APP_HOST='ok' trailing\n",
        'APP_HOST="unclosed\n',
        'APP_HOST="ok" trailing\n',
    ]
    for idx, content in enumerate(bad_cases):
        bad_file = tmp_path / f"bad_{idx}.env"
        bad_file.write_text(content, encoding="utf-8")
        with pytest.raises(ValueError):
            parse_env_file(bad_file)


def test_shutdown_error_early_stop_and_wait_timeout_branches() -> None:
    import threading
    import urllib.error

    # request_backend_shutdown returns False on network error
    with patch(
        "urllib.request.OpenerDirector.open",
        side_effect=urllib.error.URLError("connection refused"),
    ):
        assert request_backend_shutdown("http://127.0.0.1:8000", "tok", timeout_sec=0.1) is False

    # stop_backend_process returns immediately if process already exited
    done_proc = MagicMock()
    done_proc.poll.return_value = 0
    stop_backend_process(done_proc, "http://127.0.0.1:8000", "tok")
    done_proc.terminate.assert_not_called()

    # stop_backend_process stops cleanly when terminate succeeds
    term_proc = MagicMock()
    term_proc.poll.return_value = None
    term_proc.wait.side_effect = [subprocess.TimeoutExpired(cmd="b", timeout=0.1), None]
    with patch("apps.desktop.launcher.request_backend_shutdown", return_value=True):
        stop_backend_process(term_proc, "http://127.0.0.1:8000", "tok", graceful_timeout_sec=0.1)
    term_proc.terminate.assert_called_once()
    term_proc.kill.assert_not_called()

    # wait_for_ready stops immediately when stop_event is already set
    proc = MagicMock()
    proc.poll.return_value = None
    stop_event = threading.Event()
    stop_event.set()
    assert (
        wait_for_ready("http://127.0.0.1:8000", proc, timeout_sec=5.0, stop_event=stop_event)
        is False
    )

    # wait_for_ready times out cleanly on repeated URLError
    with patch(
        "urllib.request.OpenerDirector.open",
        side_effect=urllib.error.URLError("not ready"),
    ):
        assert (
            wait_for_ready(
                "http://127.0.0.1:8000",
                proc,
                timeout_sec=0.05,
                poll_interval_sec=0.02,
            )
            is False
        )


def test_main_exits_1_and_terminates_browser_when_backend_crashes_mid_session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        launcher,
        "load_launcher_env",
        lambda: {
            "APP_HOST": "127.0.0.1",
            "APP_WORKER_SPAWN_ENABLED": "false",
            "APP_MODEL_PATH": "models/custom.onnx",
        },
    )

    backend_proc = MagicMock()
    # First poll inside browser loop reports unexpected exit code 1.
    backend_proc.poll.side_effect = [1, 1]
    browser_proc = MagicMock()
    browser_proc.poll.return_value = None

    def _popen_pair(cmd: list[str], **_kwargs: Any) -> MagicMock:
        return backend_proc if "uvicorn" in cmd else browser_proc

    profile_path = tmp_path / "smart-parking-profile-crash"
    profile_path.mkdir()

    with (
        patch("apps.desktop.launcher.subprocess.Popen", side_effect=_popen_pair),
        patch("apps.desktop.launcher.wait_for_ready", return_value=True),
        patch(
            "apps.desktop.launcher.find_browser_executable",
            return_value=tmp_path / "msedge.exe",
        ),
        patch("apps.desktop.launcher.cleanup_stale_profile_dirs", return_value=0),
        patch("apps.desktop.launcher.tempfile.mkdtemp", return_value=str(profile_path)),
        patch("apps.desktop.launcher.stop_backend_process") as mock_stop,
    ):
        assert main() == 1
        mock_stop.assert_called_once()
        browser_proc.terminate.assert_called_once()

    assert "Backend exited unexpectedly." in capsys.readouterr().err
    assert not profile_path.exists()
