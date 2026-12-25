"""Runtime configuration loaded from Desktop Shell Seam environment variables."""

from __future__ import annotations

import os
import secrets
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

ENV_APP_HOST = "APP_HOST"
ENV_APP_PORT = "APP_PORT"
ENV_APP_LAUNCH_TOKEN = "APP_LAUNCH_TOKEN"
ENV_APP_SHUTDOWN_TOKEN = "APP_SHUTDOWN_TOKEN"
ENV_APP_DB_PATH = "APP_DB_PATH"
ENV_APP_EXTERNAL_API_KEY = "APP_EXTERNAL_API_KEY"
ENV_APP_WORKER_TOKEN = "APP_WORKER_TOKEN"
ENV_APP_WORKER_SPAWN_ENABLED = "APP_WORKER_SPAWN_ENABLED"
ENV_APP_ALLOWED_HOSTS = "APP_ALLOWED_HOSTS"

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DB_PATH = REPO_ROOT / "data" / "parking.db"
DEFAULT_SCHEMA_PATH = REPO_ROOT / "docs" / "contracts" / "schema.sql"
DEFAULT_FRONTEND_DIST_DIR = REPO_ROOT / "apps" / "frontend" / "dist"

_LOOPBACK_HOST_BASES = ("127.0.0.1", "localhost", "[::1]")
# Wildcard-host detection set used to reject/normalize wildcard bind hosts (not a socket bind).
_WILDCARD_BIND_HOSTS = frozenset({"*", "0.0.0.0", "::", "[::]"})  # nosec B104


def _has_explicit_port(host: str) -> bool:
    if host.startswith("["):
        return "]:" in host
    return ":" in host


def _format_host_for_header(host: str) -> str:
    normalized = host.strip().lower()
    if ":" in normalized and not normalized.startswith("["):
        return f"[{normalized}]"
    return normalized


@dataclass(frozen=True)
class AppSettings:
    """Immutable application settings for the local backend process."""

    host: str = "127.0.0.1"
    port: int = 8000
    launch_token: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    shutdown_token: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    db_path: Path = DEFAULT_DB_PATH
    schema_path: Path = DEFAULT_SCHEMA_PATH
    frontend_dist_dir: Path = DEFAULT_FRONTEND_DIST_DIR
    external_api_key: str | None = None
    worker_token: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    worker_spawn_enabled: bool = False
    extra_allowed_hosts: frozenset[str] = field(default_factory=frozenset)

    @property
    def log_dir(self) -> Path:
        return self.db_path.parent / "logs"

    @property
    def snapshot_dir(self) -> Path:
        return self.db_path.parent / "snapshots"

    @property
    def allowed_hosts(self) -> frozenset[str]:
        hosts: set[str] = set()
        for base in _LOOPBACK_HOST_BASES:
            hosts.add(base)
            hosts.add(f"{base}:{self.port}")

        formatted_host = _format_host_for_header(self.host)
        if formatted_host and formatted_host not in _WILDCARD_BIND_HOSTS:
            hosts.add(formatted_host)
            if not _has_explicit_port(formatted_host):
                hosts.add(f"{formatted_host}:{self.port}")

        for extra in self.extra_allowed_hosts:
            candidate = extra.strip().lower()
            if not candidate or "*" in candidate:
                continue
            hosts.add(candidate)
            if not _has_explicit_port(candidate):
                hosts.add(f"{candidate}:{self.port}")

        return frozenset(hosts)

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        extra_allowed_hosts: Iterable[str] = (),
    ) -> AppSettings:
        source = os.environ if env is None else env
        raw_host = source.get(ENV_APP_HOST, "").strip()
        host = raw_host or "127.0.0.1"

        raw_port = source.get(ENV_APP_PORT, "").strip()
        if raw_port:
            port = int(raw_port)
            if not (1 <= port <= 65535):
                raise ValueError(f"{ENV_APP_PORT} must be between 1 and 65535, got {port}")
        else:
            port = 8000

        raw_launch = source.get(ENV_APP_LAUNCH_TOKEN, "").strip()
        launch_token = raw_launch or secrets.token_urlsafe(32)

        raw_shutdown = source.get(ENV_APP_SHUTDOWN_TOKEN, "").strip()
        shutdown_token = raw_shutdown or secrets.token_urlsafe(32)

        raw_db_path = source.get(ENV_APP_DB_PATH, "").strip()
        db_path = Path(raw_db_path).expanduser() if raw_db_path else DEFAULT_DB_PATH

        raw_external_key = source.get(ENV_APP_EXTERNAL_API_KEY, "").strip()
        external_api_key = raw_external_key or None

        raw_worker_token = source.get(ENV_APP_WORKER_TOKEN, "").strip()
        worker_token = raw_worker_token or secrets.token_urlsafe(32)

        raw_spawn = source.get(ENV_APP_WORKER_SPAWN_ENABLED, "").strip().lower()
        if raw_spawn in ("0", "false", "no", "off"):
            worker_spawn_enabled = False
        elif raw_spawn in ("1", "true", "yes", "on"):
            worker_spawn_enabled = True
        else:
            worker_spawn_enabled = True

        raw_allowed = source.get(ENV_APP_ALLOWED_HOSTS, "")
        merged_extra_hosts: set[str] = set()
        for entry in (*raw_allowed.split(","), *extra_allowed_hosts):
            candidate = entry.strip().lower()
            if candidate and "*" not in candidate:
                merged_extra_hosts.add(candidate)

        return cls(
            host=host,
            port=port,
            launch_token=launch_token,
            shutdown_token=shutdown_token,
            db_path=db_path,
            external_api_key=external_api_key,
            worker_token=worker_token,
            worker_spawn_enabled=worker_spawn_enabled,
            extra_allowed_hosts=frozenset(merged_extra_hosts),
        )
