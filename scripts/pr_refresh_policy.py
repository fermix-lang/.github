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
import fnmatch
import heapq
import json
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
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
        title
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
          pageInfo {
            hasNextPage
          }
          nodes {
            name
          }
        }
        files(first: 100) {
          pageInfo {
            hasNextPage
          }
          nodes {
            path
          }
        }
        commits(last: 1) {
          nodes {
            commit {
              statusCheckRollup {
                state
                contexts(first: 100) {
                  pageInfo {
                    hasNextPage
                  }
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

# Synced 5-condition seed-refresh exemption mirrored from auto_merge_policy.py
SEED_REFRESH_LABEL = "seed-refresh"
SEED_REFRESH_TITLE_PREFIX = "chore(seed):"
SEED_REFRESH_FILE = "bootstrap/seed/fermix1.c"
SEED_REFRESH_EXEMPT_LABELS: frozenset[str] = frozenset(
    {
        "review:deep",
        "impact:abi",
        "impact:seed",
        "seed-break-glass",
    }
)
HARD_BLOCKING_LABELS: frozenset[str] = BLOCKING_LABELS - SEED_REFRESH_EXEMPT_LABELS

ROOT_COUPLING_PATTERNS: tuple[str, ...] = (
    ".github/**",
    "CODEOWNERS",
    "pyproject.toml",
    "uv.lock",
    "TOOLCHAIN.toml",
    "SPEC.md",
    "docs/abi.md",
    "bootstrap/**",
    "runtime/**",
    "std/**",
)
DEFAULT_LEAF_LANES: frozenset[str] = frozenset({"tools_and_editor", "docs", "examples"})
TIER_PRIORITY: dict[str, int] = {
    "docs_only": 0,
    "leaf": 1,
    "root": 2,
}
DEFAULT_ROOT_AGING_THRESHOLD = 3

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

ACTIVE_CHECK_STATUSES: frozenset[str] = frozenset(
    {
        "IN_PROGRESS",
        "QUEUED",
        "PENDING",
        "WAITING",
        "REQUESTED",
    }
)

ACTIVE_STATUS_STATES: frozenset[str] = frozenset(
    {
        "PENDING",
        "EXPECTED",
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


@dataclass(frozen=True)
class PrDependencyGraph:
    internal_blockers: dict[int, tuple[int, ...]]
    external_blockers: dict[int, tuple[int, ...]]
    topo_order: tuple[int, ...]
    cycle_and_blocked: frozenset[int]
    depths: dict[int, int]
    downstream_count: dict[int, int]
    critical_path_len: dict[int, int]
    unhealthy_propagated: dict[int, str]
    effective_tiers: dict[int, str]


@dataclass(frozen=True)
class DominoSelection:
    selected: tuple[int, ...]
    reason: str
    tiers: dict[int, str]
    lanes: dict[int, tuple[str, ...]]
    depths: dict[int, int] = field(default_factory=dict)
    downstream_count: dict[int, int] = field(default_factory=dict)
    critical_path_len: dict[int, int] = field(default_factory=dict)
    effective_tiers: dict[int, str] = field(default_factory=dict)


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


def _connection_page_truncated(raw: Any) -> bool:
    """Return True when a GraphQL connection's `pageInfo.hasNextPage` is True."""
    if not isinstance(raw, Mapping):
        return False
    page_info = raw.get("pageInfo")
    if not isinstance(page_info, Mapping):
        return False
    return bool(page_info.get("hasNextPage"))


def _node_contexts_truncated(node: Mapping[str, Any]) -> bool:
    """Detect `statusCheckRollup.contexts.pageInfo.hasNextPage` truncation in either shape."""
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
    if not isinstance(rollup, Mapping):
        return False
    contexts = rollup.get("contexts")
    if isinstance(contexts, Mapping):
        return _connection_page_truncated(contexts)
    return _connection_page_truncated(rollup)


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

    raw_files = node.get("files")
    changed_files: list[str] = []
    file_nodes: Any = None
    if isinstance(raw_files, Mapping):
        file_nodes = raw_files.get("nodes")
    elif isinstance(raw_files, Sequence) and not isinstance(raw_files, str | bytes):
        file_nodes = raw_files
    if isinstance(file_nodes, Sequence) and not isinstance(file_nodes, str | bytes):
        for entry in file_nodes:
            if isinstance(entry, Mapping):
                path = str(entry.get("path") or "").strip()
                if path:
                    changed_files.append(path)
            elif isinstance(entry, str) and entry.strip():
                changed_files.append(entry.strip())

    auto_merge_req = node.get("autoMergeRequest")
    result: dict[str, Any] = {
        "number": node.get("number"),
        "title": str(node.get("title") or ""),
        "headRefName": str(node.get("headRefName") or ""),
        "headRefOid": str(node.get("headRefOid") or ""),
        "isCrossRepository": bool(node.get("isCrossRepository")),
        "isDraft": bool(node.get("isDraft")),
        "mergeable": str(node.get("mergeable") or "UNKNOWN"),
        "mergeStateStatus": str(node.get("mergeStateStatus") or ""),
        "body": str(node.get("body") or ""),
        "autoMergeRequest": dict(auto_merge_req) if isinstance(auto_merge_req, Mapping) else None,
        "labels": labels_list,
        "labels_truncated": _connection_page_truncated(raw_labels),
        "files_truncated": _connection_page_truncated(raw_files),
        "contexts_truncated": _node_contexts_truncated(node),
        "statusCheckRollup": _extract_graphql_status_rollup(node),
    }
    if file_nodes is not None:
        result["changed_files"] = changed_files
    return result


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


def analyze_pr_dependency_graph(
    prs: Sequence[Mapping[str, Any]],
    open_blockers_by_pr: Mapping[int, Sequence[int] | set[int]] | None = None,
    *,
    raw_tiers: Mapping[int, str] | None = None,
    unhealthy_prs: Mapping[int, str] | set[int] | None = None,
) -> PrDependencyGraph:
    """Build and analyze the explicit open-PR dependency DAG using Kahn's algorithm.

    - Splits `open_blockers_by_pr` into `internal_blockers` (in open PR set, keeping
      self-loops so Kahn catches them as cycles) and `external_blockers` (not in open
      PR set, e.g. open issues or external refs).
    - Runs O(V + E) Kahn topological sort with deterministic min-heap tie-breaking by
      PR number. Nodes whose in-degree never reaches 0 go into `cycle_and_blocked`.
    - Forward pass computes strictly monotone `depths` (`depths[u] < depths[v]`),
      monotonic fail-closed `effective_tiers` (by `TIER_PRIORITY`), and transitive
      `unhealthy_propagated` (`"external-blockers"` or `"upstream-unhealthy"`).
    - Reverse pass computes `critical_path_len` and diamond-safe `downstream_count`
      (distinct transitive downstream open PRs via set union).
    """
    open_pr_nums = sorted(
        {
            raw_num
            for pr in prs
            if isinstance((raw_num := pr.get("number")), int)
            and not isinstance(raw_num, bool)
            and raw_num > 0
        }
    )
    open_pr_set = set(open_pr_nums)
    blockers_map = open_blockers_by_pr or {}

    unhealthy_set: set[int] = set()
    if isinstance(unhealthy_prs, Mapping | set | frozenset):
        for k in unhealthy_prs:
            if isinstance(k, int) and not isinstance(k, bool) and k > 0:
                unhealthy_set.add(k)

    internal_blockers: dict[int, tuple[int, ...]] = {}
    external_blockers: dict[int, tuple[int, ...]] = {}
    dependents: dict[int, list[int]] = {n: [] for n in open_pr_nums}
    indegree: dict[int, int] = {n: 0 for n in open_pr_nums}

    for v in open_pr_nums:
        raw_deps = blockers_map.get(v, ())
        cleaned = sorted(
            {d for d in raw_deps if isinstance(d, int) and not isinstance(d, bool) and d > 0}
        )
        ib = tuple(d for d in cleaned if d in open_pr_set)
        eb = tuple(d for d in cleaned if d not in open_pr_set)
        internal_blockers[v] = ib
        external_blockers[v] = eb
        indegree[v] = len(ib)
        for u in ib:
            dependents[u].append(v)

    # Kahn's topological sort with deterministic min-heap tie-breaking.
    ready: list[int] = [n for n in open_pr_nums if indegree[n] == 0]
    heapq.heapify(ready)
    topo_list: list[int] = []
    while ready:
        u = heapq.heappop(ready)
        topo_list.append(u)
        for v in dependents[u]:
            indegree[v] -= 1
            if indegree[v] == 0:
                heapq.heappush(ready, v)

    topo_order = tuple(topo_list)
    cycle_and_blocked = frozenset(open_pr_set - set(topo_list))

    # Forward pass along topological order.
    depths: dict[int, int] = {}
    effective_tiers: dict[int, str] = {}
    unhealthy_propagated: dict[int, str] = {}

    for v in topo_order:
        ib = internal_blockers[v]
        depths[v] = 0 if not ib else 1 + max(depths[u] for u in ib)

        base_tier = raw_tiers.get(v) if raw_tiers is not None else None
        best_tier = base_tier if base_tier in TIER_PRIORITY else "root"
        best_rank = TIER_PRIORITY[best_tier]
        for u in ib:
            u_tier = effective_tiers[u]
            u_rank = TIER_PRIORITY.get(u_tier, 2)
            if u_rank > best_rank:
                best_tier = u_tier
                best_rank = u_rank
        effective_tiers[v] = best_tier

        if external_blockers[v]:
            unhealthy_propagated[v] = "external-blockers"
        elif any(u in unhealthy_set or u in unhealthy_propagated for u in ib):
            unhealthy_propagated[v] = "upstream-unhealthy"

    # Reverse pass along reversed topological order.
    critical_path_len: dict[int, int] = {}
    downstream_count: dict[int, int] = {}
    reachable: dict[int, set[int]] = {}

    for u in reversed(topo_order):
        valid_deps = [v for v in dependents[u] if v in critical_path_len]
        if not valid_deps:
            critical_path_len[u] = 0
            reachable[u] = set()
            downstream_count[u] = 0
        else:
            critical_path_len[u] = 1 + max(critical_path_len[v] for v in valid_deps)
            desc: set[int] = set()
            for v in valid_deps:
                desc.add(v)
                desc.update(reachable[v])
            reachable[u] = desc
            downstream_count[u] = len(desc)

    return PrDependencyGraph(
        internal_blockers=internal_blockers,
        external_blockers=external_blockers,
        topo_order=topo_order,
        cycle_and_blocked=cycle_and_blocked,
        depths=depths,
        downstream_count=downstream_count,
        critical_path_len=critical_path_len,
        unhealthy_propagated=unhealthy_propagated,
        effective_tiers=effective_tiers,
    )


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
    """Return True if `statusCheckRollup` contains any completed failing/errored check.

    Fail-closed: truncated `contexts(first: 100)` connections are treated as failing.
    """
    if _is_contexts_truncated(pr):
        return True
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


def _has_active_status_check(pr: Mapping[str, Any]) -> bool:
    """Return True if `statusCheckRollup` has active checks and zero failing checks.

    A PR with any failing check is never treated as active (head-failure failover).
    """
    if _has_failing_status_check(pr):
        return False
    rollup = pr.get("statusCheckRollup")
    if rollup is None:
        rollup = pr.get("status_check_rollup")
    if isinstance(rollup, Mapping):
        if str(rollup.get("state") or "").strip().upper() in ACTIVE_STATUS_STATES:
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
        status = str(item.get("status") or "").strip().upper()
        if status in ACTIVE_CHECK_STATUSES:
            return True
        state = str(item.get("state") or "").strip().upper()
        if state in ACTIVE_STATUS_STATES:
            return True
    return False


def _normalize_repo_path(path: str) -> str:
    clean = path.strip().replace("\\", "/")
    while clean.startswith("./"):
        clean = clean[2:]
    return clean


def _glob_matches(path: str, pattern: str) -> bool:
    """Match a normalized repo-relative path against a ci-routes glob pattern."""
    norm_path = _normalize_repo_path(path)
    norm_pat = _normalize_repo_path(pattern)
    if not norm_path or not norm_pat:
        return False
    if norm_pat.endswith("/**"):
        prefix = norm_pat[:-3]
        return norm_path == prefix or norm_path.startswith(prefix + "/")
    if "/**" in norm_pat or "**/" in norm_pat:
        escaped = re.escape(norm_pat)
        escaped = escaped.replace(r"\*\*/", "(?:.*/)?")
        escaped = escaped.replace(r"/\*\*", "(?:/.*)?")
        escaped = escaped.replace(r"\*", "[^/]*")
        escaped = escaped.replace(r"\?", "[^/]")
        return re.fullmatch(escaped, norm_path) is not None
    return fnmatch.fnmatchcase(norm_path, norm_pat)


def load_ci_routes(routes_path: str | Path = ".github/ci-routes.json") -> dict[str, Any] | None:
    """Load caller repository's `.github/ci-routes.json`, failing closed to None."""
    path = Path(routes_path)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    lanes = data.get("lanes")
    if lanes is not None and not isinstance(lanes, dict):
        return None
    return data


def _is_files_truncated(pr: Mapping[str, Any]) -> bool:
    return bool(pr.get("files_truncated") or pr.get("filesTruncated"))


def _is_labels_truncated(pr: Mapping[str, Any]) -> bool:
    return bool(pr.get("labels_truncated") or pr.get("labelsTruncated"))


def _is_contexts_truncated(pr: Mapping[str, Any]) -> bool:
    return bool(pr.get("contexts_truncated") or pr.get("contextsTruncated"))


def _extract_pr_changed_files(
    pr: Mapping[str, Any],
    pr_num: int,
    changed_files_by_pr: Mapping[int, Sequence[str] | set[str]] | None = None,
) -> tuple[str, ...] | None:
    """Resolve normalized changed file paths for a PR, or None if unavailable/truncated.

    Fail-closed: `files(first: 100)` truncation yields None so callers classify the PR
    as `root` and refuse leaf-batch/seed-refresh fast paths.
    """
    if _is_files_truncated(pr):
        return None
    raw: Any = None
    if changed_files_by_pr is not None and pr_num in changed_files_by_pr:
        raw = changed_files_by_pr[pr_num]
    elif "changed_files" in pr and pr["changed_files"] is not None:
        raw = pr["changed_files"]
    elif "files" in pr and pr["files"] is not None:
        files_val = pr["files"]
        if isinstance(files_val, Mapping) and isinstance(files_val.get("nodes"), Sequence):
            raw = files_val["nodes"]
        else:
            raw = files_val
    if raw is None or isinstance(raw, str | bytes):
        return None
    if not isinstance(raw, Sequence | set | frozenset):
        return None
    cleaned: set[str] = set()
    for item in raw:
        if isinstance(item, Mapping):
            candidate = _normalize_repo_path(str(item.get("path") or ""))
        elif isinstance(item, str):
            candidate = _normalize_repo_path(item)
        else:
            continue
        if candidate:
            cleaned.add(candidate)
    return tuple(sorted(cleaned))


def is_seed_refresh_exempt_pr(
    pr: Mapping[str, Any],
    changed_files: Sequence[str] | set[str] | None = None,
) -> bool:
    """Return True if a PR satisfies the 5-condition seed-refresh exemption for Domino.

    Mirrors `auto_merge_policy.py`:
    1. Same-repository, non-draft PR.
    2. Carries `seed-refresh` label.
    3. Title starts with `chore(seed):`.
    4. Changed files are strictly `bootstrap/seed/fermix1.c` (fails closed if missing).
    5. Carries zero hard-blocking labels (`do-not-merge`, `status:blocked`,
       `human:architecture`, `stage0-break-glass`, `impact:tcb`).
    """
    if bool(pr.get("isDraft") or pr.get("is_draft")):
        return False
    if bool(pr.get("isCrossRepository") or pr.get("is_cross_repository")):
        return False
    if (
        _is_files_truncated(pr)
        or _is_labels_truncated(pr)
        or _is_contexts_truncated(pr)
    ):
        return False
    labels = _extract_pr_labels(pr)
    if SEED_REFRESH_LABEL not in labels:
        return False
    if labels & HARD_BLOCKING_LABELS:
        return False
    title = str(pr.get("title") or "").strip().lower()
    if not title.startswith(SEED_REFRESH_TITLE_PREFIX):
        return False

    if changed_files is None:
        raw_num = pr.get("number")
        pr_num = raw_num if isinstance(raw_num, int) and not isinstance(raw_num, bool) else 0
        resolved_files = _extract_pr_changed_files(pr, pr_num)
    else:
        resolved_files = tuple(
            sorted(
                {
                    _normalize_repo_path(f)
                    for f in changed_files
                    if f and _normalize_repo_path(f)
                }
            )
        )
    if resolved_files is None:
        return False
    return set(resolved_files) == {SEED_REFRESH_FILE}


def _effective_blocking_labels(
    pr: Mapping[str, Any],
    changed_files: Sequence[str] | set[str] | None = None,
) -> set[str]:
    """Return effective blocking labels after applying the 5-condition seed-refresh exemption.

    Fail-closed: truncated `labels(last: 100)` or `contexts(last: 100)` connections are
    treated as blocking so incomplete GraphQL data can never bypass the gate.
    """
    if _is_labels_truncated(pr) or _is_contexts_truncated(pr):
        return set(BLOCKING_LABELS)
    hit = _extract_pr_labels(pr) & BLOCKING_LABELS
    if hit and is_seed_refresh_exempt_pr(pr, changed_files=changed_files):
        return hit - SEED_REFRESH_EXEMPT_LABELS
    return hit


def classify_pr_tier_and_lanes(
    changed_files: Sequence[str] | set[str] | None,
    ci_routes: Mapping[str, Any] | None,
    *,
    files_truncated: bool = False,
) -> tuple[str, tuple[str, ...]]:
    """Classify a PR into `docs_only`, `leaf`, or `root` and compute triggered non-always lanes.

    Fails closed to `("root", ())` when routes or changed files are missing/empty, and
    treats truncated GraphQL `files` lists as `root`.
    """
    if ci_routes is None or not isinstance(ci_routes, Mapping) or changed_files is None:
        return ("root", ())
    if files_truncated:
        return ("root", ())

    clean_files = sorted(
        {_normalize_repo_path(f) for f in changed_files if f and _normalize_repo_path(f)}
    )
    if not clean_files:
        return ("root", ())

    raw_always_full = ci_routes.get("always_full_paths")
    always_full_patterns: tuple[str, ...] = (
        tuple(str(p) for p in raw_always_full if isinstance(p, str) and p.strip())
        if isinstance(raw_always_full, Sequence) and not isinstance(raw_always_full, str | bytes)
        else ()
    )
    raw_docs_patterns = ci_routes.get("docs_only_patterns")
    docs_patterns: tuple[str, ...] = (
        tuple(str(p) for p in raw_docs_patterns if isinstance(p, str) and p.strip())
        if isinstance(raw_docs_patterns, Sequence)
        and not isinstance(raw_docs_patterns, str | bytes)
        else ()
    )
    raw_lanes = ci_routes.get("lanes")
    lanes_map: Mapping[str, Any] = raw_lanes if isinstance(raw_lanes, Mapping) else {}

    triggered_lanes: list[str] = []
    for lane_name, lane_cfg in lanes_map.items():
        if not isinstance(lane_cfg, Mapping) or bool(lane_cfg.get("always")):
            continue
        raw_patterns = lane_cfg.get("patterns")
        if not isinstance(raw_patterns, Sequence) or isinstance(raw_patterns, str | bytes):
            continue
        patterns = [str(p) for p in raw_patterns if isinstance(p, str) and p.strip()]
        if any(_glob_matches(f, pat) for f in clean_files for pat in patterns):
            triggered_lanes.append(str(lane_name))
    sorted_lanes = tuple(sorted(set(triggered_lanes)))

    if any(_glob_matches(f, pat) for f in clean_files for pat in always_full_patterns):
        return ("root", sorted_lanes)

    # Root-coupling patterns must be evaluated before docs_only so high-risk contract
    # docs such as `docs/abi.md` cannot be short-circuited into the docs fast lane.
    if any(_glob_matches(f, pat) for f in clean_files for pat in ROOT_COUPLING_PATTERNS):
        return ("root", sorted_lanes)

    if docs_patterns and all(
        any(_glob_matches(f, pat) for pat in docs_patterns) for f in clean_files
    ):
        return ("docs_only", sorted_lanes)

    if not sorted_lanes:
        return ("root", ())

    for lane_name in sorted_lanes:
        lane_cfg = lanes_map.get(lane_name)
        if not isinstance(lane_cfg, Mapping):
            return ("root", sorted_lanes)
        raw_tier = lane_cfg.get("tier")
        if raw_tier is not None and str(raw_tier).strip():
            if str(raw_tier).strip().lower() != "leaf":
                return ("root", sorted_lanes)
        elif lane_name not in DEFAULT_LEAF_LANES:
            return ("root", sorted_lanes)

    return ("leaf", sorted_lanes)


def select_git_fetch_candidates(
    prs: Sequence[Mapping[str, Any]],
    open_blockers_by_pr: Mapping[int, Sequence[int] | set[int]] | None = None,
    *,
    has_gate_change: bool = False,
    domino_mode: bool = True,
    cycle_member_prs: Sequence[int] | set[int] = (),
    changed_files_by_pr: Mapping[int, Sequence[str] | set[str]] | None = None,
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
        pr_files = _extract_pr_changed_files(pr, raw_num, changed_files_by_pr)
        if _effective_blocking_labels(pr, changed_files=pr_files):
            continue
        if merge_state == "UNSTABLE" or _has_failing_status_check(pr):
            continue
        if merge_state in {"UNKNOWN", ""}:
            candidates.append(raw_num)

    return tuple(sorted(set(candidates)))


def count_consecutive_fast_merges(
    commit_file_lists: Sequence[Sequence[str]],
    ci_routes: Mapping[str, Any] | None,
) -> int:
    """Count consecutive recent commits classified as `docs_only` or `leaf`.

    Stops at the first `root` commit or empty commit (or immediately returns 0 when
    `ci_routes` is missing).
    """
    if ci_routes is None:
        return 0
    count = 0
    for files in commit_file_lists:
        if not files:
            break
        tier, _ = classify_pr_tier_and_lanes(files, ci_routes)
        if tier in {"docs_only", "leaf"}:
            count += 1
        else:
            break
    return count


def count_consecutive_fast_merges_git(
    base_ref: str,
    ci_routes: Mapping[str, Any] | None,
    max_commits: int = 10,
    *,
    run_cmd: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> int:
    """Count consecutive recent `docs_only`/`leaf` first-parent commits on `base_ref`."""
    if not base_ref or max_commits <= 0 or ci_routes is None:
        return 0
    cmd = [
        "git",
        "log",
        "-n",
        str(max_commits),
        "--first-parent",
        "--name-only",
        "--pretty=format:__COMMIT__%H",
        base_ref,
    ]
    proc = run_cmd(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return 0

    commit_file_lists: list[list[str]] = []
    current_files: list[str] = []
    in_commit = False
    for raw_line in proc.stdout.splitlines():
        line = raw_line.strip()
        if line.startswith("__COMMIT__"):
            if in_commit:
                commit_file_lists.append(current_files)
            current_files = []
            in_commit = True
            continue
        if in_commit and line:
            current_files.append(line)
    if in_commit:
        commit_file_lists.append(current_files)

    return count_consecutive_fast_merges(commit_file_lists, ci_routes)


def select_domino_plan(
    prs: Sequence[Mapping[str, Any]],
    open_blockers_by_pr: Mapping[int, Sequence[int] | set[int]] | None = None,
    max_domino_refreshes: int = 1,
    behind_prs: Sequence[int] | set[int] | None = None,
    *,
    ci_routes: Mapping[str, Any] | None = None,
    changed_files_by_pr: Mapping[int, Sequence[str] | set[str]] | None = None,
    max_leaf_batch: int | None = None,
    leaf_batch_mode: bool = False,
    consecutive_fast_merges: int = 0,
    root_aging_threshold: int = DEFAULT_ROOT_AGING_THRESHOLD,
) -> DominoSelection:
    """Select next Domino refresh target(s) with DAG priority, aging, failover, and batching.

    1. Applies the 5-condition `seed-refresh` exemption before skipping blocking labels.
    2. Computes `analyze_pr_dependency_graph` across all open PRs using raw tiers and
       directly unhealthy PRs.
    3. Restricts eligible candidates to healthy `depth == 0` PRs (no open internal or
       external blockers, not in `cycle_and_blocked`).
    4. Checks up-to-date eligible open PRs: if any Root PR has active checks (and zero
       failing checks), returns `selected=()` with `reason="root-in-flight"`. Failed
       up-to-date PRs do NOT block advancement (head-failure failover).
    5. Sorts eligible `BEHIND` PRs by
       `(tier_rank, -critical_path_len, -downstream_count, not auto_merge, pr_number)`
       so `docs_only` (0) and `leaf` (1) drain before `root` (2), and within a tier,
       PRs blocking longer dependency chains / more downstream PRs drain first.
    6. Weighted root aging: when `root_aging_threshold > 0`, any eligible `BEHIND`
       Root PR with `downstream_count > 0` uses effective threshold
       `max(1, root_aging_threshold // 2)` and promotes the top weighted-aged Root PR
       ordered by `(-critical_path_len, -downstream_count, not auto_merge, pr_number)`
       with `reason="root-aging-promoted"`. Unblocked roots still use
       `root_aging_threshold`.
    7. When `leaf_batch_mode` is True (or `max_leaf_batch > 1`) and the top candidate is
       `docs_only` or `leaf`, greedily selects up to `max_leaf_batch` pairwise
       file-disjoint AND lane-disjoint Leaf/Docs PRs. Root PRs remain `batch_size = 1`.
    """
    if max_domino_refreshes <= 0:
        return DominoSelection(selected=(), reason="disabled", tiers={}, lanes={})

    behind_set: set[int] = {
        n
        for n in (behind_prs or ())
        if isinstance(n, int) and not isinstance(n, bool) and n > 0
    }
    raw_tiers: dict[int, str] = {}
    tiers_map: dict[int, str] = {}
    lanes_map: dict[int, tuple[str, ...]] = {}
    files_map: dict[int, frozenset[str]] = {}
    unhealthy_prs: dict[int, str] = {}
    pr_by_num: list[tuple[int, Mapping[str, Any]]] = []

    for pr in prs:
        raw_num = pr.get("number")
        if isinstance(raw_num, bool) or not isinstance(raw_num, int) or raw_num <= 0:
            continue
        pr_by_num.append((raw_num, pr))

        is_draft = bool(pr.get("isDraft") or pr.get("is_draft"))
        is_cross_repo = bool(pr.get("isCrossRepository") or pr.get("is_cross_repository"))
        mergeable = str(pr.get("mergeable") or "").strip().upper()
        merge_state = str(
            pr.get("mergeStateStatus") or pr.get("merge_state_status") or ""
        ).strip().upper()
        pr_files = _extract_pr_changed_files(pr, raw_num, changed_files_by_pr)

        if is_draft:
            unhealthy_prs[raw_num] = "draft"
        elif is_cross_repo:
            unhealthy_prs[raw_num] = "cross-repo"
        elif mergeable == "CONFLICTING" or merge_state == "DIRTY":
            unhealthy_prs[raw_num] = "conflicting"
        elif _effective_blocking_labels(pr, changed_files=pr_files):
            unhealthy_prs[raw_num] = "blocking-label"
        elif merge_state == "UNSTABLE" or _has_failing_status_check(pr):
            unhealthy_prs[raw_num] = "failing-check"

        tier, lanes = classify_pr_tier_and_lanes(
            pr_files,
            ci_routes,
            files_truncated=_is_files_truncated(pr),
        )
        raw_tiers[raw_num] = tier
        if raw_num not in unhealthy_prs:
            tiers_map[raw_num] = tier
            lanes_map[raw_num] = lanes
            files_map[raw_num] = frozenset(pr_files or ())

    dep_graph = analyze_pr_dependency_graph(
        prs,
        open_blockers_by_pr,
        raw_tiers=raw_tiers,
        unhealthy_prs=unhealthy_prs,
    )

    behind_candidates: list[tuple[int, int, int, bool, int]] = []
    for raw_num, pr in pr_by_num:
        if raw_num in unhealthy_prs:
            continue
        if raw_num in dep_graph.cycle_and_blocked:
            tiers_map.pop(raw_num, None)
            lanes_map.pop(raw_num, None)
            continue
        if dep_graph.external_blockers.get(raw_num):
            tiers_map.pop(raw_num, None)
            lanes_map.pop(raw_num, None)
            continue
        if dep_graph.depths.get(raw_num) != 0:
            tiers_map.pop(raw_num, None)
            lanes_map.pop(raw_num, None)
            continue

        tier = tiers_map.get(raw_num, "root")
        merge_state = str(
            pr.get("mergeStateStatus") or pr.get("merge_state_status") or ""
        ).strip().upper()
        is_git_behind = raw_num in behind_set or bool(pr.get("is_behind"))
        is_explicitly_up_to_date = (
            merge_state not in {"BEHIND", "UNKNOWN", ""}
            or pr.get("is_behind") is False
        )
        is_behind = merge_state == "BEHIND" or (merge_state in {"UNKNOWN", ""} and is_git_behind)
        if not is_behind:
            # In-flight Root protection: pause Domino if an up-to-date eligible Root PR
            # has active checks and zero failures.
            if is_explicitly_up_to_date and tier == "root" and _has_active_status_check(pr):
                return DominoSelection(
                    selected=(),
                    reason="root-in-flight",
                    tiers=tiers_map,
                    lanes=lanes_map,
                    depths=dep_graph.depths,
                    downstream_count=dep_graph.downstream_count,
                    critical_path_len=dep_graph.critical_path_len,
                    effective_tiers=dep_graph.effective_tiers,
                )
            continue

        auto_merge = bool(pr.get("auto_merge") or pr.get("autoMergeRequest"))
        cp = dep_graph.critical_path_len.get(raw_num, 0)
        ds = dep_graph.downstream_count.get(raw_num, 0)
        behind_candidates.append(
            (TIER_PRIORITY.get(tier, 2), -cp, -ds, not auto_merge, raw_num)
        )

    if not behind_candidates:
        return DominoSelection(
            selected=(),
            reason="no-eligible-behind",
            tiers=tiers_map,
            lanes=lanes_map,
            depths=dep_graph.depths,
            downstream_count=dep_graph.downstream_count,
            critical_path_len=dep_graph.critical_path_len,
            effective_tiers=dep_graph.effective_tiers,
        )

    behind_candidates.sort()

    if root_aging_threshold > 0:
        weighted_threshold = max(1, root_aging_threshold // 2)
        weighted_roots: list[tuple[int, int, bool, int]] = []
        all_roots: list[tuple[int, int, bool, int]] = []
        for _, neg_cp, neg_ds, not_auto, pr_num in behind_candidates:
            if tiers_map.get(pr_num, "root") == "root":
                entry = (neg_cp, neg_ds, not_auto, pr_num)
                all_roots.append(entry)
                if -neg_ds > 0:
                    weighted_roots.append(entry)
        if weighted_roots and consecutive_fast_merges >= weighted_threshold:
            weighted_roots.sort()
            return DominoSelection(
                selected=(weighted_roots[0][3],),
                reason="root-aging-promoted",
                tiers=tiers_map,
                lanes=lanes_map,
                depths=dep_graph.depths,
                downstream_count=dep_graph.downstream_count,
                critical_path_len=dep_graph.critical_path_len,
                effective_tiers=dep_graph.effective_tiers,
            )
        if all_roots and consecutive_fast_merges >= root_aging_threshold:
            all_roots.sort()
            return DominoSelection(
                selected=(all_roots[0][3],),
                reason="root-aging-promoted",
                tiers=tiers_map,
                lanes=lanes_map,
                depths=dep_graph.depths,
                downstream_count=dep_graph.downstream_count,
                critical_path_len=dep_graph.critical_path_len,
                effective_tiers=dep_graph.effective_tiers,
            )

    use_leaf_batch = leaf_batch_mode or (max_leaf_batch is not None and max_leaf_batch > 1)
    if not use_leaf_batch:
        selected = tuple(pr_num for _, _, _, _, pr_num in behind_candidates[:max_domino_refreshes])
        top_tier = tiers_map.get(selected[0], "root")
        reason = f"{top_tier}-single" if len(selected) == 1 else "domino-batch"
        return DominoSelection(
            selected=selected,
            reason=reason,
            tiers=tiers_map,
            lanes=lanes_map,
            depths=dep_graph.depths,
            downstream_count=dep_graph.downstream_count,
            critical_path_len=dep_graph.critical_path_len,
            effective_tiers=dep_graph.effective_tiers,
        )

    top_pr = behind_candidates[0][4]
    top_tier = tiers_map.get(top_pr, "root")
    if top_tier == "root":
        return DominoSelection(
            selected=(top_pr,),
            reason="root-single",
            tiers=tiers_map,
            lanes=lanes_map,
            depths=dep_graph.depths,
            downstream_count=dep_graph.downstream_count,
            critical_path_len=dep_graph.critical_path_len,
            effective_tiers=dep_graph.effective_tiers,
        )

    batch_limit = max(1, max_leaf_batch if max_leaf_batch is not None else max_domino_refreshes)
    selected_list: list[int] = []
    used_files: set[str] = set()
    used_lanes: set[str] = set()

    for _, _, _, _, pr_num in behind_candidates:
        tier = tiers_map.get(pr_num, "root")
        if tier == "root":
            continue
        pr_file_set = files_map.get(pr_num, frozenset())
        pr_lane_set = set(lanes_map.get(pr_num, ()))
        if pr_file_set & used_files:
            continue
        if pr_lane_set & used_lanes:
            continue
        selected_list.append(pr_num)
        used_files.update(pr_file_set)
        used_lanes.update(pr_lane_set)
        if len(selected_list) >= batch_limit:
            break

    reason = "leaf-batch" if len(selected_list) > 1 else f"{top_tier}-single"
    return DominoSelection(
        selected=tuple(selected_list),
        reason=reason,
        tiers=tiers_map,
        lanes=lanes_map,
        depths=dep_graph.depths,
        downstream_count=dep_graph.downstream_count,
        critical_path_len=dep_graph.critical_path_len,
        effective_tiers=dep_graph.effective_tiers,
    )


def select_domino_refresh_targets(
    prs: Sequence[Mapping[str, Any]],
    open_blockers_by_pr: Mapping[int, Sequence[int] | set[int]] | None = None,
    max_domino_refreshes: int = 1,
    behind_prs: Sequence[int] | set[int] | None = None,
    *,
    ci_routes: Mapping[str, Any] | None = None,
    changed_files_by_pr: Mapping[int, Sequence[str] | set[str]] | None = None,
    max_leaf_batch: int | None = None,
    leaf_batch_mode: bool = False,
    consecutive_fast_merges: int = 0,
    root_aging_threshold: int = DEFAULT_ROOT_AGING_THRESHOLD,
) -> tuple[int, ...]:
    """Select at most `max_domino_refreshes` eligible BEHIND PRs in deterministic Domino order.

    Backward-compatible wrapper around `select_domino_plan`.
    """
    return select_domino_plan(
        prs,
        open_blockers_by_pr=open_blockers_by_pr,
        max_domino_refreshes=max_domino_refreshes,
        behind_prs=behind_prs,
        ci_routes=ci_routes,
        changed_files_by_pr=changed_files_by_pr,
        max_leaf_batch=max_leaf_batch,
        leaf_batch_mode=leaf_batch_mode,
        consecutive_fast_merges=consecutive_fast_merges,
        root_aging_threshold=root_aging_threshold,
    ).selected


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
    parser.add_argument("--ci-routes", default="")
    parser.add_argument("--max-leaf-batch", type=int, default=None)
    parser.add_argument("--leaf-batch-mode", action="store_true")
    parser.add_argument("--consecutive-fast-merges", type=int, default=None)
    parser.add_argument(
        "--root-aging-threshold",
        type=int,
        default=DEFAULT_ROOT_AGING_THRESHOLD,
    )
    parser.add_argument("--count-fast-merges-ref", default="")
    parser.add_argument("--with-reason", action="store_true")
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
        ci_routes: dict[str, Any] | None = None
        if isinstance(payload, dict) and isinstance(payload.get("ci_routes"), dict):
            ci_routes = payload["ci_routes"]
        elif args.ci_routes:
            ci_routes = load_ci_routes(args.ci_routes)

        changed_files_by_pr: dict[int, list[str]] | None = None
        raw_changed = payload.get("changed_files_by_pr") if isinstance(payload, dict) else None
        if isinstance(raw_changed, dict):
            changed_files_by_pr = {}
            for k, v in raw_changed.items():
                if str(k).isdigit() and isinstance(v, list):
                    changed_files_by_pr[int(k)] = [str(f) for f in v if isinstance(f, str)]

        max_leaf_batch: int | None = (
            int(payload["max_leaf_batch"])
            if isinstance(payload, dict) and payload.get("max_leaf_batch") is not None
            else args.max_leaf_batch
        )
        leaf_batch_mode = bool(
            (isinstance(payload, dict) and payload.get("leaf_batch_mode")) or args.leaf_batch_mode
        )
        root_aging_threshold = (
            int(payload["root_aging_threshold"])
            if isinstance(payload, dict) and payload.get("root_aging_threshold") is not None
            else args.root_aging_threshold
        )
        if isinstance(payload, dict) and payload.get("consecutive_fast_merges") is not None:
            consecutive_fast_merges = int(payload["consecutive_fast_merges"])
        elif args.consecutive_fast_merges is not None:
            consecutive_fast_merges = args.consecutive_fast_merges
        elif args.count_fast_merges_ref:
            consecutive_fast_merges = count_consecutive_fast_merges_git(
                args.count_fast_merges_ref,
                ci_routes,
            )
        else:
            consecutive_fast_merges = 0
        with_reason = bool(
            (isinstance(payload, dict) and payload.get("with_reason")) or args.with_reason
        )

        plan = select_domino_plan(
            prs if isinstance(prs, list) else [],
            open_blockers_by_pr=open_blockers_by_pr,
            max_domino_refreshes=limit,
            behind_prs=behind_prs,
            ci_routes=ci_routes,
            changed_files_by_pr=changed_files_by_pr,
            max_leaf_batch=max_leaf_batch,
            leaf_batch_mode=leaf_batch_mode,
            consecutive_fast_merges=consecutive_fast_merges,
            root_aging_threshold=root_aging_threshold,
        )
        if with_reason:
            print(
                json.dumps(
                    {
                        "selected": list(plan.selected),
                        "reason": plan.reason,
                        "tiers": {str(k): v for k, v in plan.tiers.items()},
                        "lanes": {str(k): list(v) for k, v in plan.lanes.items()},
                    }
                )
            )
        else:
            print(json.dumps(list(plan.selected)))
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
