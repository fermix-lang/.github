#!/usr/bin/env python3
"""Minimal-TCB auto-merge eligibility & revocation policy for fermix-lang repositories.

Determines whether a pull request should opt into GitHub auto-merge
(`--auto --squash`), have an existing auto-merge revoked (`--disable-auto`)
when blocking conditions appear after opening, or take no action.

Zero external runtime dependencies (Python 3.11+ standard library only).
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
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

    if auto_merge_enabled:
        return AutoMergeDecision(
            eligible=False,
            action="noop",
            reason="auto-merge already enabled",
            blocking_labels=(),
            open_blockers=(),
        )

    reason = (
        "trusted automated seed-refresh PR exempt from auto-applied "
        "review/impact/seed-break-glass labels"
        if seed_refresh_exempt and (label_set & SEED_REFRESH_EXEMPT_LABELS)
        else "same-repo non-draft PR with no blocking labels or open blockers"
    )
    return AutoMergeDecision(
        eligible=True,
        action="enable",
        reason=reason,
        blocking_labels=(),
        open_blockers=(),
    )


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
        "--print-blockers-only",
        action="store_true",
        help="Print extracted Blocked by / Depends on refs (space-separated) and exit.",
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
    )
    print(json.dumps(asdict(decision), sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
