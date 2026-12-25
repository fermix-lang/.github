"""Unit tests for Domino PR refresh hardening, blocker cycle detection, and GraphQL batching."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import auto_merge_policy as amp  # noqa: E402
import pr_refresh_policy as refresh  # noqa: E402


def _make_pr(
    number: int,
    *,
    merge_state: str = "BEHIND",
    mergeable: str = "MERGEABLE",
    is_draft: bool = False,
    is_cross_repo: bool = False,
    auto_merge: bool = True,
    labels: list[Any] | None = None,
    status_check_rollup: Any = None,
    is_behind: bool | None = None,
    body: str = "",
) -> dict[str, Any]:
    pr: dict[str, Any] = {
        "number": number,
        "headRefName": f"feat/pr-{number}",
        "headRefOid": f"{number:040x}",
        "isDraft": is_draft,
        "isCrossRepository": is_cross_repo,
        "mergeable": mergeable,
        "mergeStateStatus": merge_state,
        "body": body,
        "autoMergeRequest": {"enabledAt": "2026-12-18T00:00:00Z"} if auto_merge else None,
    }
    if labels is not None:
        pr["labels"] = labels
    if status_check_rollup is not None:
        pr["statusCheckRollup"] = status_check_rollup
    if is_behind is not None:
        pr["is_behind"] = is_behind
    return pr


def _make_graphql_pr_node(
    number: int,
    *,
    merge_state: str = "BEHIND",
    mergeable: str = "MERGEABLE",
    is_draft: bool = False,
    is_cross_repo: bool = False,
    auto_merge: bool = True,
    label_names: list[str] | None = None,
    rollup_state: str = "SUCCESS",
    contexts: list[dict[str, Any]] | None = None,
    body: str = "",
) -> dict[str, Any]:
    return {
        "number": number,
        "headRefName": f"feat/pr-{number}",
        "headRefOid": f"{number:040x}",
        "isCrossRepository": is_cross_repo,
        "isDraft": is_draft,
        "mergeable": mergeable,
        "mergeStateStatus": merge_state,
        "body": body,
        "autoMergeRequest": {"enabledAt": "2026-12-18T00:00:00Z"} if auto_merge else None,
        "labels": {"nodes": [{"name": name} for name in (label_names or [])]},
        "commits": {
            "nodes": [
                {
                    "commit": {
                        "statusCheckRollup": {
                            "state": rollup_state,
                            "contexts": {"nodes": contexts or []},
                        }
                    }
                }
            ]
        },
    }


class DominoRefreshHardeningTests(unittest.TestCase):
    def test_blocking_labels_mirror_auto_merge_policy(self) -> None:
        self.assertEqual(refresh.BLOCKING_LABELS, amp.BLOCKING_LABELS)
        self.assertIn("status:blocked", refresh.BLOCKING_LABELS)
        self.assertIn("do-not-merge", refresh.BLOCKING_LABELS)

    def test_unknown_merge_state_selected_when_git_behind_confirmed(self) -> None:
        prs = [
            _make_pr(10, merge_state="UNKNOWN"),
            _make_pr(11, merge_state=""),
            _make_pr(12, merge_state="UNKNOWN"),
            _make_pr(13, merge_state="UNKNOWN", mergeable="CONFLICTING"),
            _make_pr(14, merge_state="DIRTY"),
        ]
        # #10 confirmed via behind_prs, #11 confirmed via behind_prs, #12 unconfirmed,
        # #13 CONFLICTING and #14 DIRTY must still be skipped even if in behind_prs.
        selected = refresh.select_domino_refresh_targets(
            prs,
            max_domino_refreshes=5,
            behind_prs={10, 11, 13, 14},
        )
        self.assertEqual(selected, (10, 11))

    def test_unknown_merge_state_accepts_pr_is_behind_flag_and_skips_unconfirmed(self) -> None:
        prs = [
            _make_pr(20, merge_state="UNKNOWN", is_behind=False),
            _make_pr(21, merge_state="UNKNOWN", is_behind=True),
            _make_pr(22, merge_state="CLEAN", is_behind=True),
        ]
        self.assertEqual(refresh.select_domino_refresh_targets(prs, max_domino_refreshes=5), (21,))
        # Backward compatibility when behind_prs is omitted and is_behind is absent:
        self.assertEqual(
            refresh.select_domino_refresh_targets([_make_pr(23, merge_state="UNKNOWN")]),
            (),
        )

    def test_blocking_labels_skipped_so_next_clean_pr_advances(self) -> None:
        prs = [
            _make_pr(10, labels=[{"name": "status:blocked"}]),
            _make_pr(11, labels=[{"name": "DO-NOT-MERGE"}]),
            _make_pr(12, labels=["review:deep"]),
            _make_pr(13, labels=[{"name": "Impact:ABI"}]),
            _make_pr(14, labels=[{"name": "review:fast"}, {"name": "bug"}]),
        ]
        self.assertEqual(refresh.select_domino_refresh_targets(prs, max_domino_refreshes=1), (14,))
        self.assertEqual(refresh.select_domino_refresh_targets(prs, max_domino_refreshes=5), (14,))

    def test_unstable_and_failing_rollup_skipped_while_pending_or_success_eligible(self) -> None:
        prs = [
            _make_pr(10, merge_state="UNSTABLE"),
            _make_pr(11, status_check_rollup=[{"conclusion": "FAILURE", "status": "COMPLETED"}]),
            _make_pr(12, status_check_rollup=[{"conclusion": "ERROR", "status": "COMPLETED"}]),
            _make_pr(13, status_check_rollup=[{"conclusion": "TIMED_OUT", "status": "COMPLETED"}]),
            _make_pr(14, status_check_rollup=[{"conclusion": "CANCELLED", "status": "COMPLETED"}]),
            _make_pr(
                15,
                status_check_rollup=[{"conclusion": "ACTION_REQUIRED", "status": "COMPLETED"}],
            ),
            _make_pr(16, status_check_rollup=[{"state": "FAILURE"}]),
            _make_pr(17, status_check_rollup=[{"state": "ERROR"}]),
            _make_pr(
                18,
                status_check_rollup=[
                    {"conclusion": "SUCCESS", "status": "COMPLETED"},
                    {"conclusion": "", "status": "IN_PROGRESS"},
                ],
            ),
            _make_pr(19, status_check_rollup=[{"state": "PENDING"}]),
            _make_pr(20, status_check_rollup=[]),
        ]
        self.assertEqual(refresh.select_domino_refresh_targets(prs, max_domino_refreshes=1), (18,))
        self.assertEqual(
            refresh.select_domino_refresh_targets(prs, max_domino_refreshes=5),
            (18, 19, 20),
        )

    def test_select_domino_cli_accepts_behind_prs_and_filters_blocked_and_failing(self) -> None:
        payload = {
            "prs": [
                _make_pr(10, merge_state="UNKNOWN", labels=[{"name": "status:blocked"}]),
                _make_pr(
                    11,
                    merge_state="UNKNOWN",
                    status_check_rollup=[{"conclusion": "FAILURE"}],
                ),
                _make_pr(12, merge_state="UNKNOWN"),
            ],
            "open_blockers_by_pr": {},
            "behind_prs": [10, 11, 12],
            "max_domino_refreshes": 1,
        }
        buf = io.StringIO()
        with (
            patch.object(sys, "stdin", io.StringIO(json.dumps(payload))),
            redirect_stdout(buf),
        ):
            rc = refresh.main(["--select-domino"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf.getvalue()), [12])


class BlockerCycleDetectionTests(unittest.TestCase):
    def test_acyclic_chain_and_external_issue_return_empty(self) -> None:
        self.assertEqual(
            refresh.detect_blocker_cycles({10: [11], 11: [12], 12: [99]}),
            (),
        )
        self.assertEqual(refresh.detect_blocker_cycles({}), ())

    def test_self_loop_detected(self) -> None:
        self.assertEqual(
            refresh.detect_blocker_cycles({10: [10]}),
            ((10, 10),),
        )

    def test_two_node_cycle_deduplicated_canonically(self) -> None:
        self.assertEqual(
            refresh.detect_blocker_cycles({11: [10], 10: [11]}),
            ((10, 11, 10),),
        )

    def test_three_node_cycle_starts_at_smallest_pr(self) -> None:
        self.assertEqual(
            refresh.detect_blocker_cycles({12: [10], 10: [11], 11: [12]}),
            ((10, 11, 12, 10),),
        )

    def test_mixed_graph_with_cycle_acyclic_branch_and_external_issue(self) -> None:
        graph = {
            20: [21, 99],
            21: [20],
            30: [31, 99],
            31: [99],
            40: [40],
        }
        self.assertEqual(
            refresh.detect_blocker_cycles(graph),
            ((20, 21, 20), (40, 40)),
        )

    def test_select_cycle_members_self_two_three_and_overlapping_cycles(self) -> None:
        self.assertEqual(refresh.select_cycle_members([(10, 10)]), {10: (10, 10)})
        self.assertEqual(
            refresh.select_cycle_members([(10, 11, 10)]),
            {10: (10, 11, 10), 11: (10, 11, 10)},
        )
        self.assertEqual(
            refresh.select_cycle_members([(10, 11, 12, 10)]),
            {
                10: (10, 11, 12, 10),
                11: (10, 11, 12, 10),
                12: (10, 11, 12, 10),
            },
        )
        # Overlapping cycles map every participating PR to its shortest canonical cycle.
        self.assertEqual(
            refresh.select_cycle_members([(10, 11, 12, 10), (10, 12, 10), (10, 11, 10)]),
            {
                10: (10, 11, 10),
                11: (10, 11, 10),
                12: (10, 12, 10),
            },
        )
        self.assertEqual(refresh.select_cycle_members([]), {})

    def test_detect_cycles_cli_reads_stdin_and_outputs_cycles_and_members(self) -> None:
        payload = {
            "open_blockers_by_pr": {
                "10": [11, 99],
                "11": [12],
                "12": [10],
                "15": [99],
            }
        }
        buf = io.StringIO()
        with (
            patch.object(sys, "stdin", io.StringIO(json.dumps(payload))),
            redirect_stdout(buf),
        ):
            rc = refresh.main(["--detect-cycles"])
        self.assertEqual(rc, 0)
        self.assertEqual(
            json.loads(buf.getvalue()),
            {
                "cycles": [[10, 11, 12, 10]],
                "cycle_members": {
                    "10": [10, 11, 12, 10],
                    "11": [10, 11, 12, 10],
                    "12": [10, 11, 12, 10],
                },
            },
        )


class GraphQLBatchingTests(unittest.TestCase):
    def test_fetch_open_prs_graphql_paginates_multiple_pages_without_truncation(self) -> None:
        page1 = {
            "data": {
                "repository": {
                    "pullRequests": {
                        "pageInfo": {"hasNextPage": True, "endCursor": "cursor-p1"},
                        "nodes": [
                            _make_graphql_pr_node(
                                101,
                                label_names=["review:fast"],
                                contexts=[{"__typename": "CheckRun", "conclusion": "SUCCESS"}],
                            ),
                            _make_graphql_pr_node(
                                102,
                                label_names=["status:blocked"],
                                rollup_state="FAILURE",
                                contexts=[{"__typename": "CheckRun", "conclusion": "SUCCESS"}],
                            ),
                        ],
                    }
                }
            }
        }
        page2 = {
            "data": {
                "repository": {
                    "pullRequests": {
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "nodes": [
                            # Duplicate #102 across pages should be deduplicated cleanly.
                            _make_graphql_pr_node(102, label_names=["status:blocked"]),
                            _make_graphql_pr_node(
                                103,
                                merge_state="UNKNOWN",
                                body="Blocked by #55",
                                contexts=[{"__typename": "StatusContext", "state": "PENDING"}],
                            ),
                        ],
                    }
                }
            }
        }
        # gh api graphql --paginate emits concatenated JSON objects (no comma separator).
        concatenated_stdout = json.dumps(page1) + "\n" + json.dumps(page2) + "\n"
        captured_cmds: list[list[str]] = []

        def fake_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
            captured_cmds.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout=concatenated_stdout, stderr="")

        prs = refresh.fetch_open_prs_graphql("fermix-lang/fermix", "main", run_cmd=fake_run)
        self.assertEqual(len(captured_cmds), 1)
        cmd = captured_cmds[0]
        self.assertEqual(cmd[:4], ["gh", "api", "graphql", "--paginate"])
        self.assertIn("owner=fermix-lang", cmd)
        self.assertIn("name=fermix", cmd)
        self.assertIn("baseRefName=main", cmd)
        self.assertIn("pageInfo", refresh.OPEN_PRS_GRAPHQL_QUERY)
        self.assertIn("endCursor", refresh.OPEN_PRS_GRAPHQL_QUERY)

        self.assertEqual([pr["number"] for pr in prs], [101, 102, 103])
        self.assertEqual(prs[0]["labels"], [{"name": "review:fast"}])
        # Rollup-level FAILURE state is preserved even if context list only showed SUCCESS.
        self.assertTrue(refresh._has_failing_status_check(prs[1]))
        self.assertEqual(prs[2]["body"], "Blocked by #55")
        self.assertEqual(
            refresh.select_domino_refresh_targets(prs, max_domino_refreshes=5),
            (101,),
        )

    def test_graphql_connection_truncation_fails_closed(self) -> None:
        node = _make_graphql_pr_node(200, label_names=["seed-refresh"])
        node["title"] = "chore(seed): refresh bootstrap/seed/fermix1.c"
        node["labels"] = {
            "pageInfo": {"hasNextPage": True},
            "nodes": [{"name": "seed-refresh"}],
        }
        node["files"] = {
            "pageInfo": {"hasNextPage": True},
            "nodes": [{"path": "bootstrap/seed/fermix1.c"}],
        }
        node["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]["pageInfo"] = {
            "hasNextPage": True
        }
        pr = refresh.normalize_graphql_pr(node)
        self.assertTrue(pr["labels_truncated"])
        self.assertTrue(pr["files_truncated"])
        self.assertTrue(pr["contexts_truncated"])
        self.assertFalse(refresh.is_seed_refresh_exempt_pr(pr))
        self.assertTrue(refresh._has_failing_status_check(pr))
        self.assertEqual(
            refresh.classify_pr_tier_and_lanes(
                ["docs/guide.md"],
                DominoV2SchedulerTests.SAMPLE_ROUTES,
                files_truncated=True,
            ),
            ("root", ()),
        )
        self.assertEqual(refresh.select_domino_refresh_targets([pr]), ())

        # Query must request pageInfo.hasNextPage on PRs, labels, files, and contexts.
        self.assertGreaterEqual(refresh.OPEN_PRS_GRAPHQL_QUERY.count("hasNextPage"), 4)

    def test_fetch_open_prs_graphql_raises_on_cli_or_graphql_error(self) -> None:
        def fail_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="HTTP 502")

        with self.assertRaises(RuntimeError):
            refresh.fetch_open_prs_graphql("fermix-lang/fermix", "main", run_cmd=fail_run)

        def err_body_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(
                cmd, 0, stdout=json.dumps({"errors": [{"message": "rate limit"}]}), stderr=""
            )

        with self.assertRaises(RuntimeError):
            refresh.fetch_open_prs_graphql("fermix-lang/fermix", "main", run_cmd=err_body_run)

    def test_fetch_blocker_states_batches_and_short_circuits_known_open_prs(self) -> None:
        captured_cmds: list[list[str]] = []

        def fake_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
            captured_cmds.append(cmd)
            query = next(arg[len("query=") :] for arg in cmd if arg.startswith("query="))
            repo_nodes: dict[str, Any] = {}
            if "r_20:" in query:
                repo_nodes["r_20"] = {"__typename": "Issue", "state": "CLOSED"}
            if "r_21:" in query:
                repo_nodes["r_21"] = {"__typename": "PullRequest", "state": "MERGED"}
            if "r_22:" in query:
                repo_nodes["r_22"] = {"__typename": "PullRequest", "state": "CLOSED"}
            if "r_23:" in query:
                repo_nodes["r_23"] = {"__typename": "Issue", "state": "OPEN"}
            if "r_24:" in query:
                # Missing/inaccessible ref must fail closed as open.
                repo_nodes["r_24"] = None
            return subprocess.CompletedProcess(
                cmd, 0, stdout=json.dumps({"data": {"repository": repo_nodes}}), stderr=""
            )

        # #10 is already in known_open_refs (0 API calls needed for it).
        # Remaining 5 refs [20, 21, 22, 23, 24] with batch_size=2 -> 3 GraphQL calls (not 6 REST).
        states = refresh.fetch_blocker_states_graphql(
            "fermix-lang/fermix",
            [10, 20, 21, 22, 23, 24, 20],
            known_open_refs={10},
            batch_size=2,
            run_cmd=fake_run,
        )
        self.assertEqual(len(captured_cmds), 3)
        self.assertEqual(
            states,
            {
                10: "open",
                20: "closed",
                21: "closed",
                22: "closed",
                23: "open",
                24: "open",
            },
        )

    def test_resolve_open_blockers_by_pr_fail_closed_and_zero_calls_for_known_open(self) -> None:
        prs = [
            _make_pr(10, body="No blockers"),
            _make_pr(11, body="Blocked by #10"),
            _make_pr(12, body="Depends on #999", is_cross_repo=True),
        ]
        called = False

        def should_not_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
            nonlocal called
            called = True
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="boom")

        # #10 is already an open PR in `prs`, and #12 is cross-repo (skipped) -> 0 API calls!
        resolved = refresh.resolve_open_blockers_by_pr(
            "fermix-lang/fermix", prs, run_cmd=should_not_run
        )
        self.assertFalse(called)
        self.assertEqual(resolved, {11: [10]})

        # When an external ref query fails, fail-closed marks it open.
        prs_external = [_make_pr(15, body="Blocked by #500")]
        resolved_fail_closed = refresh.resolve_open_blockers_by_pr(
            "fermix-lang/fermix", prs_external, run_cmd=should_not_run
        )
        self.assertTrue(called)
        self.assertEqual(resolved_fail_closed, {15: [500]})

    def test_select_git_fetch_candidates_skips_ineligible_prs(self) -> None:
        prs = [
            _make_pr(1, is_draft=True, merge_state="UNKNOWN"),
            _make_pr(2, is_cross_repo=True, merge_state="UNKNOWN"),
            _make_pr(3, mergeable="CONFLICTING", merge_state="UNKNOWN"),
            _make_pr(4, merge_state="DIRTY"),
            _make_pr(5, merge_state="UNKNOWN"),  # blocked by open ref
            _make_pr(6, merge_state="UNKNOWN", labels=[{"name": "status:blocked"}]),
            _make_pr(
                7,
                merge_state="UNKNOWN",
                status_check_rollup=[{"conclusion": "FAILURE"}],
            ),
            _make_pr(8, merge_state="CLEAN"),
            _make_pr(9, merge_state="BEHIND"),  # already confirmed BEHIND by GraphQL
            _make_pr(10, merge_state="UNKNOWN"),  # eligible UNKNOWN -> needs fetch
            _make_pr(11, merge_state=""),  # eligible empty -> needs fetch
            _make_pr(12, merge_state="UNKNOWN"),  # cycle member -> drafted, skip
        ]
        open_blockers = {5: [99]}

        # Common push (no gate change, Domino mode): ONLY #10 and #11 need pre-selection git fetch.
        self.assertEqual(
            refresh.select_git_fetch_candidates(
                prs,
                open_blockers,
                has_gate_change=False,
                domino_mode=True,
                cycle_member_prs={12},
            ),
            (10, 11),
        )

        # Gate-changing push: skip draft(#1), fork(#2), conflicting(#3), blocked(#5), cycle(#12);
        # fetch all remaining eligible PRs (#4, #6, #7, #8, #9, #10, #11).
        self.assertEqual(
            refresh.select_git_fetch_candidates(
                prs,
                open_blockers,
                has_gate_change=True,
                domino_mode=True,
                cycle_member_prs={12},
            ),
            (4, 6, 7, 8, 9, 10, 11),
        )

        # Neither gate change nor Domino mode: zero fetches.
        self.assertEqual(
            refresh.select_git_fetch_candidates(
                prs,
                open_blockers,
                has_gate_change=False,
                domino_mode=False,
                cycle_member_prs={12},
            ),
            (),
        )

    def test_cli_select_fetch_candidates_and_resolve_blockers(self) -> None:
        payload = {
            "prs": [
                _make_pr(10, merge_state="BEHIND"),
                _make_pr(11, merge_state="UNKNOWN"),
                _make_pr(12, merge_state="UNKNOWN", is_draft=True),
            ],
            "open_blockers_by_pr": {},
            "has_gate_change": False,
            "domino_mode": True,
            "cycle_member_prs": [],
        }
        buf = io.StringIO()
        with (
            patch.object(sys, "stdin", io.StringIO(json.dumps(payload))),
            redirect_stdout(buf),
        ):
            rc = refresh.main(["--select-fetch-candidates"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf.getvalue()), [11])

        buf_blockers = io.StringIO()
        prs_for_blockers = [_make_pr(20), _make_pr(21, body="Depends on #20")]
        with (
            patch.object(sys, "stdin", io.StringIO(json.dumps(prs_for_blockers))),
            redirect_stdout(buf_blockers),
        ):
            rc2 = refresh.main(["--resolve-blockers", "--repo", "fermix-lang/fermix"])
        self.assertEqual(rc2, 0)
        self.assertEqual(json.loads(buf_blockers.getvalue()), {"21": [20]})

    def test_workflow_uses_paginated_graphql_and_no_per_pr_rest_blockers(self) -> None:
        wf = (ROOT / ".github" / "workflows" / "ci-refresh-open-prs.yml").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("gh pr list", wf)
        self.assertNotIn('repos/${REPO}/issues/${ref_n}', wf)
        self.assertIn("--fetch-open-prs", wf)
        self.assertIn("--resolve-blockers", wf)
        self.assertIn("--select-fetch-candidates", wf)
        self.assertIn("--has-gate-change", wf)


class DominoV2SchedulerTests(unittest.TestCase):
    SAMPLE_ROUTES: dict[str, Any] = {
        "schema": "fermix-ci-routes-v1",
        "always_full_paths": [
            ".github/ci-routes.json",
            ".github/workflows/ci.yml",
            "SPEC.md",
            "docs/abi.md",
        ],
        "docs_only_patterns": [
            "README.md",
            "docs/**",
        ],
        "lanes": {
            "governance": {
                "always": True,
                "patterns": [],
            },
            "compiler_bootstrap": {
                "always": False,
                "patterns": ["bootstrap/**", "runtime/**", "std/**"],
            },
            "tools_and_editor": {
                "always": False,
                "patterns": ["tools/**", "editors/vscode-fermix/**"],
            },
            "examples_leaf": {
                "always": False,
                "tier": "leaf",
                "patterns": ["examples/**"],
            },
            "custom_root": {
                "always": False,
                "tier": "root",
                "patterns": ["backends/**"],
            },
        },
    }

    def test_seed_refresh_exemption_passes_when_all_five_conditions_hold(self) -> None:
        seed_pr = _make_pr(
            50,
            labels=[
                {"name": "seed-refresh"},
                {"name": "review:deep"},
                {"name": "impact:abi"},
                {"name": "impact:seed"},
                {"name": "seed-break-glass"},
            ],
        )
        seed_pr["title"] = "chore(seed): refresh bootstrap/seed/fermix1.c"
        seed_pr["changed_files"] = ["bootstrap/seed/fermix1.c"]
        self.assertTrue(refresh.is_seed_refresh_exempt_pr(seed_pr))
        self.assertEqual(refresh.select_domino_refresh_targets([seed_pr]), (50,))

    def test_seed_refresh_exemption_blocks_hard_label_extra_file_or_wrong_title(self) -> None:
        def _base_seed(num: int) -> dict[str, Any]:
            pr = _make_pr(
                num,
                labels=[
                    {"name": "seed-refresh"},
                    {"name": "impact:seed"},
                    {"name": "seed-break-glass"},
                ],
            )
            pr["title"] = "chore(seed): refresh bootstrap/seed/fermix1.c"
            pr["changed_files"] = ["bootstrap/seed/fermix1.c"]
            return pr

        for hard_lbl in (
            "do-not-merge",
            "status:blocked",
            "human:architecture",
            "stage0-break-glass",
            "impact:tcb",
        ):
            pr = _base_seed(60)
            pr["labels"].append({"name": hard_lbl})
            self.assertFalse(refresh.is_seed_refresh_exempt_pr(pr), hard_lbl)
            self.assertEqual(refresh.select_domino_refresh_targets([pr]), (), hard_lbl)

        extra_file_pr = _base_seed(61)
        extra_file_pr["changed_files"] = ["bootstrap/seed/fermix1.c", "runtime/rt.c"]
        self.assertFalse(refresh.is_seed_refresh_exempt_pr(extra_file_pr))
        self.assertEqual(refresh.select_domino_refresh_targets([extra_file_pr]), ())

        missing_files_pr = _base_seed(62)
        del missing_files_pr["changed_files"]
        self.assertFalse(refresh.is_seed_refresh_exempt_pr(missing_files_pr))
        self.assertEqual(refresh.select_domino_refresh_targets([missing_files_pr]), ())

        wrong_title_pr = _base_seed(63)
        wrong_title_pr["title"] = "feat: not a seed refresh"
        self.assertFalse(refresh.is_seed_refresh_exempt_pr(wrong_title_pr))
        self.assertEqual(refresh.select_domino_refresh_targets([wrong_title_pr]), ())

    def test_load_ci_routes_fails_closed_when_missing_or_invalid(self) -> None:
        self.assertIsNone(refresh.load_ci_routes(ROOT / "nonexistent-ci-routes.json"))
        self.assertEqual(
            refresh.classify_pr_tier_and_lanes(["README.md"], None),
            ("root", ()),
        )
        self.assertEqual(
            refresh.classify_pr_tier_and_lanes([], self.SAMPLE_ROUTES),
            ("root", ()),
        )

    def test_docs_and_leaf_first_priority_over_older_root_pr(self) -> None:
        prs = [
            _make_pr(10),  # oldest, root
            _make_pr(11),  # newer, leaf
            _make_pr(12),  # newest, docs_only
        ]
        changed = {
            10: ["bootstrap/stage1/src/main.c"],
            11: ["tools/fermix-fmt/main.rs"],
            12: ["docs/guide.md"],
        }
        plan = refresh.select_domino_plan(
            prs,
            max_domino_refreshes=3,
            ci_routes=self.SAMPLE_ROUTES,
            changed_files_by_pr=changed,
        )
        self.assertEqual(plan.selected, (12, 11, 10))
        self.assertEqual(plan.tiers[10], "root")
        self.assertEqual(plan.tiers[11], "leaf")
        self.assertEqual(plan.tiers[12], "docs_only")

    def test_tier_classification_fails_closed_for_root_coupling_paths(self) -> None:
        for path in (
            "SPEC.md",
            "docs/abi.md",
            ".github/workflows/ci.yml",
            "CODEOWNERS",
            "pyproject.toml",
            "uv.lock",
            "TOOLCHAIN.toml",
            "bootstrap/seed/fermix1.c",
            "runtime/rt.c",
            "std/core.fx",
            "backends/llvm/emit.rs",
            "unmapped/file.txt",
        ):
            tier, _ = refresh.classify_pr_tier_and_lanes([path], self.SAMPLE_ROUTES)
            self.assertEqual(tier, "root", path)

    def test_root_coupling_pattern_precedes_docs_only_for_docs_abi(self) -> None:
        routes = {
            "docs_only_patterns": ["docs/**", "README.md"],
            "lanes": {
                "docs_lane": {"tier": "leaf", "patterns": ["docs/**", "README.md"]},
            },
        }
        self.assertEqual(
            refresh.classify_pr_tier_and_lanes(["docs/abi.md"], routes),
            ("root", ("docs_lane",)),
        )
        self.assertEqual(
            refresh.classify_pr_tier_and_lanes(["docs/guide.md"], routes),
            ("docs_only", ("docs_lane",)),
        )

    def test_inflight_root_pauses_domino_but_failed_root_triggers_failover(self) -> None:
        behind_leaf = _make_pr(20, merge_state="BEHIND")
        inflight_root = _make_pr(
            15,
            merge_state="CLEAN",
            status_check_rollup=[{"status": "IN_PROGRESS", "conclusion": ""}],
        )
        changed = {
            15: ["bootstrap/stage1/src/main.c"],
            20: ["docs/intro.md"],
        }
        paused = refresh.select_domino_plan(
            [inflight_root, behind_leaf],
            ci_routes=self.SAMPLE_ROUTES,
            changed_files_by_pr=changed,
        )
        self.assertEqual(paused.selected, ())
        self.assertEqual(paused.reason, "root-in-flight")

        failed_root = _make_pr(
            16,
            merge_state="CLEAN",
            status_check_rollup=[
                {"status": "IN_PROGRESS", "conclusion": ""},
                {"status": "COMPLETED", "conclusion": "FAILURE"},
            ],
        )
        failover = refresh.select_domino_plan(
            [failed_root, behind_leaf],
            ci_routes=self.SAMPLE_ROUTES,
            changed_files_by_pr={
                16: ["bootstrap/stage1/src/main.c"],
                20: ["docs/intro.md"],
            },
        )
        self.assertEqual(failover.selected, (20,))
        self.assertEqual(failover.reason, "docs_only-single")

    def test_orthogonal_leaf_batching_disjoint_files_and_lanes_and_root_single(self) -> None:
        prs = [
            _make_pr(10),  # docs_only A
            _make_pr(11),  # docs_only B (disjoint file, empty lanes)
            _make_pr(12),  # docs_only C (overlaps file with #10 -> excluded)
            _make_pr(13),  # leaf tools_and_editor
            _make_pr(14),  # leaf tools_and_editor (same lane as #13 -> excluded)
            _make_pr(15),  # leaf examples_leaf (disjoint file & lane -> included)
            _make_pr(16),  # root (never batched with leaf/docs)
        ]
        changed = {
            10: ["docs/a.md"],
            11: ["docs/b.md"],
            12: ["docs/a.md", "docs/c.md"],
            13: ["tools/fmt.rs"],
            14: ["editors/vscode-fermix/ext.ts"],
            15: ["examples/hello.fx"],
            16: ["runtime/rt.c"],
        }
        plan = refresh.select_domino_plan(
            prs,
            ci_routes=self.SAMPLE_ROUTES,
            changed_files_by_pr=changed,
            max_leaf_batch=4,
            leaf_batch_mode=True,
        )
        self.assertEqual(plan.selected, (10, 11, 13, 15))
        self.assertEqual(plan.reason, "leaf-batch")

        # When only Root PRs are behind, batch size is strictly 1 even with max_leaf_batch=4.
        root_prs = [_make_pr(30), _make_pr(31)]
        root_plan = refresh.select_domino_plan(
            root_prs,
            ci_routes=self.SAMPLE_ROUTES,
            changed_files_by_pr={
                30: ["bootstrap/a.c"],
                31: ["runtime/b.c"],
            },
            max_leaf_batch=4,
            leaf_batch_mode=True,
        )
        self.assertEqual(root_plan.selected, (30,))
        self.assertEqual(root_plan.reason, "root-single")

    def test_cli_select_domino_with_reason_and_workflow_non_push_safety(self) -> None:
        payload = {
            "prs": [
                _make_pr(40, merge_state="BEHIND"),
                _make_pr(41, merge_state="BEHIND"),
            ],
            "ci_routes": self.SAMPLE_ROUTES,
            "changed_files_by_pr": {
                "40": ["bootstrap/stage1/src/main.c"],
                "41": ["docs/new.md"],
            },
            "max_leaf_batch": 2,
            "leaf_batch_mode": True,
        }
        buf = io.StringIO()
        with (
            patch.object(sys, "stdin", io.StringIO(json.dumps(payload))),
            redirect_stdout(buf),
        ):
            rc = refresh.main(["--select-domino", "--with-reason"])
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["selected"], [41])
        self.assertEqual(out["reason"], "docs_only-single")
        self.assertEqual(out["tiers"]["41"], "docs_only")

        wf = (ROOT / ".github" / "workflows" / "ci-refresh-open-prs.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("max_leaf_batch", wf)
        self.assertIn('if [ "$EVENT_NAME" != "push" ]', wf)
        self.assertIn("--with-reason", wf)


class DominoV2RootAgingTests(unittest.TestCase):
    SAMPLE_ROUTES = DominoV2SchedulerTests.SAMPLE_ROUTES

    def test_count_consecutive_fast_merges_stops_at_root_or_empty(self) -> None:
        self.assertEqual(refresh.DEFAULT_ROOT_AGING_THRESHOLD, 3)
        self.assertEqual(refresh.count_consecutive_fast_merges([], self.SAMPLE_ROUTES), 0)
        self.assertEqual(refresh.count_consecutive_fast_merges([["docs/a.md"]], None), 0)
        self.assertEqual(
            refresh.count_consecutive_fast_merges(
                [
                    ["docs/a.md"],
                    ["tools/fmt.rs"],
                    ["examples/hello.fx"],
                    ["runtime/rt.c"],
                    ["docs/b.md"],
                ],
                self.SAMPLE_ROUTES,
            ),
            3,
        )
        # Empty commit stops the streak immediately.
        self.assertEqual(
            refresh.count_consecutive_fast_merges(
                [["docs/a.md"], ["tools/fmt.rs"], [], ["docs/b.md"]],
                self.SAMPLE_ROUTES,
            ),
            2,
        )

    def test_count_consecutive_fast_merges_git_parses_log_and_handles_failure(self) -> None:
        fake_log = "\n".join(
            [
                "__COMMIT__1111111111111111111111111111111111111111",
                "docs/one.md",
                "",
                "__COMMIT__2222222222222222222222222222222222222222",
                "tools/cli.rs",
                "__COMMIT__3333333333333333333333333333333333333333",
                "examples/demo.fx",
                "__COMMIT__4444444444444444444444444444444444444444",
                "bootstrap/stage1/main.c",
            ]
        )

        def ok_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
            self.assertEqual(cmd[:2], ["git", "log"])
            self.assertIn("--first-parent", cmd)
            self.assertIn("--name-only", cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout=fake_log, stderr="")

        self.assertEqual(
            refresh.count_consecutive_fast_merges_git(
                "origin/main",
                self.SAMPLE_ROUTES,
                run_cmd=ok_run,
            ),
            3,
        )

        def fail_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(cmd, 128, stdout="", stderr="unknown rev")

        self.assertEqual(
            refresh.count_consecutive_fast_merges_git(
                "origin/main",
                self.SAMPLE_ROUTES,
                run_cmd=fail_run,
            ),
            0,
        )

    def test_root_promoted_at_threshold_strictly_batch_size_one(self) -> None:
        prs = [
            _make_pr(10, auto_merge=True),  # docs_only
            _make_pr(11, auto_merge=True),  # leaf
            _make_pr(20, auto_merge=False),  # root, no auto-merge
            _make_pr(21, auto_merge=True),  # root, auto-merge -> top root
            _make_pr(22, auto_merge=True),  # root, auto-merge, higher PR number
        ]
        changed = {
            10: ["docs/a.md"],
            11: ["tools/fmt.rs"],
            20: ["runtime/a.c"],
            21: ["bootstrap/b.c"],
            22: ["std/c.fx"],
        }
        plan = refresh.select_domino_plan(
            prs,
            max_domino_refreshes=3,
            ci_routes=self.SAMPLE_ROUTES,
            changed_files_by_pr=changed,
            max_leaf_batch=4,
            leaf_batch_mode=True,
            consecutive_fast_merges=3,
            root_aging_threshold=3,
        )
        self.assertEqual(plan.selected, (21,))
        self.assertEqual(plan.reason, "root-aging-promoted")
        self.assertEqual(plan.tiers[21], "root")

    def test_no_promotion_below_threshold_or_when_disabled(self) -> None:
        prs = [_make_pr(10), _make_pr(20)]
        changed = {
            10: ["docs/a.md"],
            20: ["runtime/a.c"],
        }
        below = refresh.select_domino_plan(
            prs,
            ci_routes=self.SAMPLE_ROUTES,
            changed_files_by_pr=changed,
            consecutive_fast_merges=2,
            root_aging_threshold=3,
        )
        self.assertEqual(below.selected, (10,))
        self.assertEqual(below.reason, "docs_only-single")

        disabled = refresh.select_domino_plan(
            prs,
            ci_routes=self.SAMPLE_ROUTES,
            changed_files_by_pr=changed,
            consecutive_fast_merges=10,
            root_aging_threshold=0,
        )
        self.assertEqual(disabled.selected, (10,))
        self.assertEqual(disabled.reason, "docs_only-single")

    def test_root_in_flight_takes_precedence_over_aging(self) -> None:
        inflight_root = _make_pr(
            15,
            merge_state="CLEAN",
            status_check_rollup=[{"status": "IN_PROGRESS", "conclusion": ""}],
        )
        behind_root = _make_pr(20, merge_state="BEHIND")
        behind_docs = _make_pr(21, merge_state="BEHIND")
        plan = refresh.select_domino_plan(
            [inflight_root, behind_root, behind_docs],
            ci_routes=self.SAMPLE_ROUTES,
            changed_files_by_pr={
                15: ["bootstrap/a.c"],
                20: ["runtime/b.c"],
                21: ["docs/c.md"],
            },
            consecutive_fast_merges=5,
            root_aging_threshold=3,
        )
        self.assertEqual(plan.selected, ())
        self.assertEqual(plan.reason, "root-in-flight")

    def test_falls_back_to_fast_prs_when_no_root_pr_queued(self) -> None:
        prs = [_make_pr(10), _make_pr(11)]
        changed = {
            10: ["docs/a.md"],
            11: ["tools/fmt.rs"],
        }
        plan = refresh.select_domino_plan(
            prs,
            ci_routes=self.SAMPLE_ROUTES,
            changed_files_by_pr=changed,
            max_leaf_batch=3,
            leaf_batch_mode=True,
            consecutive_fast_merges=5,
            root_aging_threshold=3,
        )
        self.assertEqual(plan.selected, (10, 11))
        self.assertEqual(plan.reason, "leaf-batch")

    def test_cli_aging_flags_and_workflow_wiring(self) -> None:
        payload = {
            "prs": [_make_pr(10), _make_pr(20)],
            "ci_routes": self.SAMPLE_ROUTES,
            "changed_files_by_pr": {
                "10": ["docs/a.md"],
                "20": ["runtime/a.c"],
            },
        }
        buf = io.StringIO()
        with (
            patch.object(sys, "stdin", io.StringIO(json.dumps(payload))),
            redirect_stdout(buf),
        ):
            rc = refresh.main(
                [
                    "--select-domino",
                    "--with-reason",
                    "--consecutive-fast-merges",
                    "3",
                    "--root-aging-threshold",
                    "3",
                ]
            )
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["selected"], [20])
        self.assertEqual(out["reason"], "root-aging-promoted")

        # --count-fast-merges-ref triggers count_consecutive_fast_merges_git
        buf2 = io.StringIO()
        with (
            patch.object(refresh, "count_consecutive_fast_merges_git", return_value=4) as mock_cnt,
            patch.object(sys, "stdin", io.StringIO(json.dumps(payload))),
            redirect_stdout(buf2),
        ):
            rc2 = refresh.main(
                [
                    "--select-domino",
                    "--with-reason",
                    "--count-fast-merges-ref",
                    "origin/main",
                    "--root-aging-threshold",
                    "3",
                ]
            )
        self.assertEqual(rc2, 0)
        mock_cnt.assert_called_once_with("origin/main", self.SAMPLE_ROUTES)
        out2 = json.loads(buf2.getvalue())
        self.assertEqual(out2["selected"], [20])
        self.assertEqual(out2["reason"], "root-aging-promoted")

        wf = (ROOT / ".github" / "workflows" / "ci-refresh-open-prs.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("root_aging_threshold:", wf)
        self.assertIn("--count-fast-merges-ref", wf)
        self.assertIn("--root-aging-threshold", wf)


class DominoV3DependencyDagTests(unittest.TestCase):
    SAMPLE_ROUTES = DominoV2SchedulerTests.SAMPLE_ROUTES

    def test_linear_chain_topo_depth_critical_path_and_downstream(self) -> None:
        # 101 blocks 102 blocks 103
        prs = [_make_pr(103), _make_pr(101), _make_pr(102)]
        graph = refresh.analyze_pr_dependency_graph(
            prs,
            open_blockers_by_pr={102: [101], 103: [102]},
            raw_tiers={101: "leaf", 102: "docs_only", 103: "docs_only"},
        )
        self.assertEqual(graph.topo_order, (101, 102, 103))
        self.assertEqual(graph.cycle_and_blocked, frozenset())
        self.assertEqual(graph.depths, {101: 0, 102: 1, 103: 2})
        self.assertEqual(graph.critical_path_len, {101: 2, 102: 1, 103: 0})
        self.assertEqual(graph.downstream_count, {101: 2, 102: 1, 103: 0})
        self.assertEqual(graph.internal_blockers, {101: (), 102: (101,), 103: (102,)})
        self.assertEqual(graph.external_blockers, {101: (), 102: (), 103: ()})
        # Monotonic effective tiers: leaf -> docs_only -> docs_only all become leaf
        self.assertEqual(graph.effective_tiers, {101: "leaf", 102: "leaf", 103: "leaf"})

    def test_diamond_dag_does_not_double_count_downstream(self) -> None:
        # 101 -> {102, 103} -> 104
        prs = [_make_pr(101), _make_pr(102), _make_pr(103), _make_pr(104)]
        graph = refresh.analyze_pr_dependency_graph(
            prs,
            open_blockers_by_pr={102: [101], 103: [101], 104: [102, 103]},
            raw_tiers={101: "docs_only", 102: "docs_only", 103: "docs_only", 104: "leaf"},
        )
        self.assertEqual(graph.topo_order, (101, 102, 103, 104))
        self.assertEqual(graph.depths, {101: 0, 102: 1, 103: 1, 104: 2})
        self.assertEqual(graph.critical_path_len, {101: 2, 102: 1, 103: 1, 104: 0})
        self.assertEqual(graph.downstream_count, {101: 3, 102: 1, 103: 1, 104: 0})
        self.assertEqual(
            graph.effective_tiers,
            {101: "docs_only", 102: "docs_only", 103: "docs_only", 104: "leaf"},
        )

    def test_cycle_self_loop_and_downstream_of_cycle_in_cycle_and_blocked(self) -> None:
        # 10 -> 11 <-> 12 -> 13, and self-loop 20 -> 20, plus free 30
        prs = [_make_pr(n) for n in (10, 11, 12, 13, 20, 30)]
        graph = refresh.analyze_pr_dependency_graph(
            prs,
            open_blockers_by_pr={11: [10, 12], 12: [11], 13: [12], 20: [20]},
            raw_tiers={n: "leaf" for n in (10, 11, 12, 13, 20, 30)},
        )
        self.assertEqual(graph.topo_order, (10, 30))
        self.assertEqual(graph.cycle_and_blocked, frozenset({11, 12, 13, 20}))
        self.assertEqual(graph.depths, {10: 0, 30: 0})
        self.assertEqual(graph.critical_path_len, {10: 0, 30: 0})
        self.assertEqual(graph.downstream_count, {10: 0, 30: 0})

    def test_external_blockers_and_transitive_unhealthy_propagation(self) -> None:
        # 101 (unhealthy draft) -> 102 -> 103
        # 201 blocked by external issue #999 -> 202
        # 301 healthy unblocked
        prs = [_make_pr(n) for n in (101, 102, 103, 201, 202, 301)]
        graph = refresh.analyze_pr_dependency_graph(
            prs,
            open_blockers_by_pr={102: [101], 103: [102], 201: [999], 202: [201]},
            raw_tiers={
                101: "root",
                102: "docs_only",
                103: "leaf",
                201: "leaf",
                202: "docs_only",
                301: "docs_only",
            },
            unhealthy_prs={101: "draft"},
        )
        self.assertEqual(graph.internal_blockers[201], ())
        self.assertEqual(graph.external_blockers[201], (999,))
        self.assertEqual(
            graph.unhealthy_propagated,
            {
                102: "upstream-unhealthy",
                103: "upstream-unhealthy",
                201: "external-blockers",
                202: "upstream-unhealthy",
            },
        )
        # Monotonic effective_tiers: root -> docs_only -> leaf all become root
        self.assertEqual(graph.effective_tiers[101], "root")
        self.assertEqual(graph.effective_tiers[102], "root")
        self.assertEqual(graph.effective_tiers[103], "root")
        self.assertEqual(graph.effective_tiers[201], "leaf")
        self.assertEqual(graph.effective_tiers[202], "leaf")
        self.assertEqual(graph.effective_tiers[301], "docs_only")

    def test_select_domino_plan_critical_path_and_downstream_priority(self) -> None:
        # All leaf PRs, all BEHIND:
        # #10: auto_merge=True, no downstream (cp=0, ds=0)
        # #20: auto_merge=False, blocks #21 -> #22 (cp=2, ds=2) -> MUST WIN!
        # #30: auto_merge=True, blocks #31 and #32 (cp=1, ds=2) -> second
        prs = [
            _make_pr(10, auto_merge=True),
            _make_pr(20, auto_merge=False),
            _make_pr(21, auto_merge=True),
            _make_pr(22, auto_merge=True),
            _make_pr(30, auto_merge=True),
            _make_pr(31, auto_merge=True),
            _make_pr(32, auto_merge=True),
        ]
        changed = {n: ["tools/tool.rs"] for n in (10, 20, 21, 22, 30, 31, 32)}
        plan = refresh.select_domino_plan(
            prs,
            open_blockers_by_pr={
                21: [20],
                22: [21],
                31: [30],
                32: [30],
            },
            max_domino_refreshes=3,
            ci_routes=self.SAMPLE_ROUTES,
            changed_files_by_pr=changed,
        )
        # Only depth==0 PRs (#10, #20, #30) are eligible; ordered by (-cp, -ds, not auto_merge, num)
        self.assertEqual(plan.selected, (20, 30, 10))
        self.assertEqual(plan.critical_path_len[20], 2)
        self.assertEqual(plan.downstream_count[20], 2)
        self.assertEqual(plan.critical_path_len[30], 1)
        self.assertEqual(plan.downstream_count[30], 2)

    def test_weighted_root_aging_halves_threshold_for_blocking_root(self) -> None:
        # root_aging_threshold=4 -> weighted threshold is max(1, 4 // 2) = 2
        prs = [
            _make_pr(10, auto_merge=True),  # docs_only
            _make_pr(20, auto_merge=True),  # root, no downstream
            _make_pr(30, auto_merge=False),  # root, blocks #31 -> #32
            _make_pr(31, auto_merge=True),  # blocked by #30
            _make_pr(32, auto_merge=True),  # blocked by #31
        ]
        changed = {
            10: ["docs/a.md"],
            20: ["runtime/a.c"],
            30: ["bootstrap/b.c"],
            31: ["tools/c.rs"],
            32: ["docs/d.md"],
        }
        blockers = {31: [30], 32: [31]}

        # Below weighted threshold (1 < 2): docs_only wins
        below = refresh.select_domino_plan(
            prs,
            open_blockers_by_pr=blockers,
            ci_routes=self.SAMPLE_ROUTES,
            changed_files_by_pr=changed,
            consecutive_fast_merges=1,
            root_aging_threshold=4,
        )
        self.assertEqual(below.selected, (10,))
        self.assertEqual(below.reason, "docs_only-single")

        # At weighted threshold (2 >= 2): blocking root #30 promoted over #20 and #10!
        promoted = refresh.select_domino_plan(
            prs,
            open_blockers_by_pr=blockers,
            ci_routes=self.SAMPLE_ROUTES,
            changed_files_by_pr=changed,
            consecutive_fast_merges=2,
            root_aging_threshold=4,
        )
        self.assertEqual(promoted.selected, (30,))
        self.assertEqual(promoted.reason, "root-aging-promoted")

        # Without blocking roots, consecutive_fast_merges=2 is below threshold=4 -> no promotion
        unblocked_only = refresh.select_domino_plan(
            [_make_pr(10), _make_pr(20)],
            ci_routes=self.SAMPLE_ROUTES,
            changed_files_by_pr={10: ["docs/a.md"], 20: ["runtime/a.c"]},
            consecutive_fast_merges=2,
            root_aging_threshold=4,
        )
        self.assertEqual(unblocked_only.selected, (10,))
        self.assertEqual(unblocked_only.reason, "docs_only-single")


if __name__ == "__main__":
    unittest.main()
