"""Unit tests for scripts/check_anti_tamper.py."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import check_anti_tamper as cat  # noqa: E402


class AntiTamperEvaluationTests(unittest.TestCase):
    def test_allows_unprotected_business_files(self) -> None:
        verdict = cat.evaluate_anti_tamper(
            changed_paths=["src/app.py", "docs/guide.md", "tests/test_app.py"],
            event_name="pull_request",
        )
        self.assertTrue(verdict.ok)
        self.assertFalse(verdict.bypassed)

    def test_blocks_protected_workflow_and_governance_scripts_without_label(self) -> None:
        verdict = cat.evaluate_anti_tamper(
            changed_paths=[
                "src/app.py",
                ".github/workflows/ci.yml",
                "scripts/verify_governance.py",
            ],
            event_name="pull_request",
            labels=["enhancement"],
        )
        self.assertFalse(verdict.ok)
        self.assertEqual(
            verdict.protected_hits,
            (".github/workflows/ci.yml", "scripts/verify_governance.py"),
        )
        self.assertIn(cat.GATE_OVERRIDE_LABEL, verdict.reason)

    def test_allows_protected_paths_with_override_label(self) -> None:
        verdict = cat.evaluate_anti_tamper(
            changed_paths=[".github/actions/ci-route/action.yml"],
            event_name="pull_request",
            labels=["Allow-Gate-Edit"],
        )
        self.assertTrue(verdict.ok)
        self.assertTrue(verdict.bypassed)
        self.assertEqual(verdict.bypass_reason, f"label:{cat.GATE_OVERRIDE_LABEL}")

    def test_non_pull_request_events_bypass(self) -> None:
        verdict = cat.evaluate_anti_tamper(
            changed_paths=[".github/workflows/ci.yml"],
            event_name="push",
        )
        self.assertTrue(verdict.ok)
        self.assertTrue(verdict.bypassed)
        self.assertEqual(verdict.bypass_reason, "event:push")

    def test_traversal_segment_fails_closed(self) -> None:
        verdict = cat.evaluate_anti_tamper(
            changed_paths=["docs/../.github/workflows/ci.yml"],
            event_name="pull_request",
        )
        self.assertFalse(verdict.ok)
        self.assertEqual(verdict.protected_hits, ("docs/../.github/workflows/ci.yml",))

    def test_bot_exemption_requires_author_branch_and_full_path_coverage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "anti-tamper.json"
            cfg_path.write_text(
                json.dumps(
                    {
                        "exact": ["custom/gate.toml"],
                        "prefixes": ["rules/"],
                        "regexes": [r"^configs/.*\.strict\.json$"],
                        "bot_exemptions": [
                            {
                                "author": "dependabot[bot]",
                                "branch": "chore/deps",
                                "paths": [".github/workflows/", "pyproject.toml"],
                                "reason": "dependabot-workflow-bump",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            config = cat.load_anti_tamper_config(config_file=str(cfg_path))

            # Full match passes
            ok = cat.evaluate_anti_tamper(
                changed_paths=[".github/workflows/ci.yml", "pyproject.toml"],
                author="dependabot[bot]",
                head_ref="chore/deps",
                config=config,
            )
            self.assertTrue(ok.ok)
            self.assertEqual(ok.bypass_reason, "dependabot-workflow-bump")

            # Wrong author fails
            bad_author = cat.evaluate_anti_tamper(
                changed_paths=[".github/workflows/ci.yml"],
                author="someone-else",
                head_ref="chore/deps",
                config=config,
            )
            self.assertFalse(bad_author.ok)

            # Wrong branch fails
            bad_branch = cat.evaluate_anti_tamper(
                changed_paths=[".github/workflows/ci.yml"],
                author="dependabot[bot]",
                head_ref="feat/sneaky",
                config=config,
            )
            self.assertFalse(bad_branch.ok)

            # Touches extra protected path outside exemption -> fails
            partial = cat.evaluate_anti_tamper(
                changed_paths=[".github/workflows/ci.yml", "custom/gate.toml"],
                author="dependabot[bot]",
                head_ref="chore/deps",
                config=config,
            )
            self.assertFalse(partial.ok)

            # Custom prefix and regex are enforced
            self.assertFalse(
                cat.evaluate_anti_tamper(changed_paths=["rules/core.txt"], config=config).ok
            )
            self.assertFalse(
                cat.evaluate_anti_tamper(
                    changed_paths=["configs/lint.strict.json"], config=config
                ).ok
            )

    def test_plaintext_config_and_cli_paths_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cfg = tmp_dir / "protected.txt"
            cfg.write_text("# comment\nsecurity/\nMakefile\n", encoding="utf-8")
            paths_file = tmp_dir / "changed.txt"
            paths_file.write_text("security/policy.md\n", encoding="utf-8")

            err_buf = io.StringIO()
            with (
                patch.dict(os.environ, {"GITHUB_EVENT_NAME": "pull_request"}),
                redirect_stderr(err_buf),
            ):
                rc = cat.main(
                    [
                        "--config",
                        str(cfg),
                        "--paths-file",
                        str(paths_file),
                        "--protected-paths",
                        "extra/gate.py,hooks/",
                        "--labels-json",
                        "[]",
                    ]
                )
            self.assertEqual(rc, 1)
            self.assertIn("security/policy.md", err_buf.getvalue())

            out_buf = io.StringIO()
            with (
                patch.dict(os.environ, {"GITHUB_EVENT_NAME": "pull_request"}),
                redirect_stdout(out_buf),
            ):
                rc_ok = cat.main(
                    [
                        "--config",
                        str(cfg),
                        "--paths-file",
                        str(paths_file),
                        "--labels-json",
                        json.dumps([{"name": "allow-gate-edit"}]),
                    ]
                )
            self.assertEqual(rc_ok, 0)
            self.assertIn("bypassed", out_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
