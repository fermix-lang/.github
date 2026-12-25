#!/usr/bin/env python3
"""Domino v2.5 Atomic Orthogonal Leaf Integration-Branch Batching engine.

Standalone, zero-dependency policy and git-worktree builder that:
1. Validates that candidate PRs are strictly orthogonal `docs_only` or `leaf`
   PRs with pairwise disjoint files (F_i ∩ F_j = ∅) and pairwise disjoint
   non-`always` CI lanes (L_i ∩ L_j = ∅), failing closed to
   `action="fallback-single-head"` whenever fewer than `min_batch_size` (2)
   PRs qualify.
2. Builds an ephemeral integration branch (`domino/leaf-batch-<short_sha>`) in
   an isolated temporary worktree by cleanly merging each selected PR head.
   On any merge conflict, it aborts cleanly, deletes the ephemeral branch, and
   returns `status="conflict-fallback-single-head"` identifying the conflicting
   PR without mutating the caller's checkout or index.
3. Evaluates the batch CI conclusion: `success` emits `action="land-batch"`
   with an ordered landing plan and cleanup instruction; any non-success
   conclusion immediately emits `action="fallback-single-head"` (no bisect).

Reuses canonical types and helpers from `scripts/pr_refresh_policy.py`.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from pr_refresh_policy import (
    BLOCKING_LABELS,
    HARD_BLOCKING_LABELS,
    TIER_PRIORITY,
    DominoSelection,
    classify_pr_tier_and_lanes,
    compute_dependency_dag,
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
    dependency_ranks: dict[int, int] = field(default_factory=dict)
    chains: tuple[tuple[int, ...], ...] = ()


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


def validate_orthogonal_leaf_batch(
    candidates: Sequence[Mapping[str, Any]],
    ci_routes: Mapping[str, Any] | None,
    max_batch_size: int = DEFAULT_MAX_BATCH_SIZE,
    *,
    min_batch_size: int = DEFAULT_MIN_BATCH_SIZE,
    open_blockers_by_pr: Mapping[int, Sequence[int] | set[int]] | None = None,
    changed_files_by_pr: Mapping[int, Sequence[str] | set[str]] | None = None,
) -> BatchPlan:
    """Validate and select an atomic Domino v2.6 batch (orthogonal leaves + explicit dep chains).

    Fail-closed rules:
    - Requires valid `ci_routes` mapping and `max_batch_size >= min_batch_size >= 2`.
    - Strictly rejects drafts, cross-repo PRs, conflicting/`DIRTY` PRs, PRs with
      blocking labels, PRs with failing checks, PRs with truncated labels/contexts,
      PRs with missing/empty changed files, external blockers, and blocker cycles.
    - Explicit-dependency chains (`Depends on #N` / `Blocked by #N` within `candidates`):
      1. Prefix-closed (no skipping upstream): a downstream PR can enter ONLY if every
         upstream dependency is also eligible and included strictly before it in
         `Quiver.StrictMono` rank order (`rank[u] < rank[v]`).
      2. Max-tier elevation: a chain's effective tier is the highest tier of any PR in
         the chain (`docs_only < leaf < root`). A `root` chain of length >= `min_batch_size`
         runs isolated by itself (never mixed with unrelated PRs); a `docs_only`/`leaf`
         chain allows file/lane overlap internally and can piggyback orthogonal
         `docs_only`/`leaf` PRs whose files and non-`always` lanes are disjoint from the chain.
      3. Upstream failure cascades: if an upstream PR is draft, conflicting, failing,
         or otherwise ineligible, all downstream dependents are automatically rejected.
    - Units are prioritized by `(tier_rank, -unblock_count, not auto_merge, head_pr)` so
      bottleneck chains unblocking more downstream PRs run first.
    - If fewer than `min_batch_size` PRs qualify, returns `action="fallback-single-head"`.
    """
    tiers_map: dict[int, str] = {}
    lanes_map: dict[int, tuple[str, ...]] = {}
    rejected: dict[int, str] = {}
    heads_map: dict[int, str] = {}
    files_map: dict[int, frozenset[str]] = {}
    auto_merge_map: dict[int, bool] = {}
    open_blockers_map: dict[int, tuple[int, ...]] = {}
    individually_rejected: dict[int, str] = {}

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
        )

    if ci_routes is None or not isinstance(ci_routes, Mapping):
        return _fallback("missing-ci-routes")
    if min_batch_size < 2:
        return _fallback("invalid-min-batch-size")
    if max_batch_size < min_batch_size:
        return _fallback("max-batch-size-below-min")

    seen_numbers: set[int] = set()
    seen_order: list[int] = []
    for pr in candidates:
        raw_num = pr.get("number")
        if isinstance(raw_num, bool) or not isinstance(raw_num, int) or raw_num <= 0:
            continue
        if raw_num in seen_numbers:
            rejected[raw_num] = "duplicate-pr"
            continue
        seen_numbers.add(raw_num)
        seen_order.append(raw_num)
        open_blockers_map[raw_num] = _extract_open_blockers(pr, raw_num, open_blockers_by_pr)

        if bool(pr.get("isDraft") or pr.get("is_draft")):
            individually_rejected[raw_num] = "draft-pr"
            continue
        if bool(pr.get("isCrossRepository") or pr.get("is_cross_repository")):
            individually_rejected[raw_num] = "cross-repo-pr"
            continue

        mergeable = str(pr.get("mergeable") or "").strip().upper()
        merge_state = (
            str(pr.get("mergeStateStatus") or pr.get("merge_state_status") or "").strip().upper()
        )
        if mergeable == "CONFLICTING" or merge_state == "DIRTY":
            individually_rejected[raw_num] = "conflicting-pr"
            continue

        if _flag(pr, "labels_truncated"):
            individually_rejected[raw_num] = "truncated-labels"
            continue
        if _flag(pr, "contexts_truncated"):
            individually_rejected[raw_num] = "truncated-contexts"
            continue

        labels = _extract_labels(pr)
        if labels & ALL_BATCH_BLOCKING_LABELS:
            individually_rejected[raw_num] = "blocking-label"
            continue

        if merge_state == "UNSTABLE" or _has_failing_check(pr):
            individually_rejected[raw_num] = "failing-checks"
            continue

        if _flag(pr, "files_truncated"):
            tiers_map[raw_num] = "root"
            lanes_map[raw_num] = ()
            files_map[raw_num] = frozenset()
            head_ref = _extract_head_ref(pr)
            if head_ref:
                heads_map[raw_num] = head_ref
            auto_merge_map[raw_num] = bool(pr.get("auto_merge") or pr.get("autoMergeRequest"))
            continue

        pr_files = _extract_changed_files(pr, raw_num, changed_files_by_pr)
        if not pr_files:
            individually_rejected[raw_num] = "missing-changed-files"
            continue

        tier, lanes = classify_pr_tier_and_lanes(
            pr_files,
            ci_routes,
            files_truncated=False,
        )
        tiers_map[raw_num] = tier
        lanes_map[raw_num] = lanes
        files_map[raw_num] = frozenset(pr_files)
        head_ref = _extract_head_ref(pr)
        if head_ref:
            heads_map[raw_num] = head_ref
        auto_merge_map[raw_num] = bool(pr.get("auto_merge") or pr.get("autoMergeRequest"))

    dag = compute_dependency_dag(seen_order, open_blockers_map)

    for pr_num in seen_order:
        if pr_num in individually_rejected:
            rejected[pr_num] = individually_rejected[pr_num]
        elif pr_num in dag.cycle_blocked:
            rejected[pr_num] = "blocker-cycle"
        elif pr_num in dag.external_blocked:
            rejected[pr_num] = "open-blockers"

    # Rule 3: propagate upstream ineligibility strictly along topological order.
    failed_root_cause: dict[int, int] = {n: n for n in rejected}
    chain_eligible: set[int] = set()
    for pr_num in dag.topo_order:
        if pr_num in rejected:
            continue
        bad_deps = [d for d in open_blockers_map.get(pr_num, ()) if d in rejected]
        if bad_deps:
            root_cause = min(failed_root_cause.get(d, d) for d in bad_deps)
            rejected[pr_num] = f"upstream-ineligible:pr-{root_cause}"
            failed_root_cause[pr_num] = root_cause
            continue
        chain_eligible.add(pr_num)

    # Group chain-eligible PRs into connected dependency components (units).
    undirected: dict[int, set[int]] = {n: set() for n in chain_eligible}
    for pr_num in chain_eligible:
        for dep in open_blockers_map.get(pr_num, ()):
            if dep in chain_eligible:
                undirected[pr_num].add(dep)
                undirected[dep].add(pr_num)

    visited_comp: set[int] = set()
    # (effective_tier, unit_unblock, unit_auto_merge, unit_tuple, unit_files, unit_lanes)
    fast_units: list[
        tuple[int, int, bool, tuple[int, ...], frozenset[str], frozenset[str]]
    ] = []
    root_chain_units: list[
        tuple[int, int, bool, tuple[int, ...]]
    ] = []

    for pr_num in dag.topo_order:
        if pr_num not in chain_eligible or pr_num in visited_comp:
            continue
        comp: list[int] = []
        stack = [pr_num]
        visited_comp.add(pr_num)
        while stack:
            cur = stack.pop()
            comp.append(cur)
            for nb in sorted(undirected[cur]):
                if nb not in visited_comp:
                    visited_comp.add(nb)
                    stack.append(nb)

        # Canonical Quiver.StrictMono topological order: (rank, pr_num).
        ordered_comp = tuple(sorted(comp, key=lambda n: (dag.ranks[n], n)))
        if len(ordered_comp) > max_batch_size:
            for dropped in ordered_comp[max_batch_size:]:
                rejected[dropped] = "batch-size-limit"
            ordered_comp = ordered_comp[:max_batch_size]

        # Rule 2: max-tier elevation across the entire chain.
        eff_tier = max(
            (tiers_map.get(n, "root") for n in ordered_comp),
            key=lambda t: TIER_PRIORITY.get(t, 2),
        )
        if len(ordered_comp) == 1 and eff_tier == "root":
            rejected[ordered_comp[0]] = "ineligible-tier:root"
            continue

        unit_unblock = max(dag.unblock_counts.get(n, 0) for n in ordered_comp)
        unit_auto_merge = any(auto_merge_map.get(n, False) for n in ordered_comp)

        if eff_tier == "root":
            root_chain_units.append(
                (unit_unblock, len(ordered_comp), unit_auto_merge, ordered_comp)
            )
        else:
            unit_files: frozenset[str] = frozenset().union(*(files_map[n] for n in ordered_comp))
            unit_lanes: frozenset[str] = frozenset().union(*(lanes_map[n] for n in ordered_comp))
            fast_units.append(
                (
                    TIER_PRIORITY.get(eff_tier, 2),
                    unit_unblock,
                    unit_auto_merge,
                    ordered_comp,
                    unit_files,
                    unit_lanes,
                )
            )

    # Sort fast units: tier first, then highest unblock_count ("谁后面堵的人多，谁先走").
    fast_units.sort(key=lambda u: (u[0], -u[1], not u[2], u[3][0]))

    fast_selected: list[int] = []
    fast_chosen_units: list[tuple[int, ...]] = []
    fast_skipped: dict[int, str] = {}
    used_files: set[str] = set()
    used_lanes: set[str] = set()

    for _, _, _, unit, u_files, u_lanes in fast_units:
        if len(fast_selected) + len(unit) > max_batch_size:
            for n in unit:
                fast_skipped[n] = "batch-size-limit"
            continue
        if u_files & used_files:
            for n in unit:
                fast_skipped[n] = "overlapping-files"
            continue
        if u_lanes & used_lanes:
            for n in unit:
                fast_skipped[n] = "overlapping-lanes"
            continue
        fast_selected.extend(unit)
        fast_chosen_units.append(unit)
        used_files.update(u_files)
        used_lanes.update(u_lanes)

    if len(fast_selected) >= min_batch_size:
        rejected.update(fast_skipped)
        for _, _, _, r_unit in root_chain_units:
            for n in r_unit:
                rejected[n] = "ineligible-tier:root"
        selected_tuple = tuple(fast_selected)
        selected_heads = {n: heads_map[n] for n in selected_tuple if n in heads_map}
        has_chain = any(len(u) >= 2 for u in fast_chosen_units)
        reason = "dependency-chain-batch" if has_chain else "orthogonal-leaf-batch"
        domino_sel = DominoSelection(
            selected=selected_tuple,
            reason=reason,
            tiers=tiers_map,
            lanes=lanes_map,
        )
        return BatchPlan(
            action="build-batch",
            reason=reason,
            selected=selected_tuple,
            pr_heads=selected_heads,
            tiers=tiers_map,
            lanes=lanes_map,
            rejected=rejected,
            domino_selection=domino_sel,
            dependency_ranks={n: dag.ranks[n] for n in selected_tuple},
            chains=tuple(u for u in fast_chosen_units if len(u) >= 2),
        )

    # Rule 2: isolated root dependency chain (runs alone, never mixed with other PRs).
    root_chain_units.sort(key=lambda u: (-u[0], -u[1], not u[2], u[3][0]))
    eligible_root_chains = [u for u in root_chain_units if len(u[3]) >= min_batch_size]
    if eligible_root_chains:
        chosen_root = eligible_root_chains[0][3]
        for _, _, _, unit, _, _ in fast_units:
            for n in unit:
                rejected[n] = "root-chain-isolated"
        for _, _, _, r_unit in root_chain_units:
            if r_unit != chosen_root:
                for n in r_unit:
                    rejected[n] = "root-chain-isolated"
        selected_heads = {n: heads_map[n] for n in chosen_root if n in heads_map}
        reason = "dependency-chain-root-isolated"
        domino_sel = DominoSelection(
            selected=chosen_root,
            reason=reason,
            tiers=tiers_map,
            lanes=lanes_map,
        )
        return BatchPlan(
            action="build-batch",
            reason=reason,
            selected=chosen_root,
            pr_heads=selected_heads,
            tiers=tiers_map,
            lanes=lanes_map,
            rejected=rejected,
            domino_selection=domino_sel,
            dependency_ranks={n: dag.ranks[n] for n in chosen_root},
            chains=(chosen_root,),
        )

    rejected.update(fast_skipped)
    for _, _, _, r_unit in root_chain_units:
        for n in r_unit:
            rejected[n] = "ineligible-tier:root"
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
        "lanes": {str(k): list(v) for k, v in plan.lanes.items()},
        "rejected": {str(k): v for k, v in plan.rejected.items()},
        "dependency_ranks": {str(k): v for k, v in plan.dependency_ranks.items()},
        "chains": [list(c) for c in plan.chains],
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
        description="Domino v2.5 atomic orthogonal Leaf integration-branch batching engine."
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
    parser.add_argument(
        "--open-blockers-json",
        default="",
        help="Optional JSON object mapping PR number strings to open blocker number lists.",
    )
    parser.add_argument("--max-batch-size", type=int, default=DEFAULT_MAX_BATCH_SIZE)
    parser.add_argument("--min-batch-size", type=int, default=DEFAULT_MIN_BATCH_SIZE)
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

        cli_blockers: dict[int, list[int]] | None = None
        if args.open_blockers_json.strip():
            raw_blk = json.loads(args.open_blockers_json)
            if isinstance(raw_blk, dict):
                cli_blockers = {}
                for k, v in raw_blk.items():
                    if str(k).isdigit() and isinstance(v, list):
                        cli_blockers[int(k)] = [
                            int(x)
                            for x in v
                            if isinstance(x, int) and not isinstance(x, bool) and x > 0
                        ]

        plan = validate_orthogonal_leaf_batch(
            candidates,
            ci_routes,
            max_batch_size=args.max_batch_size,
            min_batch_size=args.min_batch_size,
            open_blockers_by_pr=cli_blockers,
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
