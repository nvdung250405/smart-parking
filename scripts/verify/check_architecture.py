from __future__ import annotations

import argparse
import ast
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import (  # noqa: E402
    APPS_DIR,
    CheckResult,
    configure_stdio,
    print_result,
    print_section,
    summarize_and_exit,
)

# Dependency rules from docs/architecture.md Section 3.3
RULE_PURE_CV_FORBIDDEN = frozenset(
    {
        "cv2",
        "onnxruntime",
        "fastapi",
        "uvicorn",
        "sqlite3",
        "aiosqlite",
        "sqlalchemy",
        "httpx",
        "requests",
        "urllib",
        "desktop",
        "training",
        "backend",
    }
)

RULE_CV_WORKER_FORBIDDEN = frozenset(
    {"sqlite3", "aiosqlite", "sqlalchemy", "desktop", "training", "backend"}
)

RULE_BACKEND_FORBIDDEN = frozenset(
    {"desktop", "training", "cv2", "onnxruntime", "torch", "ultralytics"}
)

RULE_DESKTOP_FORBIDDEN = frozenset(
    {"sqlite3", "aiosqlite", "sqlalchemy", "cv2", "onnxruntime", "fastapi", "training"}
)


def _collect_dotted_targets(dotted: str) -> list[str]:
    parts = dotted.split(".")
    targets = [parts[0]]
    if parts[0] == "apps" and len(parts) >= 2 and parts[1]:
        targets.append(parts[1])
    return targets


def extract_root_imports(source: str, filename: str = "<string>") -> list[tuple[int, str]]:
    tree = ast.parse(source, filename=filename)
    imports: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                for target in _collect_dotted_targets(alias.name):
                    imports.append((node.lineno, target))
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                for target in _collect_dotted_targets(node.module):
                    imports.append((node.lineno, target))
            elif node.level >= 2 and node.module:
                imports.append((node.lineno, node.module.split(".", 1)[0]))
    return imports


def check_source_against_rules(rel_path: str, source: str) -> list[str]:
    posix = rel_path.replace("\\", "/")
    parts = Path(posix).parts
    violations: list[str] = []
    imports = extract_root_imports(source, filename=posix)

    def enforce(rule_name: str, forbidden: frozenset[str]) -> None:
        for lineno, root in imports:
            if root in forbidden:
                violations.append(f"{posix}:{lineno} violates {rule_name} (forbidden import '{root}')")

    if len(parts) >= 2 and parts[0] == "apps":
        area = parts[1]
        filename = parts[-1]
        if area == "cv_worker":
            if filename in {"spatial.py", "state_engine.py"}:
                enforce("Rule 1 (Pure AI Sandwich Core)", RULE_PURE_CV_FORBIDDEN)
            else:
                enforce("Rule 2 (Single-Writer & Worker Isolation)", RULE_CV_WORKER_FORBIDDEN)
        elif area == "backend":
            enforce("Rule 3 (Backend Isolation)", RULE_BACKEND_FORBIDDEN)
        elif area == "desktop":
            enforce("Rule 4 (Thin Desktop Shell)", RULE_DESKTOP_FORBIDDEN)

    return violations


def run_self_test() -> CheckResult:
    bad_samples = [
        ("apps/cv_worker/spatial.py", "import cv2\n", "cv2"),
        ("apps/cv_worker/state_engine.py", "from fastapi import FastAPI\n", "fastapi"),
        ("apps/cv_worker/reporter.py", "from sqlite3 import connect\n", "sqlite3"),
        ("apps/backend/main.py", "import training\n", "training"),
        ("apps/desktop/launcher.py", "import onnxruntime as ort\n", "onnxruntime"),
        ("apps/cv_worker/reporter.py", "from apps.backend.core import db\n", "backend"),
        ("apps/backend/main.py", "import apps.desktop.launcher\n", "desktop"),
        ("apps/cv_worker/reporter.py", "from ..backend import db\n", "backend"),
    ]
    good_samples = [
        ("apps/cv_worker/spatial.py", "import math\nfrom dataclasses import dataclass\n"),
        ("apps/cv_worker/state_engine.py", "from .spatial import compute_occupancy\n"),
        ("apps/cv_worker/reporter.py", "import json\nimport httpx\n"),
        ("apps/backend/main.py", "import sqlite3\nimport fastapi\n"),
        ("apps/desktop/launcher.py", "import subprocess\nimport urllib.request\n"),
    ]

    try:
        for rel, src, expected_mod in bad_samples:
            found = check_source_against_rules(rel, src)
            assert any(expected_mod in msg for msg in found), (
                f"Expected violation for '{expected_mod}' in {rel}, got {found}"
            )
        for rel, src in good_samples:
            found = check_source_against_rules(rel, src)
            assert not found, f"Unexpected violation in clean sample {rel}: {found}"
        return CheckResult(
            "architecture.ast_self_test",
            "PASS",
            f"Detected all {len(bad_samples)} forbidden imports & accepted all {len(good_samples)} clean samples",
        )
    except Exception as exc:
        return CheckResult("architecture.ast_self_test", "FAIL", str(exc))


def check_apps_directory() -> CheckResult:
    if not APPS_DIR.exists():
        return CheckResult(
            "architecture.apps_scan",
            "SKIP",
            "apps/ directory does not exist yet (pre-implementation baseline)",
        )
    py_files = sorted(APPS_DIR.rglob("*.py"))
    if not py_files:
        return CheckResult(
            "architecture.apps_scan",
            "SKIP",
            "apps/ exists but contains no Python files yet",
        )

    violations: list[str] = []
    for path in py_files:
        rel = path.relative_to(APPS_DIR.parent).as_posix()
        try:
            source = path.read_text(encoding="utf-8")
            violations.extend(check_source_against_rules(rel, source))
        except SyntaxError as exc:
            violations.append(f"{rel}:{exc.lineno} SyntaxError: {exc.msg}")

    if violations:
        return CheckResult(
            "architecture.apps_scan",
            "FAIL",
            f"{len(violations)} violations: " + "; ".join(violations[:10]),
        )
    return CheckResult(
        "architecture.apps_scan",
        "PASS",
        f"Scanned {len(py_files)} Python files in apps/; 0 import rule violations",
    )


def main(argv: list[str] | None = None) -> int:
    configure_stdio()
    parser = argparse.ArgumentParser(description="Static AST dependency rule checker")
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Run built-in in-memory AST self-tests (enabled by default)",
    )
    parser.parse_args(argv)

    start = time.monotonic()
    print_section("Architecture Dependency Verification (AST)")
    results = [run_self_test(), check_apps_directory()]
    for res in results:
        print_result(res)
    return summarize_and_exit(results, time.monotonic() - start)


if __name__ == "__main__":
    raise SystemExit(main())
