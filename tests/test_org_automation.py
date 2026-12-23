"""Unit tests for org-wide governance & automation scripts and reusable workflows."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import pr_refresh_policy as refresh  # noqa: E402
import sync_issue_checklist as checklist  # noqa: E402
import sync_roadmap_drift as drift  # noqa: E402
import verify_docs as docs  # noqa: E402
import verify_governance as gov  # noqa: E402


class SyncIssueChecklistTests(unittest.TestCase):
    def test_extract_fallback_issue_numbers_handles_refs_and_parens(self) -> None:
        msg = "feat(parser): add attributes\n\nRefs: #35\nPart of #42\nAlso (#35) and (#99)"
        self.assertEqual(checklist.extract_fallback_issue_numbers(msg), [35, 42, 99])

    def test_parse_directives_supports_explicit_multi_issue_and_fallback(self) -> None:
        commits = [
            {
                "id": "abcdef1234567890",
                "message": (
                    "feat: finish E1-bis\n\n"
                    "Refs: #35\n"
                    "Check: #35 @volatile_read, @volatile_write; #40: abi_check\n"
                    "Done: E1-bis\n"
                ),
            }
        ]
        directives = checklist.parse_commit_check_directives(commits)
        self.assertEqual(
            [(d.issue_number, d.keyword, d.short_sha) for d in directives],
            [
                (35, "@volatile_read", "abcdef1"),
                (35, "@volatile_write", "abcdef1"),
                (40, "abi_check", "abcdef1"),
                (35, "E1-bis", "abcdef1"),
            ],
        )

    def test_collect_event_commits_supports_pull_request_payload(self) -> None:
        payload = {
            "pull_request": {
                "title": "feat: add volatile intrinsics (#35)",
                "body": "Check: @volatile_read",
                "merge_commit_sha": "1234567890abcdef",
            }
        }
        commits = checklist.collect_event_commits(payload)
        self.assertEqual(len(commits), 1)
        self.assertEqual(commits[0]["sha"], "1234567890abcdef")
        directives = checklist.parse_commit_check_directives(commits)
        self.assertEqual(len(directives), 1)
        self.assertEqual(directives[0].issue_number, 35)
        self.assertEqual(directives[0].keyword, "@volatile_read")

    def test_apply_checklist_matches_prefers_backticks_skips_fences_and_is_idempotent(
        self,
    ) -> None:
        body = (
            "## Tasks\n"
            "- [ ] Implement parser for `@volatile_read`\n"
            "- [ ] Mention volatile_read in docs\n"
            "```md\n"
            "- [ ] `fenced_item` should not be ticked\n"
            "```\n"
            "- [x] Already done `existing_item`\n"
        )
        res = checklist.apply_checklist_matches(
            body,
            [
                ("@volatile_read", "f1bb919"),
                ("fenced_item", "f1bb919"),
                ("existing_item", "f1bb919"),
            ],
        )
        self.assertEqual(len(res.matched), 1)
        self.assertEqual(res.matched[0].keyword, "@volatile_read")
        self.assertEqual(len(res.already_checked), 1)
        self.assertEqual(res.already_checked[0].keyword, "existing_item")
        self.assertEqual(len(res.unmatched), 1)
        self.assertEqual(res.unmatched[0].keyword, "fenced_item")
        self.assertIn("- [x] Implement parser for `@volatile_read` `(f1bb919)`", res.updated_body)
        self.assertIn("- [ ] Mention volatile_read in docs", res.updated_body)
        self.assertIn("- [ ] `fenced_item` should not be ticked", res.updated_body)

        # Running a second time is idempotent and classifies item as already_checked
        second = checklist.apply_checklist_matches(
            res.updated_body,
            [("@volatile_read", "f1bb919")],
        )
        self.assertEqual(second.matched, ())
        self.assertEqual(len(second.already_checked), 1)
        self.assertEqual(second.unmatched, ())
        self.assertEqual(second.updated_body, res.updated_body)

    def test_sync_issue_checklists_patches_issue_and_skips_pr(self) -> None:
        patched: list[tuple[str, str]] = []

        def fake_fetch(
            url: str,
            method: str,
            headers: dict[str, str],
            body: str | None = None,
        ) -> checklist.HttpResponse:
            if method == "GET" and url.endswith("/issues/35"):
                return checklist.HttpResponse(
                    status=200,
                    body=json.dumps({"number": 35, "body": "- [ ] Add `S5` precedence"}),
                )
            if method == "GET" and url.endswith("/issues/36"):
                return checklist.HttpResponse(
                    status=200,
                    body=json.dumps({"number": 36, "body": "- [ ] PR item", "pull_request": {}}),
                )
            if method == "PATCH":
                patched.append((url, body or ""))
                return checklist.HttpResponse(status=200, body="{}")
            return checklist.HttpResponse(status=404, body="{}")

        payload = {
            "commits": [
                {
                    "id": "4934c72000000000",
                    "message": "fix(parser): S5\n\nCheck: #35 S5; #36 PR item",
                }
            ]
        }
        updated = checklist.sync_issue_checklists(
            event_payload=payload,
            repository="fermix-lang/fermix",
            token="test-token",
            fetcher=fake_fetch,
        )
        self.assertEqual(updated, [(35, 1)])
        self.assertEqual(len(patched), 1)
        self.assertIn("- [x] Add `S5` precedence `(4934c72)`", patched[0][1])

    def test_dry_run_strict_validates_without_patching_and_rejects_typos(self) -> None:
        patch_calls: list[str] = []

        def fake_fetch(
            url: str,
            method: str,
            headers: dict[str, str],
            body: str | None = None,
        ) -> checklist.HttpResponse:
            if method == "PATCH":
                patch_calls.append(url)
            if method == "GET" and url.endswith("/issues/34"):
                return checklist.HttpResponse(
                    status=200,
                    body=json.dumps(
                        {
                            "number": 34,
                            "body": "- [ ] **G1 — MVS**\n- [x] **G3 — wrapv**\n",
                        }
                    ),
                )
            return checklist.HttpResponse(status=404, body="{}")

        ok_payload = {
            "pull_request": {
                "title": "fix(checker): close G1",
                "body": "Check: #34 G1, G3",
            }
        }
        matched = checklist.sync_issue_checklists(
            ok_payload,
            repository="fermix-lang/fermix",
            token="tok",
            fetcher=fake_fetch,
            dry_run=True,
            strict=True,
        )
        self.assertEqual(matched, [(34, 1)])
        self.assertEqual(patch_calls, [])

        bad_payload = {
            "pull_request": {
                "title": "fix(checker): typo keyword",
                "body": "Check: #34 NON_EXISTENT_ITEM",
            }
        }
        with self.assertRaises(ValueError):
            checklist.sync_issue_checklists(
                bad_payload,
                repository="fermix-lang/fermix",
                token="tok",
                fetcher=fake_fetch,
                dry_run=True,
                strict=True,
            )


class PrTrackingGovernanceTests(unittest.TestCase):
    def test_feat_fix_perf_require_tracking_ref_or_explicit_none(self) -> None:
        base_body = (
            "<details>\n<summary>简体中文</summary>\n\n说明\n\n</details>\n\n"
            "## Summary\n\nSummary.\n\n## Verification\n\n- [x] ok\n"
        )
        errs = gov.check_pr_metadata("feat(stage1): add feature", base_body, "dev")
        self.assertTrue(any("Tracking: none" in e for e in errs))

        with_ref = base_body + "\nRefs: #34\n"
        self.assertEqual(gov.check_pr_metadata("feat(stage1): add feature", with_ref, "dev"), [])

        with_none = base_body + "\nTracking: none\n"
        self.assertEqual(gov.check_pr_metadata("perf(stage1): speed up", with_none, "dev"), [])

        # docs/chore PRs do not require a tracking reference
        self.assertEqual(gov.check_pr_metadata("chore: tidy ci", base_body, "dev"), [])


class RoadmapDriftTests(unittest.TestCase):
    def test_extract_line_refs_distinguishes_pr_and_issue(self) -> None:
        refs = drift.extract_line_refs(
            "Finish CI — #29 (PR #28) and https://github.com/fermix-lang/fermix-os/issues/2",
            default_repo="fermix",
        )
        self.assertEqual(
            refs,
            (
                drift.RefTarget("fermix-os", "issue", 2),
                drift.RefTarget("fermix", "pull", 28),
                drift.RefTarget("fermix", "issue", 29),
            ),
        )

    def test_scan_and_fix_drift_ticks_completed_and_skips_open_and_fences(self) -> None:
        body = (
            "## Roadmap\n"
            "- [ ] Completed work — #29 (PR #28)\n"
            "- [ ] Still open — #30\n"
            "```md\n"
            "- [ ] Fenced — #29\n"
            "```\n"
        )

        def fake_resolve(ref: drift.RefTarget) -> drift.RefState:
            if ref.number in {28, 29}:
                return drift.RefState(True, f"{ref.repo}#{ref.number} (closed)")
            return drift.RefState(False, f"{ref.repo}#{ref.number} (open)")

        res = drift.scan_and_fix_drift(body, default_repo="fermix", resolver=fake_resolve)
        self.assertEqual(len(res.drifted), 1)
        self.assertIn("- [x] Completed work — #29 (PR #28)", res.updated_body)
        self.assertIn("- [ ] Still open — #30", res.updated_body)
        self.assertIn("- [ ] Fenced — #29", res.updated_body)


class PrRefreshPolicyTests(unittest.TestCase):
    def test_classify_gate_files_maps_scopes(self) -> None:
        result = refresh.classify_gate_files(
            ["README.md", ".github/workflows/ci.yml", "scripts/verify_docs.py"]
        )
        self.assertEqual(result.scopes, ("all", "docs"))
        self.assertEqual(result.gate_files, (".github/workflows/ci.yml", "scripts/verify_docs.py"))

    def test_evaluate_pr_refresh_skips_fork_draft_conflict_and_unaffected(self) -> None:
        fork = refresh.evaluate_pr_refresh(
            [".github/workflows/ci.yml"],
            ["src/main.fmx"],
            is_cross_repository=True,
        )
        self.assertFalse(fork.should_refresh)
        self.assertEqual(fork.reason, "fork-pr")

        draft = refresh.evaluate_pr_refresh(
            [".github/workflows/ci.yml"],
            ["src/main.fmx"],
            is_draft=True,
        )
        self.assertFalse(draft.should_refresh)
        self.assertEqual(draft.reason, "draft-pr")

        conflict = refresh.evaluate_pr_refresh(
            [".github/workflows/ci.yml"],
            ["src/main.fmx"],
            mergeable="CONFLICTING",
        )
        self.assertFalse(conflict.should_refresh)
        self.assertEqual(conflict.reason, "merge-conflict")

        unaffected = refresh.evaluate_pr_refresh(
            ["pyproject.toml"],
            ["README.md"],
        )
        self.assertFalse(unaffected.should_refresh)
        self.assertEqual(unaffected.reason, "unaffected-scope")

    def test_evaluate_pr_refresh_triggers_when_scope_intersects(self) -> None:
        decision = refresh.evaluate_pr_refresh(
            [".github/workflows/ci.yml"],
            ["scripts/sync_org_profile.py"],
        )
        self.assertTrue(decision.should_refresh)
        self.assertEqual(decision.reason, "gate-impacted")
        self.assertEqual(decision.matched_scopes, ("all",))

    def test_evaluate_pr_refresh_skips_when_open_blockers_present(self) -> None:
        decision = refresh.evaluate_pr_refresh(
            [".github/workflows/ci.yml"],
            ["scripts/sync_org_profile.py"],
            open_blockers=(42,),
        )
        self.assertFalse(decision.should_refresh)
        self.assertEqual(decision.reason, "blocked-by-open-ref")

    def test_extract_blocked_by_refs_parses_multiline_and_ignores_code_fences(self) -> None:
        body = (
            "## Summary\n"
            "Blocked by #12, #15 and #18\n"
            "depends on: #9\n"
            "```md\n"
            "Blocked by #999\n"
            "Depends on #888\n"
            "```\n"
            "~~~text\n"
            "Blocked by #777\n"
            "~~~\n"
            "Also DEPENDS ON #15 / #21\n"
        )
        self.assertEqual(refresh.extract_blocked_by_refs(body), (9, 12, 15, 18, 21))
        self.assertEqual(refresh.extract_blocked_by_refs(""), ())

    def test_select_domino_refresh_targets_prioritizes_auto_merge_and_skips_ineligible(
        self,
    ) -> None:
        prs = [
            {
                "number": 10,
                "isDraft": True,
                "isCrossRepository": False,
                "mergeable": "MERGEABLE",
                "mergeStateStatus": "BEHIND",
                "autoMergeRequest": {"enabledAt": "2026-12-17T00:00:00Z"},
            },
            {
                "number": 11,
                "isDraft": False,
                "isCrossRepository": True,
                "mergeable": "MERGEABLE",
                "mergeStateStatus": "BEHIND",
                "auto_merge": True,
            },
            {
                "number": 12,
                "isDraft": False,
                "isCrossRepository": False,
                "mergeable": "CONFLICTING",
                "mergeStateStatus": "BEHIND",
                "auto_merge": True,
            },
            {
                "number": 13,
                "isDraft": False,
                "isCrossRepository": False,
                "mergeable": "MERGEABLE",
                "mergeStateStatus": "BEHIND",
                "auto_merge": True,
            },
            {
                "number": 14,
                "isDraft": False,
                "isCrossRepository": False,
                "mergeable": "MERGEABLE",
                "mergeStateStatus": "CLEAN",
                "auto_merge": True,
            },
            {
                "number": 15,
                "isDraft": False,
                "isCrossRepository": False,
                "mergeable": "MERGEABLE",
                "mergeStateStatus": "BEHIND",
                "auto_merge": False,
            },
            {
                "number": 20,
                "isDraft": False,
                "isCrossRepository": False,
                "mergeable": "MERGEABLE",
                "mergeStateStatus": "BEHIND",
                "autoMergeRequest": {"enabledAt": "2026-12-17T01:00:00Z"},
            },
            {
                "number": 18,
                "isDraft": False,
                "isCrossRepository": False,
                "mergeable": "MERGEABLE",
                "mergeStateStatus": "BEHIND",
                "auto_merge": True,
            },
        ]
        # PR #13 has an open blocker so it must be skipped; #18 beats #20 (both auto_merge) and #15.
        selected_one = refresh.select_domino_refresh_targets(
            prs, open_blockers_by_pr={13: [7]}, max_domino_refreshes=1
        )
        self.assertEqual(selected_one, (18,))

        selected_all = refresh.select_domino_refresh_targets(
            prs, open_blockers_by_pr={13: [7]}, max_domino_refreshes=5
        )
        self.assertEqual(selected_all, (18, 20, 15))
        self.assertEqual(
            refresh.select_domino_refresh_targets(prs, max_domino_refreshes=0),
            (),
        )


class VerifyDocsAndWorkflowContractsTests(unittest.TestCase):
    def test_verify_docs_passes_on_workspace(self) -> None:
        self.assertEqual(docs.check_markdown_hygiene(ROOT), [])
        self.assertEqual(docs.check_profile_parity(ROOT), [])
        self.assertEqual(docs.check_workflow_checkout_hygiene(ROOT), [])

    def test_markdown_hygiene_catches_broken_link_and_placeholder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bad.md").write_text(
                "# Title\n\nSee [missing](does-not-exist.md) and [TBD].\n",
                encoding="utf-8",
            )
            errors = docs.check_markdown_hygiene(root)
            self.assertTrue(any("broken relative link" in e for e in errors))
            self.assertTrue(any("placeholder" in e for e in errors))

    def test_workflow_checkout_hygiene_has_no_stale_allowlist(self) -> None:
        self.assertFalse(hasattr(docs, "PERSIST_CREDENTIALS_ALLOWLIST"))
        sha = "a" * 40
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wf_dir = root / ".github" / "workflows"
            wf_dir.mkdir(parents=True)
            (wf_dir / "org-sync.yml").write_text(
                "permissions:\n"
                "  contents: write\n"
                "jobs:\n"
                "  sync:\n"
                "    steps:\n"
                f"      - uses: actions/checkout@{sha}\n"
                "        with:\n"
                "          persist-credentials: false\n",
                encoding="utf-8",
            )
            self.assertEqual(docs.check_workflow_checkout_hygiene(root), [])
            (wf_dir / "org-sync.yml").write_text(
                "permissions:\n"
                "  contents: write\n"
                "jobs:\n"
                "  sync:\n"
                "    steps:\n"
                f"      - uses: actions/checkout@{sha}\n",
                encoding="utf-8",
            )
            errors = docs.check_workflow_checkout_hygiene(root)
            self.assertEqual(len(errors), 1)
            self.assertIn("persist-credentials: false", errors[0])

    def test_profile_parity_catches_ref_metric_and_zh_anchor_drift(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "profile").mkdir()
            tail = (
                "\n## Repositories\n"
                "[fermix](https://github.com/fermix-lang/fermix) "
                "[fermix-formal](https://github.com/fermix-lang/fermix-formal) "
                "[fermix-wheels](https://github.com/fermix-lang/fermix-wheels) "
                "[fermix-os](https://github.com/fermix-lang/fermix-os)\n"
                "## Community\n"
                "<!-- AUTO:START -->\n<!-- AUTO:END -->\n"
            )
            (root / "profile" / "README.md").write_text(
                "# Fermix\n## Method\n## Roadmap\n"
                "fermix#10 · `27` verified `.lean` modules · `42` verified wheels\n" + tail,
                encoding="utf-8",
            )
            (root / "profile" / "README.zh-CN.md").write_text(
                "# Fermix\n## 方法\n## 路线图\n"
                "fermix#11 · `27` 个已验证 `.lean` 模块 · `41` 个已验证轮子\n" + tail,
                encoding="utf-8",
            )
            for rel in docs.ZH_ANCHOR_FILES:
                (root / rel).write_text("# Doc\n", encoding="utf-8")
            errors = docs.check_profile_parity(root)
            self.assertTrue(any("`fermix#NN` references" in e for e in errors), errors)
            self.assertTrue(any("wheel counts" in e for e in errors), errors)
            self.assertTrue(
                any(f"{rel}: missing Simplified Chinese section anchor" in e for e in errors)
                for rel in docs.ZH_ANCHOR_FILES
            )

    def test_reusable_workflows_and_actionlint_contracts(self) -> None:
        action = (ROOT / ".github" / "actions" / "actionlint" / "action.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("rhysd/actionlint:1.7.7@sha256:", action)

        sync_wf = (ROOT / ".github" / "workflows" / "sync-issue-checklist.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("workflow_call:", sync_wf)
        self.assertIn("issues: write", sync_wf)
        self.assertIn("scripts/sync_issue_checklist.py", sync_wf)

        pr_gov = (ROOT / ".github" / "workflows" / "pr-governance.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("workflow_call:", pr_gov)
        self.assertIn("verify_governance.py --pr-only", pr_gov)
        self.assertIn("verify_governance.py --check-yaml .", pr_gov)
        self.assertIn("sync_issue_checklist.py --dry-run --strict", pr_gov)
        self.assertIn("fetch-depth: 2", pr_gov)
        self.assertIn("id: changes", pr_gov)
        self.assertIn("workflows_changed=", pr_gov)
        self.assertIn("hooks_changed=", pr_gov)
        self.assertIn("steps.changes.outputs.workflows_changed == 'true'", pr_gov)
        self.assertIn("steps.changes.outputs.hooks_changed == 'true'", pr_gov)
        self.assertIn("failing closed", pr_gov)
        self.assertNotIn("${{ env.HOME }}", pr_gov)

        refresh_wf = (ROOT / ".github" / "workflows" / "ci-refresh-open-prs.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("workflow_call:", refresh_wf)
        self.assertIn("scripts/pr_refresh_policy.py", refresh_wf)
        self.assertIn("<!-- gate-refresh:", refresh_wf)



class YamlSyntaxGateTests(unittest.TestCase):
    def test_workspace_yaml_files_pass(self) -> None:
        self.assertEqual(gov.check_yaml_syntax(ROOT), [])

    def test_catches_broken_multiline_scalar_duplicate_keys_and_tabs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wf_dir = root / ".github" / "workflows"
            wf_dir.mkdir(parents=True)
            (wf_dir / "broken.yml").write_text(
                "name: Broken\non:\n  push:\njobs:\n  a:\n    runs-on: ubuntu-latest\n"
                "    steps:\n      - run: |\n          printf 'hello\n' world\n",
                encoding="utf-8",
            )
            (root / "dup.yaml").write_text("a: 1\na: 2\n", encoding="utf-8")
            (root / "tabs.yml").write_text("a:\n\tb: 1\n", encoding="utf-8")
            (wf_dir / "no_jobs.yml").write_text("name: Empty\non:\n  push:\n", encoding="utf-8")

            errors = gov.check_yaml_syntax(root)
            joined = "\n".join(errors)
            self.assertIn("broken.yml", joined)
            self.assertIn("dup.yaml", joined)
            self.assertIn("duplicate key", joined)
            self.assertIn("tabs.yml", joined)
            self.assertIn("leading tab", joined)
            self.assertIn("no_jobs.yml", joined)
            self.assertIn("missing top-level `jobs`", joined)


if __name__ == "__main__":
    unittest.main()
