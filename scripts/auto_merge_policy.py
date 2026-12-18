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

AutoMergeAction = Literal["enable", "disable", "noop"]


@dataclass(frozen=True)
class AutoMergeDecision:
    eligible: bool
    action: AutoMergeAction
    reason: str
    blocking_labels: tuple[str, ...]
    open_blockers: tuple[int, ...]


def evaluate_auto_merge(
    *,
    is_draft: bool,
    is_cross_repository: bool,
    auto_merge_enabled: bool,
    labels: list[str] | tuple[str, ...],
    open_blockers: list[int] | tuple[int, ...] = (),
    mergeable_state: str = "",
    head_ref_name: str = "",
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

    label_set = {lbl.strip().lower() for lbl in labels if lbl and lbl.strip()}
    hit_labels = tuple(sorted(label_set & BLOCKING_LABELS))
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

    return AutoMergeDecision(
        eligible=True,
        action="enable",
        reason="same-repo non-draft PR with no blocking labels or open blockers",
        blocking_labels=(),
        open_blockers=(),
    )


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
    )
    print(json.dumps(asdict(decision), sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
