"""Rotating file logging and sensitive credential/token masking."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Iterable
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOGGER_NAME = "smart_parking.backend"
_RTSP_CREDENTIAL_PATTERN = re.compile(r"(?i)(rtsps?://[^:/\s]*):([^\s/]+)@")


def mask_sensitive_text(text: str, secrets_to_mask: Iterable[str] = ()) -> str:
    """Mask RTSP/RTSPS passwords and any explicit secret values in text."""
    masked = _RTSP_CREDENTIAL_PATTERN.sub(r"\1:***@", text)
    for secret in secrets_to_mask:
        if secret:
            masked = masked.replace(secret, "***")
    return masked


class _SecretMaskingFormatter(logging.Formatter):
    converter = staticmethod(time.gmtime)

    def __init__(self, fmt: str, datefmt: str, secrets_to_mask: tuple[str, ...]) -> None:
        super().__init__(fmt=fmt, datefmt=datefmt)
        self._secrets_to_mask = tuple(s for s in secrets_to_mask if s)

    def format(self, record: logging.LogRecord) -> str:
        rendered = super().format(record)
        return mask_sensitive_text(rendered, self._secrets_to_mask)


def close_logging_handlers(logger: logging.Logger) -> None:
    """Remove and close all attached handlers to release log file locks."""
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()


def configure_logging(log_dir: Path, secrets_to_mask: Iterable[str] = ()) -> logging.Logger:
    """Configure rotating file logger under log_dir/backend.log."""
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "backend.log"

    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    # Close previous handlers so test runs using tmp_path do not leak open files on Windows.
    close_logging_handlers(logger)

    file_handler = RotatingFileHandler(
        filename=log_file,
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    formatter = _SecretMaskingFormatter(
        fmt="%(asctime)sZ %(levelname)s %(name)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
        secrets_to_mask=tuple(secrets_to_mask),
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    return logger
