from __future__ import annotations

import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import (  # noqa: E402
    CONTRACTS_DIR,
    DOCS_DIR,
    CheckResult,
    configure_stdio,
    parse_frontmatter,
    print_result,
    print_section,
    summarize_and_exit,
)

BASELINE_FILES = (
    "README.md",
    "spec.md",
    "architecture.md",
    "construction-plan.md",
    "runbook.md",
    "test-plan.md",
    "adr/0001-yolo-ground-contact-detection.md",
    "adr/0002-onnx-cpu-first-inference.md",
    "adr/0003-zone-state-machine-debounce-grace.md",
    "adr/0004-privacy-by-design-snapshot-ttl.md",
    "adr/0005-hybrid-local-desktop-sqlite-wal.md",
    "adr/0006-yolo11s-960-inter-area.md",
    "contracts/schema.sql",
    "contracts/cv-pipeline.schema.json",
    "contracts/openapi.yaml",
)

MARKDOWN_DOCS_WITH_FM = (
    "README.md",
    "spec.md",
    "architecture.md",
    "construction-plan.md",
    "runbook.md",
    "test-plan.md",
    "adr/0001-yolo-ground-contact-detection.md",
    "adr/0002-onnx-cpu-first-inference.md",
    "adr/0003-zone-state-machine-debounce-grace.md",
    "adr/0004-privacy-by-design-snapshot-ttl.md",
    "adr/0005-hybrid-local-desktop-sqlite-wal.md",
    "adr/0006-yolo11s-960-inter-area.md",
)

LINK_RE = re.compile(r"(?<!!)\[[^\]]+\]\(([^)]+)\)")
FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
MAP_ROW_RE = re.compile(r"^\|\s*\[[^\]]+\]\(([^)]+)\)\s*\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|", re.MULTILINE)
FORBIDDEN_SHORTHAND_RE = re.compile(r"\bC[123]\b")


def check_baseline_files() -> CheckResult:
    missing = [rel for rel in BASELINE_FILES if not (DOCS_DIR / rel).is_file()]
    if missing:
        return CheckResult("docs.baseline", "FAIL", f"Missing files: {', '.join(missing)}")
    return CheckResult("docs.baseline", "PASS", f"All {len(BASELINE_FILES)} baseline files exist")


def check_internal_links() -> CheckResult:
    broken: list[str] = []
    total_links = 0
    readme_file_targets: set[str] = set()
    readme_path = (DOCS_DIR / "README.md").resolve()

    for md_path in sorted(DOCS_DIR.rglob("*.md")):
        raw = md_path.read_text(encoding="utf-8")
        stripped = FENCE_RE.sub("", raw)
        for target in LINK_RE.findall(stripped):
            clean = target.strip().strip("<>")
            if clean.startswith(("http://", "https://", "#", "mailto:")):
                continue
            path_part = clean.split("#", 1)[0]
            if not path_part:
                continue
            total_links += 1
            resolved = (md_path.parent / path_part).resolve()
            if not resolved.exists():
                broken.append(f"{md_path.relative_to(DOCS_DIR).as_posix()} -> {clean}")
            elif md_path.resolve() == readme_path and resolved.is_file():
                try:
                    readme_file_targets.add(resolved.relative_to(DOCS_DIR).as_posix())
                except ValueError:
                    pass

    if broken:
        return CheckResult("docs.links", "FAIL", f"Broken links ({len(broken)}): {', '.join(broken)}")

    expected_from_readme = set(BASELINE_FILES) - {"README.md"}
    missing_from_readme = sorted(expected_from_readme - readme_file_targets)
    if missing_from_readme:
        return CheckResult(
            "docs.links",
            "FAIL",
            f"README.md missing links to: {', '.join(missing_from_readme)}",
        )
    return CheckResult(
        "docs.links",
        "PASS",
        f"{total_links} relative links valid; README.md covers all {len(expected_from_readme)} files",
    )


def check_frontmatter_and_map() -> CheckResult:
    fm_by_rel: dict[str, dict] = {}
    errors: list[str] = []

    for rel in MARKDOWN_DOCS_WITH_FM:
        path = DOCS_DIR / rel
        if not path.is_file():
            errors.append(f"missing {rel}")
            continue
        try:
            fm = parse_frontmatter(path)
        except Exception as exc:
            errors.append(f"{rel}: {exc}")
            continue
        for key in ("id", "status", "owner"):
            if not fm.get(key):
                errors.append(f"{rel}: missing frontmatter key '{key}'")
        fm_by_rel[rel] = fm

    if errors:
        return CheckResult("docs.frontmatter", "FAIL", "; ".join(errors))

    readme_text = (DOCS_DIR / "README.md").read_text(encoding="utf-8")
    rows = MAP_ROW_RE.findall(readme_text)
    map_entries = {rel: (doc_id, status) for rel, doc_id, status in rows}

    target_md_files = [rel for rel in MARKDOWN_DOCS_WITH_FM if rel != "README.md"]
    mismatches: list[str] = []
    for rel in target_md_files:
        if rel not in map_entries:
            mismatches.append(f"{rel} missing from README Document Map")
            continue
        tbl_id, tbl_status = map_entries[rel]
        fm = fm_by_rel[rel]
        if tbl_id != str(fm["id"]) or tbl_status != str(fm["status"]):
            mismatches.append(
                f"{rel}: README=({tbl_id}, {tbl_status}) vs frontmatter=({fm['id']}, {fm['status']})"
            )

    if mismatches:
        return CheckResult("docs.frontmatter", "FAIL", "; ".join(mismatches))

    return CheckResult(
        "docs.frontmatter",
        "PASS",
        f"Valid frontmatter on {len(MARKDOWN_DOCS_WITH_FM)} markdown docs; "
        f"{len(target_md_files)}/{len(target_md_files)} match README Document Map",
    )


def check_terminology() -> CheckResult:
    candidates = sorted(DOCS_DIR.rglob("*.md")) + sorted(
        p for p in CONTRACTS_DIR.iterdir() if p.is_file()
    )
    hits: list[str] = []
    for path in candidates:
        text = path.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), start=1):
            for match in FORBIDDEN_SHORTHAND_RE.finditer(line):
                hits.append(f"{path.relative_to(DOCS_DIR).as_posix()}:{lineno} ({match.group(0)})")

    if hits:
        return CheckResult("docs.terminology", "FAIL", f"Forbidden shorthand found: {', '.join(hits)}")
    return CheckResult(
        "docs.terminology",
        "PASS",
        f"Scanned {len(candidates)} files; 0 forbidden shorthand tokens (C4 allowed)",
    )


def run_checks() -> list[CheckResult]:
    return [
        check_baseline_files(),
        check_internal_links(),
        check_frontmatter_and_map(),
        check_terminology(),
    ]


def main() -> int:
    configure_stdio()
    start = time.monotonic()
    print_section("Docs Verification (docs/)")
    results = run_checks()
    for res in results:
        print_result(res)
    return summarize_and_exit(results, time.monotonic() - start)


if __name__ == "__main__":
    raise SystemExit(main())
