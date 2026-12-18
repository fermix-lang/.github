"""Unit tests for Domino PR refresh hardening and blocker cycle detection (Issue #46)."""

from __future__ import annotations

import io
import json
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
) -> dict[str, Any]:
    pr: dict[str, Any] = {
        "number": number,
        "isDraft": is_draft,
        "isCrossRepository": is_cross_repo,
        "mergeable": mergeable,
        "mergeStateStatus": merge_state,
        "autoMergeRequest": {"enabledAt": "2026-12-18T00:00:00Z"} if auto_merge else None,
    }
    if labels is not None:
        pr["labels"] = labels
    if status_check_rollup is not None:
        pr["statusCheckRollup"] = status_check_rollup
    if is_behind is not None:
        pr["is_behind"] = is_behind
    return pr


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


if __name__ == "__main__":
    unittest.main()
