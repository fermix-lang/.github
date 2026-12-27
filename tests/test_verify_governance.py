"""Unit tests for verify_governance.py Domino concurrency contract and agent:ready closing gate."""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import verify_governance as gov  # noqa: E402


class VerifyGovernanceDominoConcurrencyTests(unittest.TestCase):
    def test_domino_caller_accepts_cancel_in_progress_false(self) -> None:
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

    def test_domino_caller_rejects_cancel_in_progress_true(self) -> None:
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
  cancel-in-progress: true
jobs:
  refresh:
    uses: fermix-lang/.github/.github/workflows/ci-refresh-open-prs.yml@main
    secrets:
      ci_bot_token: ${{ secrets.CI_BOT_TOKEN || secrets.FERMIX_ORG_SYNC_TOKEN }}
""",
                encoding="utf-8",
            )
            errors = gov.check_domino_refresh_contract(Path(tmp))
            self.assertEqual(len(errors), 1)
            self.assertIn("cancel-in-progress: true", errors[0])

    def test_domino_caller_rejects_missing_concurrency_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wf = Path(tmp) / ".github" / "workflows" / "ci-refresh-open-prs.yml"
            wf.parent.mkdir(parents=True)
            wf.write_text(
                """on:
  push:
    branches: [main]
  workflow_dispatch:
jobs:
  refresh:
    uses: fermix-lang/.github/.github/workflows/ci-refresh-open-prs.yml@main
    secrets:
      ci_bot_token: ${{ secrets.CI_BOT_TOKEN || secrets.FERMIX_ORG_SYNC_TOKEN }}
""",
                encoding="utf-8",
            )
            errors = gov.check_domino_refresh_contract(Path(tmp))
            self.assertEqual(len(errors), 1)
            self.assertIn("concurrency:", errors[0])

    def test_domino_caller_rejects_concurrency_without_cancel_in_progress_false(self) -> None:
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
jobs:
  refresh:
    uses: fermix-lang/.github/.github/workflows/ci-refresh-open-prs.yml@main
    secrets:
      ci_bot_token: ${{ secrets.CI_BOT_TOKEN || secrets.FERMIX_ORG_SYNC_TOKEN }}
""",
                encoding="utf-8",
            )
            errors = gov.check_domino_refresh_contract(Path(tmp))
            self.assertEqual(len(errors), 1)
            self.assertIn("cancel-in-progress: false", errors[0])


def _make_issue(
    *,
    state: str = "open",
    labels: list[str] | None = None,
    is_pr: bool = False,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "state": state,
        "labels": [{"name": lbl} for lbl in (labels or [])],
    }
    if is_pr:
        payload["pull_request"] = {
            "url": "https://api.github.com/repos/fermix-lang/fermix-os/pulls/62"
        }
    return payload


class VerifyGovernanceAgentReadyClosingRefsTests(unittest.TestCase):
    def test_open_agent_ready_bare_ref_without_close_fails(self) -> None:
        calls: list[tuple[str, int]] = []

        def fetcher(repo: str, num: int) -> dict[str, Any] | None:
            calls.append((repo, num))
            return _make_issue(state="open", labels=["agent:ready"])

        errors = gov.check_agent_ready_closing_refs(
            pr_title="feat(os): implement scheduler",
            pr_body="## Summary\nRefs #59\n",
            repo="fermix-lang/fermix-os",
            issue_fetcher=fetcher,
        )
        self.assertEqual(calls, [("fermix-lang/fermix-os", 59)])
        self.assertEqual(len(errors), 1)
        self.assertIn("agent:ready", errors[0])
        self.assertIn("Closes #59", errors[0])
        self.assertIn("Keep-open: #59", errors[0])

    def test_open_agent_ready_cross_repo_ref_without_close_fails(self) -> None:
        calls: list[tuple[str, int]] = []

        def fetcher(repo: str, num: int) -> dict[str, Any] | None:
            calls.append((repo, num))
            return _make_issue(state="open", labels=["agent:ready"])

        errors = gov.check_agent_ready_closing_refs(
            pr_title="feat(os): implement scheduler",
            pr_body="## Summary\nRefs fermix-lang/fermix-os#59\n",
            repo="fermix-lang/fermix",
            issue_fetcher=fetcher,
        )
        self.assertEqual(calls, [("fermix-lang/fermix-os", 59)])
        self.assertEqual(len(errors), 1)
        self.assertIn("Closes fermix-lang/fermix-os#59", errors[0])
        self.assertIn("Keep-open: fermix-lang/fermix-os#59", errors[0])

    def test_open_agent_ready_full_url_without_close_fails(self) -> None:
        calls: list[tuple[str, int]] = []

        def fetcher(repo: str, num: int) -> dict[str, Any] | None:
            calls.append((repo, num))
            return _make_issue(state="open", labels=["agent:ready"])

        errors = gov.check_agent_ready_closing_refs(
            pr_title="feat(os): implement scheduler",
            pr_body="## Summary\nSee https://github.com/fermix-lang/fermix-os/issues/59\n",
            repo="fermix-lang/fermix-os",
            issue_fetcher=fetcher,
        )
        self.assertEqual(calls, [("fermix-lang/fermix-os", 59)])
        self.assertEqual(len(errors), 1)
        self.assertIn("Closes #59", errors[0])

    def test_closing_keywords_pass_without_calling_fetcher(self) -> None:
        cases = [
            "Closes #59",
            "Closes: #59",
            "Fixes fermix-lang/fermix-os#59",
            "Resolves #59",
            "Resolved https://github.com/fermix-lang/fermix-os/issues/59",
        ]
        for body_line in cases:
            with self.subTest(body_line=body_line):
                calls: list[tuple[str, int]] = []

                def fetcher(
                    repo: str,
                    num: int,
                    _calls: list[tuple[str, int]] = calls,
                ) -> dict[str, Any] | None:
                    _calls.append((repo, num))
                    return _make_issue(state="open", labels=["agent:ready"])

                errors = gov.check_agent_ready_closing_refs(
                    pr_title="feat(os): implement scheduler (#59)",
                    pr_body=f"## Summary\n{body_line}\n",
                    repo="fermix-lang/fermix-os",
                    issue_fetcher=fetcher,
                )
                self.assertEqual(errors, [])
                self.assertEqual(calls, [])

    def test_keep_open_escape_hatch_passes_without_calling_fetcher(self) -> None:
        for body in (
            "Refs #59\nKeep-open: #59",
            "Refs fermix-lang/fermix-os#59\nKeep-open: fermix-lang/fermix-os#59",
        ):
            with self.subTest(body=body):
                calls: list[tuple[str, int]] = []

                def fetcher(
                    repo: str,
                    num: int,
                    _calls: list[tuple[str, int]] = calls,
                ) -> dict[str, Any] | None:
                    _calls.append((repo, num))
                    return _make_issue(state="open", labels=["agent:ready"])

                errors = gov.check_agent_ready_closing_refs(
                    pr_title="feat(os): partial step",
                    pr_body=body,
                    repo="fermix-lang/fermix-os",
                    issue_fetcher=fetcher,
                )
                self.assertEqual(errors, [])
                self.assertEqual(calls, [])

    def test_open_non_agent_ready_issue_passes(self) -> None:
        for labels in (["human:architecture"], []):
            with self.subTest(labels=labels):

                def fetcher(
                    _r: str,
                    _n: int,
                    _lbl: list[str] = labels,
                ) -> dict[str, Any] | None:
                    return _make_issue(state="open", labels=_lbl)

                errors = gov.check_agent_ready_closing_refs(
                    pr_title="feat(os): prep work",
                    pr_body="Refs #262",
                    repo="fermix-lang/fermix-os",
                    issue_fetcher=fetcher,
                )
                self.assertEqual(errors, [])

    def test_closed_agent_ready_issue_passes(self) -> None:
        errors = gov.check_agent_ready_closing_refs(
            pr_title="docs(os): follow-up note",
            pr_body="Refs #59",
            repo="fermix-lang/fermix-os",
            issue_fetcher=lambda _r, _n: _make_issue(state="closed", labels=["agent:ready"]),
        )
        self.assertEqual(errors, [])

    def test_pull_request_reference_is_ignored(self) -> None:
        errors = gov.check_agent_ready_closing_refs(
            pr_title="docs(os): follow-up to #62",
            pr_body="Refs #62",
            repo="fermix-lang/fermix-os",
            issue_fetcher=lambda _r, _n: _make_issue(
                state="open", labels=["agent:ready"], is_pr=True
            ),
        )
        self.assertEqual(errors, [])

    def test_human_fast_track_and_dependabot_skip_check(self) -> None:
        calls: list[tuple[str, int]] = []

        def fetcher(repo: str, num: int) -> dict[str, Any] | None:
            calls.append((repo, num))
            return _make_issue(state="open", labels=["agent:ready"])

        self.assertEqual(
            gov.check_agent_ready_closing_refs(
                pr_title="feat(os): hotfix",
                pr_body="Refs #59",
                repo="fermix-lang/fermix-os",
                pr_labels={"human:fast-track"},
                issue_fetcher=fetcher,
            ),
            [],
        )
        self.assertEqual(
            gov.check_agent_ready_closing_refs(
                pr_title="chore(deps): bump foo",
                pr_body="Refs #59",
                repo="fermix-lang/fermix-os",
                pr_author="dependabot[bot]",
                issue_fetcher=fetcher,
            ),
            [],
        )
        self.assertEqual(calls, [])

    def test_missing_github_token_skips_gracefully_with_warning(self) -> None:
        buf = io.StringIO()
        with redirect_stderr(buf):
            errors = gov.check_agent_ready_closing_refs(
                pr_title="feat(os): implement scheduler",
                pr_body="Refs #59",
                repo="fermix-lang/fermix-os",
                github_token="",
            )
        self.assertEqual(errors, [])
        self.assertIn("GITHUB_TOKEN", buf.getvalue())

    def test_fetcher_returning_none_skips_gracefully_with_warning(self) -> None:
        buf = io.StringIO()
        with redirect_stderr(buf):
            errors = gov.check_agent_ready_closing_refs(
                pr_title="feat(os): implement scheduler",
                pr_body="Refs #59",
                repo="fermix-lang/fermix-os",
                issue_fetcher=lambda _r, _n: None,
            )
        self.assertEqual(errors, [])
        self.assertIn("could not fetch issue #59", buf.getvalue())

    def test_resolves_keyword_satisfies_pr_metadata_tracking_ref(self) -> None:
        body = (
            "<details><summary>简体中文</summary>\n\n摘要\n\n</details>\n\n"
            "## Summary\nResolves #59\n\n"
            "## Verification\n- [x] Tested\n"
        )
        errors = gov.check_pr_metadata(
            pr_title="feat(os): implement scheduler",
            pr_body=body,
        )
        self.assertEqual(errors, [])

    def test_html_comments_stripped_before_metadata_and_closing_checks(self) -> None:
        # Commented-out Chinese block, Summary, and tracking ref must NOT pass.
        commented_body = (
            "<!-- <details><summary>简体中文</summary>假内容</details> -->\n"
            "<!-- ## Summary -->\n"
            "<!-- Closes #123 / Tracking: none -->\n"
            "## Verification\n- [x] Tested\n"
        )
        errors = gov.check_pr_metadata(
            pr_title="feat(ci): harden gate",
            pr_body=commented_body,
        )
        joined = "\n".join(errors)
        self.assertIn("简体中文", joined)
        self.assertIn("## Summary", joined)
        self.assertIn("tracking Issue", joined)

        # Commented-out Closes #59 must NOT satisfy agent:ready closing check.
        closing_errors = gov.check_agent_ready_closing_refs(
            pr_title="feat(os): task",
            pr_body="## Summary\nRefs #59\n<!-- Closes #59 -->\n",
            repo="fermix-lang/fermix-os",
            issue_fetcher=lambda _r, _n: _make_issue(state="open", labels=["agent:ready"]),
        )
        self.assertEqual(len(closing_errors), 1)

    def test_placeholder_check_ignores_html_comments_and_code_but_rejects_prose(self) -> None:
        clean_with_comment_and_code = (
            "<!-- [TODO] template guidance -->\n"
            "<details><summary>简体中文</summary>\n\n说明 `PLACEHOLDER` 示例。\n\n</details>\n\n"
            "## Summary\nRemove leftover markers.\n\n"
            "```text\nTBD FIXME PLACEHOLDER\n```\n\n"
            "Refs: #80\n\n"
            "## Verification\n- [x] Tested\n"
        )
        self.assertEqual(
            gov.check_pr_metadata("fix(gov): strip html comments", clean_with_comment_and_code),
            [],
        )

        dirty_body = (
            "<details><summary>简体中文</summary>\n\n[待补充]\n\n</details>\n\n"
            "## Summary\nDetails TBD.\n\n"
            "Refs: #80\n\n"
            "## Verification\n- [x] Tested\n"
        )
        errors = gov.check_pr_metadata("fix(gov): strip html comments", dirty_body)
        self.assertTrue(any("unresolved placeholder" in e for e in errors))

        inline_comment_literal = (
            "<details><summary>简体中文</summary>\n\n"
            "剥离 `<!-- ... -->` 注释，避免 `[TODO]` / `TBD` 误报。\n\n"
            "</details>\n\n"
            "## Summary\nStrip `<!-- ... -->` comments outside code spans.\n\n"
            "Refs: #80\n\n"
            "## Verification\n- [x] Tested\n"
        )
        self.assertEqual(
            gov.check_pr_metadata("fix(gov): strip html comments", inline_comment_literal),
            [],
        )


class VerifyGovernanceLicenseAndTrademarkHygieneTests(unittest.TestCase):
    def test_accepts_full_spdx_expression_in_org_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "TRADEMARK.md").write_text(
                "Dual-licensed under Apache-2.0 WITH LLVM-exception OR MulanPSL-2.0.\n",
                encoding="utf-8",
            )
            (root / "README.md").write_text("# Org\n", encoding="utf-8")
            (root / "CONTRIBUTING.md").write_text(
                "Apache-2.0 WITH LLVM-exception OR MulanPSL-2.0\n",
                encoding="utf-8",
            )
            pkg = root / "editor" / "package.json"
            pkg.parent.mkdir(parents=True)
            pkg.write_text(
                '{"license": "Apache-2.0 WITH LLVM-exception OR MulanPSL-2.0"}\n',
                encoding="utf-8",
            )
            self.assertEqual(gov.check_license_and_trademark_hygiene(root), [])

    def test_rejects_bare_spdx_across_target_files_and_package_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "TRADEMARK.md").write_text("Apache-2.0 OR MulanPSL-2.0\n", encoding="utf-8")
            (root / "README.md").write_text(
                f"See {gov.TRADEMARK_POLICY_URL}\nApache-2.0 OR MulanPSL-2.0\n",
                encoding="utf-8",
            )
            (root / "CONTRIBUTING.md").write_text("Apache-2.0 OR MulanPSL-2.0\n", encoding="utf-8")
            (root / "CITATION.cff").write_text(
                "license: Apache-2.0 OR MulanPSL-2.0\n", encoding="utf-8"
            )
            pkg = root / "ext" / "package.json"
            pkg.parent.mkdir(parents=True)
            pkg.write_text('{"license": "Apache-2.0 OR MulanPSL-2.0"}\n', encoding="utf-8")
            # node_modules should be ignored
            nm = root / "node_modules" / "dep" / "package.json"
            nm.parent.mkdir(parents=True)
            nm.write_text('{"license": "Apache-2.0 OR MulanPSL-2.0"}\n', encoding="utf-8")

            errors = gov.check_license_and_trademark_hygiene(root)
            self.assertEqual(len(errors), 5)
            joined = "\n".join(errors)
            for rel in (
                "TRADEMARK.md:1:",
                "README.md:2:",
                "CONTRIBUTING.md:1:",
                "CITATION.cff:1:",
                "ext/package.json:1:",
            ):
                self.assertIn(rel, joined)
            self.assertNotIn("node_modules", joined)

    def test_child_repo_passes_when_bilingual_readmes_link_trademark_policy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            link = gov.TRADEMARK_POLICY_URL
            (root / "README.md").write_text(
                f"# Child\n[Trademark Policy]({link})\n", encoding="utf-8"
            )
            (root / "README.zh-CN.md").write_text(
                f"# 子仓库\n[商标规范]({link})\n", encoding="utf-8"
            )
            self.assertEqual(gov.check_license_and_trademark_hygiene(root), [])

    def test_child_repo_rejects_missing_trademark_link_in_readmes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "README.md").write_text("# Child\nNo link here.\n", encoding="utf-8")
            (root / "README.zh-CN.md").write_text("# 子仓库\n这里也没有链接。\n", encoding="utf-8")
            errors = gov.check_license_and_trademark_hygiene(root)
            self.assertEqual(len(errors), 2)
            self.assertIn("README.md:", errors[0])
            self.assertIn("README.zh-CN.md:", errors[1])
            self.assertIn(gov.TRADEMARK_POLICY_URL, errors[0])


if __name__ == "__main__":
    unittest.main()
