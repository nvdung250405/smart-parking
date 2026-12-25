"""Cross-module integration test for Desktop Shell Seam ↔ Backend subprocess lifecycle."""

from __future__ import annotations

import secrets
import subprocess
import sys
from pathlib import Path

from apps.desktop.launcher import (
    build_backend_env,
    find_free_port,
    request_backend_shutdown,
    wait_for_ready,
)
from tests._helpers import REPO_ROOT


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
