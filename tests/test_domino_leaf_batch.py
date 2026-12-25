"""Unit and local-git integration tests for Domino v2.5 Leaf integration-branch batching."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import domino_leaf_batch as batch  # noqa: E402
import verify_governance as gov  # noqa: E402


def _sample_routes() -> dict[str, Any]:
    return {
        "always_full_paths": ["compiler/**", "Cargo.toml"],
        "docs_only_patterns": ["docs/**", "*.md"],
        "lanes": {
            "core": {"always": True, "patterns": ["**"]},
            "tools": {"tier": "leaf", "patterns": ["tools/**"]},
            "editor": {"tier": "leaf", "patterns": ["editor/**"]},
            "examples": {"tier": "leaf", "patterns": ["examples/**"]},
            "bench": {"tier": "leaf", "patterns": ["bench/**"]},
            "runtime_lane": {"tier": "root", "patterns": ["runtime/**"]},
        },
    }


def _make_pr(
    number: int,
    files: list[str],
    *,
    is_draft: bool = False,
    is_cross_repo: bool = False,
    mergeable: str = "MERGEABLE",
    merge_state: str = "BEHIND",
    labels: list[str] | None = None,
    open_blockers: list[int] | None = None,
    head_sha: str = "",
    auto_merge: bool = False,
    status_rollup: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    pr: dict[str, Any] = {
        "number": number,
        "title": f"feat: PR #{number}",
        "headRefName": f"feat/pr-{number}",
        "headRefOid": head_sha or f"{number:040x}",
        "isDraft": is_draft,
        "isCrossRepository": is_cross_repo,
        "mergeable": mergeable,
        "mergeStateStatus": merge_state,
        "labels": [{"name": lbl} for lbl in (labels or [])],
        "changed_files": files,
        "autoMergeRequest": {"enabledAt": "2026-12-18T00:00:00Z"} if auto_merge else None,
        "statusCheckRollup": status_rollup or [],
    }
    if open_blockers is not None:
        pr["open_blockers"] = open_blockers
    return pr


def _init_git_repo(repo_dir: Path) -> str:
    env = {
        "GIT_AUTHOR_NAME": "Test User",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test User",
        "GIT_COMMITTER_EMAIL": "test@example.com",
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(repo_dir),
    }

    def run(*args: str) -> str:
        proc = subprocess.run(
            ["git", *args],
            cwd=repo_dir,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        return proc.stdout.strip()

    run("init", "-b", "main")
    (repo_dir / "README.md").write_text("# base\n", encoding="utf-8")
    (repo_dir / "tools").mkdir()
    (repo_dir / "tools" / "a.txt").write_text("base-a\n", encoding="utf-8")
    (repo_dir / "editor").mkdir()
    (repo_dir / "editor" / "b.txt").write_text("base-b\n", encoding="utf-8")
    run("add", ".")
    run("commit", "-m", "initial commit")
    return run("rev-parse", "HEAD")


def _commit_on_branch(
    repo_dir: Path,
    branch: str,
    base_sha: str,
    rel_path: str,
    content: str,
) -> str:
    env = {
        "GIT_AUTHOR_NAME": "Test User",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test User",
        "GIT_COMMITTER_EMAIL": "test@example.com",
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(repo_dir),
    }

    def run(*args: str) -> str:
        proc = subprocess.run(
            ["git", *args],
            cwd=repo_dir,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        return proc.stdout.strip()

    run("checkout", "-b", branch, base_sha)
    target = repo_dir / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    run("add", rel_path)
    run("commit", "-m", f"update {rel_path}")
    sha = run("rev-parse", "HEAD")
    run("checkout", "main")
    return sha


class TestValidateOrthogonalLeafBatch(unittest.TestCase):
    def test_valid_two_pr_orthogonal_docs_and_leaf(self) -> None:
        routes = _sample_routes()
        candidates = [
            _make_pr(10, ["docs/guide.md"]),
            _make_pr(11, ["tools/fmt.py"]),
        ]
        plan = batch.validate_orthogonal_leaf_batch(candidates, routes)
        self.assertEqual(plan.action, "build-batch")
        self.assertEqual(plan.selected, (10, 11))
        self.assertEqual(plan.tiers[10], "docs_only")
        self.assertEqual(plan.tiers[11], "leaf")
        self.assertEqual(plan.lanes[10], ())
        self.assertEqual(plan.lanes[11], ("tools",))
        self.assertEqual(plan.domino_selection.selected, (10, 11))
        self.assertEqual(plan.rejected, {})

    def test_valid_four_pr_orthogonal_leaf_batch(self) -> None:
        routes = _sample_routes()
        candidates = [
            _make_pr(1, ["tools/a.py"]),
            _make_pr(2, ["editor/b.py"]),
            _make_pr(3, ["examples/c.fx"]),
            _make_pr(4, ["bench/d.py"]),
            _make_pr(5, ["docs/extra.md"]),
        ]
        plan = batch.validate_orthogonal_leaf_batch(candidates, routes, max_batch_size=4)
        self.assertEqual(plan.action, "build-batch")
        # docs_only (PR #5) ranks ahead of leaf PRs (tier 0 < tier 1).
        self.assertEqual(plan.selected, (5, 1, 2, 3))
        self.assertEqual(plan.rejected[4], "batch-size-limit")

    def test_rejects_root_prs_and_keeps_orthogonal_leaves(self) -> None:
        routes = _sample_routes()
        candidates = [
            _make_pr(100, ["compiler/lexer.rs"]),
            _make_pr(101, ["runtime/gc.c"]),
            _make_pr(102, ["unmapped/file.txt"]),
            _make_pr(103, ["tools/lint.py"]),
            _make_pr(104, ["editor/lsp.py"]),
        ]
        plan = batch.validate_orthogonal_leaf_batch(candidates, routes)
        self.assertEqual(plan.action, "build-batch")
        self.assertEqual(plan.selected, (103, 104))
        self.assertEqual(plan.rejected[100], "ineligible-tier:root")
        self.assertEqual(plan.rejected[101], "ineligible-tier:root")
        self.assertEqual(plan.rejected[102], "ineligible-tier:root")

    def test_rejects_overlapping_files_and_overlapping_lanes(self) -> None:
        routes = _sample_routes()
        candidates = [
            _make_pr(20, ["tools/shared.py"]),
            _make_pr(21, ["tools/shared.py"]),
            _make_pr(22, ["tools/other.py"]),
            _make_pr(23, ["editor/ui.py"]),
        ]
        plan = batch.validate_orthogonal_leaf_batch(candidates, routes)
        self.assertEqual(plan.action, "build-batch")
        self.assertEqual(plan.selected, (20, 23))
        self.assertEqual(plan.rejected[21], "overlapping-files")
        self.assertEqual(plan.rejected[22], "overlapping-lanes")

    def test_rejects_draft_conflicting_cross_repo_blocked_and_labels(self) -> None:
        routes = _sample_routes()
        candidates = [
            _make_pr(30, ["tools/a.py"], is_draft=True),
            _make_pr(31, ["tools/b.py"], mergeable="CONFLICTING"),
            _make_pr(32, ["tools/c.py"], merge_state="DIRTY"),
            _make_pr(33, ["tools/d.py"], is_cross_repo=True),
            _make_pr(34, ["tools/e.py"], open_blockers=[99]),
            _make_pr(35, ["tools/f.py"], labels=["do-not-merge"]),
            _make_pr(36, ["tools/g.py"], labels=["impact:tcb"]),
            _make_pr(
                37,
                ["tools/h.py"],
                status_rollup=[{"status": "COMPLETED", "conclusion": "FAILURE"}],
            ),
            _make_pr(38, []),
            _make_pr(39, ["editor/ok.py"]),
            _make_pr(40, ["examples/ok.fx"]),
        ]
        plan = batch.validate_orthogonal_leaf_batch(candidates, routes)
        self.assertEqual(plan.action, "build-batch")
        self.assertEqual(plan.selected, (39, 40))
        self.assertEqual(plan.rejected[30], "draft-pr")
        self.assertEqual(plan.rejected[31], "conflicting-pr")
        self.assertEqual(plan.rejected[32], "conflicting-pr")
        self.assertEqual(plan.rejected[33], "cross-repo-pr")
        self.assertEqual(plan.rejected[34], "open-blockers")
        self.assertEqual(plan.rejected[35], "blocking-label")
        self.assertEqual(plan.rejected[36], "blocking-label")
        self.assertEqual(plan.rejected[37], "failing-checks")
        self.assertEqual(plan.rejected[38], "missing-changed-files")

    def test_fewer_than_two_eligible_falls_back_to_single_head(self) -> None:
        routes = _sample_routes()
        single = batch.validate_orthogonal_leaf_batch([_make_pr(50, ["tools/a.py"])], routes)
        self.assertEqual(single.action, "fallback-single-head")
        self.assertEqual(single.reason, "insufficient-orthogonal-prs")
        self.assertEqual(single.selected, ())

        empty = batch.validate_orthogonal_leaf_batch([], routes)
        self.assertEqual(empty.action, "fallback-single-head")
        self.assertEqual(empty.selected, ())

        overlap_only = batch.validate_orthogonal_leaf_batch(
            [_make_pr(51, ["tools/a.py"]), _make_pr(52, ["tools/b.py"])],
            routes,
        )
        self.assertEqual(overlap_only.action, "fallback-single-head")
        self.assertEqual(overlap_only.reason, "insufficient-orthogonal-prs")
        self.assertEqual(overlap_only.rejected[52], "overlapping-lanes")

    def test_missing_ci_routes_fails_closed(self) -> None:
        plan = batch.validate_orthogonal_leaf_batch(
            [_make_pr(60, ["docs/a.md"]), _make_pr(61, ["docs/b.md"])],
            None,
        )
        self.assertEqual(plan.action, "fallback-single-head")
        self.assertEqual(plan.reason, "missing-ci-routes")


class TestBuildIntegrationBranch(unittest.TestCase):
    def test_clean_merge_of_two_disjoint_pr_branches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = Path(tmp)
            base_sha = _init_git_repo(repo_dir)
            sha_1 = _commit_on_branch(repo_dir, "pr-101", base_sha, "tools/a.txt", "from-101\n")
            sha_2 = _commit_on_branch(repo_dir, "pr-102", base_sha, "editor/b.txt", "from-102\n")

            branch_name = batch.make_integration_branch_name(base_sha)
            result = batch.build_integration_branch(
                base_sha,
                [(101, sha_1), (102, sha_2)],
                branch_name,
                repo_dir,
            )
            self.assertEqual(result.status, "built")
            self.assertEqual(result.branch_name, branch_name)
            self.assertEqual(result.base_sha, base_sha)
            self.assertEqual(result.merged_prs, (101, 102))
            self.assertIsNone(result.conflicting_pr)
            self.assertTrue(len(result.head_sha) == 40)

            # Verify repo_dir HEAD stayed cleanly on main.
            head_now = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=repo_dir,
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
            self.assertEqual(head_now, base_sha)

            # Verify both files appear on the ephemeral integration branch.
            content_a = subprocess.run(
                ["git", "show", f"{branch_name}:tools/a.txt"],
                cwd=repo_dir,
                capture_output=True,
                text=True,
                check=True,
            ).stdout
            content_b = subprocess.run(
                ["git", "show", f"{branch_name}:editor/b.txt"],
                cwd=repo_dir,
                capture_output=True,
                text=True,
                check=True,
            ).stdout
            self.assertEqual(content_a, "from-101\n")
            self.assertEqual(content_b, "from-102\n")

    def test_conflict_aborts_cleanly_and_deletes_ephemeral_branch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = Path(tmp)
            base_sha = _init_git_repo(repo_dir)
            sha_1 = _commit_on_branch(repo_dir, "pr-201", base_sha, "tools/a.txt", "change-201\n")
            sha_2 = _commit_on_branch(repo_dir, "pr-202", base_sha, "tools/a.txt", "change-202\n")

            branch_name = batch.make_integration_branch_name(base_sha)
            result = batch.build_integration_branch(
                base_sha,
                [(201, sha_1), (202, sha_2)],
                branch_name,
                repo_dir,
            )
            self.assertEqual(result.status, "conflict-fallback-single-head")
            self.assertEqual(result.conflicting_pr, 202)
            self.assertEqual(result.merged_prs, (201,))
            self.assertEqual(result.head_sha, "")
            self.assertEqual(result.reason, "merge-conflict:pr-202")

            # Ephemeral branch must be deleted on conflict.
            branches = subprocess.run(
                ["git", "branch", "--list", branch_name],
                cwd=repo_dir,
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
            self.assertEqual(branches, "")


class TestEvaluateBatchOutcome(unittest.TestCase):
    def test_success_emits_land_batch(self) -> None:
        outcome = batch.evaluate_batch_outcome(
            "success",
            [12, 10, 12, 11],
            branch_name="domino/leaf-batch-abcdef1234",
        )
        self.assertEqual(outcome.action, "land-batch")
        self.assertEqual(outcome.ci_conclusion, "success")
        self.assertEqual(outcome.ordered_prs, (12, 10, 11))
        self.assertTrue(outcome.delete_branch)
        self.assertEqual(outcome.cleanup_branch, "domino/leaf-batch-abcdef1234")

    def test_non_success_falls_back_to_single_head_without_bisect(self) -> None:
        for conclusion in ("failure", "cancelled", "timed_out", "action_required", ""):
            outcome = batch.evaluate_batch_outcome(
                conclusion,
                [10, 11],
                branch_name="domino/leaf-batch-abcdef1234",
            )
            self.assertEqual(outcome.action, "fallback-single-head")
            self.assertEqual(outcome.ordered_prs, ())
            self.assertTrue(outcome.delete_branch)
            self.assertEqual(outcome.cleanup_branch, "domino/leaf-batch-abcdef1234")


class TestWorkflowGovernanceAndCli(unittest.TestCase):
    def test_reusable_workflow_passes_repo_governance(self) -> None:
        wf_path = ROOT / ".github" / "workflows" / "_reusable-domino-leaf-batch.yml"
        self.assertTrue(wf_path.is_file())
        text = wf_path.read_text(encoding="utf-8")
        self.assertIn("workflow_call:", text)
        self.assertIn("persist-credentials: false", text)
        self.assertIn("contents: write", text)
        self.assertIn("pull-requests: write", text)
        self.assertIn("actions: write", text)
        self.assertIn("timeout-minutes:", text)
        self.assertNotIn("--admin", text)
        self.assertNotIn("pull_request_target", text)
        self.assertIn("concurrency:", text)
        self.assertIn("cancel-in-progress: false", text)
        self.assertIn("inputs.base_branch", text)
        self.assertIn("--verify-heads", text)
        self.assertIn("PLANNED_HEADS_JSON", text)
        self.assertIn("--force-with-lease=", text)
        self.assertIn("refs/heads/${branch_name}:${remote_oid}", text)

        errors = gov.check_actions_sha_pinning(ROOT, skip_pin_check=True)
        self.assertEqual(errors, [])

    def test_verify_planned_pr_heads_detects_drift_and_missing_plan(self) -> None:
        self.assertEqual(
            batch.verify_planned_pr_heads({10: "a" * 40}, {10: "a" * 40}),
            (),
        )
        self.assertEqual(
            batch.verify_planned_pr_heads({10: "a" * 40}, {10: "b" * 40}),
            (f"head-drift:pr-10:planned={'a' * 40}:fetched={'b' * 40}",),
        )
        self.assertEqual(
            batch.verify_planned_pr_heads({10: "a" * 40}, {}),
            (f"missing-fetched-head:pr-10:planned={'a' * 40}",),
        )
        self.assertEqual(
            batch.verify_planned_pr_heads({}, {10: "a" * 40}),
            ("missing-planned-heads",),
        )
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "domino_leaf_batch.py"), "--verify-heads"],
            input=json.dumps(
                {
                    "planned_heads": {"10": "a" * 40},
                    "fetched_heads": {"10": "b" * 40},
                }
            ),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 1)
        data = json.loads(proc.stdout)
        self.assertFalse(data["ok"])
        self.assertTrue(data["drift"])

    def test_files_truncated_pr_is_classified_root_and_rejected_from_leaf_batch(self) -> None:
        truncated = _make_pr(1, ["docs/a.md"])
        truncated["files_truncated"] = True
        normal = _make_pr(2, ["tools/x.py"])
        plan = batch.validate_orthogonal_leaf_batch(
            [truncated, normal],
            _sample_routes(),
        )
        self.assertEqual(plan.tiers[1], "root")
        self.assertEqual(plan.rejected[1], "ineligible-tier:root")
        self.assertEqual(plan.action, "fallback-single-head")

    def test_cli_plan_and_evaluate(self) -> None:
        payload = json.dumps(
            {
                "prs": [
                    _make_pr(1, ["docs/a.md"]),
                    _make_pr(2, ["tools/x.py"]),
                ],
                "ci_routes": _sample_routes(),
            }
        )
        plan_proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "domino_leaf_batch.py"), "--plan"],
            input=payload,
            capture_output=True,
            text=True,
            check=True,
        )
        plan_data = json.loads(plan_proc.stdout)
        self.assertEqual(plan_data["action"], "build-batch")
        self.assertEqual(plan_data["selected"], [1, 2])

        eval_proc = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "domino_leaf_batch.py"),
                "--evaluate",
                "--ci-conclusion",
                "failure",
                "--prs",
                "1,2",
                "--branch-name",
                "domino/leaf-batch-1234567890",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        eval_data = json.loads(eval_proc.stdout)
        self.assertEqual(eval_data["action"], "fallback-single-head")
        self.assertTrue(eval_data["delete_branch"])


class TestDominoV3OrderIdealBatch(unittest.TestCase):
    def test_pure_chain_same_file_and_lane_accepted_in_topological_order(self) -> None:
        routes = _sample_routes()
        # Provided intentionally out of topological order to verify sorting by (depth, pr_number).
        candidates = [
            _make_pr(103, ["tools/shared.py"], open_blockers=[102]),
            _make_pr(101, ["tools/shared.py"]),
            _make_pr(102, ["tools/shared.py"], open_blockers=[101]),
        ]
        plan = batch.validate_orthogonal_leaf_batch(candidates, routes)
        self.assertEqual(plan.action, "build-batch")
        self.assertEqual(plan.reason, "order-ideal-leaf-batch")
        self.assertEqual(plan.selected, (101, 102, 103))
        self.assertEqual(plan.depths, {101: 0, 102: 1, 103: 2})
        self.assertEqual(plan.effective_tiers, {101: "leaf", 102: "leaf", 103: "leaf"})
        self.assertEqual(plan.rejected, {})

    def test_parallel_orthogonal_chains_packed_together_topologically(self) -> None:
        routes = _sample_routes()
        candidates = [
            _make_pr(101, ["tools/a.py"]),
            _make_pr(102, ["tools/a.py"], open_blockers=[101]),
            _make_pr(201, ["editor/b.py"]),
            _make_pr(202, ["editor/b.py"], open_blockers=[201]),
        ]
        plan = batch.validate_orthogonal_leaf_batch(candidates, routes, max_batch_size=4)
        self.assertEqual(plan.action, "build-batch")
        self.assertEqual(plan.reason, "order-ideal-leaf-batch")
        # Both depth-0 roots precede both depth-1 dependents.
        self.assertEqual(plan.selected, (101, 201, 102, 202))
        self.assertEqual(plan.rejected, {})

    def test_overlapping_chains_reject_second_chain(self) -> None:
        routes = _sample_routes()
        # Same file overlap between chain 101->102 and chain 201->202.
        same_file = [
            _make_pr(101, ["tools/shared.py"]),
            _make_pr(102, ["tools/shared.py"], open_blockers=[101]),
            _make_pr(201, ["tools/shared.py"]),
            _make_pr(202, ["tools/shared.py"], open_blockers=[201]),
        ]
        plan_file = batch.validate_orthogonal_leaf_batch(same_file, routes)
        self.assertEqual(plan_file.action, "build-batch")
        self.assertEqual(plan_file.selected, (101, 102))
        self.assertEqual(plan_file.rejected[201], "overlapping-files")
        self.assertEqual(plan_file.rejected[202], "overlapping-files")

        # Same lane overlap (different files) between chain 101->102 and chain 201->202.
        same_lane = [
            _make_pr(101, ["tools/a.py"]),
            _make_pr(102, ["tools/a.py"], open_blockers=[101]),
            _make_pr(201, ["tools/b.py"]),
            _make_pr(202, ["tools/b.py"], open_blockers=[201]),
        ]
        plan_lane = batch.validate_orthogonal_leaf_batch(same_lane, routes)
        self.assertEqual(plan_lane.action, "build-batch")
        self.assertEqual(plan_lane.selected, (101, 102))
        self.assertEqual(plan_lane.rejected[201], "overlapping-lanes")
        self.assertEqual(plan_lane.rejected[202], "overlapping-lanes")

    def test_effective_tier_propagation_and_root_chain_exclusivity(self) -> None:
        routes = _sample_routes()
        candidates = [
            _make_pr(101, ["compiler/parser.rs"]),  # root
            _make_pr(102, ["docs/parser.md"], open_blockers=[101]),  # docs_only -> effective root
            _make_pr(201, ["tools/helper.py"]),  # single orthogonal leaf
        ]
        plan = batch.validate_orthogonal_leaf_batch(candidates, routes)
        self.assertEqual(plan.action, "build-batch")
        self.assertEqual(plan.reason, "root-dep-chain-batch")
        self.assertEqual(plan.selected, (101, 102))
        self.assertEqual(plan.tiers[102], "docs_only")
        self.assertEqual(plan.effective_tiers[102], "root")
        self.assertEqual(plan.rejected[201], "root-chain-exclusive")

        # Blocked when root_in_flight=True.
        blocked_plan = batch.validate_orthogonal_leaf_batch(
            candidates,
            routes,
            root_in_flight=True,
        )
        self.assertEqual(blocked_plan.action, "fallback-single-head")
        self.assertEqual(blocked_plan.reason, "root-in-flight")
        self.assertEqual(blocked_plan.rejected[101], "root-in-flight")
        self.assertEqual(blocked_plan.rejected[102], "root-in-flight")

        # CLI --root-in-flight propagates properly.
        proc = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "domino_leaf_batch.py"),
                "--plan",
                "--root-in-flight",
            ],
            input=json.dumps({"prs": candidates, "ci_routes": routes}),
            capture_output=True,
            text=True,
            check=True,
        )
        cli_data = json.loads(proc.stdout)
        self.assertEqual(cli_data["action"], "fallback-single-head")
        self.assertEqual(cli_data["reason"], "root-in-flight")

    def test_external_blocker_cycle_and_upstream_unhealthy_propagation(self) -> None:
        routes = _sample_routes()
        candidates = [
            # External issue blocker
            _make_pr(10, ["tools/ext.py"], open_blockers=[999]),
            # Cycle 101 <-> 102 and downstream 103
            _make_pr(101, ["editor/c1.py"], open_blockers=[102]),
            _make_pr(102, ["editor/c2.py"], open_blockers=[101]),
            _make_pr(103, ["editor/c3.py"], open_blockers=[102]),
            # Unhealthy upstream draft 201 -> 202 -> 203
            _make_pr(201, ["examples/u1.fx"], is_draft=True),
            _make_pr(202, ["examples/u2.fx"], open_blockers=[201]),
            _make_pr(203, ["examples/u3.fx"], open_blockers=[202]),
            # Healthy orthogonal pair so we verify the batch still works cleanly
            _make_pr(301, ["bench/ok1.py"]),
            _make_pr(302, ["docs/ok2.md"]),
        ]
        plan = batch.validate_orthogonal_leaf_batch(candidates, routes)
        self.assertEqual(plan.action, "build-batch")
        self.assertEqual(plan.selected, (302, 301))
        self.assertEqual(plan.rejected[10], "open-blockers")
        self.assertEqual(plan.rejected[101], "blocker-cycle")
        self.assertEqual(plan.rejected[102], "blocker-cycle")
        self.assertEqual(plan.rejected[103], "blocker-cycle")
        self.assertEqual(plan.rejected[201], "draft-pr")
        self.assertEqual(plan.rejected[202], "upstream-unhealthy")
        self.assertEqual(plan.rejected[203], "upstream-unhealthy")

    def test_max_batch_size_trims_to_valid_order_ideal_prefix(self) -> None:
        routes = _sample_routes()
        candidates = [
            _make_pr(101, ["tools/chain.py"]),
            _make_pr(102, ["tools/chain.py"], open_blockers=[101]),
            _make_pr(103, ["tools/chain.py"], open_blockers=[102]),
            _make_pr(104, ["tools/chain.py"], open_blockers=[103]),
        ]
        plan = batch.validate_orthogonal_leaf_batch(candidates, routes, max_batch_size=2)
        self.assertEqual(plan.action, "build-batch")
        self.assertEqual(plan.selected, (101, 102))
        self.assertEqual(plan.rejected[103], "batch-size-limit")
        self.assertEqual(plan.rejected[104], "batch-size-limit")

    def test_git_stacked_chain_merge_toctou_and_outcome(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = Path(tmp)
            base_sha = _init_git_repo(repo_dir)
            # Stacked chain: PR 101 builds on base_sha; PR 102 stacks on 101 (same file).
            sha_101 = _commit_on_branch(
                repo_dir, "pr-101", base_sha, "tools/a.txt", "line-1\nline-2\n"
            )
            sha_102 = _commit_on_branch(
                repo_dir, "pr-102", sha_101, "tools/a.txt", "line-1\nline-2\nline-3\n"
            )

            branch_name = batch.make_integration_branch_name(base_sha)
            result = batch.build_integration_branch(
                base_sha,
                [(101, sha_101), (102, sha_102)],
                branch_name,
                repo_dir,
            )
            self.assertEqual(result.status, "built")
            self.assertEqual(result.merged_prs, (101, 102))
            self.assertIsNone(result.conflicting_pr)

            content = subprocess.run(
                ["git", "show", f"{branch_name}:tools/a.txt"],
                cwd=repo_dir,
                capture_output=True,
                text=True,
                check=True,
            ).stdout
            self.assertEqual(content, "line-1\nline-2\nline-3\n")

            # TOCTOU catches mid-chain head mutation on PR 102.
            drift = batch.verify_planned_pr_heads(
                {101: sha_101, 102: sha_102},
                {101: sha_101, 102: "c" * 40},
            )
            self.assertEqual(len(drift), 1)
            self.assertIn("head-drift:pr-102", drift[0])

            # Success preserves topological ordering.
            ok_outcome = batch.evaluate_batch_outcome(
                "success",
                [101, 102],
                branch_name=branch_name,
            )
            self.assertEqual(ok_outcome.action, "land-batch")
            self.assertEqual(ok_outcome.ordered_prs, (101, 102))

            # Failure falls back to single-head without bisection.
            fail_outcome = batch.evaluate_batch_outcome(
                "failure",
                [101, 102],
                branch_name=branch_name,
            )
            self.assertEqual(fail_outcome.action, "fallback-single-head")
            self.assertEqual(fail_outcome.ordered_prs, ())
            self.assertTrue(fail_outcome.delete_branch)



    def test_cli_plan_reads_open_blockers_by_pr_from_stdin_dict(self) -> None:
        import io
        from unittest import mock

        payload = {
            "prs": [
                _make_pr(101, ["tools/a.py"], head_sha="1" * 40),
                _make_pr(102, ["tools/a.py"], head_sha="2" * 40),
            ],
            "ci_routes": _sample_routes(),
            "open_blockers_by_pr": {"102": [101]},
        }
        buf = io.StringIO()
        with (
            mock.patch.object(sys, "stdin", io.StringIO(json.dumps(payload))),
            mock.patch.object(sys, "stdout", buf),
        ):
            rc = batch.main(["--plan"])
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["action"], "build-batch")
        self.assertEqual(out["selected"], [101, 102])
        self.assertEqual(out["depths"], {"101": 0, "102": 1})


if __name__ == "__main__":
    unittest.main()
