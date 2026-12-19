#!/usr/bin/env python3
"""Unit tests for scripts/preflight_pr.py."""

from __future__ import annotations

import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import preflight_pr  # noqa: E402

VALID_BODY = """<details>
<summary>简体中文</summary>

中文摘要。

</details>

## Summary
- Add preflight check script.

Tracking: none

## Verification
- [x] `python3 -m unittest discover -s tests -q`
"""

MISORDERED_BODY = """## Summary
- Wrong order.

<details>
<summary>简体中文</summary>

中文摘要放在 Summary 之后。

</details>

Tracking: none

## Verification
- [x] Checked
"""


class PreflightPrTests(unittest.TestCase):
    def test_resolve_tool_command_prefers_direct_then_uv_then_none(self) -> None:
        direct_cmd = preflight_pr.resolve_tool_command(
            "ruff",
            subargs=("check",),
            targets=("scripts", "tests"),
            version="0.11.2",
            use_uv=True,
            which=lambda name: f"/usr/bin/{name}" if name == "ruff" else None,
        )
        self.assertEqual(direct_cmd, ["/usr/bin/ruff", "check", "scripts", "tests"])

        uv_cmd = preflight_pr.resolve_tool_command(
            "mypy",
            targets=("scripts",),
            version="1.15.0",
            use_uv=True,
            which=lambda name: "/usr/local/bin/uv" if name == "uv" else None,
        )
        self.assertEqual(
            uv_cmd,
            ["/usr/local/bin/uv", "run", "--with", "mypy==1.15.0", "mypy", "scripts"],
        )

        no_uv_cmd = preflight_pr.resolve_tool_command(
            "mypy",
            targets=("scripts",),
            version="1.15.0",
            use_uv=False,
            which=lambda name: "/usr/local/bin/uv" if name == "uv" else None,
        )
        self.assertIsNone(no_uv_cmd)

        none_cmd = preflight_pr.resolve_tool_command(
            "ruff",
            subargs=("check",),
            use_uv=True,
            which=lambda _name: None,
        )
        self.assertIsNone(none_cmd)

    def test_governance_check_passes_valid_body_and_rejects_misordered_zh(self) -> None:
        ok = preflight_pr.run_governance_pr_check(
            repo_root=ROOT,
            pr_title="feat(ci): add preflight CLI",
            pr_body=VALID_BODY,
        )
        self.assertEqual(ok.status, "passed", msg=ok.detail)

        bad = preflight_pr.run_governance_pr_check(
            repo_root=ROOT,
            pr_title="feat(ci): add preflight CLI",
            pr_body=MISORDERED_BODY,
        )
        self.assertEqual(bad.status, "failed")
        self.assertIn("before `## Summary`", bad.detail)

    def test_governance_check_requires_checkboxes_and_nonempty_fields(self) -> None:
        no_checkbox = VALID_BODY.replace("- [x]", "- done")
        res = preflight_pr.run_governance_pr_check(
            repo_root=ROOT,
            pr_title="feat(ci): add preflight CLI",
            pr_body=no_checkbox,
        )
        self.assertEqual(res.status, "failed")
        self.assertIn("checkbox", res.detail.lower())

        empty_res = preflight_pr.run_governance_pr_check(
            repo_root=ROOT,
            pr_title="",
            pr_body=VALID_BODY,
        )
        self.assertEqual(empty_res.status, "failed")

    def test_optional_tool_skip_vs_strict_mode(self) -> None:
        skipped = preflight_pr.run_optional_tool(
            "ruff",
            repo_root=ROOT,
            subargs=("check",),
            which=lambda _name: None,
        )
        self.assertEqual(skipped.status, "skipped")

        strict_fail = preflight_pr.run_optional_tool(
            "ruff",
            repo_root=ROOT,
            subargs=("check",),
            strict_tools=True,
            which=lambda _name: None,
        )
        self.assertEqual(strict_fail.status, "failed")

    def test_cli_end_to_end_with_body_file_and_skipped_tools(self) -> None:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".md") as tf:
            tf.write(VALID_BODY)
            tf.flush()
            out = StringIO()
            err = StringIO()
            with (
                patch.object(preflight_pr, "resolve_tool_command", return_value=None),
                redirect_stdout(out),
                redirect_stderr(err),
            ):
                rc = preflight_pr.main(
                    [
                        "--pr-title",
                        "feat(ci): add preflight CLI",
                        "--pr-body-file",
                        tf.name,
                    ]
                )
        self.assertEqual(rc, 0, msg=err.getvalue())
        self.assertIn("[PASSED] governance-pr", out.getvalue())
        self.assertIn("[SKIPPED] ruff", out.getvalue())
        self.assertIn("[SKIPPED] mypy", out.getvalue())

    def test_cli_returns_nonzero_when_body_file_missing(self) -> None:
        err = StringIO()
        with redirect_stderr(err):
            rc = preflight_pr.main(
                [
                    "--pr-title",
                    "feat(ci): missing body file",
                    "--pr-body-file",
                    "/tmp/definitely-does-not-exist-preflight-test.md",
                ]
            )
        self.assertEqual(rc, 1)
        self.assertIn("not found", err.getvalue())


if __name__ == "__main__":
    unittest.main()
