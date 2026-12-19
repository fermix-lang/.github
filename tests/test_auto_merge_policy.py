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

    def test_seed_refresh_exempts_seed_break_glass_for_bot_and_org_sync_token(self) -> None:
        # Bot-authored seed-refresh PR (GITHUB_TOKEN path)
        by_bot = amp.evaluate_auto_merge(
            is_draft=False,
            is_cross_repository=False,
            auto_merge_enabled=False,
            labels=["seed-break-glass"],
            mergeable_state="MERGEABLE",
            head_ref_name="chore/seed-refresh",
            title="chore(seed): refresh bootstrap/seed/fermix1.c",
            author_login="github-actions[bot]",
            commit_authors=["github-actions[bot]"],
            changed_files=["bootstrap/seed/fermix1.c"],
        )
        self.assertTrue(by_bot.eligible)
        self.assertEqual(by_bot.action, "enable")
        self.assertEqual(by_bot.blocking_labels, ())

        # Org-sync PAT PR (like fermix#315: human PR author, bot commit author)
        by_pat = amp.evaluate_auto_merge(
            is_draft=False,
            is_cross_repository=False,
            auto_merge_enabled=False,
            labels=["seed-break-glass"],
            mergeable_state="MERGEABLE",
            head_ref_name="chore/seed-refresh",
            title="chore(seed): refresh bootstrap/seed/fermix1.c",
            author_login="3y3y3y-huaiji",
            commit_authors=["github-actions[bot]"],
            changed_files=["bootstrap/seed/fermix1.c"],
        )
        self.assertTrue(by_pat.eligible)
        self.assertEqual(by_pat.action, "enable")
        self.assertEqual(by_pat.blocking_labels, ())

    def test_seed_break_glass_still_blocks_manual_spoofed_or_mixed_prs(self) -> None:
        cases: list[tuple[str, str, str, str, list[str], list[str]]] = [
            # Manual/feature branch carrying seed-break-glass
            (
                "feature-branch",
                "fix/manual-seed-edit",
                "fix(seed): manual edit",
                "human-dev",
                ["human-dev"],
                ["bootstrap/seed/fermix1.c"],
            ),
            # Spoofed title on feature branch
            (
                "spoofed-title-wrong-branch",
                "feat/spoof",
                "chore(seed): refresh bootstrap/seed/fermix1.c",
                "github-actions[bot]",
                ["github-actions[bot]"],
                ["bootstrap/seed/fermix1.c"],
            ),
            # Right branch and title, but human commit author
            (
                "human-commit-on-seed-branch",
                "chore/seed-refresh",
                "chore(seed): refresh bootstrap/seed/fermix1.c",
                "human-dev",
                ["human-dev"],
                ["bootstrap/seed/fermix1.c"],
            ),
            # Extra file modified alongside bootstrap/seed/fermix1.c
            (
                "extra-file",
                "chore/seed-refresh",
                "chore(seed): refresh bootstrap/seed/fermix1.c",
                "github-actions[bot]",
                ["github-actions[bot]"],
                ["bootstrap/seed/fermix1.c", "scripts/verify-bootstrap.py"],
            ),
            # Wrong title on chore/seed-refresh
            (
                "wrong-title",
                "chore/seed-refresh",
                "chore: unrelated change",
                "github-actions[bot]",
                ["github-actions[bot]"],
                ["bootstrap/seed/fermix1.c"],
            ),
        ]
        for (
            name,
            head_ref_name,
            title,
            author_login,
            commit_authors,
            changed_files,
        ) in cases:
            decision = amp.evaluate_auto_merge(
                is_draft=False,
                is_cross_repository=False,
                auto_merge_enabled=True,
                labels=["seed-break-glass"],
                mergeable_state="MERGEABLE",
                head_ref_name=head_ref_name,
                title=title,
                author_login=author_login,
                commit_authors=commit_authors,
                changed_files=changed_files,
            )
            self.assertFalse(decision.eligible, msg=name)
            self.assertEqual(decision.action, "disable", msg=name)
            self.assertEqual(decision.blocking_labels, ("seed-break-glass",), msg=name)

        # Additional blocking label must still block even on trusted seed-refresh PR
        with_other_label = amp.evaluate_auto_merge(
            is_draft=False,
            is_cross_repository=False,
            auto_merge_enabled=True,
            labels=["seed-break-glass", "do-not-merge"],
            mergeable_state="MERGEABLE",
            head_ref_name="chore/seed-refresh",
            title="chore(seed): refresh bootstrap/seed/fermix1.c",
            author_login="github-actions[bot]",
            commit_authors=["github-actions[bot]"],
            changed_files=["bootstrap/seed/fermix1.c"],
        )
        self.assertFalse(with_other_label.eligible)
        self.assertEqual(with_other_label.action, "disable")
        self.assertEqual(with_other_label.blocking_labels, ("do-not-merge",))

    def test_seed_refresh_exempts_all_four_auto_applied_labels(self) -> None:
        all_four = ["seed-break-glass", "review:deep", "impact:seed", "impact:abi"]
        decision = amp.evaluate_auto_merge(
            is_draft=False,
            is_cross_repository=False,
            auto_merge_enabled=False,
            labels=all_four,
            mergeable_state="MERGEABLE",
            head_ref_name="chore/seed-refresh",
            title="chore(seed): refresh bootstrap/seed/fermix1.c",
            author_login="github-actions[bot]",
            commit_authors=["github-actions[bot]"],
            changed_files=["bootstrap/seed/fermix1.c"],
        )
        self.assertTrue(decision.eligible)
        self.assertEqual(decision.action, "enable")
        self.assertEqual(decision.blocking_labels, ())

    def test_seed_refresh_still_blocks_manual_and_emergency_brake_labels(self) -> None:
        for brake_label in (
            "do-not-merge",
            "status:blocked",
            "human:architecture",
            "stage0-break-glass",
            "impact:tcb",
        ):
            decision = amp.evaluate_auto_merge(
                is_draft=False,
                is_cross_repository=False,
                auto_merge_enabled=True,
                labels=[
                    "seed-break-glass",
                    "review:deep",
                    "impact:seed",
                    "impact:abi",
                    brake_label,
                ],
                mergeable_state="MERGEABLE",
                head_ref_name="chore/seed-refresh",
                title="chore(seed): refresh bootstrap/seed/fermix1.c",
                author_login="github-actions[bot]",
                commit_authors=["github-actions[bot]"],
                changed_files=["bootstrap/seed/fermix1.c"],
            )
            self.assertFalse(decision.eligible, msg=brake_label)
            self.assertEqual(decision.action, "disable", msg=brake_label)
            self.assertEqual(decision.blocking_labels, (brake_label,), msg=brake_label)

    def test_manual_pr_still_blocked_by_exempt_labels(self) -> None:
        for lbl in ("review:deep", "impact:abi", "impact:seed", "seed-break-glass"):
            decision = amp.evaluate_auto_merge(
                is_draft=False,
                is_cross_repository=False,
                auto_merge_enabled=True,
                labels=[lbl],
                mergeable_state="MERGEABLE",
                head_ref_name="fix/manual-change",
                title="fix(core): manual change",
                author_login="human-dev",
                commit_authors=["human-dev"],
                changed_files=["src/main.rs"],
            )
            self.assertFalse(decision.eligible, msg=lbl)
            self.assertEqual(decision.action, "disable", msg=lbl)
            self.assertEqual(decision.blocking_labels, (lbl,), msg=lbl)

    def test_cli_seed_refresh_exemption_and_workflow_fields(self) -> None:
        pr_json = json.dumps(
            {
                "number": 315,
                "title": "chore(seed): refresh bootstrap/seed/fermix1.c",
                "body": "Automated refresh of `bootstrap/seed/fermix1.c`",
                "author": {"login": "3y3y3y-huaiji"},
                "commits": [{"authors": [{"login": "github-actions[bot]"}]}],
                "files": [{"path": "bootstrap/seed/fermix1.c"}],
                "isDraft": False,
                "isCrossRepository": False,
                "autoMergeRequest": None,
                "labels": [{"name": "seed-break-glass"}],
                "mergeable": "MERGEABLE",
                "headRefName": "chore/seed-refresh",
            }
        )
        buf = StringIO()
        with redirect_stdout(buf):
            rc = amp.main(["--pr-json", pr_json])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload["eligible"])
        self.assertEqual(payload["action"], "enable")
        self.assertEqual(payload["blocking_labels"], [])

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
        self.assertIn("author,commits,files", wf)


if __name__ == "__main__":
    unittest.main()
