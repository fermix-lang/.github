#!/usr/bin/env python3
"""Domino v3 Order-Ideal (Chain + Orthogonal Chain) Integration-Branch Batching engine.

Standalone, zero-dependency policy and git-worktree builder that:
1. Analyzes the candidate PR dependency DAG via Kahn's algorithm, splitting
   blockers into internal (in-candidate) vs. external (fail-closed rejected).
   Propagates `upstream-unhealthy` transitively to enforce Order-Ideal closure
   and computes monotonic fail-closed `effective_tier` across ancestors.
2. Groups healthy candidates into dependency units (single PRs or weakly
   connected chains/Order Ideals). Within a unit, overlapping files and lanes
   are allowed and ordered strictly topologically by `(depth, pr_number)`.
   Between `docs_only`/`leaf` units, strict pairwise file disjointness
   (F_i ∩ F_j = ∅) and non-`always` CI lane disjointness (L_i ∩ L_j = ∅) are
   enforced. Multi-PR `root` chains may run alone when `allow_root_chains=True`
   and `root_in_flight=False`.
3. Builds an ephemeral integration branch (`domino/leaf-batch-<short_sha>`) in
   an isolated temporary worktree by cleanly merging each selected PR head in
   exact topological order. On any merge conflict, it aborts cleanly, deletes
   the ephemeral branch, and returns `status="conflict-fallback-single-head"`
   identifying the conflicting PR without mutating the caller's checkout.
4. Evaluates the batch CI conclusion: `success` emits `action="land-batch"`
   with an ordered landing plan and cleanup instruction; any non-success
   conclusion immediately emits `action="fallback-single-head"` (no bisect).

Reuses canonical types and helpers from `scripts/pr_refresh_policy.py`.
"""

from __future__ import annotations

import argparse
import heapq
import json
import re
import subprocess
import sys
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from pr_refresh_policy import (
    BLOCKING_LABELS,
    HARD_BLOCKING_LABELS,
    TIER_PRIORITY,
    DominoSelection,
    classify_pr_tier_and_lanes,
    load_ci_routes,
)

INTEGRATION_BRANCH_PREFIX = "domino/leaf-batch-"
DEFAULT_MIN_BATCH_SIZE = 2
DEFAULT_MAX_BATCH_SIZE = 4

ELIGIBLE_BATCH_TIERS: frozenset[str] = frozenset({"docs_only", "leaf"})
ALL_BATCH_BLOCKING_LABELS: frozenset[str] = BLOCKING_LABELS | HARD_BLOCKING_LABELS
BRANCH_NAME_RE = re.compile(r"^[A-Za-z0-9._/-]+$")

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
FAILING_STATUS_STATES: frozenset[str] = frozenset({"FAILURE", "ERROR"})

DEFAULT_GIT_IDENTITY: dict[str, str] = {
    "GIT_AUTHOR_NAME": "domino-leaf-batch[bot]",
    "GIT_AUTHOR_EMAIL": "domino-leaf-batch[bot]@users.noreply.github.com",
    "GIT_COMMITTER_NAME": "domino-leaf-batch[bot]",
    "GIT_COMMITTER_EMAIL": "domino-leaf-batch[bot]@users.noreply.github.com",
}


@dataclass(frozen=True)
class BatchPlan:
    action: str
    reason: str
    selected: tuple[int, ...]
    pr_heads: dict[int, str]
    tiers: dict[int, str]
    lanes: dict[int, tuple[str, ...]]
    rejected: dict[int, str]
    domino_selection: DominoSelection
    depths: dict[int, int] = field(default_factory=dict)
    effective_tiers: dict[int, str] = field(default_factory=dict)


@dataclass(frozen=True)
class _CandidateDagAnalysis:
    internal_blockers: dict[int, tuple[int, ...]]
    external_blockers: dict[int, tuple[int, ...]]
    dependents: dict[int, tuple[int, ...]]
    cycle_nodes: frozenset[int]
    depths: dict[int, int]
    critical_path_len: dict[int, int]
    downstream_count: dict[int, int]
    topo_order: tuple[int, ...]


@dataclass(frozen=True)
class BatchBuildResult:
    status: str
    branch_name: str
    base_sha: str
    head_sha: str
    merged_prs: tuple[int, ...]
    conflicting_pr: int | None
    conflicting_head: str | None
    reason: str


@dataclass(frozen=True)
class BatchOutcome:
    action: str
    ci_conclusion: str
    ordered_prs: tuple[int, ...]
    cleanup_branch: str
    delete_branch: bool
    reason: str


def _normalize_repo_path(path: str) -> str:
    clean = path.strip().replace("\\", "/")
    while clean.startswith("./"):
        clean = clean[2:]
    return clean


def _extract_labels(pr: Mapping[str, Any]) -> set[str]:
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


def _extract_changed_files(
    pr: Mapping[str, Any],
    pr_num: int,
    changed_files_by_pr: Mapping[int, Sequence[str] | set[str]] | None = None,
) -> tuple[str, ...] | None:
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


def _extract_open_blockers(
    pr: Mapping[str, Any],
    pr_num: int,
    open_blockers_by_pr: Mapping[int, Sequence[int] | set[int]] | None = None,
) -> tuple[int, ...]:
    raw: Any = None
    if open_blockers_by_pr is not None and pr_num in open_blockers_by_pr:
        raw = open_blockers_by_pr[pr_num]
    elif pr.get("open_blockers") is not None:
        raw = pr.get("open_blockers")
    elif pr.get("openBlockers") is not None:
        raw = pr.get("openBlockers")
    if not isinstance(raw, Sequence | set | frozenset) or isinstance(raw, str | bytes):
        return ()
    return tuple(
        sorted({int(x) for x in raw if isinstance(x, int) and not isinstance(x, bool) and x > 0})
    )


def _flag(pr: Mapping[str, Any], key: str) -> bool:
    camel = key.split("_")[0] + "".join(part.title() for part in key.split("_")[1:])
    return bool(pr.get(key) or pr.get(camel))


def _has_failing_check(pr: Mapping[str, Any]) -> bool:
    if _flag(pr, "contexts_truncated"):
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


def _extract_head_ref(pr: Mapping[str, Any]) -> str:
    for key in ("headRefOid", "head_sha", "headRefName", "head_ref", "head"):
        val = pr.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def make_integration_branch_name(
    base_sha: str,
    prefix: str = INTEGRATION_BRANCH_PREFIX,
) -> str:
    """Return a deterministic ephemeral integration branch name."""
    cleaned = base_sha.strip().lower()
    if not re.fullmatch(r"[0-9a-f]{7,40}", cleaned):
        raise ValueError(f"Invalid base commit SHA for branch name: {base_sha!r}")
    short_sha = cleaned[:10]
    branch = f"{prefix}{short_sha}"
    if not BRANCH_NAME_RE.fullmatch(branch) or ".." in branch:
        raise ValueError(f"Invalid integration branch name: {branch!r}")
    return branch


def _analyze_candidate_dag(
    candidate_numbers: Iterable[int],
    blockers_by_pr: Mapping[int, Sequence[int] | set[int] | tuple[int, ...]],
) -> _CandidateDagAnalysis:
    """Run Kahn's topological analysis over candidate PRs.

    Splits each PR's blockers into internal (within `candidate_numbers`) vs.
    external (not in `candidate_numbers`). Self-loops, cycles, and any nodes
    downstream of cycles are flagged in `cycle_nodes`.
    """
    nodes = sorted(set(candidate_numbers))
    node_set = set(nodes)
    internal_blockers: dict[int, tuple[int, ...]] = {}
    external_blockers: dict[int, tuple[int, ...]] = {}
    dependents_acc: dict[int, list[int]] = {n: [] for n in nodes}
    in_degree: dict[int, int] = {}

    for n in nodes:
        raw_blockers = sorted(set(blockers_by_pr.get(n, ())))
        int_b = tuple(b for b in raw_blockers if b in node_set)
        ext_b = tuple(b for b in raw_blockers if b not in node_set)
        internal_blockers[n] = int_b
        external_blockers[n] = ext_b
        in_degree[n] = len(int_b)
        for b in int_b:
            dependents_acc[b].append(n)

    dependents: dict[int, tuple[int, ...]] = {n: tuple(sorted(dependents_acc[n])) for n in nodes}

    heap: list[int] = [n for n in nodes if in_degree[n] == 0]
    heapq.heapify(heap)
    topo: list[int] = []
    while heap:
        u = heapq.heappop(heap)
        topo.append(u)
        for w in dependents[u]:
            in_degree[w] -= 1
            if in_degree[w] == 0:
                heapq.heappush(heap, w)

    topo_set = set(topo)
    cycle_nodes = frozenset(n for n in nodes if n not in topo_set)

    depths: dict[int, int] = {}
    for n in topo:
        if not internal_blockers[n]:
            depths[n] = 0
        else:
            depths[n] = 1 + max(depths[b] for b in internal_blockers[n])

    critical_path_len: dict[int, int] = {}
    reachable: dict[int, set[int]] = {}
    downstream_count: dict[int, int] = {}
    for u in reversed(topo):
        acyclic_deps = [w for w in dependents[u] if w in depths]
        if not acyclic_deps:
            critical_path_len[u] = 1
            reachable[u] = set()
            downstream_count[u] = 0
        else:
            critical_path_len[u] = 1 + max(critical_path_len[w] for w in acyclic_deps)
            reach: set[int] = set()
            for w in acyclic_deps:
                reach.add(w)
                reach.update(reachable[w])
            reachable[u] = reach
            downstream_count[u] = len(reach)

    return _CandidateDagAnalysis(
        internal_blockers=internal_blockers,
        external_blockers=external_blockers,
        dependents=dependents,
        cycle_nodes=cycle_nodes,
        depths=depths,
        critical_path_len=critical_path_len,
        downstream_count=downstream_count,
        topo_order=tuple(topo),
    )


def _order_ideal_prefix(
    members: Sequence[int],
    internal_blockers: Mapping[int, tuple[int, ...]],
    depths: Mapping[int, int],
    limit: int,
) -> tuple[list[int], list[int]]:
    """Return `(included, excluded)` where `included` is a valid Order-Ideal prefix.

    Guarantees `len(included) <= max(limit, 0)` and every included PR has all
    its in-unit internal blockers already included (never skipping an ancestor).
    """
    member_set = set(members)
    ordered = sorted(members, key=lambda n: (depths.get(n, 0), n))
    included: list[int] = []
    included_set: set[int] = set()
    excluded: list[int] = []
    for n in ordered:
        if len(included) >= limit:
            excluded.append(n)
            continue
        in_unit_blockers = [b for b in internal_blockers.get(n, ()) if b in member_set]
        if all(b in included_set for b in in_unit_blockers):
            included.append(n)
            included_set.add(n)
        else:
            excluded.append(n)
    return included, excluded


def _weakly_connected_units(
    healthy_nodes: Sequence[int],
    internal_blockers: Mapping[int, tuple[int, ...]],
    depths: Mapping[int, int],
) -> list[tuple[int, ...]]:
    """Group healthy nodes into weakly connected components sorted by `(depth, pr)`."""
    healthy_set = set(healthy_nodes)
    adj: dict[int, set[int]] = {n: set() for n in healthy_nodes}
    for n in healthy_nodes:
        for b in internal_blockers.get(n, ()):
            if b in healthy_set:
                adj[n].add(b)
                adj[b].add(n)

    visited: set[int] = set()
    units: list[tuple[int, ...]] = []
    for start in healthy_nodes:
        if start in visited:
            continue
        stack = [start]
        comp: list[int] = []
        visited.add(start)
        while stack:
            curr = stack.pop()
            comp.append(curr)
            for nxt in adj[curr]:
                if nxt not in visited:
                    visited.add(nxt)
                    stack.append(nxt)
        comp.sort(key=lambda n: (depths.get(n, 0), n))
        units.append(tuple(comp))
    return units


def validate_orthogonal_leaf_batch(
    candidates: Sequence[Mapping[str, Any]],
    ci_routes: Mapping[str, Any] | None,
    max_batch_size: int = DEFAULT_MAX_BATCH_SIZE,
    *,
    min_batch_size: int = DEFAULT_MIN_BATCH_SIZE,
    open_blockers_by_pr: Mapping[int, Sequence[int] | set[int]] | None = None,
    changed_files_by_pr: Mapping[int, Sequence[str] | set[str]] | None = None,
    allow_root_chains: bool = True,
    root_in_flight: bool = False,
) -> BatchPlan:
    """Validate and select a Domino v3 Order-Ideal (chain + orthogonal) batch.

    Fail-closed rules:
    - Requires valid `ci_routes` mapping and `max_batch_size >= min_batch_size >= 2`.
    - External blockers (not in `candidates`) are rejected with `"open-blockers"`.
    - Self-loops, cycles, and downstream-of-cycle PRs are rejected with `"blocker-cycle"`.
    - Unhealthy PRs (draft, cross-repo, conflicting/`DIRTY`, truncated metadata,
      blocking label, failing checks, missing changed files, open external blockers,
      blocker cycle) transitively reject all downstream dependents with
      `"upstream-unhealthy"` (strict Order-Ideal closure).
    - Computes monotonic fail-closed `effective_tier` across ancestors
      (`docs_only` < `leaf` < `root`).
    - Within a dependency unit (chain/Order Ideal), overlapping files and lanes are
      permitted and members are sorted strictly topologically by `(depth, pr_number)`.
    - Between `docs_only`/`leaf` units, enforces strict pairwise file disjointness
      (F_i ∩ F_j = ∅) AND non-`always` CI lane disjointness (L_i ∩ L_j = ∅).
    - Standalone single `root` PRs are rejected as `"ineligible-tier:root"`.
      Multi-PR `root` chains (size >= `min_batch_size`) are allowed ONLY when
      `allow_root_chains=True` and `root_in_flight=False`, and MUST run alone
      with `reason="root-dep-chain-batch"`.
    - If fewer than `min_batch_size` PRs qualify, returns
      `action="fallback-single-head"`.
    """
    tiers_map: dict[int, str] = {}
    effective_tiers_map: dict[int, str] = {}
    depths_map: dict[int, int] = {}
    lanes_map: dict[int, tuple[str, ...]] = {}
    rejected: dict[int, str] = {}
    heads_map: dict[int, str] = {}
    files_map: dict[int, frozenset[str]] = {}
    auto_merge_map: dict[int, bool] = {}

    def _fallback(reason: str) -> BatchPlan:
        sel = DominoSelection(selected=(), reason=reason, tiers=tiers_map, lanes=lanes_map)
        return BatchPlan(
            action="fallback-single-head",
            reason=reason,
            selected=(),
            pr_heads={},
            tiers=tiers_map,
            lanes=lanes_map,
            rejected=rejected,
            domino_selection=sel,
            depths=depths_map,
            effective_tiers=effective_tiers_map,
        )

    if ci_routes is None or not isinstance(ci_routes, Mapping):
        return _fallback("missing-ci-routes")
    if min_batch_size < 2:
        return _fallback("invalid-min-batch-size")
    if max_batch_size < min_batch_size:
        return _fallback("max-batch-size-below-min")

    # Pass 1: Deduplicate candidates and extract blockers.
    pr_by_num: dict[int, Mapping[str, Any]] = {}
    blockers_by_pr: dict[int, tuple[int, ...]] = {}
    for pr in candidates:
        raw_num = pr.get("number")
        if isinstance(raw_num, bool) or not isinstance(raw_num, int) or raw_num <= 0:
            continue
        if raw_num in pr_by_num:
            rejected[raw_num] = "duplicate-pr"
            continue
        pr_by_num[raw_num] = pr
        blockers_by_pr[raw_num] = _extract_open_blockers(pr, raw_num, open_blockers_by_pr)

    # Pass 2: Kahn DAG analysis over all unique candidates.
    dag = _analyze_candidate_dag(pr_by_num.keys(), blockers_by_pr)
    depths_map.update(dag.depths)

    # Pass 3: Per-PR health checks & tier/lane classification.
    for pr_num, pr in pr_by_num.items():
        if bool(pr.get("isDraft") or pr.get("is_draft")):
            rejected[pr_num] = "draft-pr"
            continue
        if bool(pr.get("isCrossRepository") or pr.get("is_cross_repository")):
            rejected[pr_num] = "cross-repo-pr"
            continue

        mergeable = str(pr.get("mergeable") or "").strip().upper()
        merge_state = (
            str(pr.get("mergeStateStatus") or pr.get("merge_state_status") or "").strip().upper()
        )
        if mergeable == "CONFLICTING" or merge_state == "DIRTY":
            rejected[pr_num] = "conflicting-pr"
            continue

        if _flag(pr, "labels_truncated"):
            rejected[pr_num] = "truncated-labels"
            continue
        if _flag(pr, "contexts_truncated"):
            rejected[pr_num] = "truncated-contexts"
            continue
        if _flag(pr, "files_truncated"):
            # Fail-closed: truncated files(first: 100) can never enter batching.
            tiers_map[pr_num] = "root"
            effective_tiers_map[pr_num] = "root"
            lanes_map[pr_num] = ()
            rejected[pr_num] = "ineligible-tier:root"
            continue

        if dag.external_blockers[pr_num]:
            rejected[pr_num] = "open-blockers"
            continue
        if pr_num in dag.cycle_nodes:
            rejected[pr_num] = "blocker-cycle"
            continue

        labels = _extract_labels(pr)
        if labels & ALL_BATCH_BLOCKING_LABELS:
            rejected[pr_num] = "blocking-label"
            continue

        if merge_state == "UNSTABLE" or _has_failing_check(pr):
            rejected[pr_num] = "failing-checks"
            continue

        pr_files = _extract_changed_files(pr, pr_num, changed_files_by_pr)
        if not pr_files:
            rejected[pr_num] = "missing-changed-files"
            continue

        tier, lanes = classify_pr_tier_and_lanes(
            pr_files,
            ci_routes,
            files_truncated=_flag(pr, "files_truncated"),
        )
        tiers_map[pr_num] = tier
        lanes_map[pr_num] = lanes
        if tier not in ELIGIBLE_BATCH_TIERS and not allow_root_chains:
            effective_tiers_map[pr_num] = tier
            rejected[pr_num] = f"ineligible-tier:{tier}"
            continue

        files_map[pr_num] = frozenset(pr_files)
        head_ref = _extract_head_ref(pr)
        if head_ref:
            heads_map[pr_num] = head_ref
        auto_merge_map[pr_num] = bool(pr.get("auto_merge") or pr.get("autoMergeRequest"))

    # Pass 4: Transitive Order-Ideal closure ("upstream-unhealthy").
    for pr_num in dag.topo_order:
        if pr_num in rejected:
            continue
        if any(blocker in rejected for blocker in dag.internal_blockers[pr_num]):
            rejected[pr_num] = "upstream-unhealthy"

    # Pass 5: Monotonic fail-closed effective_tier propagation along DAG.
    healthy_nodes = [n for n in dag.topo_order if n not in rejected]
    for n in healthy_nodes:
        eff_tier = tiers_map[n]
        eff_prio = TIER_PRIORITY.get(eff_tier, 2)
        for b in dag.internal_blockers[n]:
            b_tier = effective_tiers_map.get(b, tiers_map.get(b, "root"))
            b_prio = TIER_PRIORITY.get(b_tier, 2)
            if b_prio > eff_prio:
                eff_prio = b_prio
                eff_tier = b_tier
        effective_tiers_map[n] = eff_tier

    # Pass 6: Group healthy candidates into weakly connected dependency units.
    units = _weakly_connected_units(healthy_nodes, dag.internal_blockers, dag.depths)
    leaf_units: list[tuple[tuple[int, int, int, bool, int], tuple[int, ...]]] = []
    multi_root_units: list[tuple[tuple[int, int, int, bool, int], tuple[int, ...]]] = []

    for members in units:
        unit_tier = max(
            (effective_tiers_map[n] for n in members),
            key=lambda t: TIER_PRIORITY.get(t, 2),
        )
        unit_tier_rank = TIER_PRIORITY.get(unit_tier, 2)
        unit_crit = max(dag.critical_path_len.get(n, 1) for n in members)
        unit_size = len(members)
        any_auto = any(auto_merge_map.get(n, False) for n in members)
        min_pr = min(members)
        sort_key = (unit_tier_rank, -unit_crit, -unit_size, not any_auto, min_pr)

        if unit_tier in ELIGIBLE_BATCH_TIERS:
            leaf_units.append((sort_key, members))
        elif unit_size == 1:
            rejected[members[0]] = f"ineligible-tier:{unit_tier}"
        else:
            multi_root_units.append((sort_key, members))

    leaf_units.sort(key=lambda item: item[0])
    multi_root_units.sort(key=lambda item: item[0])

    # Pass 7: Greedily pack orthogonal docs_only/leaf units.
    selected_list: list[int] = []
    used_files: set[str] = set()
    used_lanes: set[str] = set()
    leaf_rejected: dict[int, str] = {}

    for _, members in leaf_units:
        remaining = max_batch_size - len(selected_list)
        if remaining <= 0:
            for n in members:
                leaf_rejected[n] = "batch-size-limit"
            continue

        if len(members) <= remaining:
            candidate_members = list(members)
            overflow: list[int] = []
        else:
            candidate_members, overflow = _order_ideal_prefix(
                members, dag.internal_blockers, dag.depths, remaining
            )
            if not candidate_members:
                for n in members:
                    leaf_rejected[n] = "batch-size-limit"
                continue

        unit_files: set[str] = set()
        unit_lanes: set[str] = set()
        for n in candidate_members:
            unit_files.update(files_map[n])
            unit_lanes.update(lanes_map[n])

        if unit_files & used_files:
            for n in members:
                leaf_rejected[n] = "overlapping-files"
            continue
        if unit_lanes & used_lanes:
            for n in members:
                leaf_rejected[n] = "overlapping-lanes"
            continue

        selected_list.extend(candidate_members)
        used_files.update(unit_files)
        used_lanes.update(unit_lanes)
        for n in overflow:
            leaf_rejected[n] = "batch-size-limit"

    if len(selected_list) >= min_batch_size:
        rejected.update(leaf_rejected)
        for _, members in multi_root_units:
            reason_code = "root-in-flight" if root_in_flight else "root-chain-exclusive"
            for n in members:
                rejected[n] = reason_code
        selected_set = set(selected_list)
        has_internal_edge = any(
            any(b in selected_set for b in dag.internal_blockers.get(n, ()))
            for n in selected_list
        )
        if has_internal_edge:
            selected_tuple = tuple(sorted(selected_list, key=lambda n: (dag.depths.get(n, 0), n)))
            batch_reason = "order-ideal-leaf-batch"
        else:
            selected_tuple = tuple(selected_list)
            batch_reason = "orthogonal-leaf-batch"
        selected_heads = {n: heads_map[n] for n in selected_tuple if n in heads_map}
        domino_sel = DominoSelection(
            selected=selected_tuple,
            reason=batch_reason,
            tiers=tiers_map,
            lanes=lanes_map,
        )
        return BatchPlan(
            action="build-batch",
            reason=batch_reason,
            selected=selected_tuple,
            pr_heads=selected_heads,
            tiers=tiers_map,
            lanes=lanes_map,
            rejected=rejected,
            domino_selection=domino_sel,
            depths=depths_map,
            effective_tiers=effective_tiers_map,
        )

    # Pass 8: No orthogonal leaf/docs batch met min_batch_size; check multi-PR root chains.
    if multi_root_units:
        if root_in_flight:
            rejected.update(leaf_rejected)
            for _, members in multi_root_units:
                for n in members:
                    rejected[n] = "root-in-flight"
            return _fallback("root-in-flight")

        if allow_root_chains:
            _, top_members = multi_root_units[0]
            included, overflow = _order_ideal_prefix(
                top_members, dag.internal_blockers, dag.depths, max_batch_size
            )
            if len(included) >= min_batch_size:
                for n in overflow:
                    rejected[n] = "batch-size-limit"
                for _, other_members in multi_root_units[1:]:
                    for n in other_members:
                        rejected[n] = "root-chain-exclusive"
                for _, l_members in leaf_units:
                    for n in l_members:
                        rejected[n] = "root-chain-exclusive"
                selected_tuple = tuple(sorted(included, key=lambda n: (dag.depths.get(n, 0), n)))
                selected_heads = {n: heads_map[n] for n in selected_tuple if n in heads_map}
                domino_sel = DominoSelection(
                    selected=selected_tuple,
                    reason="root-dep-chain-batch",
                    tiers=tiers_map,
                    lanes=lanes_map,
                )
                return BatchPlan(
                    action="build-batch",
                    reason="root-dep-chain-batch",
                    selected=selected_tuple,
                    pr_heads=selected_heads,
                    tiers=tiers_map,
                    lanes=lanes_map,
                    rejected=rejected,
                    domino_selection=domino_sel,
                    depths=depths_map,
                    effective_tiers=effective_tiers_map,
                )

    rejected.update(leaf_rejected)
    return _fallback("insufficient-orthogonal-prs")


def _normalize_pr_heads(
    pr_heads: Sequence[tuple[int, str]] | Mapping[int, str],
) -> list[tuple[int, str]]:
    items: list[tuple[int, str]] = (
        list(pr_heads.items()) if isinstance(pr_heads, Mapping) else list(pr_heads)
    )
    out: list[tuple[int, str]] = []
    seen: set[int] = set()
    for pr_num, head_ref in items:
        if isinstance(pr_num, bool) or not isinstance(pr_num, int) or pr_num <= 0:
            raise ValueError(f"Invalid PR number: {pr_num!r}")
        if pr_num in seen:
            continue
        cleaned_ref = head_ref.strip()
        if not cleaned_ref:
            raise ValueError(f"Empty head ref for PR #{pr_num}")
        seen.add(pr_num)
        out.append((pr_num, cleaned_ref))
    return out


def verify_planned_pr_heads(
    planned_heads: Sequence[tuple[int, str]] | Mapping[int, str],
    fetched_heads: Sequence[tuple[int, str]] | Mapping[int, str],
) -> tuple[str, ...]:
    """Return deterministic drift descriptions when fetched PR heads diverge from plan.

    The leaf-batch workflow must abort before building/pushing when any planned PR head
    moved between `--plan` and `--build` (TOCTOU protection).
    """
    planned = {pr: ref for pr, ref in _normalize_pr_heads(planned_heads)}
    fetched = {pr: ref for pr, ref in _normalize_pr_heads(fetched_heads)}
    if not planned:
        return ("missing-planned-heads",)
    drift: list[str] = []
    for pr_num in sorted(planned):
        planned_oid = planned[pr_num]
        fetched_oid = fetched.get(pr_num)
        if fetched_oid is None:
            drift.append(f"missing-fetched-head:pr-{pr_num}:planned={planned_oid}")
        elif fetched_oid != planned_oid:
            drift.append(
                f"head-drift:pr-{pr_num}:planned={planned_oid}:fetched={fetched_oid}"
            )
    return tuple(drift)


def _run_git(
    repo_dir: Path,
    args: Sequence[str],
    *,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def _build_git_env() -> dict[str, str]:
    import os

    env = dict(os.environ)
    for key, value in DEFAULT_GIT_IDENTITY.items():
        env.setdefault(key, value)
    return env


def build_integration_branch(
    base_ref: str,
    pr_heads: Sequence[tuple[int, str]] | Mapping[int, str],
    branch_name: str,
    repo_dir: str | Path,
) -> BatchBuildResult:
    """Build an ephemeral integration branch off `base_ref` in an isolated worktree.

    Merges each `(pr_number, head_ref)` cleanly with `--no-ff`. On ANY merge
    conflict or merge error, aborts the merge, removes the temporary worktree,
    deletes `branch_name`, and returns `status="conflict-fallback-single-head"`
    identifying the conflicting PR.
    """
    repo_path = Path(repo_dir).resolve()
    normalized_heads = _normalize_pr_heads(pr_heads)
    if not normalized_heads:
        return BatchBuildResult(
            status="conflict-fallback-single-head",
            branch_name=branch_name,
            base_sha="",
            head_sha="",
            merged_prs=(),
            conflicting_pr=None,
            conflicting_head=None,
            reason="no-pr-heads-provided",
        )

    base_proc = _run_git(repo_path, ["rev-parse", "--verify", f"{base_ref}^{{commit}}"])
    if base_proc.returncode != 0:
        detail = (base_proc.stderr or base_proc.stdout or "").strip()
        return BatchBuildResult(
            status="conflict-fallback-single-head",
            branch_name=branch_name,
            base_sha="",
            head_sha="",
            merged_prs=(),
            conflicting_pr=None,
            conflicting_head=None,
            reason=f"invalid-base-ref:{detail or base_ref}",
        )
    base_sha = base_proc.stdout.strip()

    target_branch = branch_name.strip()
    if not target_branch:
        target_branch = make_integration_branch_name(base_sha)
    if not BRANCH_NAME_RE.fullmatch(target_branch) or ".." in target_branch:
        raise ValueError(f"Invalid integration branch name: {target_branch!r}")

    git_env = _build_git_env()
    merged: list[int] = []

    with tempfile.TemporaryDirectory(prefix="domino_leaf_batch_") as tmp_dir:
        wt_path = Path(tmp_dir) / "wt"
        add_proc = _run_git(
            repo_path,
            ["worktree", "add", "-B", target_branch, str(wt_path), base_sha],
            env=git_env,
        )
        if add_proc.returncode != 0:
            detail = (add_proc.stderr or add_proc.stdout or "").strip()
            return BatchBuildResult(
                status="conflict-fallback-single-head",
                branch_name=target_branch,
                base_sha=base_sha,
                head_sha="",
                merged_prs=(),
                conflicting_pr=None,
                conflicting_head=None,
                reason=f"worktree-create-failed:{detail}",
            )

        try:
            for pr_num, head_ref in normalized_heads:
                head_proc = _run_git(wt_path, ["rev-parse", "--verify", f"{head_ref}^{{commit}}"])
                if head_proc.returncode != 0:
                    _run_git(wt_path, ["merge", "--abort"], env=git_env)
                    _remove_worktree_and_branch(repo_path, wt_path, target_branch, git_env)
                    return BatchBuildResult(
                        status="conflict-fallback-single-head",
                        branch_name=target_branch,
                        base_sha=base_sha,
                        head_sha="",
                        merged_prs=tuple(merged),
                        conflicting_pr=pr_num,
                        conflicting_head=head_ref,
                        reason=f"invalid-pr-head:{pr_num}:{head_ref}",
                    )

                head_sha_ref = head_proc.stdout.strip()
                merge_proc = _run_git(
                    wt_path,
                    [
                        "merge",
                        "--no-ff",
                        "--no-edit",
                        "-m",
                        f"chore(domino): batch PR #{pr_num} ({head_sha_ref[:10]})",
                        head_sha_ref,
                    ],
                    env=git_env,
                )
                if merge_proc.returncode != 0:
                    _run_git(wt_path, ["merge", "--abort"], env=git_env)
                    _remove_worktree_and_branch(repo_path, wt_path, target_branch, git_env)
                    return BatchBuildResult(
                        status="conflict-fallback-single-head",
                        branch_name=target_branch,
                        base_sha=base_sha,
                        head_sha="",
                        merged_prs=tuple(merged),
                        conflicting_pr=pr_num,
                        conflicting_head=head_ref,
                        reason=f"merge-conflict:pr-{pr_num}",
                    )
                merged.append(pr_num)

            final_proc = _run_git(wt_path, ["rev-parse", "HEAD"])
            final_sha = final_proc.stdout.strip() if final_proc.returncode == 0 else ""
        finally:
            if wt_path.exists():
                _run_git(repo_path, ["worktree", "remove", "--force", str(wt_path)], env=git_env)

    return BatchBuildResult(
        status="built",
        branch_name=target_branch,
        base_sha=base_sha,
        head_sha=final_sha,
        merged_prs=tuple(merged),
        conflicting_pr=None,
        conflicting_head=None,
        reason="merged-cleanly",
    )


def _remove_worktree_and_branch(
    repo_path: Path,
    wt_path: Path,
    branch_name: str,
    git_env: Mapping[str, str],
) -> None:
    if wt_path.exists():
        _run_git(repo_path, ["worktree", "remove", "--force", str(wt_path)], env=git_env)
    _run_git(repo_path, ["branch", "-D", branch_name], env=git_env)


def evaluate_batch_outcome(
    ci_conclusion: str,
    pr_numbers: Sequence[int],
    *,
    branch_name: str = "",
) -> BatchOutcome:
    """Evaluate integration-branch CI outcome without bisecting.

    - `success`: emits `action="land-batch"` with ordered PR numbers and branch cleanup.
    - Anything else (`failure`, `cancelled`, `timed_out`, etc.): immediately emits
      `action="fallback-single-head"` and instructs caller to drop the ephemeral branch
      so Domino v2 serializes the Leaf PRs one by one.
    """
    normalized = ci_conclusion.strip().lower()
    ordered: list[int] = []
    seen: set[int] = set()
    for pr_num in pr_numbers:
        if isinstance(pr_num, bool) or not isinstance(pr_num, int) or pr_num <= 0:
            continue
        if pr_num not in seen:
            seen.add(pr_num)
            ordered.append(pr_num)

    cleanup = branch_name.strip()
    if normalized == "success":
        return BatchOutcome(
            action="land-batch",
            ci_conclusion="success",
            ordered_prs=tuple(ordered),
            cleanup_branch=cleanup,
            delete_branch=bool(cleanup),
            reason="batch-ci-green",
        )

    conclusion_label = normalized or "unknown"
    return BatchOutcome(
        action="fallback-single-head",
        ci_conclusion=conclusion_label,
        ordered_prs=(),
        cleanup_branch=cleanup,
        delete_branch=bool(cleanup),
        reason=f"batch-ci-{conclusion_label}-fallback-single-head",
    )


def _plan_to_json_dict(plan: BatchPlan) -> dict[str, Any]:
    return {
        "action": plan.action,
        "reason": plan.reason,
        "selected": list(plan.selected),
        "pr_heads": {str(k): v for k, v in plan.pr_heads.items()},
        "tiers": {str(k): v for k, v in plan.tiers.items()},
        "effective_tiers": {str(k): v for k, v in plan.effective_tiers.items()},
        "depths": {str(k): v for k, v in plan.depths.items()},
        "lanes": {str(k): list(v) for k, v in plan.lanes.items()},
        "rejected": {str(k): v for k, v in plan.rejected.items()},
        "domino_selection": {
            "selected": list(plan.domino_selection.selected),
            "reason": plan.domino_selection.reason,
            "tiers": {str(k): v for k, v in plan.domino_selection.tiers.items()},
            "lanes": {str(k): list(v) for k, v in plan.domino_selection.lanes.items()},
        },
    }


def _parse_pr_heads_payload(raw: str) -> list[tuple[int, str]]:
    payload = json.loads(raw or "[]")
    out: list[tuple[int, str]] = []
    if isinstance(payload, dict):
        for k, v in payload.items():
            if str(k).isdigit() and isinstance(v, str):
                out.append((int(k), v))
        return out
    if isinstance(payload, list):
        for item in payload:
            if (
                isinstance(item, list)
                and len(item) == 2
                and isinstance(item[0], int)
                and not isinstance(item[0], bool)
                and isinstance(item[1], str)
            ):
                out.append((item[0], item[1]))
            elif isinstance(item, dict):
                raw_num = item.get("number")
                head = item.get("head") or item.get("headRefOid") or item.get("head_ref")
                if (
                    isinstance(raw_num, int)
                    and not isinstance(raw_num, bool)
                    and isinstance(head, str)
                ):
                    out.append((raw_num, head))
    return out


def _parse_int_csv(raw: str) -> list[int]:
    out: list[int] = []
    for part in raw.split(","):
        cleaned = part.strip()
        if cleaned.isdigit():
            val = int(cleaned)
            if val > 0:
                out.append(val)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Domino v3 Order-Ideal integration-branch batching engine."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", action="store_true", help="Validate orthogonal Leaf/Docs batch.")
    mode.add_argument("--build", action="store_true", help="Build ephemeral integration branch.")
    mode.add_argument("--evaluate", action="store_true", help="Evaluate batch CI conclusion.")
    mode.add_argument(
        "--verify-heads",
        action="store_true",
        help="Abort if fetched PR heads differ from planned pr_heads (TOCTOU guard).",
    )

    parser.add_argument("--candidates-file", default="", help="JSON file of candidate PRs.")
    parser.add_argument("--ci-routes", default=".github/ci-routes.json", help="Path to ci-routes.")
    parser.add_argument("--max-batch-size", type=int, default=DEFAULT_MAX_BATCH_SIZE)
    parser.add_argument("--min-batch-size", type=int, default=DEFAULT_MIN_BATCH_SIZE)
    parser.add_argument(
        "--root-in-flight",
        action="store_true",
        help="Block root dependency chain batches while another root batch is in flight.",
    )
    parser.add_argument("--base-ref", default="origin/main")
    parser.add_argument("--branch-name", default="")
    parser.add_argument("--repo-dir", default=".")
    parser.add_argument("--ci-conclusion", default="")
    parser.add_argument("--prs", default="", help="Comma-separated PR numbers for --evaluate.")
    args = parser.parse_args(argv)

    if args.verify_heads:
        raw_stdin = sys.stdin.read() or "{}"
        parsed_payload = json.loads(raw_stdin)
        if not isinstance(parsed_payload, dict):
            parsed_payload = {}
        planned = _parse_pr_heads_payload(json.dumps(parsed_payload.get("planned_heads") or {}))
        fetched = _parse_pr_heads_payload(json.dumps(parsed_payload.get("fetched_heads") or {}))
        drift = verify_planned_pr_heads(planned, fetched)
        print(json.dumps({"ok": not drift, "drift": list(drift)}))
        return 0 if not drift else 1

    if args.plan:
        raw_input = (
            Path(args.candidates_file).read_text(encoding="utf-8")
            if args.candidates_file
            else (sys.stdin.read() or "[]")
        )
        parsed = json.loads(raw_input)
        candidates: list[Mapping[str, Any]]
        if isinstance(parsed, dict) and isinstance(parsed.get("prs"), list):
            candidates = [p for p in parsed["prs"] if isinstance(p, dict)]
            ci_routes: Mapping[str, Any] | None = (
                parsed["ci_routes"]
                if isinstance(parsed.get("ci_routes"), dict)
                else load_ci_routes(args.ci_routes)
            )
        elif isinstance(parsed, list):
            candidates = [p for p in parsed if isinstance(p, dict)]
            ci_routes = load_ci_routes(args.ci_routes)
        else:
            candidates = []
            ci_routes = load_ci_routes(args.ci_routes)

        open_blockers_map: dict[int, list[int]] | None = None
        if isinstance(parsed, dict) and isinstance(parsed.get("open_blockers_by_pr"), dict):
            open_blockers_map = {}
            for k, v in parsed["open_blockers_by_pr"].items():
                if str(k).isdigit() and isinstance(v, list):
                    open_blockers_map[int(k)] = [
                        int(x)
                        for x in v
                        if isinstance(x, int) and not isinstance(x, bool) and x > 0
                    ]

        plan = validate_orthogonal_leaf_batch(
            candidates,
            ci_routes,
            max_batch_size=args.max_batch_size,
            min_batch_size=args.min_batch_size,
            open_blockers_by_pr=open_blockers_map,
            root_in_flight=args.root_in_flight,
        )
        print(json.dumps(_plan_to_json_dict(plan)))
        return 0

    if args.build:
        pr_heads = _parse_pr_heads_payload(sys.stdin.read())
        result = build_integration_branch(
            base_ref=args.base_ref,
            pr_heads=pr_heads,
            branch_name=args.branch_name,
            repo_dir=args.repo_dir,
        )
        print(json.dumps(asdict(result)))
        return 0

    pr_numbers = _parse_int_csv(args.prs)
    if not pr_numbers:
        stdin_text = sys.stdin.read().strip()
        if stdin_text:
            raw_prs = json.loads(stdin_text)
            if isinstance(raw_prs, list):
                pr_numbers = [
                    x for x in raw_prs if isinstance(x, int) and not isinstance(x, bool) and x > 0
                ]
    outcome = evaluate_batch_outcome(
        args.ci_conclusion,
        pr_numbers,
        branch_name=args.branch_name,
    )
    print(json.dumps(asdict(outcome)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
