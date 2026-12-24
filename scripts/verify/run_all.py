from __future__ import annotations

import argparse
import importlib.util
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import (  # noqa: E402
    APPS_DIR,
    REPO_ROOT,
    TESTS_DIR,
    CheckResult,
    configure_stdio,
    print_result,
    print_section,
    summarize_and_exit,
)

VERIFY_DIR = Path(__file__).resolve().parent


def _run_subprocess_step(name: str, cmd: list[str]) -> CheckResult:
    step_start = time.monotonic()
    proc = subprocess.run(cmd, cwd=str(REPO_ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace")
    elapsed = time.monotonic() - step_start
    if proc.stdout:
        print(proc.stdout.rstrip())
    if proc.stderr:
        print(proc.stderr.rstrip(), file=sys.stderr)
    if proc.returncode == 0:
        return CheckResult(name, "PASS", f"exit 0 ({elapsed:.2f}s)")
    return CheckResult(name, "FAIL", f"exit {proc.returncode} ({elapsed:.2f}s)")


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


def _run_optional_tool(name: str, tool: str, target_dirs: list[Path], args: list[str], strict: bool) -> CheckResult:
    existing = [d for d in target_dirs if d.exists()]
    if not existing:
        names = ", ".join(d.name + "/" for d in target_dirs)
        return CheckResult(name, "SKIP", f"No target directory yet ({names})")

    base_cmd = _resolve_tool_command(tool)
    if not base_cmd:
        status = "FAIL" if strict else "SKIP"
        return CheckResult(name, status, f"'{tool}' not found in interpreter env or PATH")

    cmd = [*base_cmd, *args, *(str(d) for d in existing)]
    return _run_subprocess_step(name, cmd)


def main(argv: list[str] | None = None) -> int:
    configure_stdio()
    parser = argparse.ArgumentParser(description="Run all Smart Parking deterministic verification checks")
    parser.add_argument(
        "--strict-tools",
        action="store_true",
        help="Fail if optional tools (ruff/pytest) are missing when apps/ or tests/ exists",
    )
    args = parser.parse_args(argv)

    start = time.monotonic()
    results: list[CheckResult] = []

    print_section("Smart Parking — Deterministic Verification Suite")

    results.append(_run_subprocess_step("suite.check_docs", [sys.executable, str(VERIFY_DIR / "check_docs.py")]))
    results.append(_run_subprocess_step("suite.check_contracts", [sys.executable, str(VERIFY_DIR / "check_contracts.py")]))
    results.append(
        _run_subprocess_step(
            "suite.check_architecture",
            [sys.executable, str(VERIFY_DIR / "check_architecture.py"), "--self-test"],
        )
    )

    print_section("Optional Code Quality Tools (Phase 2+)")
    ruff_res = _run_optional_tool("tools.ruff", "ruff", [APPS_DIR, TESTS_DIR], ["check"], args.strict_tools)
    pytest_res = _run_optional_tool("tools.pytest", "pytest", [TESTS_DIR], ["-q"], args.strict_tools)
    results.extend([ruff_res, pytest_res])
    print_result(ruff_res)
    print_result(pytest_res)

    print_section("Final Summary")
    for res in results:
        print_result(res)
    return summarize_and_exit(results, time.monotonic() - start)


if __name__ == "__main__":
    raise SystemExit(main())
