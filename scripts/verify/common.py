from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml

REPO_ROOT: Path = Path(__file__).resolve().parents[2]
DOCS_DIR: Path = REPO_ROOT / "docs"
CONTRACTS_DIR: Path = DOCS_DIR / "contracts"
ADR_DIR: Path = DOCS_DIR / "adr"
APPS_DIR: Path = REPO_ROOT / "apps"
TESTS_DIR: Path = REPO_ROOT / "tests"
TRAINING_DIR: Path = REPO_ROOT / "training"
SCRIPTS_DIR: Path = REPO_ROOT / "scripts"
FRONTEND_DIR: Path = APPS_DIR / "frontend"

Status = Literal["PASS", "FAIL", "SKIP"]

_FRONTMATTER_RE = re.compile(r"^---\r?\n(.*?)\r?\n---\r?\n", re.DOTALL)


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: Status
    detail: str


def configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def print_section(title: str) -> None:
    print(f"\n=== {title} ===")


def print_result(result: CheckResult) -> None:
    print(f"[{result.status}] {result.name}: {result.detail}")


def summarize_and_exit(results: list[CheckResult], elapsed_sec: float | None = None) -> int:
    passed = sum(1 for r in results if r.status == "PASS")
    skipped = sum(1 for r in results if r.status == "SKIP")
    failed = sum(1 for r in results if r.status == "FAIL")
    timing = f" in {elapsed_sec:.2f}s" if elapsed_sec is not None else ""
    print(f"\nSummary: PASS={passed}, SKIP={skipped}, FAIL={failed}{timing}")
    return 1 if failed > 0 else 0


def parse_frontmatter(md_path: Path) -> dict:
    text = md_path.read_text(encoding="utf-8")
    match = _FRONTMATTER_RE.match(text)
    if not match:
        raise ValueError(f"Missing YAML frontmatter in {md_path}")
    data = yaml.safe_load(match.group(1))
    if not isinstance(data, dict):
        raise ValueError(f"YAML frontmatter in {md_path} must be a mapping")
    return data
