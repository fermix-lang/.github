#!/usr/bin/env python3
"""Scoped PR refresh policy for fermix-lang repositories.

Determines whether an open PR should be refreshed when CI/governance gates
change on the base branch. Zero external runtime dependencies.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import asdict, dataclass

GATE_SCOPE_ORDER: tuple[str, ...] = ("all", "docs", "code")
ZERO_SHA_RE = re.compile(r"^0+$")

ALL_SCOPE_EXACT: frozenset[str] = frozenset(
    {
        ".github/workflows/ci.yml",
        ".github/workflows/codeql.yml",
        ".github/workflows/pr-governance.yml",
        "scripts/verify_governance.py",
        "scripts/pr_refresh_policy.py",
        "TOOLCHAIN.toml",
    }
)

DOCS_SCOPE_EXACT: frozenset[str] = frozenset(
    {
        "scripts/verify_docs.py",
    }
)

CODE_SCOPE_EXACT: frozenset[str] = frozenset(
    {
        "pyproject.toml",
        "Makefile",
        "lakefile.lean",
        "lakefile.toml",
        "lean-toolchain",
        "Cargo.toml",
    }
)


@dataclass(frozen=True)
class GateClassification:
    scopes: tuple[str, ...]
    gate_files: tuple[str, ...]


@dataclass(frozen=True)
class PrClassification:
    category: str
    scopes: tuple[str, ...]


@dataclass(frozen=True)
class RefreshDecision:
    should_refresh: bool
    reason: str
    pr_category: str
    matched_scopes: tuple[str, ...]
    gate_files: tuple[str, ...]


def scope_for_gate_file(file_path: str) -> str | None:
    """Return the PR gate scope affected by a base-branch file change, or None."""
    clean = file_path.strip()
    if not clean:
        return None
    if clean in ALL_SCOPE_EXACT or clean.startswith(".github/actions/"):
        return "all"
    if clean in DOCS_SCOPE_EXACT:
        return "docs"
    if clean in CODE_SCOPE_EXACT or (
        clean.startswith("scripts/verify_") and clean.endswith(".py")
    ):
        return "code"
    return None


def classify_gate_files(files: list[str]) -> GateClassification:
    """Summarize PR-impacting gate files and their canonical scopes."""
    scopes: set[str] = set()
    gate_files: list[str] = []
    for file_path in sorted({f.strip() for f in files if f and f.strip()}):
        scope = scope_for_gate_file(file_path)
        if scope is None:
            continue
        scopes.add(scope)
        gate_files.append(file_path)
    ordered_scopes = tuple(s for s in GATE_SCOPE_ORDER if s in scopes)
    return GateClassification(scopes=ordered_scopes, gate_files=tuple(gate_files))


def _is_doc_file(file_path: str) -> bool:
    return (
        file_path.endswith(".md")
        or file_path.startswith("docs/")
        or file_path.startswith("profile/")
    )


def _is_workflow_file(file_path: str) -> bool:
    return file_path.startswith(".github/")


def classify_pr_files(pr_files: list[str]) -> PrClassification:
    """Classify a PR by changed paths and compute subscribed gate scopes."""
    clean_files = sorted({f.strip() for f in pr_files if f and f.strip()})
    if not clean_files:
        return PrClassification(category="empty", scopes=("all",))

    docs_only = all(_is_doc_file(f) for f in clean_files)
    workflows_only = all(_is_workflow_file(f) for f in clean_files)

    if docs_only:
        category = "docs-only"
    elif workflows_only:
        category = "workflows-only"
    else:
        category = "code"

    scopes: set[str] = {"all"}
    if docs_only or workflows_only or any(
        _is_doc_file(f) or _is_workflow_file(f) or f.startswith("scripts/")
        for f in clean_files
    ):
        scopes.add("docs")
    if not docs_only:
        scopes.add("code")

    ordered_scopes = tuple(s for s in GATE_SCOPE_ORDER if s in scopes)
    return PrClassification(category=category, scopes=ordered_scopes)


def evaluate_pr_refresh(
    gate_files: list[str],
    pr_files: list[str],
    *,
    is_draft: bool = False,
    is_cross_repository: bool = False,
    mergeable: str = "MERGEABLE",
) -> RefreshDecision:
    """Decide whether an open PR should be refreshed for the given gate changes."""
    pr = classify_pr_files(pr_files)
    gate = classify_gate_files(gate_files)

    if is_cross_repository:
        return RefreshDecision(
            should_refresh=False,
            reason="fork-pr",
            pr_category=pr.category,
            matched_scopes=(),
            gate_files=gate.gate_files,
        )
    if is_draft:
        return RefreshDecision(
            should_refresh=False,
            reason="draft-pr",
            pr_category=pr.category,
            matched_scopes=(),
            gate_files=gate.gate_files,
        )
    if mergeable.upper() == "CONFLICTING":
        return RefreshDecision(
            should_refresh=False,
            reason="merge-conflict",
            pr_category=pr.category,
            matched_scopes=(),
            gate_files=gate.gate_files,
        )
    if not gate.scopes:
        return RefreshDecision(
            should_refresh=False,
            reason="no-gate-change",
            pr_category=pr.category,
            matched_scopes=(),
            gate_files=(),
        )

    matched = tuple(s for s in gate.scopes if s in pr.scopes)
    if not matched:
        return RefreshDecision(
            should_refresh=False,
            reason="unaffected-scope",
            pr_category=pr.category,
            matched_scopes=(),
            gate_files=gate.gate_files,
        )

    return RefreshDecision(
        should_refresh=True,
        reason="gate-impacted",
        pr_category=pr.category,
        matched_scopes=matched,
        gate_files=gate.gate_files,
    )


def git_diff_names(base_ref: str, head_ref: str, *, three_dot: bool = False) -> list[str]:
    """Return changed file paths between two git refs."""
    if not head_ref:
        return []
    if not base_ref or ZERO_SHA_RE.match(base_ref):
        cmd = ["git", "diff-tree", "--no-commit-id", "--name-only", "-r", head_ref]
    else:
        sep = "..." if three_dot else ".."
        cmd = ["git", "diff", "--name-only", f"{base_ref}{sep}{head_ref}"]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return []
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def _parse_bool(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate PR refresh policy.")
    parser.add_argument("--should-refresh", action="store_true")
    parser.add_argument("--gate-base", default="")
    parser.add_argument("--gate-head", default="HEAD")
    parser.add_argument("--base-ref", default="HEAD")
    parser.add_argument("--pr-head", default="")
    parser.add_argument("--draft", default="false")
    parser.add_argument("--cross-repo", default="false")
    parser.add_argument("--mergeable", default="MERGEABLE")
    args = parser.parse_args(argv)

    if not args.should_refresh:
        parser.print_help(sys.stderr)
        return 2

    gate_files = git_diff_names(args.gate_base, args.gate_head, three_dot=False)
    pr_files = git_diff_names(args.base_ref, args.pr_head, three_dot=True)
    decision = evaluate_pr_refresh(
        gate_files=gate_files,
        pr_files=pr_files,
        is_draft=_parse_bool(args.draft),
        is_cross_repository=_parse_bool(args.cross_repo),
        mergeable=args.mergeable,
    )
    print(json.dumps(asdict(decision)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
