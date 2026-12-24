"""Browser App-Mode Shell launcher for the Desktop Shell Seam."""

from __future__ import annotations

import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from pathlib import Path

ENV_APP_HOST = "APP_HOST"
ENV_APP_PORT = "APP_PORT"
ENV_APP_LAUNCH_TOKEN = "APP_LAUNCH_TOKEN"
ENV_APP_SHUTDOWN_TOKEN = "APP_SHUTDOWN_TOKEN"
ENV_APP_DB_PATH = "APP_DB_PATH"

DESKTOP_SEAM_ENV_VARS = (
    ENV_APP_HOST,
    ENV_APP_PORT,
    ENV_APP_LAUNCH_TOKEN,
    ENV_APP_SHUTDOWN_TOKEN,
    ENV_APP_DB_PATH,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
_SHUTDOWN_HEADER = "X-Shutdown-Token"


def find_free_port(host: str = "127.0.0.1") -> int:
    """Bind an ephemeral loopback port and return the assigned port number."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        sock.listen(1)
        return int(sock.getsockname()[1])


def build_backend_env(
    *,
    host: str,
    port: int,
    launch_token: str,
    shutdown_token: str,
    db_path: Path,
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Build subprocess environment containing all Desktop Shell Seam variables."""
    env = dict(os.environ if base_env is None else base_env)
    env[ENV_APP_HOST] = host
    env[ENV_APP_PORT] = str(port)
    env[ENV_APP_LAUNCH_TOKEN] = launch_token
    env[ENV_APP_SHUTDOWN_TOKEN] = shutdown_token
    env[ENV_APP_DB_PATH] = str(db_path)
    return env


def wait_for_ready(
    base_url: str,
    backend_proc: subprocess.Popen[bytes] | subprocess.Popen[str],
    timeout_sec: float = 15.0,
    poll_interval_sec: float = 0.15,
) -> bool:
    """Poll /api/health/ready until backend reports db_ready=true or exits early."""
    deadline = time.monotonic() + timeout_sec
    ready_url = f"{base_url.rstrip('/')}/api/health/ready"

    while time.monotonic() < deadline:
        if backend_proc.poll() is not None:
            return False

        try:
            req = urllib.request.Request(ready_url, method="GET")
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                if resp.status == 200:
                    payload = json.loads(resp.read().decode("utf-8"))
                    if isinstance(payload, dict) and payload.get("db_ready") is True:
                        return True
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError):
            pass

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(poll_interval_sec, remaining))

    return False


def find_browser_executable() -> Path | None:
    """Locate Microsoft Edge or Google Chrome executable for app-mode shell."""
    candidates = (
        "msedge",
        "msedge.exe",
        "chrome",
        "chrome.exe",
        "google-chrome",
        "chromium",
        "chromium-browser",
    )
    for name in candidates:
        found = shutil.which(name)
        if found:
            return Path(found)

    explicit_paths: list[Path] = []
    if sys.platform == "win32":
        roots = [
            os.environ.get("PROGRAMFILES"),
            os.environ.get("PROGRAMFILES(X86)"),
            os.environ.get("LOCALAPPDATA"),
        ]
        for root in roots:
            if not root:
                continue
            base = Path(root)
            explicit_paths.append(base / "Microsoft" / "Edge" / "Application" / "msedge.exe")
            explicit_paths.append(base / "Google" / "Chrome" / "Application" / "chrome.exe")
    elif sys.platform == "darwin":
        explicit_paths.extend(
            [
                Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
                Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            ]
        )

    for path in explicit_paths:
        if path.is_file():
            return path
    return None


def is_early_browser_exit(elapsed_sec: float, threshold_sec: float = 2.0) -> bool:
    """Detect premature browser exit caused by Windows Startup Boost handoff."""
    return elapsed_sec < threshold_sec


def request_backend_shutdown(
    base_url: str,
    shutdown_token: str,
    timeout_sec: float = 3.0,
) -> bool:
    """Send authenticated soft-shutdown request without exposing the token."""
    url = f"{base_url.rstrip('/')}/__internal/shutdown"
    req = urllib.request.Request(
        url,
        data=b"",
        method="POST",
        headers={
            _SHUTDOWN_HEADER: shutdown_token,
            "Origin": base_url.rstrip("/"),
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            return resp.status in (200, 202)
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def stop_backend_process(
    backend_proc: subprocess.Popen[bytes] | subprocess.Popen[str],
    base_url: str,
    shutdown_token: str,
    graceful_timeout_sec: float = 4.0,
) -> None:
    """Gracefully stop backend via HTTP shutdown, escalating to terminate/kill."""
    if backend_proc.poll() is not None:
        return

    request_backend_shutdown(base_url, shutdown_token)
    try:
        backend_proc.wait(timeout=graceful_timeout_sec)
        return
    except subprocess.TimeoutExpired:
        pass

    backend_proc.terminate()
    try:
        backend_proc.wait(timeout=2.0)
        return
    except subprocess.TimeoutExpired:
        pass

    backend_proc.kill()
    try:
        backend_proc.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        pass


def _wait_for_interrupt(backend_proc: subprocess.Popen[bytes] | subprocess.Popen[str]) -> None:
    while backend_proc.poll() is None:
        time.sleep(0.25)


def main() -> int:
    """Launch backend, open Browser App-Mode Shell, and clean up on exit."""
    host = "127.0.0.1"
    port = find_free_port(host)
    launch_token = secrets.token_urlsafe(32)
    shutdown_token = secrets.token_urlsafe(32)
    db_path_raw = os.environ.get(ENV_APP_DB_PATH, "").strip()
    db_path = Path(db_path_raw).expanduser() if db_path_raw else REPO_ROOT / "data" / "parking.db"
    base_url = f"http://{host}:{port}"

    env = build_backend_env(
        host=host,
        port=port,
        launch_token=launch_token,
        shutdown_token=shutdown_token,
        db_path=db_path,
    )
    cmd = [
        sys.executable,
        "-m",
        "uvicorn",
        "apps.backend.main:create_app",
        "--factory",
        "--host",
        host,
        "--port",
        str(port),
    ]

    backend_proc = subprocess.Popen(cmd, cwd=str(REPO_ROOT), env=env)
    profile_dir: Path | None = None

    try:
        if not wait_for_ready(base_url, backend_proc):
            print("Backend failed to become ready in time.", file=sys.stderr)
            return 1

        launch_url = f"{base_url}/__launch?t={launch_token}"
        browser_exe = find_browser_executable()
        if browser_exe is None:
            print("No Edge/Chrome executable found. Open this URL manually:")
            print(launch_url)
            print("Press Ctrl+C to stop Smart Parking.")
            _wait_for_interrupt(backend_proc)
            return 0

        profile_dir = Path(tempfile.mkdtemp(prefix="smart-parking-profile-"))
        browser_cmd = [
            str(browser_exe),
            f"--user-data-dir={profile_dir}",
            f"--app={launch_url}",
            "--no-first-run",
            "--no-default-browser-check",
        ]
        started_at = time.monotonic()
        browser_proc = subprocess.Popen(browser_cmd)

        while browser_proc.poll() is None:
            if backend_proc.poll() is not None:
                print("Backend exited unexpectedly.", file=sys.stderr)
                return 1
            time.sleep(0.25)

        elapsed = time.monotonic() - started_at
        if is_early_browser_exit(elapsed):
            print(
                "Warning: Browser exited early (< 2.0s), likely due to Edge Startup Boost "
                "handoff. Keeping backend running; press Ctrl+C to stop."
            )
            _wait_for_interrupt(backend_proc)
        return 0
    except KeyboardInterrupt:
        return 0
    finally:
        stop_backend_process(backend_proc, base_url, shutdown_token)
        if profile_dir is not None:
            shutil.rmtree(profile_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
