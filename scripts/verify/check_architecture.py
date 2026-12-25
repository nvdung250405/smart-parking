from __future__ import annotations

import argparse
import ast
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import (  # noqa: E402
    APPS_DIR,
    REPO_ROOT,
    TRAINING_DIR,
    CheckResult,
    configure_stdio,
    print_result,
    print_section,
    summarize_and_exit,
)

IGNORED_DIR_NAMES = frozenset(
    {
        "node_modules",
        "dist",
        ".venv",
        "__pycache__",
        ".git",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
    }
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
    {"desktop", "training", "cv_worker", "cv2", "onnxruntime", "torch", "ultralytics"}
)

RULE_DESKTOP_FORBIDDEN = frozenset(
    {
        "sqlite3",
        "aiosqlite",
        "sqlalchemy",
        "cv2",
        "onnxruntime",
        "fastapi",
        "training",
        "backend",
        "cv_worker",
    }
)

RULE_TRAINING_FORBIDDEN = frozenset(
    {"backend", "desktop", "fastapi", "uvicorn", "sqlite3", "aiosqlite", "sqlalchemy", "scripts"}
)

RULE_MODULE_TEST_FORBIDDEN: dict[str, frozenset[str]] = {
    "cv_worker": frozenset({"backend", "desktop", "training"}),
    "backend": frozenset({"cv_worker", "desktop", "training"}),
    "desktop": frozenset({"backend", "cv_worker", "training"}),
    "training": frozenset({"apps", "backend", "cv_worker", "desktop", "scripts"}),
}

ALLOWED_BACKEND_CROSS_DOMAIN: frozenset[tuple[str, str]] = frozenset(
    {
        ("system", "violations"),
        ("worker_bridge", "violations"),
    }
)


def is_ignored_path(path: Path) -> bool:
    """Return True if any path segment belongs to an ignored tooling/vendor directory."""
    return any(part in IGNORED_DIR_NAMES for part in path.parts)


def _collect_dotted_targets(dotted: str) -> list[str]:
    parts = dotted.split(".")
    targets = [parts[0]]
    if parts[0] == "apps" and len(parts) >= 2 and parts[1]:
        targets.append(parts[1])
    return targets


def _extract_backend_domain_imports(
    source: str,
    rel_posix: str,
) -> list[tuple[int, str]]:
    """Extract target backend domain names imported by a file in apps/backend/domains/<domain>/."""
    parts = Path(rel_posix).parts
    pkg_parts = list(parts[:-1])
    tree = ast.parse(source, filename=rel_posix)
    domain_targets: list[tuple[int, str]] = []

    def _record_resolved(lineno: int, full_module: str) -> None:
        segs = full_module.split(".")
        if len(segs) >= 4 and segs[0] == "apps" and segs[1] == "backend" and segs[2] == "domains":
            domain_targets.append((lineno, segs[3]))

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                _record_resolved(node.lineno, alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                _record_resolved(node.lineno, node.module)
            elif node.level > 0:
                base_len = len(pkg_parts) - node.level + 1
                if base_len < 0:
                    continue
                base = pkg_parts[:base_len]
                if node.module:
                    _record_resolved(node.lineno, ".".join(base + node.module.split(".")))
                else:
                    for alias in node.names:
                        _record_resolved(node.lineno, ".".join(base + [alias.name]))
    return domain_targets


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
            elif node.level >= 2:
                if node.module:
                    imports.append((node.lineno, node.module.split(".", 1)[0]))
                else:
                    for alias in node.names:
                        imports.append((node.lineno, alias.name.split(".", 1)[0]))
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
        if len(parts) >= 3 and parts[2] == "tests":
            forbidden_for_tests = RULE_MODULE_TEST_FORBIDDEN.get(area)
            if forbidden_for_tests is not None:
                enforce(f"Rule 5 (Module Test Isolation: apps/{area}/tests)", forbidden_for_tests)
            return violations

        if area == "cv_worker":
            if filename in {"spatial.py", "state_engine.py"}:
                enforce("Rule 1 (Pure AI Sandwich Core)", RULE_PURE_CV_FORBIDDEN)
            else:
                enforce("Rule 2 (Single-Writer & Worker Isolation)", RULE_CV_WORKER_FORBIDDEN)
        elif area == "backend":
            enforce("Rule 3 (Backend Isolation)", RULE_BACKEND_FORBIDDEN)
            if len(parts) >= 4 and parts[2] == "domains":
                src_domain = parts[3]
                for lineno, dst_domain in _extract_backend_domain_imports(source, posix):
                    if (
                        dst_domain != src_domain
                        and (src_domain, dst_domain) not in ALLOWED_BACKEND_CROSS_DOMAIN
                    ):
                        violations.append(
                            f"{posix}:{lineno} violates Rule 6 (Backend Domain Boundary: "
                            f"forbidden cross-domain import '{src_domain}' -> '{dst_domain}')"
                        )
        elif area == "desktop":
            enforce("Rule 4 (Thin Desktop Shell)", RULE_DESKTOP_FORBIDDEN)
    elif len(parts) >= 2 and parts[0] == "training":
        if parts[1] == "tests":
            enforce("Rule 5 (Module Test Isolation: training/tests)", RULE_MODULE_TEST_FORBIDDEN["training"])
        else:
            enforce("Rule 7 (Training Isolation)", RULE_TRAINING_FORBIDDEN)

    return violations


def _iter_python_files(root_dir: Path) -> list[Path]:
    return sorted(p for p in root_dir.rglob("*.py") if not is_ignored_path(p.relative_to(REPO_ROOT)))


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
        ("apps/cv_worker/reporter.py", "from .. import backend\n", "backend"),
        ("apps/cv_worker/tests/unit/test_bad.py", "from apps.backend.main import create_app\n", "backend"),
        ("apps/backend/tests/contract/test_bad.py", "from apps.cv_worker import spatial\n", "cv_worker"),
        ("apps/desktop/tests/unit/test_bad.py", "from apps.backend.core import config\n", "backend"),
        ("apps/backend/domains/cameras/router.py", "from ..zones import repository\n", "zones"),
        ("apps/backend/domains/zones/service.py", "from apps.backend.domains.cameras import schemas\n", "cameras"),
        ("training/tests/unit/test_bad.py", "from scripts.benchmark import soak_test\n", "scripts"),
        ("training/eval_nfr.py", "from apps.backend.core import db\n", "backend"),
        ("apps/backend/main.py", "from apps.cv_worker import spatial\n", "cv_worker"),
        ("apps/desktop/launcher.py", "from apps.backend.core import config\n", "backend"),
        ("apps/desktop/launcher.py", "import apps.cv_worker.worker\n", "cv_worker"),
    ]
    good_samples = [
        ("apps/cv_worker/spatial.py", "import math\nfrom dataclasses import dataclass\n"),
        ("apps/cv_worker/state_engine.py", "from .spatial import compute_occupancy\n"),
        ("apps/cv_worker/reporter.py", "import json\nimport httpx\n"),
        ("apps/backend/main.py", "import sqlite3\nimport fastapi\n"),
        ("apps/desktop/launcher.py", "import subprocess\nimport urllib.request\n"),
        ("apps/cv_worker/tests/unit/test_ok.py", "from apps.cv_worker import spatial\nfrom tests._helpers import REPO_ROOT\n"),
        ("apps/backend/tests/contract/test_ok.py", "import sqlite3\nfrom apps.backend.main import create_app\n"),
        ("apps/backend/domains/system/schemas.py", "from ..violations.schemas import ViolationResponse\n"),
        ("apps/backend/domains/worker_bridge/service.py", "from ..violations import repository\n"),
        ("training/eval_nfr.py", "from apps.cv_worker.spatial import compute_occupancy\n"),
        ("training/tests/unit/test_ok.py", "from training.eval_nfr import evaluate_manifest\n"),
    ]
    ignored_sample = Path("apps/frontend/node_modules/flatted/python/flatted.py")
    non_ignored_sample = Path("apps/backend/main.py")

    try:
        for rel, src, expected_mod in bad_samples:
            found = check_source_against_rules(rel, src)
            assert any(expected_mod in msg for msg in found), (
                f"Expected violation for '{expected_mod}' in {rel}, got {found}"
            )
        for rel, src in good_samples:
            found = check_source_against_rules(rel, src)
            assert not found, f"Unexpected violation in clean sample {rel}: {found}"
        assert is_ignored_path(ignored_sample) is True, (
            f"Expected {ignored_sample} to be ignored by check_apps_directory()"
        )
        assert is_ignored_path(non_ignored_sample) is False, (
            f"Expected {non_ignored_sample} NOT to be ignored"
        )
        return CheckResult(
            "architecture.ast_self_test",
            "PASS",
            f"Detected all {len(bad_samples)} forbidden imports, accepted all {len(good_samples)} clean samples & verified ignored dirs",
        )
    except Exception as exc:
        return CheckResult("architecture.ast_self_test", "FAIL", str(exc))


def _scan_directory(check_name: str, root_dir: Path, label: str) -> CheckResult:
    if not root_dir.exists():
        return CheckResult(
            check_name,
            "SKIP",
            f"{label}/ directory does not exist yet (pre-implementation baseline)",
        )
    py_files = _iter_python_files(root_dir)
    if not py_files:
        return CheckResult(
            check_name,
            "SKIP",
            f"{label}/ exists but contains no Python files yet",
        )

    violations: list[str] = []
    for path in py_files:
        rel = path.relative_to(REPO_ROOT).as_posix()
        try:
            source = path.read_text(encoding="utf-8")
            violations.extend(check_source_against_rules(rel, source))
        except SyntaxError as exc:
            violations.append(f"{rel}:{exc.lineno} SyntaxError: {exc.msg}")

    if violations:
        return CheckResult(
            check_name,
            "FAIL",
            f"{len(violations)} violations: " + "; ".join(violations[:10]),
        )
    return CheckResult(
        check_name,
        "PASS",
        f"Scanned {len(py_files)} Python files in {label}/; 0 import rule violations",
    )


def check_apps_directory() -> CheckResult:
    return _scan_directory("architecture.apps_scan", APPS_DIR, "apps")


def check_training_directory() -> CheckResult:
    return _scan_directory("architecture.training_scan", TRAINING_DIR, "training")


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
    results = [run_self_test(), check_apps_directory(), check_training_directory()]
    for res in results:
        print_result(res)
    return summarize_and_exit(results, time.monotonic() - start)


if __name__ == "__main__":
    raise SystemExit(main())
