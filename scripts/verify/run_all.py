from __future__ import annotations

import argparse
import importlib.util
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import (  # noqa: E402
    APPS_DIR,
    FRONTEND_DIR,
    REPO_ROOT,
    SCRIPTS_DIR,
    TESTS_DIR,
    TRAINING_DIR,
    CheckResult,
    configure_stdio,
    print_result,
    print_section,
    summarize_and_exit,
)

VERIFY_DIR = Path(__file__).resolve().parent
_PYTEST_SKIPPED_RE = re.compile(r"\b(\d+)\s+skipped\b")


def _run_subprocess_step(
    name: str,
    cmd: list[str],
    *,
    cwd: Path = REPO_ROOT,
    forbid_skipped: bool = False,
) -> CheckResult:
    step_start = time.monotonic()
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    elapsed = time.monotonic() - step_start
    if proc.stdout:
        print(proc.stdout.rstrip())
    if proc.stderr:
        print(proc.stderr.rstrip(), file=sys.stderr)
    if proc.returncode != 0:
        return CheckResult(name, "FAIL", f"exit {proc.returncode} ({elapsed:.2f}s)")
    if forbid_skipped:
        combined = f"{proc.stdout}\n{proc.stderr}"
        match = _PYTEST_SKIPPED_RE.search(combined)
        if match and int(match.group(1)) > 0:
            return CheckResult(
                name,
                "FAIL",
                f"pytest reported {match.group(1)} skipped test(s) (forbidden by policy)",
            )
    return CheckResult(name, "PASS", f"exit 0 ({elapsed:.2f}s)")


def _resolve_tool_command(tool: str) -> list[str] | None:
    exe_dir = Path(sys.executable).resolve().parent
    for candidate_name in (f"{tool}.exe", tool):
        candidate = exe_dir / candidate_name
        if candidate.is_file():
            return [str(candidate)]

    if importlib.util.find_spec(tool) is not None:
        return [sys.executable, "-m", tool]

    found = shutil.which(tool)
    if found:
        return [found]

    return None


def _run_optional_tool(
    name: str,
    tool: str,
    target_dirs: list[Path],
    args: list[str],
    strict: bool,
    *,
    forbid_skipped: bool = False,
    pass_targets: bool = True,
) -> CheckResult:
    existing = [d for d in target_dirs if d.exists()]
    if not existing:
        names = ", ".join(d.name + "/" for d in target_dirs)
        return CheckResult(name, "SKIP", f"No target directory yet ({names})")

    base_cmd = _resolve_tool_command(tool)
    if not base_cmd:
        status = "FAIL" if strict else "SKIP"
        return CheckResult(name, status, f"'{tool}' not found in interpreter env or PATH")

    cmd = [*base_cmd, *args, *(str(d) for d in existing)] if pass_targets else [*base_cmd, *args]
    return _run_subprocess_step(name, cmd, forbid_skipped=forbid_skipped)


def _run_frontend_checks(strict: bool) -> list[CheckResult]:
    if not (FRONTEND_DIR / "package.json").is_file():
        return [CheckResult("frontend", "SKIP", "apps/frontend/package.json not found")]

    npm_bin = shutil.which("npm.cmd") if sys.platform == "win32" else shutil.which("npm")
    if not npm_bin:
        npm_bin = shutil.which("npm")
    if not npm_bin:
        status = "FAIL" if strict else "SKIP"
        return [CheckResult("frontend", status, "'npm' not found in PATH")]

    steps = [
        ("frontend.typecheck", [npm_bin, "run", "typecheck"]),
        ("frontend.lint", [npm_bin, "run", "lint"]),
        ("frontend.test", [npm_bin, "run", "test"]),
        ("frontend.build", [npm_bin, "run", "build"]),
    ]
    results: list[CheckResult] = []
    for step_name, cmd in steps:
        res = _run_subprocess_step(step_name, cmd, cwd=FRONTEND_DIR)
        results.append(res)
        print_result(res)
    return results


def main(argv: list[str] | None = None) -> int:
    configure_stdio()
    parser = argparse.ArgumentParser(
        description="Run all Smart Parking deterministic verification checks"
    )
    parser.add_argument(
        "--strict-tools",
        action="store_true",
        help="Fail if optional tools (ruff/mypy/pytest) are missing when apps/ or tests/ exists",
    )
    parser.add_argument(
        "--with-frontend",
        action="store_true",
        help="Also run frontend typecheck, lint, vitest, and production build",
    )
    parser.add_argument(
        "--with-security",
        action="store_true",
        help="Also run Bandit static security scan across non-test Python code",
    )
    args = parser.parse_args(argv)

    start = time.monotonic()
    results: list[CheckResult] = []

    print_section("Smart Parking — Deterministic Verification Suite")

    results.append(
        _run_subprocess_step("suite.check_docs", [sys.executable, str(VERIFY_DIR / "check_docs.py")])
    )
    results.append(
        _run_subprocess_step(
            "suite.check_contracts", [sys.executable, str(VERIFY_DIR / "check_contracts.py")]
        )
    )
    results.append(
        _run_subprocess_step(
            "suite.check_architecture",
            [sys.executable, str(VERIFY_DIR / "check_architecture.py"), "--self-test"],
        )
    )

    print_section("Code Quality & Test Tools")
    ruff_res = _run_optional_tool(
        "tools.ruff",
        "ruff",
        [APPS_DIR, TESTS_DIR, TRAINING_DIR, SCRIPTS_DIR],
        ["check"],
        args.strict_tools,
    )
    mypy_res = _run_optional_tool(
        "tools.mypy",
        "mypy",
        [APPS_DIR, TRAINING_DIR, SCRIPTS_DIR],
        [],
        args.strict_tools,
    )
    pytest_res = _run_optional_tool(
        "tools.pytest",
        "pytest",
        [TESTS_DIR],
        ["-q"],
        args.strict_tools,
        forbid_skipped=True,
        pass_targets=False,
    )
    for res in (ruff_res, mypy_res, pytest_res):
        results.append(res)
        print_result(res)

    if args.with_frontend:
        print_section("Frontend Verification Suite")
        results.extend(_run_frontend_checks(args.strict_tools))

    if args.with_security:
        print_section("Security Verification Suite")
        bandit_res = _run_optional_tool(
            "security.bandit",
            "bandit",
            [APPS_DIR, SCRIPTS_DIR, TRAINING_DIR],
            [
                "-r",
                "apps/backend",
                "apps/cv_worker",
                "apps/desktop",
                "scripts",
                "training",
                "-x",
                "apps/backend/tests,apps/cv_worker/tests,apps/desktop/tests,training/tests",
                "-ll",
                "-ii",
                "-q",
            ],
            args.strict_tools,
            pass_targets=False,
        )
        results.append(bandit_res)
        print_result(bandit_res)

    print_section("Final Summary")
    for res in results:
        print_result(res)
    return summarize_and_exit(results, time.monotonic() - start)


if __name__ == "__main__":
    raise SystemExit(main())
