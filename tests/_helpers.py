"""Shared path constants and schema helpers for Smart Parking test suites."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
CONTRACTS_DIR = REPO_ROOT / "docs" / "contracts"
OPENAPI_PATH = CONTRACTS_DIR / "openapi.yaml"
CV_SCHEMA_PATH = CONTRACTS_DIR / "cv-pipeline.schema.json"


def load_openapi_spec() -> dict[str, Any]:
    return yaml.safe_load(OPENAPI_PATH.read_text(encoding="utf-8"))


def load_cv_schema() -> dict[str, Any]:
    return json.loads(CV_SCHEMA_PATH.read_text(encoding="utf-8"))
