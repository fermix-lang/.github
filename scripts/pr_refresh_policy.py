#!/usr/bin/env python3
"""Scoped PR refresh & Domino single-head policy for fermix-lang repositories.

Determines:
1. Whether an open PR should be refreshed when CI/governance gates change on
   the base branch (`evaluate_pr_refresh`).
2. Which `Blocked by #N` / `Depends on #N` references appear in a PR body
   (`extract_blocked_by_refs`) and whether any dependency cycles exist
   (`detect_blocker_cycles`, `select_cycle_members`).
3. Which `BEHIND` open PR(s) should advance next in Domino single-head mode
   (`select_domino_refresh_targets`).

Zero external runtime dependencies.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

GATE_SCOPE_ORDER: tuple[str, ...] = ("all", "docs", "code")
ZERO_SHA_RE = re.compile(r"^0+$")

FENCE_START_RE = re.compile(r"^\s*(`{3,}|~{3,})")
BLOCKED_BY_CLAUSE_RE = re.compile(
    r"(?i)\b(?:blocked\s+by|depends\s+on)\s*:?\s*((?:(?:,|\band\b|&|/|\s)*#\d+)+)"
)
ISSUE_NUM_RE = re.compile(r"#(\d+)")

# Canonical blocking labels mirrored from auto_merge_policy.py (kept self-contained
# because ci-refresh-open-prs.yml sparse-checkouts only scripts/pr_refresh_policy.py).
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

FAILING_CHECK_CONCLUSIONS: frozenset[str] = frozenset(
    {
        "FAILURE",
        "ERROR",
        "TIMED_OUT",
        "CANCELLED",
        "ACTION_REQUIRED",
        "STARTUP_FAILURE",
    }
)

FAILING_STATUS_STATES: frozenset[str] = frozenset(
    {
        "FAILURE",
        "ERROR",
    }
)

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


def extract_blocked_by_refs(pr_body: str) -> tuple[int, ...]:
    """Parse `Blocked by #N` / `Depends on #N` references, ignoring fenced code blocks."""
    if not pr_body:
        return ()

    refs: set[int] = set()
    in_fence = False
    fence_char = ""
    fence_len = 0

    for line in pr_body.splitlines():
        fence_match = FENCE_START_RE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len:
                in_fence = False
                fence_char = ""
                fence_len = 0
            continue
        if in_fence:
            continue

        for clause in BLOCKED_BY_CLAUSE_RE.finditer(line):
            for num_match in ISSUE_NUM_RE.finditer(clause.group(1)):
                num = int(num_match.group(1))
                if num > 0:
                    refs.add(num)

    return tuple(sorted(refs))


def detect_blocker_cycles(
    open_blockers_by_pr: Mapping[int, Sequence[int] | set[int]],
) -> tuple[tuple[int, ...], ...]:
    """Find all elementary `Blocked by` / `Depends on` dependency cycles deterministically.

    Returns canonical cycles sorted lexicographically, each rotated to start and end at
    its smallest PR number (e.g. `(10, 11, 10)` or `(10, 10)` for a self-loop).
    """
    adj: dict[int, tuple[int, ...]] = {}
    for raw_node, raw_deps in open_blockers_by_pr.items():
        if isinstance(raw_node, bool) or not isinstance(raw_node, int) or raw_node <= 0:
            continue
        deps = tuple(
            sorted(
                {
                    d
                    for d in raw_deps
                    if isinstance(d, int) and not isinstance(d, bool) and d > 0
                }
            )
        )
        if deps:
            adj[raw_node] = deps

    cycles: set[tuple[int, ...]] = set()

    def _dfs(start: int, curr: int, path: list[int], in_path: set[int]) -> None:
        for nxt in adj.get(curr, ()):
            if nxt == start:
                cycles.add((*path, start))
            elif nxt > start and nxt not in in_path and nxt in adj:
                path.append(nxt)
                in_path.add(nxt)
                _dfs(start, nxt, path, in_path)
                in_path.remove(nxt)
                path.pop()

    for start in sorted(adj):
        _dfs(start, start, [start], {start})

    return tuple(sorted(cycles))


def select_cycle_members(
    cycles: Sequence[Sequence[int]],
) -> dict[int, tuple[int, ...]]:
    """Map every PR participating in any detected cycle to its canonical cycle tuple."""
    normalized: list[tuple[int, ...]] = []
    for raw_cycle in cycles:
        cleaned = tuple(
            n for n in raw_cycle if isinstance(n, int) and not isinstance(n, bool) and n > 0
        )
        if len(cleaned) >= 2:
            normalized.append(cleaned)

    members_map: dict[int, tuple[int, ...]] = {}
    for cycle in sorted(normalized, key=lambda c: (len(c), c)):
        members = cycle[:-1] if cycle[0] == cycle[-1] else cycle
        for pr_num in members:
            members_map.setdefault(pr_num, cycle)

    return {k: members_map[k] for k in sorted(members_map)}


def _extract_pr_labels(pr: Mapping[str, Any]) -> set[str]:
    """Extract normalized lowercase label names from GitHub JSON dicts or string lists."""
    raw = pr.get("labels")
    if not isinstance(raw, Sequence) or isinstance(raw, str | bytes):
        return set()
    names: set[str] = set()
    for item in raw:
        if isinstance(item, Mapping):
            name = str(item.get("name") or "").strip().lower()
        elif isinstance(item, str):
            name = item.strip().lower()
        else:
            continue
        if name:
            names.add(name)
    return names


def _has_failing_status_check(pr: Mapping[str, Any]) -> bool:
    """Return True if `statusCheckRollup` contains any completed failing/errored check."""
    rollup = pr.get("statusCheckRollup")
    if rollup is None:
        rollup = pr.get("status_check_rollup")
    if isinstance(rollup, Mapping):
        contexts = rollup.get("contexts")
        if isinstance(contexts, Mapping) and isinstance(contexts.get("nodes"), Sequence):
            rollup = contexts["nodes"]
        elif isinstance(rollup.get("nodes"), Sequence):
            rollup = rollup["nodes"]
        else:
            return False
    if not isinstance(rollup, Sequence) or isinstance(rollup, str | bytes):
        return False
    for item in rollup:
        if not isinstance(item, Mapping):
            continue
        conclusion = str(item.get("conclusion") or "").strip().upper()
        if conclusion in FAILING_CHECK_CONCLUSIONS:
            return True
        state = str(item.get("state") or "").strip().upper()
        if state in FAILING_STATUS_STATES:
            return True
    return False


def select_domino_refresh_targets(
    prs: Sequence[Mapping[str, Any]],
    open_blockers_by_pr: Mapping[int, Sequence[int] | set[int]] | None = None,
    max_domino_refreshes: int = 1,
    behind_prs: Sequence[int] | set[int] | None = None,
) -> tuple[int, ...]:
    """Select at most `max_domino_refreshes` eligible BEHIND PRs in deterministic Domino order.

    Skips Draft PRs, cross-repo PRs, `CONFLICTING` / `DIRTY` PRs, any PR with >=1
    still-open blocker ref, PRs carrying blocking labels, and PRs with `UNSTABLE`
    merge state or failing/errored `statusCheckRollup` entries. Accepts PRs with
    `mergeStateStatus == "BEHIND"` or `mergeStateStatus in {"UNKNOWN", ""}` when
    confirmed behind via `behind_prs` or `pr["is_behind"]`. Among remaining eligible
    PRs, prioritizes `auto_merge=True` (or non-empty `autoMergeRequest`), then lowest
    PR number (oldest first).
    """
    if max_domino_refreshes <= 0:
        return ()

    blockers_map = open_blockers_by_pr or {}
    behind_set: set[int] = {
        n
        for n in (behind_prs or ())
        if isinstance(n, int) and not isinstance(n, bool) and n > 0
    }
    candidates: list[tuple[bool, int]] = []

    for pr in prs:
        raw_num = pr.get("number")
        if isinstance(raw_num, bool) or not isinstance(raw_num, int) or raw_num <= 0:
            continue

        is_draft = bool(pr.get("isDraft") or pr.get("is_draft"))
        is_cross_repo = bool(pr.get("isCrossRepository") or pr.get("is_cross_repository"))
        mergeable = str(pr.get("mergeable") or "").strip().upper()
        merge_state = str(
            pr.get("mergeStateStatus") or pr.get("merge_state_status") or ""
        ).strip().upper()

        if is_draft or is_cross_repo:
            continue
        if mergeable == "CONFLICTING" or merge_state == "DIRTY":
            continue
        if blockers_map.get(raw_num):
            continue
        if _extract_pr_labels(pr) & BLOCKING_LABELS:
            continue
        if merge_state == "UNSTABLE" or _has_failing_status_check(pr):
            continue

        is_git_behind = raw_num in behind_set or bool(pr.get("is_behind"))
        if merge_state != "BEHIND" and not (merge_state in {"UNKNOWN", ""} and is_git_behind):
            continue

        auto_merge = bool(pr.get("auto_merge") or pr.get("autoMergeRequest"))
        candidates.append((not auto_merge, raw_num))

    candidates.sort()
    return tuple(pr_num for _, pr_num in candidates[:max_domino_refreshes])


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
    open_blockers: Sequence[int] = (),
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
    if open_blockers:
        return RefreshDecision(
            should_refresh=False,
            reason="blocked-by-open-ref",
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


def _parse_int_csv(raw: str) -> tuple[int, ...]:
    out: list[int] = []
    for part in raw.split(","):
        cleaned = part.strip()
        if cleaned.isdigit():
            val = int(cleaned)
            if val > 0:
                out.append(val)
    return tuple(out)


def _parse_open_blockers_map(raw_blockers: Any) -> dict[int, list[int]]:
    open_blockers_by_pr: dict[int, list[int]] = {}
    if isinstance(raw_blockers, dict):
        for k, v in raw_blockers.items():
            if str(k).isdigit() and isinstance(v, list):
                open_blockers_by_pr[int(k)] = [
                    int(x) for x in v if isinstance(x, int) and not isinstance(x, bool)
                ]
    return open_blockers_by_pr


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate PR refresh and Domino gate policy.")
    parser.add_argument("--should-refresh", action="store_true")
    parser.add_argument("--extract-blockers", action="store_true")
    parser.add_argument("--detect-cycles", action="store_true")
    parser.add_argument("--select-domino", action="store_true")
    parser.add_argument("--gate-base", default="")
    parser.add_argument("--gate-head", default="HEAD")
    parser.add_argument("--base-ref", default="HEAD")
    parser.add_argument("--pr-head", default="")
    parser.add_argument("--draft", default="false")
    parser.add_argument("--cross-repo", default="false")
    parser.add_argument("--mergeable", default="MERGEABLE")
    parser.add_argument("--open-blockers", default="")
    parser.add_argument("--max-domino-refreshes", type=int, default=1)
    args = parser.parse_args(argv)

    if args.extract_blockers:
        body = sys.stdin.read()
        print(json.dumps(list(extract_blocked_by_refs(body))))
        return 0

    if args.detect_cycles:
        payload = json.loads(sys.stdin.read() or "{}")
        raw_blockers = (
            payload.get("open_blockers_by_pr")
            if isinstance(payload, dict) and "open_blockers_by_pr" in payload
            else payload
        )
        cycles = detect_blocker_cycles(_parse_open_blockers_map(raw_blockers))
        cycle_members = select_cycle_members(cycles)
        print(
            json.dumps(
                {
                    "cycles": [list(cycle) for cycle in cycles],
                    "cycle_members": {
                        str(pr_num): list(cycle) for pr_num, cycle in cycle_members.items()
                    },
                }
            )
        )
        return 0

    if args.select_domino:
        payload = json.loads(sys.stdin.read() or "{}")
        prs = payload.get("prs") if isinstance(payload, dict) else []
        raw_blockers = payload.get("open_blockers_by_pr") if isinstance(payload, dict) else {}
        open_blockers_by_pr = _parse_open_blockers_map(raw_blockers)
        raw_behind = payload.get("behind_prs") if isinstance(payload, dict) else None
        behind_prs: list[int] | None = None
        if isinstance(raw_behind, list):
            behind_prs = [
                int(x) for x in raw_behind if isinstance(x, int) and not isinstance(x, bool)
            ]
        limit = (
            int(payload["max_domino_refreshes"])
            if isinstance(payload, dict) and "max_domino_refreshes" in payload
            else args.max_domino_refreshes
        )
        selected = select_domino_refresh_targets(
            prs if isinstance(prs, list) else [],
            open_blockers_by_pr=open_blockers_by_pr,
            max_domino_refreshes=limit,
            behind_prs=behind_prs,
        )
        print(json.dumps(list(selected)))
        return 0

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
        open_blockers=_parse_int_csv(args.open_blockers),
    )
    print(json.dumps(asdict(decision)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
