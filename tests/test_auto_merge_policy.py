#!/usr/bin/env python3
"""Unit tests for auto_merge_policy.py and _reusable-auto-merge.yml."""

from __future__ import annotations

import json
import sys
import tempfile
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
        self.assertIn('--repo "$REPO"', wf)
        self.assertIn("--tests-diff-file", wf)
        self.assertIn("gh pr diff", wf)

    def test_control_plane_blocks_protected_rule_gate_and_unknown_paths(self) -> None:
        protected_cases = [
            ".github/workflows/ci.yml",
            ".github/workflows/_reusable-auto-merge.yml",
            "scripts/auto_merge_policy.py",
            "scripts/verify_governance.py",
            "CODEOWNERS",
            "pyproject.toml",
            "uv.lock",
            "governance/policy.json",
            "AGENTS.md",
            "../.github/workflows/ci.yml",
        ]
        for path in protected_cases:
            d_on = amp.evaluate_auto_merge(
                is_draft=False,
                is_cross_repository=False,
                auto_merge_enabled=True,
                labels=[],
                changed_files=[path],
                repository="fermix-lang/.github",
            )
            self.assertFalse(d_on.eligible, msg=path)
            self.assertEqual(d_on.action, "disable", msg=path)
            self.assertIn("human review", d_on.reason, msg=path)

            d_off = amp.evaluate_auto_merge(
                is_draft=False,
                is_cross_repository=False,
                auto_merge_enabled=False,
                labels=[],
                changed_files=[path],
                repository="fermix-lang/.github",
            )
            self.assertFalse(d_off.eligible, msg=path)
            self.assertEqual(d_off.action, "noop", msg=path)

        # Missing or empty file list fails closed in control-plane mode
        empty_or_missing_files: tuple[list[str] | None, ...] = (None, [])
        for files in empty_or_missing_files:
            decision = amp.evaluate_auto_merge(
                is_draft=False,
                is_cross_repository=False,
                auto_merge_enabled=True,
                labels=[],
                changed_files=files,
                control_plane_mode=True,
            )
            self.assertFalse(decision.eligible, msg=str(files))
            self.assertEqual(decision.action, "disable", msg=str(files))

    def test_control_plane_allows_safe_config_and_docs(self) -> None:
        safe_sets = [
            ["README.md"],
            ["README.zh-CN.md"],
            ["profile/README.md"],
            ["docs/guide.md", "docs/notes/overview.md"],
            ["PULL_REQUEST_TEMPLATE.md"],
            ["CONTRIBUTING.md", "SUPPORT.md", "CODE_OF_CONDUCT.md", "FUNDING.yml"],
        ]
        for files in safe_sets:
            decision = amp.evaluate_auto_merge(
                is_draft=False,
                is_cross_repository=False,
                auto_merge_enabled=False,
                labels=[],
                changed_files=files,
                repository="fermix-lang/.github",
            )
            self.assertTrue(decision.eligible, msg=str(files))
            self.assertEqual(decision.action, "enable", msg=str(files))
            self.assertIn("control-plane safe", decision.reason, msg=str(files))

        # Blocking label still blocks safe docs PR
        blocked = amp.evaluate_auto_merge(
            is_draft=False,
            is_cross_repository=False,
            auto_merge_enabled=True,
            labels=["do-not-merge"],
            changed_files=["README.md"],
            repository="fermix-lang/.github",
        )
        self.assertFalse(blocked.eligible)
        self.assertEqual(blocked.action, "disable")
        self.assertEqual(blocked.blocking_labels, ("do-not-merge",))

    def test_control_plane_allows_additive_tests_only(self) -> None:
        additive_diff = (
            "diff --git a/tests/test_example.py b/tests/test_example.py\n"
            "--- a/tests/test_example.py\n"
            "+++ b/tests/test_example.py\n"
            "@@ -1,3 +1,7 @@\n"
            " def test_existing():\n"
            "     assert True\n"
            "+\n"
            "+def test_new_case():\n"
            "+    assert 1 + 1 == 2\n"
        )
        decision = amp.evaluate_auto_merge(
            is_draft=False,
            is_cross_repository=False,
            auto_merge_enabled=False,
            labels=[],
            changed_files=["tests/test_example.py"],
            repository="fermix-lang/.github",
            tests_diff=additive_diff,
        )
        self.assertTrue(decision.eligible)
        self.assertEqual(decision.action, "enable")

        # Removing an assertion line in README.md must NOT trigger tests/** rejection
        mixed_diff = (
            "diff --git a/README.md b/README.md\n"
            "--- a/README.md\n"
            "+++ b/README.md\n"
            "@@ -1,2 +1,1 @@\n"
            "-assert example_doc_line\n"
            "diff --git a/tests/test_example.py b/tests/test_example.py\n"
            "--- a/tests/test_example.py\n"
            "+++ b/tests/test_example.py\n"
            "@@ -1,2 +1,4 @@\n"
            "+def test_extra():\n"
            "+    assert True\n"
        )
        mixed_decision = amp.evaluate_auto_merge(
            is_draft=False,
            is_cross_repository=False,
            auto_merge_enabled=False,
            labels=[],
            changed_files=["README.md", "tests/test_example.py"],
            repository="fermix-lang/.github",
            tests_diff=mixed_diff,
        )
        self.assertTrue(mixed_decision.eligible)
        self.assertEqual(mixed_decision.action, "enable")

    def test_control_plane_blocks_deleted_or_unverified_tests(self) -> None:
        # Missing diff for tests/** fails closed
        no_diff = amp.evaluate_auto_merge(
            is_draft=False,
            is_cross_repository=False,
            auto_merge_enabled=True,
            labels=[],
            changed_files=["tests/test_auto_merge_policy.py"],
            repository="fermix-lang/.github",
            tests_diff=None,
        )
        self.assertFalse(no_diff.eligible)
        self.assertEqual(no_diff.action, "disable")

        bad_diffs = [
            (
                "removed-assert",
                "diff --git a/tests/test_a.py b/tests/test_a.py\n"
                "--- a/tests/test_a.py\n"
                "+++ b/tests/test_a.py\n"
                "-    assert x == 1\n"
                "+    assert x >= 0\n",
            ),
            (
                "removed-unittest-assert",
                "diff --git a/tests/test_a.py b/tests/test_a.py\n"
                "--- a/tests/test_a.py\n"
                "+++ b/tests/test_a.py\n"
                "-        self.assertEqual(a, b)\n",
            ),
            (
                "removed-test-def",
                "diff --git a/tests/test_a.py b/tests/test_a.py\n"
                "--- a/tests/test_a.py\n"
                "+++ b/tests/test_a.py\n"
                "-    def test_important(self) -> None:\n",
            ),
            (
                "removed-async-test-def",
                "diff --git a/tests/test_a.py b/tests/test_a.py\n"
                "--- a/tests/test_a.py\n"
                "+++ b/tests/test_a.py\n"
                "-async def test_async_case():\n",
            ),
        ]
        for label, diff_text in bad_diffs:
            decision = amp.evaluate_auto_merge(
                is_draft=False,
                is_cross_repository=False,
                auto_merge_enabled=True,
                labels=[],
                changed_files=["tests/test_a.py"],
                repository="fermix-lang/.github",
                tests_diff=diff_text,
            )
            self.assertFalse(decision.eligible, msg=label)
            self.assertEqual(decision.action, "disable", msg=label)

    def test_non_control_plane_repo_unchanged(self) -> None:
        wf_decision = amp.evaluate_auto_merge(
            is_draft=False,
            is_cross_repository=False,
            auto_merge_enabled=False,
            labels=["review:standard"],
            changed_files=[".github/workflows/ci.yml", "src/main.rs"],
            repository="fermix-lang/fermix",
        )
        self.assertTrue(wf_decision.eligible)
        self.assertEqual(wf_decision.action, "enable")

        seed_decision = amp.evaluate_auto_merge(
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
            repository="fermix-lang/fermix",
        )
        self.assertTrue(seed_decision.eligible)
        self.assertEqual(seed_decision.action, "enable")

    def test_cli_control_plane_with_tests_diff_file(self) -> None:
        pr_json = json.dumps(
            {
                "number": 42,
                "body": "Tracking: none",
                "isDraft": False,
                "isCrossRepository": False,
                "autoMergeRequest": {"mergeMethod": "SQUASH"},
                "labels": [],
                "mergeable": "MERGEABLE",
                "headRefName": "test/weaken-check",
                "files": [{"path": "tests/test_auto_merge_policy.py"}],
            }
        )
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".diff") as tf:
            tf.write(
                "diff --git a/tests/test_auto_merge_policy.py b/tests/test_auto_merge_policy.py\n"
                "--- a/tests/test_auto_merge_policy.py\n"
                "+++ b/tests/test_auto_merge_policy.py\n"
                "-        self.assertTrue(decision.eligible)\n"
            )
            tf.flush()
            buf = StringIO()
            with redirect_stdout(buf):
                rc = amp.main(
                    [
                        "--pr-json",
                        pr_json,
                        "--repo",
                        "fermix-lang/.github",
                        "--tests-diff-file",
                        tf.name,
                    ]
                )
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertFalse(payload["eligible"])
        self.assertEqual(payload["action"], "disable")

    def test_clean_ready_helpers_and_cli(self) -> None:
        green_checks = [
            {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SUCCESS"},
            {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SKIPPED"},
            {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "NEUTRAL"},
            {"__typename": "StatusContext", "state": "SUCCESS"},
        ]
        self.assertTrue(amp.all_status_checks_green(green_checks))
        self.assertTrue(
            amp.is_pr_clean_and_green(
                {"mergeStateStatus": "CLEAN", "statusCheckRollup": green_checks}
            )
        )
        self.assertFalse(
            amp.is_pr_clean_and_green(
                {"mergeStateStatus": "BLOCKED", "statusCheckRollup": green_checks}
            )
        )

        non_green_cases: list[object] = [
            None,
            [],
            [{"__typename": "CheckRun", "status": "IN_PROGRESS", "conclusion": ""}],
            [{"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "FAILURE"}],
            [{"__typename": "StatusContext", "state": "PENDING"}],
            [{"__typename": "StatusContext", "state": "FAILURE"}],
        ]
        for case in non_green_cases:
            self.assertFalse(amp.all_status_checks_green(case), msg=str(case))
            self.assertFalse(
                amp.is_pr_clean_and_green({"mergeStateStatus": "CLEAN", "statusCheckRollup": case}),
                msg=str(case),
            )

        ready_json = json.dumps({"mergeStateStatus": "CLEAN", "statusCheckRollup": green_checks})
        buf_ok = StringIO()
        with redirect_stdout(buf_ok):
            self.assertEqual(amp.main(["--pr-json", ready_json, "--check-clean-ready"]), 0)
        self.assertEqual(buf_ok.getvalue().strip(), "true")

        pending_json = json.dumps({"mergeStateStatus": "CLEAN", "statusCheckRollup": []})
        buf_fail = StringIO()
        with redirect_stdout(buf_fail):
            self.assertEqual(amp.main(["--pr-json", pending_json, "--check-clean-ready"]), 1)
        self.assertEqual(buf_fail.getvalue().strip(), "false")

    def test_reusable_workflow_clean_status_fallback(self) -> None:
        wf = (ROOT / ".github" / "workflows" / "_reusable-auto-merge.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("mergeStateStatus,statusCheckRollup", wf)
        self.assertIn("--check-clean-ready", wf)
        self.assertIn("--needs-tests-diff", wf)
        self.assertIn('grep -qi "clean status"', wf)
        self.assertIn('gh pr merge "$PR_NUMBER" --repo "$REPO" --squash', wf)

    def test_protected_security_test_matcher(self) -> None:
        protected_paths = (
            "tests/test_negative_soundness_suite.py",
            "./tests/test_negative_soundness_suite.py",
            "test_negative_soundness_suite.py",
            "subpkg/tests/test_negative_soundness_suite.py",
            "tests/test_security_policy.py",
            "tests/test_prompt_injection.py",
            "tests/test_memory_safety.py",
            "tests/test_caps_enforcement.py",
            "tests/test_fcore_v2_simd_and_capability_lowering.py",
            "tests/test_stage1_dx_capabilities.py",
            "tests/test_soundness_regressions.py",
            "tests/test_verify_abi_adversarial.py",
            "tests/test_sandbox_escape.py",
            "tests/test_stage1_idx_check_stringop_overflow.py",
            "tests/test_trae_hook_guard.py",
            "TESTS/TEST_SECURITY_GUARDS.PY",
        )
        for path in protected_paths:
            self.assertTrue(amp.is_protected_security_test_path(path), msg=path)

        normal_paths = (
            "tests/test_std_library.py",
            "tests/test_abi_diff.py",
            "tests/test_cli_contract_matrix.py",
            "tests/test_stage1_async_await.py",
            "tests/test_verify_examples.py",
            "tests/helpers/security_utils.py",
            "src/security.py",
            "docs/security_notes.md",
            "",
        )
        for path in normal_paths:
            self.assertFalse(amp.is_protected_security_test_path(path), msg=path)

    def test_non_control_plane_blocks_unverified_or_removed_security_assertions(self) -> None:
        # Missing diff for protected security test fails closed
        no_diff = amp.evaluate_auto_merge(
            is_draft=False,
            is_cross_repository=False,
            auto_merge_enabled=True,
            labels=[],
            changed_files=["tests/test_negative_soundness_suite.py"],
            repository="fermix-lang/fermix",
            tests_diff=None,
        )
        self.assertFalse(no_diff.eligible)
        self.assertEqual(no_diff.action, "disable")
        self.assertIn("fail-closed", no_diff.reason)

        bad_diffs = [
            (
                "removed-assert",
                "tests/test_negative_soundness_suite.py",
                "diff --git a/tests/test_negative_soundness_suite.py "
                "b/tests/test_negative_soundness_suite.py\n"
                "--- a/tests/test_negative_soundness_suite.py\n"
                "+++ b/tests/test_negative_soundness_suite.py\n"
                "-    assert rejected is True\n"
                "+    assert rejected is not None\n",
            ),
            (
                "removed-test-def",
                "tests/test_prompt_injection.py",
                "diff --git a/tests/test_prompt_injection.py b/tests/test_prompt_injection.py\n"
                "--- a/tests/test_prompt_injection.py\n"
                "+++ b/tests/test_prompt_injection.py\n"
                "-def test_blocks_shell_injection():\n",
            ),
            (
                "removed-unittest-assert",
                "tests/test_stage1_dx_capabilities.py",
                "diff --git a/tests/test_stage1_dx_capabilities.py "
                "b/tests/test_stage1_dx_capabilities.py\n"
                "--- a/tests/test_stage1_dx_capabilities.py\n"
                "+++ b/tests/test_stage1_dx_capabilities.py\n"
                "-        self.assertEqual(cap_denied, True)\n",
            ),
        ]
        for label, file_path, diff_text in bad_diffs:
            d_on = amp.evaluate_auto_merge(
                is_draft=False,
                is_cross_repository=False,
                auto_merge_enabled=True,
                labels=[],
                changed_files=[file_path],
                repository="fermix-lang/fermix",
                tests_diff=diff_text,
            )
            self.assertFalse(d_on.eligible, msg=label)
            self.assertEqual(d_on.action, "disable", msg=label)
            self.assertIn("protected security/soundness", d_on.reason, msg=label)

            d_off = amp.evaluate_auto_merge(
                is_draft=False,
                is_cross_repository=False,
                auto_merge_enabled=False,
                labels=[],
                changed_files=[file_path],
                repository="fermix-lang/fermix",
                tests_diff=diff_text,
            )
            self.assertFalse(d_off.eligible, msg=label)
            self.assertEqual(d_off.action, "noop", msg=label)

    def test_non_control_plane_allows_additive_security_tests_and_normal_refactors(self) -> None:
        # Pure additive change to protected security suite is allowed
        additive_diff = (
            "diff --git a/tests/test_negative_soundness_suite.py "
            "b/tests/test_negative_soundness_suite.py\n"
            "--- a/tests/test_negative_soundness_suite.py\n"
            "+++ b/tests/test_negative_soundness_suite.py\n"
            "@@ -10,2 +10,5 @@\n"
            " def test_existing_case():\n"
            "     assert True\n"
            "+def test_new_negative_case():\n"
            "+    assert rejects_unsound()\n"
        )
        ok_additive = amp.evaluate_auto_merge(
            is_draft=False,
            is_cross_repository=False,
            auto_merge_enabled=False,
            labels=[],
            changed_files=["tests/test_negative_soundness_suite.py"],
            repository="fermix-lang/fermix",
            tests_diff=additive_diff,
        )
        self.assertTrue(ok_additive.eligible)
        self.assertEqual(ok_additive.action, "enable")
        self.assertIn("additive change", ok_additive.reason)

        # Removing assertion in normal unit test does NOT block additive security suite change
        mixed_diff = (
            "diff --git a/tests/test_std_library.py b/tests/test_std_library.py\n"
            "--- a/tests/test_std_library.py\n"
            "+++ b/tests/test_std_library.py\n"
            "-    assert old_helper() == 1\n"
            "+    assert new_helper() == 1\n"
            "diff --git a/tests/test_negative_soundness_suite.py "
            "b/tests/test_negative_soundness_suite.py\n"
            "--- a/tests/test_negative_soundness_suite.py\n"
            "+++ b/tests/test_negative_soundness_suite.py\n"
            "+def test_extra_guard():\n"
            "+    assert True\n"
        )
        ok_mixed = amp.evaluate_auto_merge(
            is_draft=False,
            is_cross_repository=False,
            auto_merge_enabled=False,
            labels=[],
            changed_files=[
                "tests/test_std_library.py",
                "tests/test_negative_soundness_suite.py",
            ],
            repository="fermix-lang/fermix",
            tests_diff=mixed_diff,
        )
        self.assertTrue(ok_mixed.eligible)
        self.assertEqual(ok_mixed.action, "enable")

        # Normal unit-test refactor without touching protected suite does not require diff
        ok_normal = amp.evaluate_auto_merge(
            is_draft=False,
            is_cross_repository=False,
            auto_merge_enabled=False,
            labels=[],
            changed_files=["tests/test_std_library.py", "src/main.rs"],
            repository="fermix-lang/fermix",
            tests_diff=None,
        )
        self.assertTrue(ok_normal.eligible)
        self.assertEqual(ok_normal.action, "enable")

    def test_cli_needs_tests_diff_and_non_control_plane_diff_file(self) -> None:
        cases = [
            ("fermix-lang/.github", ["tests/test_auto_merge_policy.py"], "true"),
            ("fermix-lang/.github", ["README.md"], "false"),
            ("fermix-lang/fermix", ["tests/test_negative_soundness_suite.py"], "true"),
            ("fermix-lang/fermix", ["tests/test_security_policy.py"], "true"),
            ("fermix-lang/fermix", ["tests/test_std_library.py"], "false"),
        ]
        for repo, files, expected in cases:
            pr_json = json.dumps({"files": [{"path": p} for p in files]})
            buf = StringIO()
            with redirect_stdout(buf):
                rc = amp.main(["--pr-json", pr_json, "--repo", repo, "--needs-tests-diff"])
            self.assertEqual(rc, 0, msg=f"{repo}:{files}")
            self.assertEqual(buf.getvalue().strip(), expected, msg=f"{repo}:{files}")

        # End-to-end CLI check denying removed assertion in non-control-plane protected test
        pr_json = json.dumps(
            {
                "number": 99,
                "body": "Tracking: none",
                "isDraft": False,
                "isCrossRepository": False,
                "autoMergeRequest": {"mergeMethod": "SQUASH"},
                "labels": [],
                "mergeable": "MERGEABLE",
                "headRefName": "fix/refactor-tests",
                "files": [{"path": "tests/test_negative_soundness_suite.py"}],
            }
        )
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".diff") as tf:
            tf.write(
                "diff --git a/tests/test_negative_soundness_suite.py "
                "b/tests/test_negative_soundness_suite.py\n"
                "--- a/tests/test_negative_soundness_suite.py\n"
                "+++ b/tests/test_negative_soundness_suite.py\n"
                "-    assert must_reject(bad_input)\n"
            )
            tf.flush()
            buf = StringIO()
            with redirect_stdout(buf):
                rc = amp.main(
                    [
                        "--pr-json",
                        pr_json,
                        "--repo",
                        "fermix-lang/fermix",
                        "--tests-diff-file",
                        tf.name,
                    ]
                )
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertFalse(payload["eligible"])
        self.assertEqual(payload["action"], "disable")


    def test_all_status_checks_green_tolerates_superseded_cancelled_run(self) -> None:
        checks = [
            {
                "__typename": "CheckRun",
                "name": "Evaluate & Enable Auto-Merge",
                "status": "COMPLETED",
                "conclusion": "CANCELLED",
            },
            {
                "__typename": "CheckRun",
                "name": "Evaluate & Enable Auto-Merge",
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
            },
            {
                "__typename": "CheckRun",
                "name": "PR Governance Gate",
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
            },
        ]
        self.assertTrue(amp.all_status_checks_green(checks))

    def test_all_status_checks_green_rejects_unrecovered_cancelled_or_failure(self) -> None:
        only_cancelled = [
            {
                "__typename": "CheckRun",
                "name": "Evaluate & Enable Auto-Merge",
                "status": "COMPLETED",
                "conclusion": "CANCELLED",
            },
        ]
        self.assertFalse(amp.all_status_checks_green(only_cancelled))

        cancelled_plus_failure = [
            {
                "__typename": "CheckRun",
                "name": "Test Matrix",
                "status": "COMPLETED",
                "conclusion": "FAILURE",
            },
            {
                "__typename": "CheckRun",
                "name": "Test Matrix",
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
            },
        ]
        self.assertFalse(amp.all_status_checks_green(cancelled_plus_failure))

    def test_pr_auto_merge_workflow_serializes_without_cancelling(self) -> None:
        wf_path = ROOT / ".github" / "workflows" / "pr-auto-merge.yml"
        text = wf_path.read_text(encoding="utf-8")
        self.assertIn("cancel-in-progress: false", text)
        self.assertNotIn("cancel-in-progress: true", text)


if __name__ == "__main__":
    unittest.main()
