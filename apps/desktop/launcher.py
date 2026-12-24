"""Browser App-Mode Shell launcher stub for the Desktop Shell Seam."""

from __future__ import annotations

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


def main() -> int:
    """Entry point placeholder for the desktop shell launcher."""
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
