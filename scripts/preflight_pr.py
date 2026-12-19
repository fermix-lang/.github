#!/usr/bin/env python3
"""Lightweight stdlib-first pre-push PR preflight CLI for fermix-lang/.github.

Validates:
  (a) PR title and body via ``scripts/verify_governance.py --pr-only``
      (including ``<details><summary>简体中文</summary>`` placement before
      ``## Summary``, ``Tracking:`` / issue ref rules, and ``- [x]`` checkboxes).
  (b) Optional ``ruff check`` (direct binary or via ``uv run --with ruff==...``).
  (c) Optional ``mypy`` (direct binary or via ``uv run --with mypy==...``).

Zero external runtime dependencies (Python 3.11+ standard library only).
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

DEFAULT_REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TARGETS: tuple[str, ...] = ("scripts", "tests")
DEFAULT_RUFF_VERSION = "0.11.2"
DEFAULT_MYPY_VERSION = "1.15.0"

CheckStatus = Literal["passed", "failed", "skipped"]


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: CheckStatus
    detail: str = ""


def resolve_tool_command(
    tool: str,
    *,
    subargs: tuple[str, ...] = (),
    targets: tuple[str, ...] = DEFAULT_TARGETS,
    version: str = "",
    use_uv: bool = True,
    which: Callable[[str], str | None] = shutil.which,
) -> list[str] | None:
    """Resolve command args for an optional tool, preferring direct install over uv."""
    direct = which(tool)
    if direct:
        return [direct, *subargs, *targets]
    if use_uv:
        uv_bin = which("uv")
        if uv_bin:
            spec = f"{tool}=={version}" if version else tool
            return [uv_bin, "run", "--with", spec, tool, *subargs, *targets]
    return None


def _summarize_output(proc: subprocess.CompletedProcess[str]) -> str:
    combined = "\n".join(part.strip() for part in (proc.stdout, proc.stderr) if part.strip())
    return combined


def run_governance_pr_check(
    *,
    repo_root: Path,
    pr_title: str,
    pr_body: str,
    pr_author: str = "",
    pr_labels: str = "",
) -> CheckResult:
    """Validate PR title and body using ``scripts/verify_governance.py --pr-only``."""
    script = repo_root / "scripts" / "verify_governance.py"
    if not script.is_file():
        return CheckResult(
            name="governance-pr",
            status="failed",
            detail=f"missing governance script: {script}",
        )
    if not pr_title.strip() or not pr_body.strip():
        return CheckResult(
            name="governance-pr",
            status="failed",
            detail="PR title and PR body are both required for --pr-only validation.",
        )

    env = dict(os.environ)
    env["PR_TITLE"] = pr_title
    env["PR_BODY"] = pr_body
    if pr_author:
        env["PR_AUTHOR"] = pr_author
    if pr_labels:
        env["PR_LABELS"] = pr_labels

    proc = subprocess.run(
        [sys.executable, str(script), "--pr-only"],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    detail = _summarize_output(proc)
    if proc.returncode == 0:
        return CheckResult(name="governance-pr", status="passed", detail=detail)
    return CheckResult(name="governance-pr", status="failed", detail=detail)


def run_optional_tool(
    tool: str,
    *,
    repo_root: Path,
    subargs: tuple[str, ...] = (),
    targets: tuple[str, ...] = DEFAULT_TARGETS,
    version: str = "",
    use_uv: bool = True,
    strict_tools: bool = False,
    which: Callable[[str], str | None] = shutil.which,
) -> CheckResult:
    """Run an optional linter/typechecker when installed or available via uv."""
    cmd = resolve_tool_command(
        tool,
        subargs=subargs,
        targets=targets,
        version=version,
        use_uv=use_uv,
        which=which,
    )
    if cmd is None:
        if strict_tools:
            return CheckResult(
                name=tool,
                status="failed",
                detail=f"{tool} not found (and uv is unavailable or disabled).",
            )
        return CheckResult(
            name=tool,
            status="skipped",
            detail=f"{tool} not installed and uv unavailable; skipped.",
        )

    proc = subprocess.run(
        cmd,
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    detail = _summarize_output(proc)
    if proc.returncode == 0:
        return CheckResult(name=tool, status="passed", detail=detail)
    return CheckResult(name=tool, status="failed", detail=detail)


def run_preflight(
    *,
    repo_root: Path,
    pr_title: str,
    pr_body: str,
    pr_author: str = "",
    pr_labels: str = "",
    targets: tuple[str, ...] = DEFAULT_TARGETS,
    skip_ruff: bool = False,
    skip_mypy: bool = False,
    ruff_version: str = DEFAULT_RUFF_VERSION,
    mypy_version: str = DEFAULT_MYPY_VERSION,
    use_uv: bool = True,
    strict_tools: bool = False,
    which: Callable[[str], str | None] = shutil.which,
) -> list[CheckResult]:
    """Execute the configured preflight checks and return ordered results."""
    results: list[CheckResult] = [
        run_governance_pr_check(
            repo_root=repo_root,
            pr_title=pr_title,
            pr_body=pr_body,
            pr_author=pr_author,
            pr_labels=pr_labels,
        )
    ]
    if not skip_ruff:
        results.append(
            run_optional_tool(
                "ruff",
                repo_root=repo_root,
                subargs=("check",),
                targets=targets,
                version=ruff_version,
                use_uv=use_uv,
                strict_tools=strict_tools,
                which=which,
            )
        )
    if not skip_mypy:
        results.append(
            run_optional_tool(
                "mypy",
                repo_root=repo_root,
                targets=targets,
                version=mypy_version,
                use_uv=use_uv,
                strict_tools=strict_tools,
                which=which,
            )
        )
    return results


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run pre-push PR governance, ruff, and mypy preflight checks."
    )
    parser.add_argument(
        "--pr-title",
        default="",
        help="PR title (defaults to PR_TITLE env var).",
    )
    parser.add_argument(
        "--pr-body-file",
        default="",
        help="Path to PR body markdown file (defaults to PR_BODY env var).",
    )
    parser.add_argument(
        "--pr-author",
        default="",
        help="Optional PR author login (defaults to PR_AUTHOR env var).",
    )
    parser.add_argument(
        "--pr-labels",
        default="",
        help="Optional comma-separated PR labels (defaults to PR_LABELS env var).",
    )
    parser.add_argument(
        "--repo-root",
        default=str(DEFAULT_REPO_ROOT),
        help="Repository root directory.",
    )
    parser.add_argument(
        "--targets",
        nargs="+",
        default=list(DEFAULT_TARGETS),
        help="Paths to pass to ruff check and mypy (default: scripts tests).",
    )
    parser.add_argument(
        "--skip-ruff",
        action="store_true",
        help="Skip optional ruff check.",
    )
    parser.add_argument(
        "--skip-mypy",
        action="store_true",
        help="Skip optional mypy check.",
    )
    parser.add_argument(
        "--ruff-version",
        default=DEFAULT_RUFF_VERSION,
        help=f"Version pin when running ruff via uv (default: {DEFAULT_RUFF_VERSION}).",
    )
    parser.add_argument(
        "--mypy-version",
        default=DEFAULT_MYPY_VERSION,
        help=f"Version pin when running mypy via uv (default: {DEFAULT_MYPY_VERSION}).",
    )
    parser.add_argument(
        "--no-uv",
        action="store_true",
        help="Disable uv fallback when ruff or mypy is not directly installed.",
    )
    parser.add_argument(
        "--strict-tools",
        action="store_true",
        help="Fail instead of skipping when optional ruff or mypy is unavailable.",
    )
    return parser.parse_args(argv)


def _format_result(result: CheckResult) -> str:
    tag = result.status.upper()
    if result.detail:
        return f"[{tag}] {result.name}\n{result.detail}"
    return f"[{tag}] {result.name}"


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    pr_title = str(args.pr_title or os.environ.get("PR_TITLE", ""))
    pr_author = str(args.pr_author or os.environ.get("PR_AUTHOR", ""))
    pr_labels = str(args.pr_labels or os.environ.get("PR_LABELS", ""))

    if args.pr_body_file:
        body_path = Path(args.pr_body_file)
        if not body_path.is_file():
            print(f"[FAIL] governance-pr\nPR body file not found: {body_path}", file=sys.stderr)
            return 1
        pr_body = body_path.read_text(encoding="utf-8")
    else:
        pr_body = os.environ.get("PR_BODY", "")

    results = run_preflight(
        repo_root=Path(args.repo_root).resolve(),
        pr_title=pr_title,
        pr_body=pr_body,
        pr_author=pr_author,
        pr_labels=pr_labels,
        targets=tuple(args.targets),
        skip_ruff=bool(args.skip_ruff),
        skip_mypy=bool(args.skip_mypy),
        ruff_version=str(args.ruff_version),
        mypy_version=str(args.mypy_version),
        use_uv=not bool(args.no_uv),
        strict_tools=bool(args.strict_tools),
    )

    has_failure = False
    for result in results:
        stream = sys.stderr if result.status == "failed" else sys.stdout
        print(_format_result(result), file=stream)
        if result.status == "failed":
            has_failure = True

    return 1 if has_failure else 0


if __name__ == "__main__":
    raise SystemExit(main())
