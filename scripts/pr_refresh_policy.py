#!/usr/bin/env python3
"""Scoped PR refresh & Domino single-head policy for fermix-lang repositories.

Determines:
1. Paginated GraphQL fetching of open PRs (`fetch_open_prs_graphql`) and batched
   GraphQL resolution of `Blocked by #N` / `Depends on #N` states
   (`fetch_blocker_states_graphql`, `resolve_open_blockers_by_pr`), scaling as
   `O(ceil(N/100))` instead of `O(N)` REST calls.
2. Whether an open PR should be refreshed when CI/governance gates change on
   the base branch (`evaluate_pr_refresh`).
3. Which `Blocked by #N` / `Depends on #N` references appear in a PR body
   (`extract_blocked_by_refs`) and whether any dependency cycles exist
   (`detect_blocker_cycles`, `select_cycle_members`).
4. Which `BEHIND` open PR(s) should advance next in Domino single-head mode
   (`select_domino_refresh_targets`) and which PRs require `git fetch`
   (`select_git_fetch_candidates`).

Zero external runtime dependencies.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

GATE_SCOPE_ORDER: tuple[str, ...] = ("all", "docs", "code")
ZERO_SHA_RE = re.compile(r"^0+$")
BLOCKER_BATCH_SIZE = 100

OPEN_PRS_GRAPHQL_QUERY = """
query($owner: String!, $name: String!, $baseRefName: String!, $endCursor: String) {
  repository(owner: $owner, name: $name) {
    pullRequests(
      states: OPEN
      baseRefName: $baseRefName
      first: 100
      after: $endCursor
      orderBy: { field: CREATED_AT, direction: ASC }
    ) {
      pageInfo {
        hasNextPage
        endCursor
      }
      nodes {
        number
        headRefName
        headRefOid
        isCrossRepository
        isDraft
        mergeable
        mergeStateStatus
        body
        autoMergeRequest {
          enabledAt
        }
        labels(first: 100) {
          nodes {
            name
          }
        }
        commits(last: 1) {
          nodes {
            commit {
              statusCheckRollup {
                state
                contexts(first: 100) {
                  nodes {
                    __typename
                    ... on CheckRun {
                      status
                      conclusion
                    }
                    ... on StatusContext {
                      state
                    }
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}
""".strip()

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

RESOLVED_BLOCKER_STATES: frozenset[str] = frozenset(
    {
        "CLOSED",
        "MERGED",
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


def _split_repo(repo: str) -> tuple[str, str]:
    """Split an `owner/name` repository slug and validate both components."""
    parts = [p.strip() for p in repo.strip().split("/")]
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise ValueError(f"Invalid repository slug (expected 'owner/name'): {repo!r}")
    return parts[0], parts[1]


def _parse_json_stream(raw: str) -> list[dict[str, Any]]:
    """Parse one JSON object, a JSON list of objects, or concatenated JSON objects.

    `gh api graphql --paginate` outputs one JSON object per page without commas.
    """
    text = raw.strip()
    if not text:
        return []
    decoder = json.JSONDecoder()
    idx = 0
    length = len(text)
    pages: list[dict[str, Any]] = []
    while idx < length:
        while idx < length and text[idx].isspace():
            idx += 1
        if idx >= length:
            break
        obj, end = decoder.raw_decode(text, idx)
        idx = end
        if isinstance(obj, dict):
            pages.append(obj)
        elif isinstance(obj, list):
            for item in obj:
                if isinstance(item, dict):
                    pages.append(item)
    return pages


def _extract_graphql_status_rollup(node: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Flatten GraphQL `commits.nodes[-1].commit.statusCheckRollup` to context dicts."""
    rollup: Any = node.get("statusCheckRollup")
    if rollup is None:
        commits = node.get("commits")
        if isinstance(commits, Mapping):
            commit_nodes = commits.get("nodes")
            if isinstance(commit_nodes, Sequence) and commit_nodes:
                last_node = commit_nodes[-1]
                if isinstance(last_node, Mapping):
                    commit_obj = last_node.get("commit")
                    if isinstance(commit_obj, Mapping):
                        rollup = commit_obj.get("statusCheckRollup")

    if isinstance(rollup, Sequence) and not isinstance(rollup, str | bytes):
        return [dict(item) for item in rollup if isinstance(item, Mapping)]

    if not isinstance(rollup, Mapping):
        return []

    raw_contexts: Any = None
    contexts = rollup.get("contexts")
    if isinstance(contexts, Mapping) and isinstance(contexts.get("nodes"), Sequence):
        raw_contexts = contexts["nodes"]
    elif isinstance(rollup.get("nodes"), Sequence):
        raw_contexts = rollup["nodes"]

    items: list[dict[str, Any]] = []
    if isinstance(raw_contexts, Sequence) and not isinstance(raw_contexts, str | bytes):
        for entry in raw_contexts:
            if isinstance(entry, Mapping):
                items.append(dict(entry))

    rollup_state = str(rollup.get("state") or "").strip().upper()
    if rollup_state in FAILING_STATUS_STATES and not any(
        str(it.get("conclusion") or "").strip().upper() in FAILING_CHECK_CONCLUSIONS
        or str(it.get("state") or "").strip().upper() in FAILING_STATUS_STATES
        for it in items
    ):
        items.append({"state": rollup_state})

    return items


def normalize_graphql_pr(node: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize a GitHub GraphQL PullRequest node to the flat PR schema."""
    raw_labels = node.get("labels")
    labels_list: list[dict[str, str]] = []
    label_nodes: Any = None
    if isinstance(raw_labels, Mapping):
        label_nodes = raw_labels.get("nodes")
    elif isinstance(raw_labels, Sequence) and not isinstance(raw_labels, str | bytes):
        label_nodes = raw_labels
    if isinstance(label_nodes, Sequence) and not isinstance(label_nodes, str | bytes):
        for item in label_nodes:
            if isinstance(item, Mapping):
                name = str(item.get("name") or "").strip()
                if name:
                    labels_list.append({"name": name})
            elif isinstance(item, str) and item.strip():
                labels_list.append({"name": item.strip()})

    auto_merge_req = node.get("autoMergeRequest")
    return {
        "number": node.get("number"),
        "headRefName": str(node.get("headRefName") or ""),
        "headRefOid": str(node.get("headRefOid") or ""),
        "isCrossRepository": bool(node.get("isCrossRepository")),
        "isDraft": bool(node.get("isDraft")),
        "mergeable": str(node.get("mergeable") or "UNKNOWN"),
        "mergeStateStatus": str(node.get("mergeStateStatus") or ""),
        "body": str(node.get("body") or ""),
        "autoMergeRequest": dict(auto_merge_req) if isinstance(auto_merge_req, Mapping) else None,
        "labels": labels_list,
        "statusCheckRollup": _extract_graphql_status_rollup(node),
    }


def fetch_open_prs_graphql(
    repo: str,
    base_branch: str,
    *,
    run_cmd: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> list[dict[str, Any]]:
    """Fetch all open PRs targeting `base_branch` via paginated GraphQL (`O(ceil(N/100))`)."""
    owner, name = _split_repo(repo)
    cmd = [
        "gh",
        "api",
        "graphql",
        "--paginate",
        "-f",
        f"owner={owner}",
        "-f",
        f"name={name}",
        "-f",
        f"baseRefName={base_branch}",
        "-f",
        f"query={OPEN_PRS_GRAPHQL_QUERY}",
    ]
    proc = run_cmd(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"gh api graphql --paginate failed (rc={proc.returncode}): {detail}")

    pages = _parse_json_stream(proc.stdout)
    prs: list[dict[str, Any]] = []
    seen_numbers: set[int] = set()
    for page in pages:
        data = page.get("data")
        if not isinstance(data, Mapping):
            errors = page.get("errors")
            raise RuntimeError(f"GraphQL open-PR query returned no data: {errors!r}")
        repo_obj = data.get("repository")
        if not isinstance(repo_obj, Mapping):
            continue
        pr_conn = repo_obj.get("pullRequests")
        if not isinstance(pr_conn, Mapping):
            continue
        nodes = pr_conn.get("nodes")
        if not isinstance(nodes, Sequence):
            continue
        for node in nodes:
            if not isinstance(node, Mapping):
                continue
            normalized = normalize_graphql_pr(node)
            raw_num = normalized.get("number")
            if isinstance(raw_num, bool) or not isinstance(raw_num, int) or raw_num <= 0:
                continue
            if raw_num in seen_numbers:
                continue
            seen_numbers.add(raw_num)
            prs.append(normalized)
    return prs


def build_blocker_batch_query(ref_numbers: Sequence[int]) -> str:
    """Build a batched GraphQL query checking `issueOrPullRequest(number: N)` states."""
    unique_nums = sorted(
        {n for n in ref_numbers if isinstance(n, int) and not isinstance(n, bool) and n > 0}
    )
    if not unique_nums:
        raise ValueError("ref_numbers must contain at least one positive integer")
    aliases = "\n".join(
        f"    r_{n}: issueOrPullRequest(number: {n}) {{\n"
        f"      __typename\n"
        f"      ... on Issue {{ state }}\n"
        f"      ... on PullRequest {{ state }}\n"
        f"    }}"
        for n in unique_nums
    )
    return (
        "query($owner: String!, $name: String!) {\n"
        "  repository(owner: $owner, name: $name) {\n"
        f"{aliases}\n"
        "  }\n"
        "}"
    )


def fetch_blocker_states_graphql(
    repo: str,
    ref_numbers: Sequence[int],
    *,
    known_open_refs: Sequence[int] | set[int] = (),
    batch_size: int = BLOCKER_BATCH_SIZE,
    run_cmd: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> dict[int, str]:
    """Resolve open/closed state for blocker issue/PR numbers via batched GraphQL (fail-closed).

    Refs already in `known_open_refs` are resolved locally as `"open"` with zero API calls.
    Remaining refs are queried in chunks of `batch_size` (default 100) using aliased
    `issueOrPullRequest(number: N)` fields. Any API error, missing node, or unrecognized
    state fails closed as `"open"`.
    """
    if batch_size <= 0:
        raise ValueError(f"batch_size must be positive, got {batch_size}")

    known_open: set[int] = {
        n for n in known_open_refs if isinstance(n, int) and not isinstance(n, bool) and n > 0
    }
    unique_refs = sorted(
        {n for n in ref_numbers if isinstance(n, int) and not isinstance(n, bool) and n > 0}
    )
    states: dict[int, str] = {}
    to_query: list[int] = []
    for ref_n in unique_refs:
        if ref_n in known_open:
            states[ref_n] = "open"
        else:
            to_query.append(ref_n)

    if not to_query:
        return states

    owner, name = _split_repo(repo)
    for start in range(0, len(to_query), batch_size):
        chunk = to_query[start : start + batch_size]
        query = build_blocker_batch_query(chunk)
        cmd = [
            "gh",
            "api",
            "graphql",
            "-f",
            f"owner={owner}",
            "-f",
            f"name={name}",
            "-f",
            f"query={query}",
        ]
        proc = run_cmd(cmd, capture_output=True, text=True, check=False)
        repo_data: Mapping[str, Any] | None = None
        if proc.returncode == 0:
            try:
                pages = _parse_json_stream(proc.stdout)
            except json.JSONDecodeError:
                pages = []
            if pages:
                data = pages[0].get("data")
                if isinstance(data, Mapping):
                    raw_repo = data.get("repository")
                    if isinstance(raw_repo, Mapping):
                        repo_data = raw_repo

        for ref_n in chunk:
            if repo_data is None:
                states[ref_n] = "open"
                continue
            node = repo_data.get(f"r_{ref_n}")
            if not isinstance(node, Mapping):
                # Fail-closed: missing or inaccessible ref is treated as open/blocked.
                states[ref_n] = "open"
                continue
            raw_state = str(node.get("state") or "").strip().upper()
            states[ref_n] = "closed" if raw_state in RESOLVED_BLOCKER_STATES else "open"

    return states


def resolve_open_blockers_by_pr(
    repo: str,
    prs: Sequence[Mapping[str, Any]],
    *,
    batch_size: int = BLOCKER_BATCH_SIZE,
    run_cmd: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> dict[int, list[int]]:
    """Extract and resolve still-open `Blocked by #N` / `Depends on #N` refs for all PRs."""
    refs_by_pr: dict[int, tuple[int, ...]] = {}
    known_open_prs: set[int] = set()
    all_refs: set[int] = set()

    for pr in prs:
        raw_num = pr.get("number")
        if isinstance(raw_num, bool) or not isinstance(raw_num, int) or raw_num <= 0:
            continue
        known_open_prs.add(raw_num)
        if pr.get("isCrossRepository") or pr.get("is_cross_repository"):
            continue
        refs = extract_blocked_by_refs(str(pr.get("body") or ""))
        if refs:
            refs_by_pr[raw_num] = refs
            all_refs.update(refs)

    if not all_refs:
        return {}

    states = fetch_blocker_states_graphql(
        repo,
        sorted(all_refs),
        known_open_refs=known_open_prs,
        batch_size=batch_size,
        run_cmd=run_cmd,
    )
    open_blockers_by_pr: dict[int, list[int]] = {}
    for pr_num in sorted(refs_by_pr):
        still_open = [
            ref_n for ref_n in refs_by_pr[pr_num] if states.get(ref_n, "open") != "closed"
        ]
        if still_open:
            open_blockers_by_pr[pr_num] = still_open
    return open_blockers_by_pr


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
    if isinstance(raw, Mapping) and isinstance(raw.get("nodes"), Sequence):
        raw = raw["nodes"]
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
        if str(rollup.get("state") or "").strip().upper() in FAILING_STATUS_STATES:
            return True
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


def select_git_fetch_candidates(
    prs: Sequence[Mapping[str, Any]],
    open_blockers_by_pr: Mapping[int, Sequence[int] | set[int]] | None = None,
    *,
    has_gate_change: bool = False,
    domino_mode: bool = True,
    cycle_member_prs: Sequence[int] | set[int] = (),
) -> tuple[int, ...]:
    """Select the minimal set of open PRs that require `git fetch` prior to Domino selection.

    - Always skips cross-repo PRs, draft PRs, cycle members, `CONFLICTING` PRs, and PRs
      with open blockers.
    - When `has_gate_change` is True, every remaining eligible PR needs `git fetch` to
      compute changed PR files and base-ancestor status for `--should-refresh`.
    - When `has_gate_change` is False and `domino_mode` is True, only Domino-eligible PRs
      whose `mergeStateStatus` is `UNKNOWN` or empty need pre-selection `git fetch` to
      confirm whether they are behind `TARGET_SHA` (PRs already reported as `BEHIND` do not
      need pre-selection fetch; only the final Domino-selected candidate(s) are fetched).
    - When neither `has_gate_change` nor `domino_mode` is True, no PRs need `git fetch`.
    """
    if not has_gate_change and not domino_mode:
        return ()

    blockers_map = open_blockers_by_pr or {}
    cycle_set: set[int] = {
        n for n in cycle_member_prs if isinstance(n, int) and not isinstance(n, bool) and n > 0
    }
    candidates: list[int] = []

    for pr in prs:
        raw_num = pr.get("number")
        if isinstance(raw_num, bool) or not isinstance(raw_num, int) or raw_num <= 0:
            continue

        is_draft = bool(pr.get("isDraft") or pr.get("is_draft")) or raw_num in cycle_set
        is_cross_repo = bool(pr.get("isCrossRepository") or pr.get("is_cross_repository"))
        mergeable = str(pr.get("mergeable") or "").strip().upper()
        merge_state = str(
            pr.get("mergeStateStatus") or pr.get("merge_state_status") or ""
        ).strip().upper()

        if is_draft or is_cross_repo:
            continue
        if mergeable == "CONFLICTING":
            continue
        if blockers_map.get(raw_num):
            continue

        if has_gate_change:
            candidates.append(raw_num)
            continue

        # No gate change: only Domino-eligible UNKNOWN/"" PRs need pre-selection git fetch.
        if merge_state == "DIRTY":
            continue
        if _extract_pr_labels(pr) & BLOCKING_LABELS:
            continue
        if merge_state == "UNSTABLE" or _has_failing_status_check(pr):
            continue
        if merge_state in {"UNKNOWN", ""}:
            candidates.append(raw_num)

    return tuple(sorted(set(candidates)))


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
    parser.add_argument("--fetch-open-prs", action="store_true")
    parser.add_argument("--resolve-blockers", action="store_true")
    parser.add_argument("--has-gate-change", action="store_true")
    parser.add_argument("--select-fetch-candidates", action="store_true")
    parser.add_argument("--should-refresh", action="store_true")
    parser.add_argument("--extract-blockers", action="store_true")
    parser.add_argument("--detect-cycles", action="store_true")
    parser.add_argument("--select-domino", action="store_true")
    parser.add_argument("--repo", default="")
    parser.add_argument("--base-branch", default="main")
    parser.add_argument("--batch-size", type=int, default=BLOCKER_BATCH_SIZE)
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

    if args.fetch_open_prs:
        fetched_prs = fetch_open_prs_graphql(args.repo, args.base_branch)
        print(json.dumps(fetched_prs))
        return 0

    if args.resolve_blockers:
        raw_prs = json.loads(sys.stdin.read() or "[]")
        prs_list = raw_prs if isinstance(raw_prs, list) else []
        open_blockers = resolve_open_blockers_by_pr(
            args.repo,
            prs_list,
            batch_size=args.batch_size,
        )
        print(json.dumps({str(k): v for k, v in open_blockers.items()}))
        return 0

    if args.has_gate_change:
        gate_files = git_diff_names(args.gate_base, args.gate_head, three_dot=False)
        gate = classify_gate_files(gate_files)
        print(
            json.dumps(
                {
                    "has_gate_change": bool(gate.scopes),
                    "scopes": list(gate.scopes),
                    "gate_files": list(gate.gate_files),
                }
            )
        )
        return 0

    if args.select_fetch_candidates:
        payload = json.loads(sys.stdin.read() or "{}")
        prs_raw = payload.get("prs") if isinstance(payload, dict) else []
        raw_blockers = payload.get("open_blockers_by_pr") if isinstance(payload, dict) else {}
        open_blockers_by_pr = _parse_open_blockers_map(raw_blockers)
        has_gate_change = (
            bool(payload.get("has_gate_change")) if isinstance(payload, dict) else False
        )
        domino_mode = bool(payload.get("domino_mode", True)) if isinstance(payload, dict) else True
        raw_cycle = payload.get("cycle_member_prs") if isinstance(payload, dict) else []
        cycle_members = (
            [int(x) for x in raw_cycle if isinstance(x, int) and not isinstance(x, bool)]
            if isinstance(raw_cycle, list)
            else []
        )
        candidates = select_git_fetch_candidates(
            prs_raw if isinstance(prs_raw, list) else [],
            open_blockers_by_pr=open_blockers_by_pr,
            has_gate_change=has_gate_change,
            domino_mode=domino_mode,
            cycle_member_prs=cycle_members,
        )
        print(json.dumps(list(candidates)))
        return 0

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
        cycle_members_map = select_cycle_members(cycles)
        print(
            json.dumps(
                {
                    "cycles": [list(cycle) for cycle in cycles],
                    "cycle_members": {
                        str(pr_num): list(cycle) for pr_num, cycle in cycle_members_map.items()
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
