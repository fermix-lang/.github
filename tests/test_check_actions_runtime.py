"""Unit tests for scripts/check_actions_runtime.py."""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import check_actions_runtime as car  # noqa: E402

SHA40 = "3d3c42e5aac5ba805825da76410c181273ba90b1"
OTHER_SHA40 = "36300bab3f61b84e19f32b6bd26b7897f3c7e951"
SHA64 = "a" * 64


class AuditWorkflowContentTests(unittest.TestCase):
    def test_accepts_40_and_64_char_pins_including_flow_and_quoted_keys(self) -> None:
        content = f"""
jobs:
  build:
    steps:
      - uses: actions/checkout@{SHA40} # v7
        with:
          persist-credentials: false
      - "uses": "astral-sh/setup-uv@{SHA64}" # v10.4.2
      - 'uses': 'actions/cache@{SHA40}' # v5
      - {{ uses: actions/setup-node@{SHA40}, with: {{ node-version: 24 }} }} # v6
      - {{ "uses": "actions/upload-artifact@{SHA40}" }} # v6
      - uses: ./.github/actions/local-helper
"""
        errors = car.audit_workflow_content(content, ".github/workflows/ok.yml")
        self.assertEqual(errors, [])

    def test_rejects_mutable_tag_refs_in_block_flow_and_quoted_forms(self) -> None:
        content = """
steps:
  - uses: actions/checkout@v7
  - "uses": "actions/setup-python@v6"
  - { uses: astral-sh/setup-uv@main }
  - { 'uses': 'actions/cache@v5' }
  - uses: actions/setup-node
"""
        errors = car.audit_workflow_content(content, ".github/workflows/bad.yml")
        self.assertEqual(len(errors), 5)

    def test_rejects_deprecated_node20_official_action_majors(self) -> None:
        content = f"""
steps:
  - uses: actions/checkout@{SHA40} # v4
  - uses: actions/setup-node@{SHA40} # v4.2.0
  - uses: actions/cache@{SHA40} # v4
  - uses: actions/upload-artifact@{SHA40} # v4
  - uses: actions/download-artifact@{SHA40} # v5
  - uses: actions/github-script@{SHA40} # v7
  - uses: actions/setup-python@{SHA40} # v5
"""
        errors = car.audit_workflow_content(content, ".github/workflows/node20.yml")
        self.assertEqual(len(errors), 7)
        for err in errors:
            self.assertIn("deprecated Node 20 runtime", err)

    def test_ignores_uses_inside_block_scalar_and_comments(self) -> None:
        content = f"""
steps:
  # uses: actions/checkout@v1
  - uses: actions/checkout@{SHA40} # v7
    with:
      persist-credentials: false
  - name: Write test fixture
    run: |
      cat <<'EOF' > bad.yml
      uses: actions/checkout@v1
      EOF
"""
        self.assertEqual(car.audit_workflow_content(content, ".github/workflows/scalar.yml"), [])


class AuditWorkflowHygieneTests(unittest.TestCase):
    def test_accepts_compliant_workflow_with_block_and_flow_checkout(self) -> None:
        content = f"""
on:
  pull_request:
permissions:
  contents: read
jobs:
  check:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA40} # v7
        with:
          persist-credentials: false
      - {{ uses: actions/checkout@{SHA40}, with: {{ persist-credentials: false }} }} # v7
"""
        self.assertEqual(car.audit_workflow_hygiene(content, ".github/workflows/ok.yml"), [])

    def test_rejects_missing_permissions_timeout_and_persist_credentials(self) -> None:
        content = f"""
on:
  push:
jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@{SHA40} # v7
      - {{ uses: actions/checkout@{SHA40} }} # v7
"""
        errors = car.audit_workflow_hygiene(content, ".github/workflows/bad.yml")
        joined = "\n".join(errors)
        self.assertIn("missing explicit top-level `permissions:`", joined)
        self.assertIn("timeout-minutes:", joined)
        self.assertEqual(joined.count("persist-credentials: false"), 2)

    def test_rejects_pull_request_target_variants(self) -> None:
        variants = [
            "on:\n  pull_request_target:\npermissions:\n  contents: read\n",
            "on: pull_request_target\npermissions:\n  contents: read\n",
            "on: [push, pull_request_target]\npermissions:\n  contents: read\n",
        ]
        for content in variants:
            with self.subTest(content=content):
                errors = car.audit_workflow_hygiene(content, ".github/workflows/prt.yml")
                self.assertTrue(any("pull_request_target" in e for e in errors))


class PinVerificationAndDirectoryAuditTests(unittest.TestCase):
    def test_upstream_tag_verification_exact_mismatch_and_offline(self) -> None:
        tasks = [
            car.PinTask("wf.yml", 1, "actions/checkout", SHA40, "v7"),
            car.PinTask("wf.yml", 2, "actions/setup-uv", OTHER_SHA40, "v10"),
        ]

        def exact_fetcher(repo: str) -> car.UpstreamTagsResult:
            if repo == "actions/checkout":
                return car.UpstreamTagsResult(True, {"v7": SHA40}, {SHA40: "v7"})
            return car.UpstreamTagsResult(True, {"v10": SHA40}, {SHA40: "v10"})

        errors, warnings = car.verify_pinned_action_tags(tasks, tag_fetcher=exact_fetcher)
        self.assertEqual(len(errors), 1)
        self.assertIn("not any published tag commit", errors[0])
        self.assertEqual(warnings, [])

        def major_mismatch_fetcher(repo: str) -> car.UpstreamTagsResult:
            if repo == "actions/checkout":
                return car.UpstreamTagsResult(True, {"v7": SHA40}, {SHA40: "v7"})
            return car.UpstreamTagsResult(
                True,
                {"v10": SHA40, "v9": OTHER_SHA40},
                {SHA40: "v10", OTHER_SHA40: "v9"},
            )

        errors, _ = car.verify_pinned_action_tags(tasks, tag_fetcher=major_mismatch_fetcher)
        self.assertEqual(len(errors), 1)
        self.assertIn("mismatching comment major", errors[0])

        def offline_fetcher(_repo: str) -> car.UpstreamTagsResult:
            return car.UpstreamTagsResult(False, {}, {}, error="offline")

        errors, warnings = car.verify_pinned_action_tags(tasks, tag_fetcher=offline_fetcher)
        self.assertEqual(errors, [])
        self.assertEqual(len(warnings), 2)

    def test_audit_github_dir_and_repo_self_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wf = root / ".github" / "workflows" / "ci.yml"
            act = root / ".github" / "actions" / "helper" / "action.yml"
            wf.parent.mkdir(parents=True)
            act.parent.mkdir(parents=True)
            wf.write_text(
                f"""on: pull_request
permissions:
  contents: read
jobs:
  ok:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - uses: actions/checkout@{SHA40} # v7
        with:
          persist-credentials: false
""",
                encoding="utf-8",
            )
            act.write_text(
                """name: helper
runs:
  using: composite
  steps:
    - uses: astral-sh/setup-uv@main
""",
                encoding="utf-8",
            )
            res = car.audit_github_dir(root, skip_pin_check=True)
            self.assertEqual(res.files_count, 2)
            self.assertEqual(len(res.errors), 1)
            self.assertIn("action.yml", res.errors[0])

        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        with redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
            rc = car.main(["--root", str(ROOT), "--skip-pin-check"])
        self.assertEqual(rc, 0, msg=stderr_buf.getvalue())
        self.assertIn("passed", stdout_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
