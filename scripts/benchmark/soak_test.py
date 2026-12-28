"""30-minute soak and P95 latency benchmark (Fitness Function #5)."""

from __future__ import annotations

import argparse
import csv
import ctypes
import json
import math
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

_SAMPLE_FIELDNAMES = (
    "elapsed_sec",
    "in_warmup",
    "worker_status",
    "worker_pid",
    "worker_rss_mb",
    "backend_rss_mb",
    "wal_size_mb",
    "execution_provider",
    "avg_fps",
    "api_latency_ms",
)
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_PROCESS_QUERY_LIMITED_AND_VM_READ = 0x1010
_TH32CS_SNAPPROCESS = 0x00000002
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
_READ_ENDPOINTS = (
    "/api/v1/lots/default-lot/summary",
    "/api/v1/system/health",
    "/api/v1/violations",
)
_PARKING_SLOT_POLYGON = [[0.10, 0.25], [0.45, 0.25], [0.45, 0.80], [0.10, 0.80]]
_NO_PARKING_POLYGON = [[0.55, 0.25], [0.90, 0.25], [0.90, 0.80], [0.55, 0.80]]

RAM_GROWTH_LIMIT_PCT = 10.0
API_P95_LIMIT_MS = 300.0
SSE_P95_LIMIT_SEC = 5.0
MIN_AVG_FPS = 1.0

_WIN32_DLL_LOCK = threading.Lock()
_WIN32_KERNEL32: Any = None
_WIN32_PSAPI: Any = None


def compute_percentile(values: Sequence[float], pct: float) -> float:
    """Compute percentile via linear interpolation over ``values``."""
    if math.isnan(pct) or pct < 0.0 or pct > 100.0:
        raise ValueError(f"pct must be within [0, 100], got {pct}")
    if not values:
        return 0.0
    ordered = sorted(float(v) for v in values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (pct / 100.0) * (len(ordered) - 1)
    low = math.floor(pos)
    high = math.ceil(pos)
    if low == high:
        return ordered[low]
    weight = pos - low
    return ordered[low] * (1.0 - weight) + ordered[high] * weight


def evaluate_soak_thresholds(
    metrics: dict[str, Any],
    *,
    check_fps: bool = True,
) -> dict[str, Any]:
    """Evaluate benchmark metrics against NFR-03, NFR-04, and NFR-05 thresholds."""
    raw_ram_growth = metrics.get("ram_growth_pct")
    ram_growth_ok = (
        raw_ram_growth is not None
        and math.isfinite(float(raw_ram_growth))
        and float(raw_ram_growth) < RAM_GROWTH_LIMIT_PCT
    )

    raw_crashes = metrics.get("crash_count")
    zero_crashes_ok = raw_crashes is not None and int(raw_crashes) == 0

    raw_api_p95 = metrics.get("api_p95_ms")
    api_p95_ok = (
        raw_api_p95 is not None
        and math.isfinite(float(raw_api_p95))
        and float(raw_api_p95) <= API_P95_LIMIT_MS
    )

    raw_sse_p95 = metrics.get("sse_p95_sec")
    sse_p95_ok = (
        raw_sse_p95 is not None
        and math.isfinite(float(raw_sse_p95))
        and float(raw_sse_p95) <= SSE_P95_LIMIT_SEC
    )

    raw_avg_fps = metrics.get("avg_fps_per_camera", metrics.get("avg_fps"))
    if check_fps:
        avg_fps_ok = (
            raw_avg_fps is not None
            and math.isfinite(float(raw_avg_fps))
            and float(raw_avg_fps) >= MIN_AVG_FPS
        )
    else:
        avg_fps_ok = True

    raw_backend_ram = metrics.get("backend_ram_growth_pct")
    if raw_backend_ram is not None:
        backend_ram_growth_ok = (
            math.isfinite(float(raw_backend_ram))
            and float(raw_backend_ram) < RAM_GROWTH_LIMIT_PCT
        )
    else:
        backend_ram_growth_ok = True

    if bool(metrics.get("mjpeg_enabled", False)):
        raw_mjpeg_frames = metrics.get("mjpeg_frames_received")
        mjpeg_ok = raw_mjpeg_frames is not None and int(raw_mjpeg_frames) > 0
    else:
        mjpeg_ok = True

    passed = all(
        (
            ram_growth_ok,
            backend_ram_growth_ok,
            zero_crashes_ok,
            api_p95_ok,
            sse_p95_ok,
            avg_fps_ok,
            mjpeg_ok,
        )
    )
    return {
        "ram_growth_ok": ram_growth_ok,
        "backend_ram_growth_ok": backend_ram_growth_ok,
        "zero_crashes_ok": zero_crashes_ok,
        "api_p95_ok": api_p95_ok,
        "sse_p95_ok": sse_p95_ok,
        "avg_fps_ok": avg_fps_ok,
        "mjpeg_ok": mjpeg_ok,
        "passed": passed,
    }


class _ProcessMemoryCounters(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_ulong),
        ("PageFaultCount", ctypes.c_ulong),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


class _ProcessEntry32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.c_ulong),
        ("cntUsage", ctypes.c_ulong),
        ("th32ProcessID", ctypes.c_ulong),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", ctypes.c_ulong),
        ("cntThreads", ctypes.c_ulong),
        ("th32ParentProcessID", ctypes.c_ulong),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", ctypes.c_ulong),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


def _get_win32_kernel32() -> Any:
    if sys.platform != "win32":
        raise RuntimeError("_get_win32_kernel32 is only supported on Windows.")
    global _WIN32_KERNEL32
    if _WIN32_KERNEL32 is not None:
        return _WIN32_KERNEL32
    with _WIN32_DLL_LOCK:
        if _WIN32_KERNEL32 is None:
            from ctypes import wintypes

            dll = ctypes.WinDLL("kernel32", use_last_error=True)
            dll.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
            dll.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
            dll.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry32W)]
            dll.Process32FirstW.restype = wintypes.BOOL
            dll.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry32W)]
            dll.Process32NextW.restype = wintypes.BOOL
            dll.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            dll.OpenProcess.restype = wintypes.HANDLE
            dll.CloseHandle.argtypes = [wintypes.HANDLE]
            dll.CloseHandle.restype = wintypes.BOOL
            _WIN32_KERNEL32 = dll
    return _WIN32_KERNEL32


def _get_win32_psapi() -> Any:
    if sys.platform != "win32":
        raise RuntimeError("_get_win32_psapi is only supported on Windows.")
    global _WIN32_PSAPI
    if _WIN32_PSAPI is not None:
        return _WIN32_PSAPI
    with _WIN32_DLL_LOCK:
        if _WIN32_PSAPI is None:
            from ctypes import wintypes

            dll = ctypes.WinDLL("psapi", use_last_error=True)
            dll.GetProcessMemoryInfo.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(_ProcessMemoryCounters),
                wintypes.DWORD,
            ]
            dll.GetProcessMemoryInfo.restype = wintypes.BOOL
            _WIN32_PSAPI = dll
    return _WIN32_PSAPI


def resolve_real_process_pid(
    pid: int,
    *,
    exclude_pids: frozenset[int] = frozenset(),
) -> int:
    """Resolve the real child interpreter PID spawned by a Windows venv stub launcher."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return pid
    if sys.platform != "win32":
        return pid

    kernel32 = _get_win32_kernel32()
    snapshot = kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == _INVALID_HANDLE_VALUE:
        return pid

    try:
        entry = _ProcessEntry32W()
        entry.dwSize = ctypes.sizeof(_ProcessEntry32W)
        if not kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
            return pid

        candidates: list[tuple[int, str]] = []
        while True:
            child_pid = int(entry.th32ProcessID)
            if (
                int(entry.th32ParentProcessID) == pid
                and child_pid != pid
                and child_pid not in exclude_pids
            ):
                candidates.append((child_pid, str(entry.szExeFile).lower()))
            if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                break

        if not candidates:
            return pid
        for child_pid, exe_name in candidates:
            if exe_name.startswith("python"):
                return child_pid
        return pid
    finally:
        kernel32.CloseHandle(snapshot)


def get_pid_rss_mb(pid: int) -> float | None:
    """Return resident set size in MiB for ``pid`` using stdlib only, or ``None``."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return None
    if sys.platform == "win32":
        kernel32 = _get_win32_kernel32()
        psapi = _get_win32_psapi()

        for access_mask in (
            _PROCESS_QUERY_LIMITED_AND_VM_READ,
            _PROCESS_QUERY_LIMITED_INFORMATION,
        ):
            handle = kernel32.OpenProcess(access_mask, False, pid)
            if not handle:
                continue
            try:
                counters = _ProcessMemoryCounters()
                counters.cb = ctypes.sizeof(counters)
                ok = psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb)
                if ok:
                    return float(counters.WorkingSetSize) / (1024.0 * 1024.0)
            finally:
                kernel32.CloseHandle(handle)
        return None

    status_path = Path(f"/proc/{pid}/status")
    try:
        for line in status_path.read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                parts = line.split()
                if len(parts) >= 2:
                    return float(parts[1]) / 1024.0
    except OSError:
        return None
    return None


def sample_backend_rss_mb(
    pid: int,
    *,
    exclude_pids: frozenset[int] = frozenset(),
) -> float | None:
    """Measure backend RSS with fallback to the launcher PID if child resolution misses."""
    resolved_pid = resolve_real_process_pid(pid, exclude_pids=exclude_pids)
    rss_mb = get_pid_rss_mb(resolved_pid)
    if rss_mb is None and resolved_pid != pid:
        rss_mb = get_pid_rss_mb(pid)
    return rss_mb


def _get_wal_size_mb(db_path: Path) -> float:
    wal_path = Path(f"{db_path}-wal")
    try:
        return round(wal_path.stat().st_size / (1024.0 * 1024.0), 3)
    except OSError:
        return 0.0


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _parse_event_timestamp(payload: dict[str, Any]) -> float | None:
    for key in ("updated_at", "occurred_at", "ended_at", "started_at", "server_time"):
        raw = payload.get(key)
        if not isinstance(raw, str):
            continue
        try:
            normalized = raw.replace("Z", "+00:00")
            return datetime.fromisoformat(normalized).astimezone(UTC).timestamp()
        except ValueError:
            continue
    return None


def _prepare_video_paths(
    *,
    cameras: int,
    videos: Sequence[Path],
    tmp_dir: Path,
) -> list[Path]:
    if videos:
        resolved = [Path(p).resolve() for p in videos]
        for path in resolved:
            if not path.is_file():
                raise FileNotFoundError(f"Video file not found: {path}")
        return [resolved[idx % len(resolved)] for idx in range(cameras)]

    from training.synthetic_fixture import generate_synthetic_parking_video

    generated: list[Path] = []
    for idx in range(cameras):
        out_path = tmp_dir / f"synthetic_cam_{idx + 1}.avi"
        generate_synthetic_parking_video(out_path, duration_sec=10.0)
        generated.append(out_path)
    return generated


def _wait_for_ready(
    base_url: str,
    proc: subprocess.Popen[bytes],
    timeout_sec: float = 20.0,
) -> None:
    deadline = time.monotonic() + timeout_sec
    with httpx.Client(base_url=base_url, timeout=2.0, trust_env=False) as probe:
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"Backend exited prematurely with code {proc.returncode}")
            try:
                resp = probe.get("/api/health/ready")
                if resp.status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.2)
    raise TimeoutError(f"Backend did not become ready within {timeout_sec:.1f}s")


def _seed_cameras_and_zones(
    client: httpx.Client,
    origin_headers: dict[str, str],
    video_paths: Sequence[Path],
) -> list[str]:
    camera_ids: list[str] = []
    for idx, video_path in enumerate(video_paths):
        cam_resp = client.post(
            "/api/v1/cameras",
            headers=origin_headers,
            json={
                "lot_id": "default-lot",
                "name": f"Soak Cam {idx + 1}",
                "source_type": "VIDEO_FILE",
                "source_uri": str(video_path.resolve()),
                "loop_enabled": True,
                "enabled": True,
            },
        )
        cam_resp.raise_for_status()
        camera_id = str(cam_resp.json()["camera_id"])
        camera_ids.append(camera_id)

        slot_resp = client.post(
            f"/api/v1/cameras/{camera_id}/zones",
            headers=origin_headers,
            json={
                "label": f"S{idx + 1}-1",
                "zone_type": "PARKING_SLOT",
                "polygon": _PARKING_SLOT_POLYGON,
                "violation_threshold_sec": None,
            },
        )
        slot_resp.raise_for_status()

        no_park_resp = client.post(
            f"/api/v1/cameras/{camera_id}/zones",
            headers=origin_headers,
            json={
                "label": f"NP{idx + 1}-1",
                "zone_type": "NO_PARKING",
                "polygon": _NO_PARKING_POLYGON,
                "violation_threshold_sec": 15,
            },
        )
        no_park_resp.raise_for_status()
    return camera_ids


def _sse_listener(
    *,
    base_url: str,
    cookies: dict[str, str],
    stop_event: threading.Event,
    domain_latencies: list[tuple[float, float]],
    heartbeat_latencies: list[tuple[float, float]],
    lock: threading.Lock,
) -> None:
    timeout = httpx.Timeout(connect=5.0, read=20.0, write=5.0, pool=5.0)
    event_name = ""
    data_lines: list[str] = []

    with httpx.Client(
        base_url=base_url,
        cookies=cookies,
        timeout=timeout,
        trust_env=False,
    ) as client:
        while not stop_event.is_set():
            try:
                with client.stream("GET", "/api/v1/events/stream?lot_id=default-lot") as resp:
                    if resp.status_code != 200:
                        stop_event.wait(0.5)
                        continue
                    for line in resp.iter_lines():
                        if stop_event.is_set():
                            return
                        if line.startswith("event:"):
                            event_name = line.partition(":")[2].strip()
                            continue
                        if line.startswith("data:"):
                            data_lines.append(line.partition(":")[2].strip())
                            continue
                        if line == "" and (event_name or data_lines):
                            now_mono = time.monotonic()
                            now_epoch = time.time()
                            raw_data = "\n".join(data_lines)
                            latency_sec: float | None = None
                            try:
                                parsed = json.loads(raw_data) if raw_data else {}
                            except json.JSONDecodeError:
                                parsed = {}
                            if isinstance(parsed, dict):
                                event_epoch = _parse_event_timestamp(parsed)
                                if event_epoch is not None:
                                    latency_sec = max(0.0, now_epoch - event_epoch)
                            if latency_sec is not None:
                                target = (
                                    heartbeat_latencies
                                    if event_name == "heartbeat"
                                    else domain_latencies
                                )
                                with lock:
                                    target.append((now_mono, latency_sec))
                            event_name = ""
                            data_lines = []
            except httpx.HTTPError:
                if stop_event.is_set():
                    return
                stop_event.wait(0.5)


def _mjpeg_listener(
    *,
    base_url: str,
    camera_id: str,
    cookies: dict[str, str],
    stop_event: threading.Event,
    frame_counter: list[int],
    lock: threading.Lock,
) -> None:
    timeout = httpx.Timeout(connect=5.0, read=10.0, write=5.0, pool=5.0)
    boundary = b"--frame"
    stream_path = f"/api/v1/cameras/{camera_id}/stream"

    with httpx.Client(
        base_url=base_url,
        cookies=cookies,
        timeout=timeout,
        trust_env=False,
    ) as client:
        while not stop_event.is_set():
            tail = b""
            try:
                with client.stream("GET", stream_path) as resp:
                    if resp.status_code != 200:
                        stop_event.wait(0.5)
                        continue
                    for chunk in resp.iter_bytes(chunk_size=16384):
                        if stop_event.is_set():
                            return
                        if not chunk:
                            continue
                        buf = tail + chunk
                        count = buf.count(boundary)
                        if count:
                            with lock:
                                frame_counter[0] += count
                        tail = buf[-(len(boundary) - 1) :]
            except httpx.HTTPError:
                if stop_event.is_set():
                    return
                stop_event.wait(0.5)


def _shutdown_process(
    proc: subprocess.Popen[bytes] | None,
    base_url: str,
    shutdown_token: str,
) -> None:
    if proc is None:
        return
    if proc.poll() is None:
        try:
            with httpx.Client(base_url=base_url, timeout=3.0, trust_env=False) as client:
                client.post(
                    "/__internal/shutdown",
                    headers={"X-Shutdown-Token": shutdown_token},
                )
        except httpx.HTTPError:
            pass
        try:
            proc.wait(timeout=5.0)
            return
        except subprocess.TimeoutExpired:
            pass
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=3.0)
            return
        except subprocess.TimeoutExpired:
            pass
    if proc.poll() is None:
        proc.kill()
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            pass


def _write_reports(
    out_dir: Path,
    report: dict[str, Any],
    samples: Sequence[dict[str, Any]],
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    report_path = out_dir / "soak_report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    csv_path = out_dir / "soak_samples.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=_SAMPLE_FIELDNAMES)
        writer.writeheader()
        for sample in samples:
            writer.writerow(sample)


def run_soak_benchmark(
    duration_sec: float = 1800.0,
    warmup_sec: float | None = None,
    cameras: int = 2,
    videos: Sequence[Path] = (),
    model_path: Path | None = None,
    sample_interval_sec: float = 5.0,
    out_dir: Path | None = None,
    with_mjpeg: bool = False,
) -> dict[str, Any]:
    """Run the soak and P95 latency benchmark against an isolated backend process."""
    if duration_sec <= 0:
        raise ValueError("duration_sec must be > 0")
    if sample_interval_sec <= 0:
        raise ValueError("sample_interval_sec must be > 0")
    if not (1 <= cameras <= 8):
        raise ValueError("cameras must be between 1 and 8")

    resolved_warmup = min(120.0, duration_sec * 0.2) if warmup_sec is None else max(0.0, warmup_sec)
    resolved_model = Path(model_path).resolve() if model_path is not None else None
    detector_mode = (
        "onnx" if (resolved_model is not None and resolved_model.is_file()) else "null_fallback"
    )
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    resolved_out_dir = (
        Path(out_dir).resolve()
        if out_dir is not None
        else (REPO_ROOT / "data" / "reports" / f"soak-{timestamp}")
    )

    samples: list[dict[str, Any]] = []
    api_latencies_ms: list[tuple[bool, float]] = []
    sse_domain_latencies_sec: list[tuple[float, float]] = []
    sse_heartbeat_latencies_sec: list[tuple[float, float]] = []
    sse_lock = threading.Lock()
    mjpeg_frame_counter = [0]
    mjpeg_lock = threading.Lock()
    stop_event = threading.Event()
    sse_thread: threading.Thread | None = None
    mjpeg_threads: list[threading.Thread] = []
    proc: subprocess.Popen[bytes] | None = None
    log_handle: Any = None
    crash_count = 0
    backend_crashed = False
    prev_worker_status: str | None = None
    prev_worker_pid: int | None = None
    warmup_end_mono: float | None = None

    with tempfile.TemporaryDirectory(prefix="sp-soak-") as tmp_raw:
        tmp_dir = Path(tmp_raw)
        video_paths = _prepare_video_paths(cameras=cameras, videos=videos, tmp_dir=tmp_dir)
        port = _find_free_port()
        base_url = f"http://127.0.0.1:{port}"
        launch_token = secrets.token_urlsafe(24)
        shutdown_token = secrets.token_urlsafe(24)
        db_path = tmp_dir / "parking.db"

        env = os.environ.copy()
        env["APP_HOST"] = "127.0.0.1"
        env["APP_PORT"] = str(port)
        env["APP_LAUNCH_TOKEN"] = launch_token
        env["APP_SHUTDOWN_TOKEN"] = shutdown_token
        env["APP_DB_PATH"] = str(db_path)
        env["APP_WORKER_SPAWN_ENABLED"] = "true"
        if resolved_model is not None:
            env["APP_MODEL_PATH"] = str(resolved_model)

        uvicorn_log = tmp_dir / "uvicorn.log"
        cmd = [
            sys.executable,
            "-m",
            "uvicorn",
            "apps.backend.main:create_app",
            "--factory",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ]

        try:
            log_handle = uvicorn_log.open("wb")
            proc = subprocess.Popen(
                cmd,
                cwd=str(REPO_ROOT),
                env=env,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
            )
            _wait_for_ready(base_url, proc)

            with httpx.Client(base_url=base_url, timeout=10.0, trust_env=False) as client:
                launch_resp = client.get(f"/__launch?t={launch_token}", follow_redirects=False)
                if launch_resp.status_code not in (200, 302):
                    raise RuntimeError(
                        f"Desktop launch token exchange failed with status "
                        f"{launch_resp.status_code}"
                    )
                cookies = {k: v for k, v in client.cookies.items()}
                origin_headers = {"Origin": base_url}
                camera_ids = _seed_cameras_and_zones(client, origin_headers, video_paths)

                sse_thread = threading.Thread(
                    target=_sse_listener,
                    kwargs={
                        "base_url": base_url,
                        "cookies": cookies,
                        "stop_event": stop_event,
                        "domain_latencies": sse_domain_latencies_sec,
                        "heartbeat_latencies": sse_heartbeat_latencies_sec,
                        "lock": sse_lock,
                    },
                    name="soak-sse-listener",
                    daemon=True,
                )
                sse_thread.start()

                if with_mjpeg:
                    for cam_id in camera_ids:
                        thread = threading.Thread(
                            target=_mjpeg_listener,
                            kwargs={
                                "base_url": base_url,
                                "camera_id": cam_id,
                                "cookies": cookies,
                                "stop_event": stop_event,
                                "frame_counter": mjpeg_frame_counter,
                                "lock": mjpeg_lock,
                            },
                            name=f"soak-mjpeg-{cam_id}",
                            daemon=True,
                        )
                        thread.start()
                        mjpeg_threads.append(thread)

                start_mono = time.monotonic()
                warmup_end_mono = start_mono + resolved_warmup
                deadline_mono = start_mono + duration_sec
                last_exclude_pids: frozenset[int] = frozenset()
                while True:
                    if proc.poll() is not None:
                        if not backend_crashed:
                            crash_count += 1
                            backend_crashed = True
                        break

                    tick_latencies: list[float] = []
                    health_payload: dict[str, Any] = {}
                    for endpoint in _READ_ENDPOINTS:
                        req_start = time.perf_counter()
                        try:
                            resp = client.get(endpoint)
                            resp.raise_for_status()
                            if endpoint == "/api/v1/system/health":
                                health_payload = resp.json()
                        except httpx.HTTPError:
                            if proc.poll() is not None and not backend_crashed:
                                crash_count += 1
                                backend_crashed = True
                        elapsed_ms = (time.perf_counter() - req_start) * 1000.0
                        tick_latencies.append(elapsed_ms)

                    elapsed_sec = time.monotonic() - start_mono
                    in_warmup = elapsed_sec < resolved_warmup
                    for elapsed_ms in tick_latencies:
                        api_latencies_ms.append((in_warmup, elapsed_ms))
                    worker_status = str(health_payload.get("worker_status", "UNKNOWN"))
                    worker_pid = health_payload.get("worker_pid")
                    worker_rss_mb = health_payload.get("worker_rss_mb")
                    exclude_pids = (
                        frozenset({int(worker_pid)})
                        if isinstance(worker_pid, int) and not isinstance(worker_pid, bool)
                        else frozenset()
                    )
                    last_exclude_pids = exclude_pids
                    if proc.poll() is None:
                        backend_rss_mb = sample_backend_rss_mb(
                            proc.pid,
                            exclude_pids=exclude_pids,
                        )
                    else:
                        backend_rss_mb = None
                    wal_size_mb = _get_wal_size_mb(db_path)
                    execution_provider = str(health_payload.get("execution_provider", "NONE"))
                    cam_items = health_payload.get("cameras") or []
                    avg_fps = (
                        sum(float(item.get("fps", 0.0)) for item in cam_items) / len(cam_items)
                        if cam_items
                        else 0.0
                    )

                    if worker_status == "DEGRADED" and prev_worker_status != "DEGRADED":
                        crash_count += 1
                    if (
                        prev_worker_pid is not None
                        and worker_pid is not None
                        and int(worker_pid) != prev_worker_pid
                    ):
                        crash_count += 1
                    prev_worker_status = worker_status
                    if worker_pid is not None:
                        prev_worker_pid = int(worker_pid)

                    mean_tick_ms = (
                        sum(tick_latencies) / len(tick_latencies) if tick_latencies else 0.0
                    )
                    samples.append(
                        {
                            "elapsed_sec": round(elapsed_sec, 3),
                            "in_warmup": in_warmup,
                            "worker_status": worker_status,
                            "worker_pid": worker_pid,
                            "worker_rss_mb": (
                                round(float(worker_rss_mb), 3)
                                if worker_rss_mb is not None
                                else None
                            ),
                            "backend_rss_mb": (
                                round(float(backend_rss_mb), 3)
                                if backend_rss_mb is not None
                                else None
                            ),
                            "wal_size_mb": wal_size_mb,
                            "execution_provider": execution_provider,
                            "avg_fps": round(avg_fps, 3),
                            "api_latency_ms": round(mean_tick_ms, 3),
                        }
                    )

                    remaining = deadline_mono - time.monotonic()
                    if remaining <= 0.0 or backend_crashed:
                        break
                    time.sleep(min(sample_interval_sec, remaining))

                if proc.poll() is None and not any(
                    sample["backend_rss_mb"] is not None for sample in samples
                ):
                    final_rss = sample_backend_rss_mb(proc.pid, exclude_pids=last_exclude_pids)
                    if final_rss is not None:
                        rounded_rss = round(float(final_rss), 3)
                        if samples:
                            samples[-1]["backend_rss_mb"] = rounded_rss
                        else:
                            samples.append(
                                {
                                    "elapsed_sec": round(time.monotonic() - start_mono, 3),
                                    "in_warmup": False,
                                    "worker_status": prev_worker_status or "UNKNOWN",
                                    "worker_pid": prev_worker_pid,
                                    "worker_rss_mb": None,
                                    "backend_rss_mb": rounded_rss,
                                    "wal_size_mb": _get_wal_size_mb(db_path),
                                    "execution_provider": "NONE",
                                    "avg_fps": 0.0,
                                    "api_latency_ms": 0.0,
                                }
                            )
        finally:
            stop_event.set()
            _shutdown_process(proc, base_url, shutdown_token)
            if sse_thread is not None and sse_thread.is_alive():
                sse_thread.join(timeout=3.0)
            for thread in mjpeg_threads:
                if thread.is_alive():
                    thread.join(timeout=3.0)
            if log_handle is not None:
                log_handle.close()

    with sse_lock:
        recorded_domain_sse = list(sse_domain_latencies_sec)
        recorded_heartbeat_sse = list(sse_heartbeat_latencies_sec)
    with mjpeg_lock:
        mjpeg_frames_received = mjpeg_frame_counter[0]

    all_rss = [
        float(sample["worker_rss_mb"])
        for sample in samples
        if sample["worker_rss_mb"] is not None
    ]
    post_warmup_rss = [
        float(sample["worker_rss_mb"])
        for sample in samples
        if not sample["in_warmup"] and sample["worker_rss_mb"] is not None
    ]
    baseline_rss_mb = (
        post_warmup_rss[0] if post_warmup_rss else (all_rss[0] if all_rss else None)
    )
    final_rss_mb = all_rss[-1] if all_rss else None
    max_rss_mb = max(all_rss) if all_rss else None
    ram_growth_pct: float | None = (
        ((final_rss_mb - baseline_rss_mb) / baseline_rss_mb) * 100.0
        if (baseline_rss_mb is not None and final_rss_mb is not None and baseline_rss_mb > 0.0)
        else None
    )

    all_backend_rss = [
        float(sample["backend_rss_mb"])
        for sample in samples
        if sample["backend_rss_mb"] is not None
    ]
    post_warmup_backend_rss = [
        float(sample["backend_rss_mb"])
        for sample in samples
        if not sample["in_warmup"] and sample["backend_rss_mb"] is not None
    ]
    backend_baseline_rss_mb = (
        post_warmup_backend_rss[0]
        if post_warmup_backend_rss
        else (all_backend_rss[0] if all_backend_rss else None)
    )
    backend_final_rss_mb = all_backend_rss[-1] if all_backend_rss else None
    backend_max_rss_mb = max(all_backend_rss) if all_backend_rss else None
    backend_ram_growth_pct: float | None = (
        ((backend_final_rss_mb - backend_baseline_rss_mb) / backend_baseline_rss_mb) * 100.0
        if (
            backend_baseline_rss_mb is not None
            and backend_final_rss_mb is not None
            and backend_baseline_rss_mb > 0.0
        )
        else None
    )
    wal_sizes = [float(sample["wal_size_mb"]) for sample in samples]
    max_wal_size_mb = max(wal_sizes) if wal_sizes else 0.0

    post_warmup_fps = [float(sample["avg_fps"]) for sample in samples if not sample["in_warmup"]]
    all_fps = [float(sample["avg_fps"]) for sample in samples]
    fps_source = post_warmup_fps if post_warmup_fps else all_fps
    avg_fps_per_camera = sum(fps_source) / len(fps_source) if fps_source else 0.0

    post_warmup_api = [ms for in_w, ms in api_latencies_ms if not in_w]
    all_api = [ms for _, ms in api_latencies_ms]
    api_source = post_warmup_api if post_warmup_api else all_api
    api_p95_ms = compute_percentile(api_source, 95.0)

    post_domain_sse = (
        [lat for ts, lat in recorded_domain_sse if ts >= warmup_end_mono]
        if warmup_end_mono is not None
        else []
    )
    all_domain_sse = [lat for _, lat in recorded_domain_sse]
    post_heartbeat_sse = (
        [lat for ts, lat in recorded_heartbeat_sse if ts >= warmup_end_mono]
        if warmup_end_mono is not None
        else []
    )
    all_heartbeat_sse = [lat for _, lat in recorded_heartbeat_sse]

    if post_domain_sse:
        selected_sse = post_domain_sse
        sse_source = "domain_events"
    elif all_domain_sse:
        selected_sse = all_domain_sse
        sse_source = "domain_events"
    elif post_heartbeat_sse:
        selected_sse = post_heartbeat_sse
        sse_source = "heartbeat_fallback"
    elif all_heartbeat_sse:
        selected_sse = all_heartbeat_sse
        sse_source = "heartbeat_fallback"
    else:
        selected_sse = []
        sse_source = "none"

    sse_p95_sec = compute_percentile(selected_sse, 95.0) if selected_sse else None

    metrics: dict[str, Any] = {
        "duration_sec": duration_sec,
        "warmup_sec": resolved_warmup,
        "sample_interval_sec": sample_interval_sec,
        "sample_count": len(samples),
        "cameras": cameras,
        "detector_mode": detector_mode,
        "baseline_rss_mb": round(baseline_rss_mb, 3) if baseline_rss_mb is not None else None,
        "final_rss_mb": round(final_rss_mb, 3) if final_rss_mb is not None else None,
        "max_rss_mb": round(max_rss_mb, 3) if max_rss_mb is not None else None,
        "ram_growth_pct": round(ram_growth_pct, 3) if ram_growth_pct is not None else None,
        "backend_baseline_rss_mb": (
            round(backend_baseline_rss_mb, 3) if backend_baseline_rss_mb is not None else None
        ),
        "backend_final_rss_mb": (
            round(backend_final_rss_mb, 3) if backend_final_rss_mb is not None else None
        ),
        "backend_max_rss_mb": (
            round(backend_max_rss_mb, 3) if backend_max_rss_mb is not None else None
        ),
        "backend_ram_growth_pct": (
            round(backend_ram_growth_pct, 3) if backend_ram_growth_pct is not None else None
        ),
        "max_wal_size_mb": round(max_wal_size_mb, 3),
        "mjpeg_enabled": with_mjpeg,
        "mjpeg_frames_received": mjpeg_frames_received,
        "api_p95_ms": round(api_p95_ms, 3),
        "sse_p95_sec": round(sse_p95_sec, 3) if sse_p95_sec is not None else None,
        "sse_source": sse_source,
        "sse_event_count": len(selected_sse),
        "avg_fps_per_camera": round(avg_fps_per_camera, 3),
        "crash_count": crash_count,
    }
    thresholds = evaluate_soak_thresholds(metrics)
    report: dict[str, Any] = {
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "out_dir": str(resolved_out_dir),
        "metrics": metrics,
        "thresholds": thresholds,
    }
    _write_reports(resolved_out_dir, report, samples)
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run Smart Parking soak test and P95 latency benchmark.",
    )
    parser.add_argument("--duration-sec", type=float, default=1800.0)
    parser.add_argument("--warmup-sec", type=float, default=None)
    parser.add_argument("--cameras", type=int, default=2, choices=range(1, 9))
    parser.add_argument("--video", action="append", default=[])
    parser.add_argument("--model", type=str, default=None)
    parser.add_argument("--sample-interval-sec", type=float, default=5.0)
    parser.add_argument("--out-dir", type=str, default=None)
    parser.add_argument("--with-mjpeg", action="store_true")
    args = parser.parse_args(argv)

    report = run_soak_benchmark(
        duration_sec=args.duration_sec,
        warmup_sec=args.warmup_sec,
        cameras=args.cameras,
        videos=[Path(v) for v in args.video],
        model_path=Path(args.model) if args.model else None,
        sample_interval_sec=args.sample_interval_sec,
        out_dir=Path(args.out_dir) if args.out_dir else None,
        with_mjpeg=args.with_mjpeg,
    )
    print(json.dumps(report, indent=2))
    return 0 if report["thresholds"]["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
