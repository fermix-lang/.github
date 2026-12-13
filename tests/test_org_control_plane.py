"""Unit tests for fermix-lang/.github profile sync and governance gates."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import sync_org_profile as sync  # noqa: E402
import verify_governance as gov  # noqa: E402


class SyncOrgProfileTests(unittest.TestCase):
    def test_sanitize_title_escapes_brackets_and_collapses_whitespace(self) -> None:
        raw = "  [Wheel]\n  HTTP/1.1\tparser  "
        self.assertEqual(sync.sanitize_title(raw), r"\[Wheel\] HTTP/1.1 parser")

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

    def test_select_discussions_prefers_pinned_then_recent(self) -> None:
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
        ]
        selected = sync.select_discussions(items)
        self.assertEqual([d.number for d in selected], [2, 10])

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
            updated = sync.replace_block(content, populated, target.file)
            self.assertIn("fermix#101", updated)

    def test_replace_block_preserves_surrounding_prose(self) -> None:
        doc = f"before\n{sync.START_MARKER}\nold\n{sync.END_MARKER}\nafter\n"
        new_block = f"{sync.START_MARKER}\nnew\n{sync.END_MARKER}"
        self.assertEqual(
            sync.replace_block(doc, new_block, "test.md"),
            f"before\n{sync.START_MARKER}\nnew\n{sync.END_MARKER}\nafter\n",
        )


class VerifyGovernanceTests(unittest.TestCase):
    def test_repo_governance_passes_on_workspace(self) -> None:
        self.assertEqual(gov.check_required_and_forbidden_files(ROOT), [])
        self.assertEqual(gov.check_profile_markers(ROOT), [])
        self.assertEqual(gov.check_actions_sha_pinning(ROOT), [])
        self.assertEqual(gov.check_brand_hygiene(ROOT), [])

    def test_pr_metadata_accepts_plain_zh_heading_before_summary(self) -> None:
        body = "## 简体中文\n\n摘要\n\n## Summary\n\nSummary.\n\n## Verification\n\n- [x] Tested\n"
        errors = gov.check_pr_metadata("docs(profile): update roadmap", body, "3y3y3y-huaiji")
        self.assertEqual(errors, [])

    def test_pr_metadata_rejects_collapsed_details_zh_heading(self) -> None:
        body = (
            "<details open>\n<summary>简体中文</summary>\n\n摘要\n</details>\n\n"
            "## Summary\n\nSummary.\n\n## Verification\n\n- [x] Tested\n"
        )
        errors = gov.check_pr_metadata("docs(profile): update roadmap", body, "3y3y3y-huaiji")
        self.assertTrue(any("<details>" in err for err in errors))

    def test_pr_metadata_exempts_dependabot(self) -> None:
        errors = gov.check_pr_metadata("Bump actions/checkout", "Auto bump", "dependabot[bot]")
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
