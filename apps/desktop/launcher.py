"""Browser App-Mode Shell launcher for the Desktop Shell Seam."""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from typing import Any

ENV_APP_HOST = "APP_HOST"
ENV_APP_PORT = "APP_PORT"
ENV_APP_LAUNCH_TOKEN = "APP_LAUNCH_TOKEN"
ENV_APP_SHUTDOWN_TOKEN = "APP_SHUTDOWN_TOKEN"
ENV_APP_DB_PATH = "APP_DB_PATH"
ENV_APP_ENV_FILE = "APP_ENV_FILE"
ENV_APP_MODEL_PATH = "APP_MODEL_PATH"
ENV_APP_WORKER_TOKEN = "APP_WORKER_TOKEN"
ENV_APP_WORKER_SPAWN_ENABLED = "APP_WORKER_SPAWN_ENABLED"

DESKTOP_SEAM_ENV_VARS = (
    ENV_APP_HOST,
    ENV_APP_PORT,
    ENV_APP_LAUNCH_TOKEN,
    ENV_APP_SHUTDOWN_TOKEN,
    ENV_APP_DB_PATH,
)
FORBIDDEN_DOTENV_KEYS = frozenset(
    {
        ENV_APP_LAUNCH_TOKEN,
        ENV_APP_SHUTDOWN_TOKEN,
        ENV_APP_WORKER_TOKEN,
    }
)

REPO_ROOT = Path(__file__).resolve().parents[2]
_SHUTDOWN_HEADER = "X-Shutdown-Token"
_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_PORT_RE = re.compile(r"^\d+$")
_SEAM_UPPER_KEYS = frozenset(k.upper() for k in DESKTOP_SEAM_ENV_VARS)
_PROFILE_DIR_PREFIX = "smart-parking-profile-"
_FALSY_ENV_VALUES = frozenset({"0", "false", "no", "off"})


def _get_env_ci(env: Mapping[str, str], key: str) -> str:
    if key in env:
        return env[key]
    target = key.upper()
    for existing_key, value in env.items():
        if existing_key.upper() == target:
            return value
    return ""


def _pop_env_ci(env: dict[str, str], key: str) -> None:
    target = key.upper()
    for existing_key in [k for k in env if k.upper() == target]:
        env.pop(existing_key, None)


def _urlopen_no_proxy(req: urllib.request.Request, *, timeout: float) -> Any:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return opener.open(req, timeout=timeout)


def _parse_dotenv_value(raw_value: str, *, lineno: int, env_path: Path) -> str:
    stripped = raw_value.strip()
    if not stripped or stripped.startswith("#"):
        return ""

    quote = stripped[0]
    if quote == "'":
        end_idx = stripped.find("'", 1)
        if end_idx == -1:
            raise ValueError(f"Unclosed single quote on line {lineno} in {env_path}.")
        tail = stripped[end_idx + 1 :].strip()
        if tail and not tail.startswith("#"):
            raise ValueError(f"Unexpected trailing characters on line {lineno} in {env_path}.")
        return stripped[1:end_idx]

    if quote == '"':
        chars: list[str] = []
        idx = 1
        closed = False
        while idx < len(stripped):
            ch = stripped[idx]
            if ch == "\\" and idx + 1 < len(stripped) and stripped[idx + 1] in ('"', "\\"):
                chars.append(stripped[idx + 1])
                idx += 2
                continue
            if ch == '"':
                closed = True
                idx += 1
                break
            chars.append(ch)
            idx += 1
        if not closed:
            raise ValueError(f"Unclosed double quote on line {lineno} in {env_path}.")
        tail = stripped[idx:].strip()
        if tail and not tail.startswith("#"):
            raise ValueError(f"Unexpected trailing characters on line {lineno} in {env_path}.")
        return "".join(chars)

    return re.split(r"\s+#", stripped, maxsplit=1)[0].rstrip()


def parse_env_file(env_path: Path) -> dict[str, str]:
    """Parse a .env file without mutating os.environ and ignore session token keys."""
    parsed: dict[str, str] = {}
    seen_upper: dict[str, str] = {}
    text = env_path.read_text(encoding="utf-8-sig")

    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith(("export ", "export\t")):
            stripped = re.sub(r"^export\s+", "", stripped, count=1)
        if "=" not in stripped:
            raise ValueError(f"Invalid syntax on line {lineno} in {env_path}: missing '='.")

        raw_key, raw_value = stripped.split("=", 1)
        key = raw_key.strip()
        if not _ENV_KEY_RE.fullmatch(key):
            raise ValueError(
                f"Invalid environment variable key {key!r} on line {lineno} in {env_path}."
            )
        key_upper = key.upper()
        if key_upper in FORBIDDEN_DOTENV_KEYS:
            print(
                f"Warning: Ignoring forbidden session token key '{key}' in {env_path.name}.",
                file=sys.stderr,
            )
            continue

        stored_key = key_upper if key_upper.startswith("APP_") else key
        prev_key = seen_upper.get(key_upper)
        if prev_key is not None and prev_key != stored_key:
            parsed.pop(prev_key, None)
        seen_upper[key_upper] = stored_key
        parsed[stored_key] = _parse_dotenv_value(raw_value, lineno=lineno, env_path=env_path)

    return parsed


def load_launcher_env(
    base_env: Mapping[str, str] | None = None,
    *,
    default_env_path: Path | None = None,
) -> dict[str, str]:
    """Merge launcher environment with precedence shell/base_env > .env file."""
    source_env = os.environ if base_env is None else base_env
    merged = {
        key: value for key, value in source_env.items() if key.upper() not in FORBIDDEN_DOTENV_KEYS
    }
    explicit_raw = _get_env_ci(merged, ENV_APP_ENV_FILE).strip()

    if explicit_raw:
        env_path = resolve_repo_path(explicit_raw, REPO_ROOT / ".env")
        if not env_path.is_file():
            raise FileNotFoundError(f"Configured {ENV_APP_ENV_FILE} does not exist: {env_path}")
        dotenv_values = parse_env_file(env_path)
    else:
        candidate = (REPO_ROOT / ".env") if default_env_path is None else default_env_path
        dotenv_values = parse_env_file(candidate) if candidate.is_file() else {}

    existing_upper = {key.upper() for key in merged}
    for key, value in dotenv_values.items():
        key_upper = key.upper()
        if key_upper in FORBIDDEN_DOTENV_KEYS:
            continue
        if key_upper not in existing_upper:
            merged[key] = value
            existing_upper.add(key_upper)

    return merged


def resolve_host_and_local_host(effective_env: Mapping[str, str]) -> tuple[str, str]:
    """Resolve bind host for uvicorn/APP_HOST and local URL host for loopback probes."""
    raw_host = _get_env_ci(effective_env, ENV_APP_HOST).strip()
    bind_host = raw_host or "127.0.0.1"
    # Normalize explicit opt-in LAN bind host; default bind_host above remains 127.0.0.1.
    if bind_host in ("0.0.0.0", "*"):  # nosec B104
        return ("0.0.0.0", "127.0.0.1")  # nosec B104
    if bind_host in ("::", "[::]"):
        return ("::", "[::1]")
    if ":" in bind_host and not (bind_host.startswith("[") and bind_host.endswith("]")):
        return (bind_host, f"[{bind_host}]")
    return (bind_host, bind_host)


def find_free_port(host: str = "127.0.0.1") -> int:
    """Bind an ephemeral loopback port and return the assigned port number."""
    bare_host = host[1:-1] if host.startswith("[") and host.endswith("]") else host
    family = socket.AF_INET6 if ":" in bare_host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        sock.bind((bare_host, 0))
        sock.listen(1)
        return int(sock.getsockname()[1])


def ensure_port_available(host: str, port: int) -> None:
    """Fail fast if a configured TCP port cannot be bound on host."""
    bare_host = host[1:-1] if host.startswith("[") and host.endswith("]") else host
    family = socket.AF_INET6 if ":" in bare_host else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_STREAM) as sock:
            sock.bind((bare_host, port))
    except OSError as exc:
        raise OSError(f"Port {port} on {bare_host} is already in use or cannot be bound.") from exc


def resolve_port(effective_env: Mapping[str, str], local_host: str = "127.0.0.1") -> int:
    """Resolve explicit APP_PORT (1..65535) or allocate a free port on local_host."""
    raw_port = _get_env_ci(effective_env, ENV_APP_PORT).strip()
    if not raw_port:
        return find_free_port(local_host)
    if not _PORT_RE.fullmatch(raw_port):
        raise ValueError(
            f"Invalid {ENV_APP_PORT} value {raw_port!r}: expected an integer in 1..65535."
        )
    port = int(raw_port)
    if not (1 <= port <= 65535):
        raise ValueError(
            f"Invalid {ENV_APP_PORT} value {raw_port!r}: expected an integer in 1..65535."
        )
    return port


def resolve_repo_path(raw_value: str, default_path: Path) -> Path:
    """Resolve user path; relative paths are resolved against REPO_ROOT."""
    cleaned = raw_value.strip()
    if not cleaned:
        return default_path
    candidate = Path(cleaned).expanduser()
    if not candidate.is_absolute():
        candidate = REPO_ROOT / candidate
    return candidate.resolve()


def warn_if_model_missing(effective_env: Mapping[str, str], resolved_model_path: Path) -> None:
    """Warn on stderr when worker spawning is enabled but the ONNX model file is missing."""
    raw_spawn = _get_env_ci(effective_env, ENV_APP_WORKER_SPAWN_ENABLED).strip().lower()
    if raw_spawn in _FALSY_ENV_VALUES:
        return
    if not resolved_model_path.is_file():
        print(
            f"Warning: ONNX model not found at {resolved_model_path}; "
            "cv_worker will fall back to NullDetector (no vehicle detections).",
            file=sys.stderr,
        )


def cleanup_stale_profile_dirs(
    temp_root: Path | None = None,
    *,
    max_age_sec: float = 3600.0,
    now_epoch: float | None = None,
) -> int:
    """Best-effort cleanup of stale smart-parking-profile-* dirs older than max_age_sec."""
    root = Path(tempfile.gettempdir()) if temp_root is None else temp_root
    current_epoch = time.time() if now_epoch is None else now_epoch
    removed = 0

    try:
        candidates = list(root.glob(f"{_PROFILE_DIR_PREFIX}*"))
    except OSError:
        return 0

    for path in candidates:
        try:
            if path.is_symlink() or not path.is_dir():
                continue
            if (current_epoch - path.stat().st_mtime) < max_age_sec:
                continue
            shutil.rmtree(path, ignore_errors=True)
            if not path.exists():
                removed += 1
        except OSError:
            continue

    return removed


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
    source_env = os.environ if base_env is None else base_env
    env = {key: value for key, value in source_env.items() if key.upper() not in _SEAM_UPPER_KEYS}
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
    *,
    stop_event: threading.Event | None = None,
) -> bool:
    """Poll /api/health/ready until db_ready=true, backend exits early, or stop is set."""
    deadline = time.monotonic() + timeout_sec
    ready_url = f"{base_url.rstrip('/')}/api/health/ready"

    while time.monotonic() < deadline:
        if stop_event is not None and stop_event.is_set():
            return False
        if backend_proc.poll() is not None:
            return False

        try:
            req = urllib.request.Request(ready_url, method="GET")
            with _urlopen_no_proxy(req, timeout=2.0) as resp:
                if resp.status == 200:
                    payload = json.loads(resp.read().decode("utf-8"))
                    if isinstance(payload, dict) and payload.get("db_ready") is True:
                        return True
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError):
            pass

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        sleep_sec = min(poll_interval_sec, remaining)
        if stop_event is not None:
            if stop_event.wait(sleep_sec):
                return False
        else:
            time.sleep(sleep_sec)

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
    timeout_sec: float = 8.0,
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
        with _urlopen_no_proxy(req, timeout=timeout_sec) as resp:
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


def _wait_for_interrupt(
    backend_proc: subprocess.Popen[bytes] | subprocess.Popen[str],
    *,
    stop_event: threading.Event | None = None,
) -> None:
    while backend_proc.poll() is None:
        if stop_event is not None:
            if stop_event.wait(0.25):
                return
        else:
            time.sleep(0.25)


def main() -> int:
    """Launch backend, open Browser App-Mode Shell, and clean up on exit."""
    try:
        effective_env = load_launcher_env()
        for forbidden_key in FORBIDDEN_DOTENV_KEYS:
            _pop_env_ci(effective_env, forbidden_key)
        bind_host, url_host = resolve_host_and_local_host(effective_env)
        explicit_port = bool(_get_env_ci(effective_env, ENV_APP_PORT).strip())
        port = resolve_port(effective_env, url_host)
        db_path = resolve_repo_path(
            _get_env_ci(effective_env, ENV_APP_DB_PATH),
            REPO_ROOT / "data" / "parking.db",
        )
        raw_model_path = _get_env_ci(effective_env, ENV_APP_MODEL_PATH).strip()
        model_path = resolve_repo_path(raw_model_path, REPO_ROOT / "models" / "yolo.onnx")
        if raw_model_path:
            _pop_env_ci(effective_env, ENV_APP_MODEL_PATH)
            effective_env[ENV_APP_MODEL_PATH] = str(model_path)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    uvicorn_host = (
        bind_host[1:-1] if bind_host.startswith("[") and bind_host.endswith("]") else bind_host
    )
    if explicit_port:
        try:
            ensure_port_available(uvicorn_host, port)
        except OSError as exc:
            print(f"Port check failed: {exc}", file=sys.stderr)
            return 1

    warn_if_model_missing(effective_env, model_path)

    launch_token = secrets.token_urlsafe(32)
    shutdown_token = secrets.token_urlsafe(32)
    base_url = f"http://{url_host}:{port}"

    env = build_backend_env(
        host=bind_host,
        port=port,
        launch_token=launch_token,
        shutdown_token=shutdown_token,
        db_path=db_path,
        base_env=effective_env,
    )
    cmd = [
        sys.executable,
        "-m",
        "uvicorn",
        "apps.backend.main:create_app",
        "--factory",
        "--host",
        uvicorn_host,
        "--port",
        str(port),
    ]

    stop_event = threading.Event()
    prev_sigterm_handler: Any = None
    sigterm_installed = False

    def _handle_sigterm(_signum: int, _frame: Any) -> None:
        stop_event.set()

    if hasattr(signal, "SIGTERM"):
        try:
            prev_sigterm_handler = signal.signal(signal.SIGTERM, _handle_sigterm)
            sigterm_installed = True
        except ValueError:
            pass

    backend_proc: subprocess.Popen[bytes] | None = None
    browser_proc: subprocess.Popen[bytes] | None = None
    profile_dir: Path | None = None

    try:
        backend_proc = subprocess.Popen(cmd, cwd=str(REPO_ROOT), env=env)
        if not wait_for_ready(base_url, backend_proc, stop_event=stop_event):
            if stop_event.is_set():
                return 0
            rc = backend_proc.poll()
            if rc is not None:
                print(f"Backend exited early with code {rc}.", file=sys.stderr)
            else:
                print("Backend failed to become ready in time.", file=sys.stderr)
            return 1

        launch_url = f"{base_url}/__launch?t={launch_token}"
        browser_exe = find_browser_executable()
        if browser_exe is None:
            print(
                "No Edge/Chrome executable found. Open this URL manually "
                "(single-use launch token valid for 120 seconds):"
            )
            print(launch_url)
            print("Press Ctrl+C to stop Smart Parking.")
            _wait_for_interrupt(backend_proc, stop_event=stop_event)
            return 0

        cleanup_stale_profile_dirs()
        profile_dir = Path(tempfile.mkdtemp(prefix=_PROFILE_DIR_PREFIX))
        browser_cmd = [
            str(browser_exe),
            f"--user-data-dir={profile_dir}",
            f"--app={launch_url}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-background-networking",
            "--disable-component-update",
        ]
        started_at = time.monotonic()
        try:
            browser_proc = subprocess.Popen(browser_cmd)
        except OSError as exc:
            print(
                f"Warning: Failed to launch browser ({type(exc).__name__}). "
                "Open this URL manually (single-use launch token valid for 120 seconds):",
                file=sys.stderr,
            )
            shutil.rmtree(profile_dir, ignore_errors=True)
            profile_dir = None
            print(launch_url)
            print("Press Ctrl+C to stop Smart Parking.")
            _wait_for_interrupt(backend_proc, stop_event=stop_event)
            return 0

        while browser_proc.poll() is None:
            if stop_event.is_set():
                return 0
            if backend_proc.poll() is not None:
                print("Backend exited unexpectedly.", file=sys.stderr)
                return 1
            if stop_event.wait(0.25):
                return 0

        if stop_event.is_set():
            return 0

        elapsed = time.monotonic() - started_at
        if is_early_browser_exit(elapsed):
            print(
                "Warning: Browser exited early (< 2.0s), likely due to Edge Startup Boost "
                "handoff. Keeping backend running; press Ctrl+C to stop."
            )
            _wait_for_interrupt(backend_proc, stop_event=stop_event)
        return 0
    except KeyboardInterrupt:
        return 0
    finally:
        if backend_proc is not None:
            stop_backend_process(backend_proc, base_url, shutdown_token)
        if browser_proc is not None and browser_proc.poll() is None:
            browser_proc.terminate()
            try:
                browser_proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                browser_proc.kill()
                try:
                    browser_proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    pass
        if profile_dir is not None:
            shutil.rmtree(profile_dir, ignore_errors=True)
        if sigterm_installed and hasattr(signal, "SIGTERM"):
            try:
                signal.signal(signal.SIGTERM, prev_sigterm_handler)
            except ValueError:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
