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


if __name__ == "__main__":
    unittest.main()
