"""Unit tests for fermix-lang/.github profile sync and governance gates."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import sync_org_profile as sync  # noqa: E402
import verify_governance as gov  # noqa: E402


class SyncOrgProfileTests(unittest.TestCase):
    def test_default_repos_cover_four_core_repositories(self) -> None:
        self.assertEqual(
            set(sync.DEFAULT_REPOS),
            {"fermix", "fermix-formal", "fermix-wheels", "fermix-os"},
        )

    def test_sanitize_title_escapes_brackets_and_collapses_whitespace(self) -> None:
        raw = "  [Wheel]\n  HTTP/1.1\tparser  "
        self.assertEqual(sync.sanitize_title(raw), r"\[Wheel\] HTTP/1.1 parser")

    def test_sanitize_title_truncates_cleanly_with_ellipsis(self) -> None:
        raw = "a" * (sync.MAX_TITLE_LENGTH + 20)
        sanitized = sync.sanitize_title(raw)
        self.assertEqual(len(sanitized), sync.MAX_TITLE_LENGTH)
        self.assertTrue(sanitized.endswith("…"))

    def test_merge_issues_deduplicates_and_unions_labels_in_canonical_order(self) -> None:
        first = sync.OrgIssue(
            repo="fermix",
            number=12,
            title="Fix interval narrowing",
            html_url="https://github.com/fermix-lang/fermix/issues/12",
            labels=("good first issue",),
            updated_at="2026-12-01T00:00:00Z",
        )
        second = sync.OrgIssue(
            repo="fermix",
            number=12,
            title="Fix interval narrowing",
            html_url="https://github.com/fermix-lang/fermix/issues/12",
            labels=("help wanted", "wheel-testing"),
            updated_at="2026-12-02T00:00:00Z",
        )
        merged = sync.merge_issues([[first], [second]])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].labels, ("help wanted", "wheel-testing", "good first issue"))
        self.assertEqual(merged[0].updated_at, "2026-12-02T00:00:00Z")

    def test_merge_issues_preserves_all_four_repos_when_one_repo_is_busy(self) -> None:
        busy_fermix = [
            sync.OrgIssue(
                repo="fermix",
                number=idx,
                title=f"Compiler issue #{idx}",
                html_url=f"https://github.com/fermix-lang/fermix/issues/{idx}",
                labels=("help wanted",),
                updated_at=f"2026-12-13T10:0{idx}:00Z",
            )
            for idx in range(1, 7)
        ]
        siblings = [
            sync.OrgIssue(
                repo="fermix-formal",
                number=1,
                title="Lean proof roadmap",
                html_url="https://github.com/fermix-lang/fermix-formal/issues/1",
                labels=("help wanted",),
                updated_at="2026-12-12T00:00:00Z",
            ),
            sync.OrgIssue(
                repo="fermix-wheels",
                number=2,
                title="Userland wheels roadmap",
                html_url="https://github.com/fermix-lang/fermix-wheels/issues/2",
                labels=("wheel-testing",),
                updated_at="2026-12-12T00:00:00Z",
            ),
            sync.OrgIssue(
                repo="fermix-os",
                number=2,
                title="Kernel milestones",
                html_url="https://github.com/fermix-lang/fermix-os/issues/2",
                labels=("help wanted",),
                updated_at="2026-12-12T00:00:00Z",
            ),
        ]
        merged = sync.merge_issues([busy_fermix, siblings], limit=6)
        self.assertEqual(len(merged), 6)
        self.assertEqual(
            {item.repo for item in merged},
            {"fermix", "fermix-formal", "fermix-wheels", "fermix-os"},
        )

    def test_select_discussions_prefers_pinned_and_avoids_cross_repo_collisions(self) -> None:
        items = [
            sync.OrgDiscussion(
                repo="fermix",
                number=10,
                title="Newest unpinned",
                url="https://github.com/fermix-lang/fermix/discussions/10",
                category="General",
                updated_at="2026-12-12T00:00:00Z",
                pinned=False,
            ),
            sync.OrgDiscussion(
                repo="fermix",
                number=2,
                title="Older pinned",
                url="https://github.com/fermix-lang/fermix/discussions/2",
                category="Announcements",
                updated_at="2026-12-01T00:00:00Z",
                pinned=True,
            ),
            sync.OrgDiscussion(
                repo="fermix-wheels",
                number=2,
                title="Wheels discussion #2",
                url="https://github.com/fermix-lang/fermix-wheels/discussions/2",
                category="Ideas",
                updated_at="2026-12-11T00:00:00Z",
                pinned=False,
            ),
        ]
        selected = sync.select_discussions(items)
        self.assertEqual(
            [(d.repo, d.number) for d in selected],
            [("fermix", 2), ("fermix", 10), ("fermix-wheels", 2)],
        )

    def test_render_empty_and_populated_blocks_fit_checked_in_profiles(self) -> None:
        for target in sync.TARGETS:
            content = (ROOT / target.file).read_text(encoding="utf-8")
            empty_block = sync.render_block(target.lang, issues=[], discussions=[])
            self.assertIn(sync.START_MARKER, empty_block)
            self.assertIn(sync.END_MARKER, empty_block)
            populated = sync.render_block(
                target.lang,
                issues=sync.SAMPLE_ISSUES,
                discussions=sync.SAMPLE_DISCUSSIONS,
            )
            self.assertIn("fermix#1", populated)
            self.assertIn("fermix#101", populated)
            self.assertIn("fermix-formal#1", populated)
            self.assertIn("fermix-wheels#2", populated)
            self.assertIn("fermix-os#2", populated)
            updated = sync.replace_block(content, populated, target.file)
            self.assertIn("fermix#101", updated)

    def test_replace_block_preserves_surrounding_prose(self) -> None:
        doc = f"before\n{sync.START_MARKER}\nold\n{sync.END_MARKER}\nafter\n"
        new_block = f"{sync.START_MARKER}\nnew\n{sync.END_MARKER}"
        self.assertEqual(
            sync.replace_block(doc, new_block, "test.md"),
            f"before\n{sync.START_MARKER}\nnew\n{sync.END_MARKER}\nafter\n",
        )

    def test_discussions_query_requests_locked_field(self) -> None:
        self.assertIn("locked", sync.DISCUSSIONS_QUERY)

    def test_select_discussions_filters_locked_and_doc_tavern_threads(self) -> None:
        items = [
            sync.OrgDiscussion(
                repo="fermix",
                number=1,
                title="Public discussion",
                url="https://github.com/fermix-lang/fermix/discussions/1",
                category="General",
                updated_at="2026-12-12T00:00:00Z",
            ),
            sync.OrgDiscussion(
                repo="fermix",
                number=2,
                title="Locked audit thread",
                url="https://github.com/fermix-lang/fermix/discussions/2",
                category="General",
                updated_at="2026-12-13T00:00:00Z",
                locked=True,
            ),
            sync.OrgDiscussion(
                repo="fermix",
                number=3,
                title="Doc Tavern audit",
                url="https://github.com/fermix-lang/fermix/discussions/3",
                category="Doc Tavern (文档酒馆)",
                updated_at="2026-12-14T00:00:00Z",
            ),
        ]
        selected = sync.select_discussions(items)
        self.assertEqual([(d.repo, d.number) for d in selected], [("fermix", 1)])
        self.assertEqual(
            len(sync.select_discussions(items, include_internal=True)),
            3,
        )

    def test_render_annotates_architecture_gated_issues(self) -> None:
        gated = sync.OrgIssue(
            repo="fermix",
            number=77,
            title="Cross-repo ABI policy decision",
            html_url="https://github.com/fermix-lang/fermix/issues/77",
            labels=("help wanted",),
            updated_at="2026-12-12T00:00:00Z",
            architecture_gated=True,
        )
        en = sync.render_block("en", issues=[gated], discussions=[])
        zh = sync.render_block("zh", issues=[gated], discussions=[])
        self.assertIn("architecture-gated (`human:architecture`)", en)
        self.assertIn("架构门控（`human:architecture`）", zh)

    def test_merge_issues_preserves_architecture_gate_flag(self) -> None:
        plain = sync.OrgIssue(
            repo="fermix",
            number=9,
            title="Issue",
            html_url="https://github.com/fermix-lang/fermix/issues/9",
            labels=("help wanted",),
            updated_at="2026-12-01T00:00:00Z",
        )
        gated = sync.OrgIssue(
            repo="fermix",
            number=9,
            title="Issue",
            html_url="https://github.com/fermix-lang/fermix/issues/9",
            labels=("help wanted",),
            updated_at="2026-12-02T00:00:00Z",
            architecture_gated=True,
        )
        merged = sync.merge_issues([[plain], [gated]])
        self.assertEqual(len(merged), 1)
        self.assertTrue(merged[0].architecture_gated)

    def test_ecosystem_metrics_offline_defaults_to_27_formal_modules(self) -> None:
        metrics = sync.EcosystemMetrics(
            abi_version="ABI v1.0.0-beta.1 (1.0.0-beta.1)",
            stage1_stdlib_count=2,
            wheels_count=42,
            kernel_modules_count=27,
        )
        self.assertEqual(metrics.formal_modules_count, 27)
        self.assertEqual(sync.SAMPLE_METRICS.formal_modules_count, 27)


class VerifyGovernanceTests(unittest.TestCase):
    def test_repo_governance_passes_on_workspace(self) -> None:
        self.assertEqual(gov.check_required_and_forbidden_files(ROOT), [])
        self.assertEqual(gov.check_profile_markers(ROOT), [])
        self.assertEqual(gov.check_actions_sha_pinning(ROOT), [])
        self.assertEqual(gov.check_brand_hygiene(ROOT), [])

    def test_required_files_includes_control_plane_assets(self) -> None:
        expected = {
            "AGENTS.md",
            "governance/doc-tavern/README.md",
            "governance/doc-tavern/SOP.md",
            "governance/doc-tavern/DOMAIN_PLUGINS.md",
            "governance/doc-tavern/RUBRIC.md",
            "governance/doc-tavern/personas/00_dispatch_router.md",
            "governance/doc-tavern/personas/08_cicd_test_entropy_critic.md",
            "governance/doc-tavern/personas/12_abi_binary_layout_auditor.md",
            "governance/doc-tavern/personas/13_crypto_pq_gm_interop_auditor.md",
            "governance/doc-tavern/personas/14_capability_privilege_boundary_auditor.md",
            "governance/doc-tavern/personas/15_formal_spec_code_alignment_auditor.md",
            "governance/doc-tavern/personas/16_embedded_kernel_host_integrator.md",
            "scripts/trae_hook_guard.py",
            ".github/workflows/_reusable-release.yml",
        }
        self.assertTrue(expected.issubset(set(gov.REQUIRED_FILES)))

    def test_validate_trae_hooks_respects_require_present_flag(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.assertEqual(gov.validate_trae_hooks(root, require_present=False), [])
            errors = gov.validate_trae_hooks(root, require_present=True)
            self.assertEqual(len(errors), 1)
            self.assertIn(".trae/hooks.json", errors[0])

    def test_org_sync_workflow_uses_pr_flow_instead_of_direct_main_push(self) -> None:
        wf = (ROOT / ".github" / "workflows" / "org-sync.yml").read_text(encoding="utf-8")
        self.assertIn("pull-requests: write", wf)
        self.assertIn("chore/org-profile-sync", wf)
        self.assertIn("gh pr create", wf)
        self.assertNotIn("[skip ci]", wf)

    def test_notify_org_sync_workflow_enforces_least_privilege_contract(self) -> None:
        wf = (ROOT / ".github" / "workflows" / "notify-org-sync.yml").read_text(encoding="utf-8")
        self.assertIn("workflow_call:", wf)
        self.assertIn("contents: read", wf)
        self.assertIn("org_sync_dispatch_token:", wf)
        self.assertIn("https://api.github.com/repos/fermix-lang/.github/dispatches", wf)
        self.assertIn("github.repository_owner == 'fermix-lang'", wf)

    def test_pr_metadata_rejects_legacy_plain_zh_heading_without_details(self) -> None:
        body = "## 简体中文\n\n摘要\n\n## Summary\n\nSummary.\n\n## Verification\n\n- [x] Tested\n"
        errors = gov.check_pr_metadata("docs(profile): update roadmap", body, "3y3y3y-huaiji")
        self.assertTrue(
            any("<details><summary>简体中文</summary>" in err for err in errors),
            errors,
        )

    def test_pr_metadata_accepts_cross_repo_tracking_shorthand(self) -> None:
        for ref in (
            "Refs fermix-lang/fermix#123",
            "Refs: fermix-lang/fermix#123",
            "Closes fermix-lang/fermix#123",
            "Fixes fermix-lang/.github#24",
            "Part of fermix-lang/fermix-os#45",
            "Relates to fermix-lang/fermix-formal#7",
            "(fermix-lang/fermix#123)",
        ):
            body = (
                "<details>\n<summary>简体中文</summary>\n\n摘要\n\n</details>\n\n## Summary\n\n"
                f"Cross-repo fix ({ref}).\n\n## Verification\n\n- [x] Tested\n"
            )
            errors = gov.check_pr_metadata(
                "fix(governance): tighten tracking refs", body, "3y3y3y-huaiji"
            )
            self.assertEqual(errors, [], f"expected acceptance for {ref!r}")

        bad_body = (
            "<details>\n<summary>简体中文</summary>\n\n摘要\n\n</details>\n\n## Summary\n\n"
            "Refs other-org/fermix#123\n\n## Verification\n\n- [x] Tested\n"
        )
        bad_errors = gov.check_pr_metadata(
            "fix(governance): tighten tracking refs", bad_body, "3y3y3y-huaiji"
        )
        self.assertTrue(any("tracking Issue" in err for err in bad_errors), bad_errors)

    def test_pr_metadata_accepts_details_zh_block_before_summary_and_rejects_misordered(
        self,
    ) -> None:
        canonical_body = (
            "<details>\n<summary>简体中文</summary>\n\n摘要\n</details>\n\n"
            "## Summary\n\nSummary.\n\n## Verification\n\n- [x] Tested\n"
        )
        self.assertEqual(
            gov.check_pr_metadata("docs(profile): update roadmap", canonical_body, "3y3y3y-huaiji"),
            [],
        )

        open_details_body = (
            "<details open>\n<summary>简体中文</summary>\n\n摘要\n</details>\n\n"
            "## Summary\n\nSummary.\n\n## Verification\n\n- [x] Tested\n"
        )
        self.assertEqual(
            gov.check_pr_metadata(
                "docs(profile): update roadmap", open_details_body, "3y3y3y-huaiji"
            ),
            [],
        )

        after_summary_body = (
            "## Summary\n\nSummary.\n\n"
            "<details>\n<summary>简体中文</summary>\n\n摘要\n</details>\n\n"
            "## Verification\n\n- [x] Tested\n"
        )
        after_errors = gov.check_pr_metadata(
            "docs(profile): update roadmap", after_summary_body, "3y3y3y-huaiji"
        )
        self.assertTrue(any("before `## Summary`" in err for err in after_errors), after_errors)

        missing_zh_body = "## Summary\n\nSummary.\n\n## Verification\n\n- [x] Tested\n"
        missing_errors = gov.check_pr_metadata(
            "docs(profile): update roadmap", missing_zh_body, "3y3y3y-huaiji"
        )
        self.assertTrue(
            any("<details><summary>简体中文</summary>" in err for err in missing_errors)
        )

    def test_pr_metadata_exempts_human_fast_track_label(self) -> None:
        labels = gov.parse_pr_labels("bug, human:fast-track")
        errors = gov.check_pr_metadata(
            pr_title="Fix typo in readme",
            pr_body="Just a quick hand-written fix from a human contributor.",
            pr_author="external-contributor",
            pr_labels=labels,
        )
        self.assertEqual(errors, [])

    def test_pr_metadata_exempts_dependabot(self) -> None:
        errors = gov.check_pr_metadata("Bump actions/checkout", "Auto bump", "dependabot[bot]")
        self.assertEqual(errors, [])

    def test_sha_pin_regex_accepts_sha1_and_sha256_and_rejects_invalid(self) -> None:
        sha1 = "a" * 40
        sha256 = "0123456789abcdef" * 4
        self.assertIsNotNone(gov.SHA_PIN_RE.match(f"actions/checkout@{sha1}"))
        self.assertIsNotNone(gov.SHA_PIN_RE.match(f"actions/checkout@{sha256}"))

        for bad in (
            "actions/checkout@v7",
            f"actions/checkout@{'a' * 7}",
            f"actions/checkout@{'a' * 39}",
            f"actions/checkout@{'a' * 41}",
            f"actions/checkout@{'a' * 63}",
            f"actions/checkout@{'a' * 65}",
            f"actions/checkout@{'A' * 40}",
            f"actions/checkout@{'A' * 64}",
            f"actions/checkout@{'g' * 40}",
            f"actions/checkout@{'g' * 64}",
            "actions/checkout",
        ):
            self.assertIsNone(gov.SHA_PIN_RE.match(bad), f"expected rejection for {bad}")

    def test_check_actions_sha_pinning_accepts_sha1_and_sha256_workflows(self) -> None:
        sha1 = "a" * 40
        sha256 = "b" * 64
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wf_dir = root / ".github" / "workflows"
            wf_dir.mkdir(parents=True)
            (wf_dir / "valid.yml").write_text(
                "permissions:\n"
                "  contents: read\n"
                "jobs:\n"
                "  test:\n"
                "    steps:\n"
                "      - uses: ./.github/actions/local\n"
                f"      - uses: actions/checkout@{sha1}\n"
                "        with:\n"
                "          persist-credentials: false\n"
                f"      - uses: astral-sh/setup-uv@{sha256}\n",
                encoding="utf-8",
            )
            self.assertEqual(gov.check_actions_sha_pinning(root), [])

            (wf_dir / "invalid.yml").write_text(
                "permissions:\n"
                "  contents: read\n"
                "jobs:\n"
                "  test:\n"
                "    steps:\n"
                f"      - uses: actions/checkout@{'c' * 41}\n"
                f"      - uses: actions/checkout@{'d' * 63}\n",
                encoding="utf-8",
            )
            errors = gov.check_actions_sha_pinning(root)
            self.assertEqual(len(errors), 2)

    def test_render_block_includes_ecosystem_ssot_metrics(self) -> None:
        en = sync.render_block("en", issues=[], discussions=[], metrics=sync.SAMPLE_METRICS)
        zh = sync.render_block("zh", issues=[], discussions=[], metrics=sync.SAMPLE_METRICS)
        self.assertIn("Ecosystem Live Snapshot (SSOT)", en)
        self.assertIn("v1.0.0-beta.1", en)
        self.assertIn("ABI v1.0.0-beta.1 (1.0.0-beta.1)", en)
        self.assertIn("`27` verified `.lean` modules", en)
        self.assertIn("`42` verified wheels", en)
        self.assertIn("生态实时快照（跨仓 SSOT）", zh)
        self.assertIn("`27` 个纯 Fermix 模块", zh)

    def test_verify_docs_catches_stale_profile_claims(self) -> None:
        import verify_docs

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "profile").mkdir()
            common_tail = (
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
                "12 pure-Fermix systems wheels (M0–M2: old)\n"
                "- **Next**: Stage-1 native generic containers"
                + common_tail,
                encoding="utf-8",
            )
            (root / "profile" / "README.zh-CN.md").write_text(
                "# Fermix\n## 方法\n## 路线图\n12 个纯 Fermix 轮子 (M0–M2：old)"
                + common_tail,
                encoding="utf-8",
            )
            errors = verify_docs.check_profile_parity(root)
            self.assertTrue(any("stale 12-wheel count" in e for e in errors))
            self.assertTrue(any("stale M0-M2 fermix-os summary" in e for e in errors))
            self.assertTrue(any("stale Next Stage-1 generic containers" in e for e in errors))


class OrgWorkflowSupplyChainGateTests(unittest.TestCase):
    def test_workflow_supply_chain_hygiene_rejects_violations(self) -> None:
        sha1 = "a" * 40
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wf_dir = root / ".github" / "workflows"
            wf_dir.mkdir(parents=True)
            (wf_dir / "bad.yml").write_text(
                "# permissions: read-all\n"
                "on:\n"
                "  pull_request_target:\n"
                "jobs:\n"
                "  t:\n"
                "    runs-on: ubuntu-latest\n"
                "    steps:\n"
                f"      - uses: actions/checkout@{sha1} # v7\n",
                encoding="utf-8",
            )
            errors = gov.check_actions_sha_pinning(root, skip_pin_check=True)
            self.assertTrue(any("permissions:" in e for e in errors), errors)
            self.assertTrue(any("timeout-minutes:" in e for e in errors), errors)
            self.assertTrue(any("pull_request_target" in e for e in errors), errors)
            self.assertTrue(any("persist-credentials: false" in e for e in errors), errors)

    def test_verify_action_tag_pins_catches_mismatch_and_handles_offline(self) -> None:
        def fake_fetcher(_repo: str) -> tuple[dict[str, str], dict[str, str]]:
            return (
                {"v7": "a" * 40, "v4": "b" * 40},
                {"a" * 40: "v7", "b" * 40: "v4"},
            )

        def offline_fetcher(_repo: str) -> None:
            return None

        errors, warnings = gov.verify_action_tag_pins(
            [(".github/workflows/ci.yml", 10, "actions/checkout", "b" * 40, "v7")],
            fetcher=fake_fetcher,
        )
        self.assertEqual(len(errors), 1)
        self.assertIn("mismatching major", errors[0])
        self.assertEqual(warnings, [])

        offline_errors, offline_warnings = gov.verify_action_tag_pins(
            [(".github/workflows/ci.yml", 10, "actions/checkout", "a" * 40, "v7")],
            fetcher=offline_fetcher,
        )
        self.assertEqual(offline_errors, [])
        self.assertEqual(len(offline_warnings), 1)


if __name__ == "__main__":
    unittest.main()


class DominoRefreshContractTests(unittest.TestCase):
    def test_domino_contract_accepts_clean_caller(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wf = Path(tmp) / ".github" / "workflows" / "ci-refresh-open-prs.yml"
            wf.parent.mkdir(parents=True)
            wf.write_text(
                """on:
  push:
    branches: [main]
  workflow_dispatch:
concurrency:
  group: ci-refresh-open-prs
  cancel-in-progress: false
jobs:
  refresh:
    uses: fermix-lang/.github/.github/workflows/ci-refresh-open-prs.yml@main
    secrets:
      ci_bot_token: ${{ secrets.CI_BOT_TOKEN || secrets.FERMIX_ORG_SYNC_TOKEN }}
""",
                encoding="utf-8",
            )
            self.assertEqual(gov.check_domino_refresh_contract(Path(tmp)), [])

    def test_domino_contract_rejects_push_paths_and_missing_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wf = Path(tmp) / ".github" / "workflows" / "ci-refresh-open-prs.yml"
            wf.parent.mkdir(parents=True)
            wf.write_text(
                """on:
  push:
    branches: [main]
    paths:
      - '.github/workflows/ci.yml'
jobs:
  refresh:
    uses: fermix-lang/.github/.github/workflows/ci-refresh-open-prs.yml@main
    secrets:
      ci_bot_token: ${{ secrets.CI_BOT_TOKEN }}
""",
                encoding="utf-8",
            )
            errors = gov.check_domino_refresh_contract(Path(tmp))
            self.assertEqual(len(errors), 3)
            self.assertTrue(any("paths:" in e for e in errors))
            self.assertTrue(any("FERMIX_ORG_SYNC_TOKEN" in e for e in errors))
            self.assertTrue(any("concurrency:" in e for e in errors))
