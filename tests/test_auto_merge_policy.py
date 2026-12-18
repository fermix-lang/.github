#!/usr/bin/env python3
"""Unit tests for auto_merge_policy.py and _reusable-auto-merge.yml."""

from __future__ import annotations

import json
import sys
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import auto_merge_policy as amp  # noqa: E402


class AutoMergePolicyTests(unittest.TestCase):
    def test_eligible_standard_pr(self) -> None:
        decision = amp.evaluate_auto_merge(
            is_draft=False,
            is_cross_repository=False,
            auto_merge_enabled=False,
            labels=["review:standard", "enhancement"],
            open_blockers=[],
            mergeable_state="MERGEABLE",
            head_ref_name="fix/257-raw-mem",
        )
        self.assertTrue(decision.eligible)
        self.assertEqual(decision.action, "enable")
        self.assertEqual(decision.blocking_labels, ())
        self.assertEqual(decision.open_blockers, ())

    def test_rejects_draft_fork_already_enabled_and_conflict(self) -> None:
        draft_decision = amp.evaluate_auto_merge(
            is_draft=True,
            is_cross_repository=False,
            auto_merge_enabled=False,
            labels=[],
        )
        self.assertFalse(draft_decision.eligible)
        self.assertEqual(draft_decision.action, "noop")

        fork_decision = amp.evaluate_auto_merge(
            is_draft=False,
            is_cross_repository=True,
            auto_merge_enabled=False,
            labels=[],
        )
        self.assertFalse(fork_decision.eligible)
        self.assertEqual(fork_decision.action, "noop")

        already_decision = amp.evaluate_auto_merge(
            is_draft=False,
            is_cross_repository=False,
            auto_merge_enabled=True,
            labels=[],
        )
        self.assertFalse(already_decision.eligible)
        self.assertEqual(already_decision.action, "noop")

        conflict_decision = amp.evaluate_auto_merge(
            is_draft=False,
            is_cross_repository=False,
            auto_merge_enabled=False,
            labels=[],
            mergeable_state="CONFLICTING",
        )
        self.assertFalse(conflict_decision.eligible)
        self.assertEqual(conflict_decision.action, "noop")

    def test_rejects_blocking_labels_and_open_blockers(self) -> None:
        for lbl in (
            "review:deep",
            "impact:tcb",
            "impact:abi",
            "impact:seed",
            "human:architecture",
            "status:blocked",
            "do-not-merge",
        ):
            decision = amp.evaluate_auto_merge(
                is_draft=False,
                is_cross_repository=False,
                auto_merge_enabled=False,
                labels=[lbl],
            )
            self.assertFalse(decision.eligible, msg=lbl)
            self.assertEqual(decision.action, "noop", msg=lbl)
            self.assertEqual(decision.blocking_labels, (lbl,))

        blocked = amp.evaluate_auto_merge(
            is_draft=False,
            is_cross_repository=False,
            auto_merge_enabled=False,
            labels=["review:fast"],
            open_blockers=[244, 241],
        )
        self.assertFalse(blocked.eligible)
        self.assertEqual(blocked.action, "noop")
        self.assertEqual(blocked.open_blockers, (241, 244))

    def test_revokes_auto_merge_when_blocking_condition_appears_after_enable(self) -> None:
        by_label = amp.evaluate_auto_merge(
            is_draft=False,
            is_cross_repository=False,
            auto_merge_enabled=True,
            labels=["review:deep", "impact:abi"],
        )
        self.assertFalse(by_label.eligible)
        self.assertEqual(by_label.action, "disable")
        self.assertEqual(by_label.blocking_labels, ("impact:abi", "review:deep"))

        by_blocker = amp.evaluate_auto_merge(
            is_draft=False,
            is_cross_repository=False,
            auto_merge_enabled=True,
            labels=[],
            open_blockers=[260],
        )
        self.assertFalse(by_blocker.eligible)
        self.assertEqual(by_blocker.action, "disable")
        self.assertEqual(by_blocker.open_blockers, (260,))

        by_draft = amp.evaluate_auto_merge(
            is_draft=True,
            is_cross_repository=False,
            auto_merge_enabled=True,
            labels=[],
        )
        self.assertFalse(by_draft.eligible)
        self.assertEqual(by_draft.action, "disable")

    def test_blocks_experimental_and_wip_branches(self) -> None:
        for branch in ("exp/abi-sketch", "EXP/test", "wip/draft-idea"):
            d_off = amp.evaluate_auto_merge(
                is_draft=False,
                is_cross_repository=False,
                auto_merge_enabled=False,
                labels=[],
                head_ref_name=branch,
            )
            self.assertFalse(d_off.eligible, msg=branch)
            self.assertEqual(d_off.action, "noop", msg=branch)

            d_on = amp.evaluate_auto_merge(
                is_draft=False,
                is_cross_repository=False,
                auto_merge_enabled=True,
                labels=[],
                head_ref_name=branch,
            )
            self.assertFalse(d_on.eligible, msg=branch)
            self.assertEqual(d_on.action, "disable", msg=branch)

    def test_cli_extracts_blockers_and_ignores_code_fences(self) -> None:
        pr_json = json.dumps(
            {
                "number": 246,
                "body": "```md\nBlocked by #999\n```\nDepends on #244\n",
                "isDraft": False,
                "isCrossRepository": False,
                "autoMergeRequest": None,
                "labels": [{"name": "review:standard"}],
                "mergeable": "MERGEABLE",
                "headRefName": "feat/246-something",
            }
        )
        buf = StringIO()
        with redirect_stdout(buf):
            rc = amp.main(["--pr-json", pr_json, "--print-blockers-only"])
        self.assertEqual(rc, 0)
        self.assertEqual(buf.getvalue().strip(), "244")

    def test_cli_outputs_disable_action_for_enabled_blocked_pr(self) -> None:
        pr_json = json.dumps(
            {
                "number": 268,
                "body": "Tracking: #257",
                "isDraft": False,
                "isCrossRepository": False,
                "autoMergeRequest": {"mergeMethod": "SQUASH"},
                "labels": [{"name": "impact:abi"}],
                "mergeable": "MERGEABLE",
                "headRefName": "fix/257-raw-mem",
            }
        )
        buf = StringIO()
        with redirect_stdout(buf):
            rc = amp.main(["--pr-json", pr_json])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["action"], "disable")
        self.assertFalse(payload["eligible"])

    def test_reusable_workflow_least_privilege_and_sha_pin(self) -> None:
        wf = (ROOT / ".github" / "workflows" / "_reusable-auto-merge.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("permissions:\n  contents: read\n", wf)
        self.assertIn("persist-credentials: false", wf)
        self.assertIn("actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1", wf)
        self.assertIn("auto_merge_policy.py", wf)
        self.assertIn("--auto --squash", wf)
        self.assertIn("--disable-auto", wf)
        self.assertIn("headRefName", wf)


if __name__ == "__main__":
    unittest.main()
