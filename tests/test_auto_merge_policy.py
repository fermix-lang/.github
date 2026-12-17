#!/usr/bin/env python3
"""Unit tests for auto_merge_policy.py and _reusable-auto-merge.yml."""

from __future__ import annotations

import json
import sys
import unittest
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
        )
        self.assertTrue(decision.eligible)
        self.assertEqual(decision.blocking_labels, ())
        self.assertEqual(decision.open_blockers, ())

    def test_rejects_draft_fork_already_enabled_and_conflict(self) -> None:
        self.assertFalse(
            amp.evaluate_auto_merge(
                is_draft=True,
                is_cross_repository=False,
                auto_merge_enabled=False,
                labels=[],
            ).eligible
        )
        self.assertFalse(
            amp.evaluate_auto_merge(
                is_draft=False,
                is_cross_repository=True,
                auto_merge_enabled=False,
                labels=[],
            ).eligible
        )
        self.assertFalse(
            amp.evaluate_auto_merge(
                is_draft=False,
                is_cross_repository=False,
                auto_merge_enabled=True,
                labels=[],
            ).eligible
        )
        self.assertFalse(
            amp.evaluate_auto_merge(
                is_draft=False,
                is_cross_repository=False,
                auto_merge_enabled=False,
                labels=[],
                mergeable_state="CONFLICTING",
            ).eligible
        )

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
            self.assertEqual(decision.blocking_labels, (lbl,))

        blocked = amp.evaluate_auto_merge(
            is_draft=False,
            is_cross_repository=False,
            auto_merge_enabled=False,
            labels=["review:fast"],
            open_blockers=[244, 241],
        )
        self.assertFalse(blocked.eligible)
        self.assertEqual(blocked.open_blockers, (241, 244))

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
            }
        )
        from contextlib import redirect_stdout
        from io import StringIO

        buf = StringIO()
        with redirect_stdout(buf):
            rc = amp.main(["--pr-json", pr_json, "--print-blockers-only"])
        self.assertEqual(rc, 0)
        self.assertEqual(buf.getvalue().strip(), "244")

    def test_reusable_workflow_least_privilege_and_sha_pin(self) -> None:
        wf = (ROOT / ".github" / "workflows" / "_reusable-auto-merge.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("permissions:\n  contents: read\n", wf)
        self.assertIn("persist-credentials: false", wf)
        self.assertIn("actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1", wf)
        self.assertIn("auto_merge_policy.py", wf)
        self.assertIn("--auto --squash", wf)


if __name__ == "__main__":
    unittest.main()
