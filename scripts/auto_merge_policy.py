#!/usr/bin/env python3
"""Minimal-TCB auto-merge eligibility & revocation policy for fermix-lang repositories.

Determines whether a pull request should opt into GitHub auto-merge
(`--auto --squash`), have an existing auto-merge revoked (`--disable-auto`)
when blocking conditions appear after opening, or take no action.

Zero external runtime dependencies (Python 3.11+ standard library only).
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from pr_refresh_policy import extract_blocked_by_refs

BLOCKING_LABELS: frozenset[str] = frozenset(
    {
        "review:deep",
        "impact:abi",
        "impact:tcb",
        "impact:seed",
        "human:architecture",
        "status:blocked",
        "stage0-break-glass",
        "seed-break-glass",
        "do-not-merge",
    }
)

BLOCKED_BRANCH_PREFIXES: tuple[str, ...] = (
    "exp/",
    "wip/",
)

SEED_BREAK_GLASS_LABEL = "seed-break-glass"
SEED_REFRESH_EXEMPT_LABELS: frozenset[str] = frozenset(
    {
        SEED_BREAK_GLASS_LABEL,
        "review:deep",
        "impact:seed",
        "impact:abi",
    }
)
SEED_REFRESH_BRANCH = "chore/seed-refresh"
SEED_REFRESH_TITLE = "chore(seed): refresh bootstrap/seed/fermix1.c"
SEED_REFRESH_FILE = "bootstrap/seed/fermix1.c"
TRUSTED_SEED_REFRESH_ACTORS: frozenset[str] = frozenset(
    {
        "github-actions[bot]",
        "app/github-actions",
    }
)

CONTROL_PLANE_PROTECTED_EXACT_PATHS: frozenset[str] = frozenset(
    {
        "CODEOWNERS",
        "pyproject.toml",
        "uv.lock",
    }
)
CONTROL_PLANE_PROTECTED_PREFIXES: tuple[str, ...] = (
    ".github/workflows/",
    "scripts/",
)
CONTROL_PLANE_SAFE_EXACT_PATHS: frozenset[str] = frozenset(
    {
        "PULL_REQUEST_TEMPLATE.md",
        "CONTRIBUTING.md",
        "SUPPORT.md",
        "CODE_OF_CONDUCT.md",
        "FUNDING.yml",
    }
)
CONTROL_PLANE_SAFE_PREFIXES: tuple[str, ...] = (
    "docs/",
    "profile/",
)
CONTROL_PLANE_SAFE_TESTS_PREFIX = "tests/"

_REMOVED_TEST_OR_ASSERT_RE = re.compile(
    r"^(?:async\s+)?def\s+test_\w*\b|^assert\b|^self\.assert\w*\s*\("
)

AutoMergeAction = Literal["enable", "disable", "noop"]


@dataclass(frozen=True)
class AutoMergeDecision:
    eligible: bool
    action: AutoMergeAction
    reason: str
    blocking_labels: tuple[str, ...]
    open_blockers: tuple[int, ...]


def is_trusted_seed_refresh_pr(
    *,
    is_draft: bool,
    is_cross_repository: bool,
    head_ref_name: str,
    title: str = "",
    author_login: str = "",
    commit_authors: list[str] | tuple[str, ...] = (),
    changed_files: list[str] | tuple[str, ...] | None = None,
) -> bool:
    """Return True only for an automated Stage-1 seed-refresh PR matching the exact contract.

    All of the following must hold so that manual/human PRs or spoofed titles cannot
    bypass the auto-applied `seed-break-glass` / `review:deep` / `impact:seed` /
    `impact:abi` auto-merge blocks:
    1. Same-repository, non-draft PR.
    2. Exact head branch `chore/seed-refresh`.
    3. Exact PR title `chore(seed): refresh bootstrap/seed/fermix1.c`.
    4. Trusted automation actor: PR author is a trusted bot (`github-actions[bot]`),
       OR (when opened via an org-sync PAT) every commit is authored by a trusted bot.
    5. When `changed_files` is provided, the PR modifies strictly `bootstrap/seed/fermix1.c`.
    """
    if is_draft or is_cross_repository:
        return False
    if head_ref_name.strip() != SEED_REFRESH_BRANCH:
        return False
    if title.strip() != SEED_REFRESH_TITLE:
        return False

    normalized_author = author_login.strip().lower()
    normalized_commit_authors = [a.strip().lower() for a in commit_authors if a and a.strip()]
    author_is_bot = normalized_author in TRUSTED_SEED_REFRESH_ACTORS
    all_commits_by_bot = bool(normalized_commit_authors) and all(
        a in TRUSTED_SEED_REFRESH_ACTORS for a in normalized_commit_authors
    )
    if not (author_is_bot or all_commits_by_bot):
        return False

    if changed_files is not None:
        normalized_files = {f.strip() for f in changed_files if f and f.strip()}
        if normalized_files != {SEED_REFRESH_FILE}:
            return False

    return True


def is_control_plane_repo(repository: str) -> bool:
    """Return True if the repository identifier targets a `.github` control-plane repo."""
    normalized = repository.strip().lower()
    return normalized == ".github" or normalized.endswith("/.github")


def _normalize_repo_path(path: str) -> str:
    normalized = path.strip().replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized


def _is_safe_control_plane_non_test_path(path: str) -> bool:
    if path in CONTROL_PLANE_SAFE_EXACT_PATHS:
        return True
    if any(path.startswith(prefix) for prefix in CONTROL_PLANE_SAFE_PREFIXES):
        return True
    return "/" not in path and fnmatch.fnmatch(path, "README*.md")


def extract_tests_diff(unified_diff: str) -> str:
    """Extract unified diff sections belonging to `tests/**` files.

    If no `diff --git ` headers are present, returns the input unchanged so callers
    can also pass pre-filtered diff snippets directly.
    """
    if "diff --git " not in unified_diff:
        return unified_diff

    kept: list[str] = []
    in_tests_section = False
    for line in unified_diff.splitlines():
        if line.startswith("diff --git "):
            parts = line.split()
            paths: list[str] = []
            for token in parts[2:4]:
                cleaned = token
                if cleaned.startswith(("a/", "b/")):
                    cleaned = cleaned[2:]
                paths.append(_normalize_repo_path(cleaned))
            in_tests_section = any(p.startswith(CONTROL_PLANE_SAFE_TESTS_PREFIX) for p in paths)
        if in_tests_section:
            kept.append(line)
    return "\n".join(kept)


def diff_removes_tests_or_assertions(diff_text: str) -> bool:
    """Return True if a unified diff removes any test definition or assertion line."""
    for line in diff_text.splitlines():
        if not line.startswith("-") or line.startswith("--- "):
            continue
        removed = line[1:].lstrip()
        if _REMOVED_TEST_OR_ASSERT_RE.match(removed):
            return True
    return False


def evaluate_control_plane_tier(
    *,
    changed_files: list[str] | tuple[str, ...] | None,
    tests_diff: str | None = None,
) -> tuple[bool, str]:
    """Evaluate two-tier control-plane auto-merge eligibility for a `.github` repo PR.

    Returns `(allowed, reason)`. Fails closed if `changed_files` is unavailable/empty,
    if any file falls outside the safe allowlist (including protected rule/gate paths),
    or if `tests/**` is modified without diff data or with removed test/assert lines.
    """
    if changed_files is None:
        return (False, "control-plane file list unavailable; human review required")

    normalized_files = sorted(
        {_normalize_repo_path(f) for f in changed_files if f and _normalize_repo_path(f)}
    )
    if not normalized_files:
        return (False, "control-plane PR has no changed file list; human review required")

    protected_files: list[str] = []
    outside_allowlist: list[str] = []
    test_files: list[str] = []

    for path in normalized_files:
        if ".." in path.split("/"):
            outside_allowlist.append(path)
        elif path in CONTROL_PLANE_PROTECTED_EXACT_PATHS or any(
            path.startswith(prefix) for prefix in CONTROL_PLANE_PROTECTED_PREFIXES
        ):
            protected_files.append(path)
        elif path.startswith(CONTROL_PLANE_SAFE_TESTS_PREFIX):
            test_files.append(path)
        elif _is_safe_control_plane_non_test_path(path):
            continue
        else:
            outside_allowlist.append(path)

    if protected_files:
        return (
            False,
            "control-plane protected rule/gate change requires human review: "
            + ", ".join(protected_files),
        )
    if outside_allowlist:
        return (
            False,
            "control-plane change outside safe allowlist requires human review: "
            + ", ".join(outside_allowlist),
        )
    if test_files:
        if tests_diff is None:
            return (
                False,
                "control-plane tests/** diff unavailable; fail-closed pending human review",
            )
        scoped_diff = extract_tests_diff(tests_diff)
        if diff_removes_tests_or_assertions(scoped_diff):
            return (
                False,
                "control-plane tests/** diff removes or weakens test definitions/assertions; "
                "human review required",
            )
        return (True, "control-plane safe config/docs/additive-tests change")

    return (True, "control-plane safe config/docs change")


def evaluate_auto_merge(
    *,
    is_draft: bool,
    is_cross_repository: bool,
    auto_merge_enabled: bool,
    labels: list[str] | tuple[str, ...],
    open_blockers: list[int] | tuple[int, ...] = (),
    mergeable_state: str = "",
    head_ref_name: str = "",
    title: str = "",
    author_login: str = "",
    commit_authors: list[str] | tuple[str, ...] = (),
    changed_files: list[str] | tuple[str, ...] | None = None,
    repository: str = "",
    control_plane_mode: bool = False,
    tests_diff: str | None = None,
) -> AutoMergeDecision:
    """Evaluate whether a PR should enable, disable, or leave auto-merge unchanged."""
    block_action: AutoMergeAction = "disable" if auto_merge_enabled else "noop"

    if is_draft:
        return AutoMergeDecision(
            eligible=False,
            action=block_action,
            reason="draft PR",
            blocking_labels=(),
            open_blockers=(),
        )
    if is_cross_repository:
        return AutoMergeDecision(
            eligible=False,
            action=block_action,
            reason="cross-repository fork PR",
            blocking_labels=(),
            open_blockers=(),
        )

    normalized_branch = head_ref_name.strip().lower()
    for prefix in BLOCKED_BRANCH_PREFIXES:
        if normalized_branch.startswith(prefix):
            return AutoMergeDecision(
                eligible=False,
                action=block_action,
                reason=f"blocked experimental branch prefix: {prefix}",
                blocking_labels=(),
                open_blockers=(),
            )

    if mergeable_state.upper() == "CONFLICTING":
        return AutoMergeDecision(
            eligible=False,
            action=block_action,
            reason="PR has merge conflicts",
            blocking_labels=(),
            open_blockers=(),
        )

    seed_refresh_exempt = is_trusted_seed_refresh_pr(
        is_draft=is_draft,
        is_cross_repository=is_cross_repository,
        head_ref_name=head_ref_name,
        title=title,
        author_login=author_login,
        commit_authors=commit_authors,
        changed_files=changed_files,
    )

    label_set = {lbl.strip().lower() for lbl in labels if lbl and lbl.strip()}
    effective_blocking_labels = label_set & BLOCKING_LABELS
    if seed_refresh_exempt:
        effective_blocking_labels = effective_blocking_labels - SEED_REFRESH_EXEMPT_LABELS

    hit_labels = tuple(sorted(effective_blocking_labels))
    if hit_labels:
        return AutoMergeDecision(
            eligible=False,
            action=block_action,
            reason=f"blocked by label(s): {', '.join(hit_labels)}",
            blocking_labels=hit_labels,
            open_blockers=(),
        )

    unique_blockers = tuple(sorted({int(b) for b in open_blockers if int(b) > 0}))
    if unique_blockers:
        refs = ", ".join(f"#{b}" for b in unique_blockers)
        return AutoMergeDecision(
            eligible=False,
            action=block_action,
            reason=f"blocked by open issue/PR ref(s): {refs}",
            blocking_labels=(),
            open_blockers=unique_blockers,
        )

    in_control_plane = control_plane_mode or is_control_plane_repo(repository)
    cp_reason = ""
    if in_control_plane:
        cp_allowed, cp_reason = evaluate_control_plane_tier(
            changed_files=changed_files,
            tests_diff=tests_diff,
        )
        if not cp_allowed:
            return AutoMergeDecision(
                eligible=False,
                action=block_action,
                reason=cp_reason,
                blocking_labels=(),
                open_blockers=(),
            )

    if auto_merge_enabled:
        return AutoMergeDecision(
            eligible=False,
            action="noop",
            reason="auto-merge already enabled",
            blocking_labels=(),
            open_blockers=(),
        )

    if seed_refresh_exempt and (label_set & SEED_REFRESH_EXEMPT_LABELS):
        reason = (
            "trusted automated seed-refresh PR exempt from auto-applied "
            "review/impact/seed-break-glass labels"
        )
    elif in_control_plane:
        reason = cp_reason
    else:
        reason = "same-repo non-draft PR with no blocking labels or open blockers"
    return AutoMergeDecision(
        eligible=True,
        action="enable",
        reason=reason,
        blocking_labels=(),
        open_blockers=(),
    )


_GREEN_CHECK_CONCLUSIONS: frozenset[str] = frozenset({"SUCCESS", "SKIPPED", "NEUTRAL"})


def all_status_checks_green(status_checks: Any) -> bool:
    """Return True iff statusCheckRollup has at least one check and all are completed & green."""
    if not isinstance(status_checks, list | tuple) or not status_checks:
        return False
    for entry in status_checks:
        if not isinstance(entry, dict):
            return False
        typename = str(entry.get("__typename") or "").strip()
        if typename == "StatusContext" or ("state" in entry and "status" not in entry):
            if str(entry.get("state") or "").strip().upper() != "SUCCESS":
                return False
            continue
        status = str(entry.get("status") or "").strip().upper()
        conclusion = str(entry.get("conclusion") or "").strip().upper()
        if status != "COMPLETED" or conclusion not in _GREEN_CHECK_CONCLUSIONS:
            return False
    return True


def is_pr_clean_and_green(pr: dict[str, Any]) -> bool:
    """Return True iff PR mergeStateStatus is CLEAN and all status checks are green."""
    if str(pr.get("mergeStateStatus") or "").strip().upper() != "CLEAN":
        return False
    return all_status_checks_green(pr.get("statusCheckRollup"))


def _extract_commit_authors(pr: dict[str, Any]) -> tuple[str, ...]:
    authors: list[str] = []
    for commit in pr.get("commits") or []:
        if not isinstance(commit, dict):
            continue
        commit_author_list = commit.get("authors") or []
        if not commit_author_list:
            authors.append("")
            continue
        for entry in commit_author_list:
            if isinstance(entry, dict):
                authors.append(str(entry.get("login") or ""))
            else:
                authors.append(str(entry))
    return tuple(authors)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Evaluate PR auto-merge eligibility.")
    parser.add_argument("--pr-json", required=True, help="JSON object from `gh pr view --json`.")
    parser.add_argument(
        "--open-blockers",
        default="",
        help="Comma-separated open blocker issue/PR numbers.",
    )
    parser.add_argument(
        "--repo",
        default="",
        help="Target repository name (e.g., fermix-lang/.github).",
    )
    parser.add_argument(
        "--control-plane-mode",
        action="store_true",
        help="Explicitly enforce two-tier control-plane policy regardless of repo name.",
    )
    parser.add_argument(
        "--tests-diff-file",
        default="",
        help="Path to unified diff file used to verify tests/** changes are additive.",
    )
    parser.add_argument(
        "--print-blockers-only",
        action="store_true",
        help="Print extracted Blocked by / Depends on refs (space-separated) and exit.",
    )
    parser.add_argument(
        "--check-clean-ready",
        action="store_true",
        help="Exit 0 iff mergeStateStatus is CLEAN and all statusCheckRollup entries are green.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    pr: dict[str, Any] = json.loads(args.pr_json)
    body = str(pr.get("body") or "")

    if args.print_blockers_only:
        refs = extract_blocked_by_refs(body)
        print(" ".join(str(r) for r in refs))
        return 0

    if args.check_clean_ready:
        ready = is_pr_clean_and_green(pr)
        print("true" if ready else "false")
        return 0 if ready else 1

    raw_labels = pr.get("labels") or []
    labels = [
        str(item["name"]) if isinstance(item, dict) else str(item)
        for item in raw_labels
    ]
    raw_author = pr.get("author")
    author_login = str(raw_author.get("login") or "") if isinstance(raw_author, dict) else ""
    commit_authors = _extract_commit_authors(pr)

    changed_files: tuple[str, ...] | None = None
    if "files" in pr and isinstance(pr["files"], list):
        changed_files = tuple(
            str(item["path"]) if isinstance(item, dict) else str(item)
            for item in pr["files"]
        )

    tests_diff: str | None = None
    if args.tests_diff_file:
        tests_diff_path = Path(args.tests_diff_file)
        if tests_diff_path.is_file():
            tests_diff = tests_diff_path.read_text(encoding="utf-8", errors="replace")

    open_blockers = [
        int(tok.strip())
        for tok in args.open_blockers.split(",")
        if tok.strip().isdigit()
    ]
    decision = evaluate_auto_merge(
        is_draft=bool(pr.get("isDraft", False)),
        is_cross_repository=bool(pr.get("isCrossRepository", False)),
        auto_merge_enabled=pr.get("autoMergeRequest") is not None,
        labels=labels,
        open_blockers=open_blockers,
        mergeable_state=str(pr.get("mergeable") or ""),
        head_ref_name=str(pr.get("headRefName") or ""),
        title=str(pr.get("title") or ""),
        author_login=author_login,
        commit_authors=commit_authors,
        changed_files=changed_files,
        repository=str(args.repo or ""),
        control_plane_mode=bool(args.control_plane_mode),
        tests_diff=tests_diff,
    )
    print(json.dumps(asdict(decision), sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
