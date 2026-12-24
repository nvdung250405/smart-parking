"""Smoke tests verifying scaffold integrity and baseline contracts."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_python_runtime_supported() -> None:
    """Verify the active Python interpreter matches pyproject.toml (>=3.11,<3.13)."""
    assert (3, 11) <= sys.version_info[:2] < (3, 13), (
        f"Unsupported Python runtime: {sys.version_info.major}.{sys.version_info.minor}"
    )


def test_scaffold_packages_importable() -> None:
    """Verify all scaffold modules import cleanly without side effects."""
    module_names = (
        "apps.desktop.launcher",
        "apps.backend.main",
        "apps.cv_worker.spatial",
        "apps.cv_worker.state_engine",
        "apps.cv_worker.worker",
    )
    for name in module_names:
        module = importlib.import_module(name)
        assert module is not None


def test_baseline_contracts_exist() -> None:
    """Verify the three contract source-of-truth files exist on disk."""
    contracts_dir = REPO_ROOT / "docs" / "contracts"
    expected_files = (
        "schema.sql",
        "cv-pipeline.schema.json",
        "openapi.yaml",
    )
    for filename in expected_files:
        assert (contracts_dir / filename).is_file(), f"Missing contract: {filename}"
