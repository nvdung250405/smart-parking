"""OS and Win32 process liveness and RSS memory inspection utilities."""

from __future__ import annotations

import ctypes
import os
import sys
import threading
from pathlib import Path
from typing import Any

__all__ = ["get_process_rss_mb", "is_process_alive"]

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259
_WIN32_DLL_LOCK = threading.Lock()
_WIN32_KERNEL32: Any = None
_WIN32_PSAPI: Any = None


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
            dll.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            dll.OpenProcess.restype = wintypes.HANDLE
            dll.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            dll.GetExitCodeProcess.restype = wintypes.BOOL
            dll.CloseHandle.argtypes = [wintypes.HANDLE]
            dll.CloseHandle.restype = wintypes.BOOL
            dll.GetCurrentProcess.argtypes = []
            dll.GetCurrentProcess.restype = wintypes.HANDLE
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


def is_process_alive(pid: int) -> bool:
    """Return True iff the given OS process ID is currently running."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    if sys.platform == "win32":
        from ctypes import wintypes

        kernel32 = _get_win32_kernel32()
        handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            exit_code = wintypes.DWORD(0)
            ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
            return bool(ok) and int(exit_code.value) == _STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def get_process_rss_mb() -> float:
    """Return resident set size (RSS) of the current worker process in MiB."""
    try:
        if sys.platform == "win32":
            kernel32 = _get_win32_kernel32()
            psapi = _get_win32_psapi()

            counters = _ProcessMemoryCounters()
            counters.cb = ctypes.sizeof(_ProcessMemoryCounters)
            handle = kernel32.GetCurrentProcess()
            if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                return round(counters.WorkingSetSize / (1024 * 1024), 3)
            return 0.0

        status_path = Path("/proc/self/status")
        if status_path.is_file():
            for line in status_path.read_text(encoding="utf-8").splitlines():
                if line.startswith("VmRSS:"):
                    parts = line.split()
                    if len(parts) >= 2:
                        return round(float(parts[1]) / 1024.0, 3)

        import resource

        usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        divisor = (1024.0 * 1024.0) if sys.platform == "darwin" else 1024.0
        return round(float(usage) / divisor, 3)
    except Exception:
        return 0.0
