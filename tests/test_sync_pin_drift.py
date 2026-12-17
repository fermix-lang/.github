"""Unit tests for scripts/sync_pin_drift.py (cross-repo SSOT pin-drift auditor)."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import sync_pin_drift as pin_drift  # noqa: E402

SHA_A = "a" * 40
SHA_B = "b" * 40
SHA_C = "c" * 40
SHA_STALE = "1" * 40
SHA256_A = "0123456789abcdef" * 4


class SyncPinDriftParsersTests(unittest.TestCase):
    def test_parse_toolchain_ref_extracts_compiler_sha(self) -> None:
        toml_text = (
            "[compiler]\n"
            'repo = "fermix-lang/fermix"\n'
            f'ref = "{SHA_A}"\n'
            'bootstrap = "seed"\n'
        )
        self.assertEqual(pin_drift.parse_toolchain_ref(toml_text), SHA_A)
        self.assertIsNone(pin_drift.parse_toolchain_ref("not valid = [toml"))
        self.assertIsNone(pin_drift.parse_toolchain_ref("[other]\nref = 'abc'\n"))

    def test_parse_fermix_formal_sha_extracts_sha1_and_sha256(self) -> None:
        py_sha1 = f'FERMIX_FORMAL_SHA = "{SHA_B}"\n'
        py_sha256 = f"FERMIX_FORMAL_SHA = '{SHA256_A}'\n"
        self.assertEqual(pin_drift.parse_fermix_formal_sha(py_sha1), SHA_B)
        self.assertEqual(pin_drift.parse_fermix_formal_sha(py_sha256), SHA256_A)
        self.assertIsNone(pin_drift.parse_fermix_formal_sha("FERMIX_FORMAL_SHA = 'not-a-sha'\n"))

    def test_extract_org_workflow_pins_ignores_comments_and_other_actions(self) -> None:
        yml = (
            "jobs:\n"
            "  gov:\n"
            f"    # uses: fermix-lang/.github/.github/workflows/pr-governance.yml@{SHA_STALE}\n"
            f"    uses: fermix-lang/.github/.github/workflows/pr-governance.yml@{SHA_C}\n"
            "  other:\n"
            "    steps:\n"
            f"      - uses: actions/checkout@{SHA_A}\n"
            "      - uses: fermix-lang/.github/.github/workflows/"
            f"sync-issue-checklist.yml@{SHA_STALE}\n"
            "      - uses: fermix-lang/.github/.github/actions/"
            f"ci-route@{SHA_STALE}\n"
        )
        pins = pin_drift.extract_org_workflow_pins("fermix", "pr-governance.yml", yml)
        self.assertEqual(len(pins), 3)
        self.assertEqual(
            (pins[0].repo, pins[0].workflow, pins[0].sha, pins[0].line),
            ("fermix", "pr-governance.yml", SHA_C, 4),
        )
        self.assertEqual(
            (pins[1].target, pins[1].sha, pins[1].line),
            (
                "fermix-lang/.github/.github/workflows/sync-issue-checklist.yml",
                SHA_STALE,
                8,
            ),
        )
        self.assertEqual(
            (pins[2].target, pins[2].sha, pins[2].line),
            (
                "fermix-lang/.github/.github/actions/ci-route",
                SHA_STALE,
                9,
            ),
        )

    def test_parse_manifest_supports_nested_and_flat_layouts(self) -> None:
        nested = pin_drift.parse_manifest(
            {
                "compiler_version": "v1.0.0-beta.1",
                "abi_version": "1.0.0-beta.1",
                "lean_obligation_schema": "fmx-lean-v1",
                "lean_bridge_schema": "fmx-lean-v2",
                "pins": {
                    "fermix_sha": SHA_A,
                    "fermix_formal_sha": SHA_B,
                    "org_github_sha": SHA_C,
                },
            }
        )
        self.assertEqual(nested.compiler_version, "v1.0.0-beta.1")
        self.assertEqual(nested.abi_version, "1.0.0-beta.1")
        self.assertEqual(nested.fermix_sha, SHA_A)
        self.assertEqual(nested.fermix_formal_sha, SHA_B)
        self.assertEqual(nested.org_github_sha, SHA_C)
        self.assertEqual(nested.lean_obligation_schema, "fmx-lean-v1")
        self.assertEqual(nested.lean_bridge_schema, "fmx-lean-v2")

        repos_layout = pin_drift.parse_manifest(
            {
                "lean_schema": "fmx-lean-v2",
                "repos": {
                    "fermix": {"sha": SHA_A},
                    "fermix-formal": {"commit": SHA_B},
                    ".github": SHA_C,
                },
            }
        )
        self.assertEqual(repos_layout.fermix_sha, SHA_A)
        self.assertEqual(repos_layout.fermix_formal_sha, SHA_B)
        self.assertEqual(repos_layout.org_github_sha, SHA_C)
        self.assertEqual(repos_layout.lean_obligation_schema, "fmx-lean-v2")
        self.assertEqual(repos_layout.lean_bridge_schema, "fmx-lean-v2")

    def test_parse_manifest_extracts_org_github_workflow_sha_key(self) -> None:
        nested = pin_drift.parse_manifest(
            {
                "compiler_version": "1.0.0-beta.1",
                "abi_version": "1.0.0-beta.1",
                "pins": {
                    "fermix_formal_sha": SHA_B,
                    "org_github_workflow_sha": SHA_C,
                },
            }
        )
        self.assertEqual(nested.fermix_formal_sha, SHA_B)
        self.assertEqual(nested.org_github_sha, SHA_C)

        flat = pin_drift.parse_manifest({"org_github_workflow_sha": SHA_C})
        self.assertEqual(flat.org_github_sha, SHA_C)


class SyncPinDriftAuditTests(unittest.TestCase):
    def test_clean_snapshot_reports_zero_drift(self) -> None:
        snapshot = pin_drift.build_offline_sample_snapshot(simulate_drift=False)
        report = pin_drift.audit_pin_drift(snapshot, manifest_source="ssot/manifest.json")
        self.assertFalse(report.has_drift)
        self.assertEqual(report.findings, ())
        parsed = json.loads(report.to_json())
        self.assertEqual(parsed["status"], "clean")
        self.assertEqual(parsed["drift_count"], 0)
        self.assertIn("CLEAN", report.to_markdown())

    def test_detects_drift_from_manifest_org_github_workflow_sha(self) -> None:
        manifest = pin_drift.parse_manifest(
            {
                "pins": {
                    "fermix_formal_sha": SHA_B,
                    "org_github_workflow_sha": SHA_C,
                }
            }
        )
        trailing_snapshot = pin_drift.RepoPinSnapshot(
            fermix_main_sha=SHA_A,
            fermix_formal_main_sha=SHA_B,
            org_github_main_sha=None,
            manifest=manifest,
            toolchain_refs={"fermix-wheels": SHA_A, "fermix-os": SHA_A},
            fermix_formal_sha_in_fermix=SHA_B,
            workflow_pins=(
                pin_drift.WorkflowPinRef(
                    repo="fermix",
                    workflow="pr-governance.yml",
                    target="fermix-lang/.github/.github/workflows/pr-governance.yml",
                    sha=SHA_STALE,
                    line=15,
                ),
            ),
        )
        drift_report = pin_drift.audit_pin_drift(
            trailing_snapshot, manifest_source="fermix/ssot/manifest.json"
        )
        self.assertTrue(drift_report.has_drift)
        self.assertEqual(drift_report.expected_workflow_sha, SHA_C)
        self.assertEqual(len(drift_report.findings), 1)
        self.assertEqual(drift_report.findings[0].category, "workflow-pin")
        self.assertEqual(drift_report.findings[0].expected, SHA_C)
        self.assertEqual(drift_report.findings[0].actual, SHA_STALE)

        aligned_snapshot = pin_drift.RepoPinSnapshot(
            fermix_main_sha=SHA_A,
            fermix_formal_main_sha=SHA_B,
            org_github_main_sha=None,
            manifest=manifest,
            toolchain_refs={"fermix-wheels": SHA_A, "fermix-os": SHA_A},
            fermix_formal_sha_in_fermix=SHA_B,
            workflow_pins=(
                pin_drift.WorkflowPinRef(
                    repo="fermix",
                    workflow="pr-governance.yml",
                    target="fermix-lang/.github/.github/workflows/pr-governance.yml",
                    sha=SHA_C,
                    line=15,
                ),
            ),
        )
        clean_report = pin_drift.audit_pin_drift(
            aligned_snapshot, manifest_source="fermix/ssot/manifest.json"
        )
        self.assertFalse(clean_report.has_drift)
        self.assertEqual(clean_report.expected_workflow_sha, SHA_C)

    def test_detects_toolchain_formal_and_workflow_drift(self) -> None:
        snapshot = pin_drift.RepoPinSnapshot(
            fermix_main_sha=SHA_A,
            fermix_formal_main_sha=SHA_B,
            org_github_main_sha=SHA_C,
            manifest=pin_drift.ManifestPins(
                fermix_sha=SHA_A,
                fermix_formal_sha=SHA_B,
                org_github_sha=SHA_C,
            ),
            toolchain_refs={
                "fermix-wheels": SHA_A,
                "fermix-os": SHA_STALE,
            },
            fermix_formal_sha_in_fermix=SHA_STALE,
            workflow_pins=(
                pin_drift.WorkflowPinRef(
                    repo="fermix",
                    workflow="pr-governance.yml",
                    target="fermix-lang/.github/.github/workflows/pr-governance.yml",
                    sha=SHA_C,
                    line=61,
                ),
                pin_drift.WorkflowPinRef(
                    repo="fermix-wheels",
                    workflow="pr-governance.yml",
                    target="fermix-lang/.github/.github/workflows/pr-governance.yml",
                    sha=SHA_STALE,
                    line=35,
                ),
            ),
        )
        report = pin_drift.audit_pin_drift(snapshot, manifest_source="ssot/manifest.json")
        self.assertTrue(report.has_drift)
        categories = [f.category for f in report.findings]
        self.assertEqual(categories, ["toolchain", "fermix-formal", "workflow-pin"])
        self.assertEqual(report.findings[0].repo, "fermix-os")
        self.assertEqual(report.findings[1].repo, "fermix")
        self.assertEqual(report.findings[2].repo, "fermix-wheels")

        md = report.to_markdown()
        self.assertIn("DRIFT (3 finding(s))", md)
        self.assertIn("fermix-wheels", md)
        self.assertIn("fermix-os", md)

    def test_detects_peer_toolchain_divergence_without_manifest(self) -> None:
        snapshot = pin_drift.RepoPinSnapshot(
            fermix_main_sha=None,
            fermix_formal_main_sha=SHA_B,
            org_github_main_sha=SHA_C,
            manifest=None,
            toolchain_refs={
                "fermix-wheels": SHA_A,
                "fermix-os": SHA_STALE,
            },
            fermix_formal_sha_in_fermix=SHA_B,
            workflow_pins=(),
        )
        report = pin_drift.audit_pin_drift(snapshot, manifest_source="live-repo-metadata")
        self.assertTrue(report.has_drift)
        self.assertEqual(len(report.findings), 1)
        self.assertEqual(report.findings[0].category, "toolchain")
        self.assertIn("divergence", report.findings[0].message)

    def test_detects_toolchain_drift_against_fermix_main_sha_when_manifest_fermix_sha_is_none(
        self,
    ) -> None:
        manifest = pin_drift.ManifestPins(
            fermix_sha=None,
            fermix_formal_sha=SHA_B,
            org_github_sha=SHA_C,
        )
        snapshot = pin_drift.RepoPinSnapshot(
            fermix_main_sha=SHA_A,
            fermix_formal_main_sha=SHA_B,
            org_github_main_sha=SHA_C,
            manifest=manifest,
            toolchain_refs={
                "fermix-wheels": SHA_STALE,
                "fermix-os": SHA_STALE,
            },
            fermix_formal_sha_in_fermix=SHA_B,
            workflow_pins=(),
        )
        report = pin_drift.audit_pin_drift(snapshot, manifest_source="fermix/ssot/manifest.json")
        self.assertTrue(report.has_drift)
        self.assertEqual(report.expected_toolchain_sha, SHA_A)
        self.assertEqual(len(report.findings), 2)
        self.assertEqual([f.repo for f in report.findings], ["fermix-wheels", "fermix-os"])
        self.assertTrue(all(f.expected == SHA_A for f in report.findings))

    def test_cli_strict_exit_codes_and_deterministic_json_output(self) -> None:
        buf_clean = io.StringIO()
        with redirect_stdout(buf_clean):
            rc_clean = pin_drift.main(["--offline", "--strict", "--format", "json"])
        self.assertEqual(rc_clean, 0)
        clean_data = json.loads(buf_clean.getvalue())
        self.assertEqual(clean_data["status"], "clean")

        buf_drift = io.StringIO()
        with redirect_stdout(buf_drift):
            rc_drift = pin_drift.main(
                ["--offline", "--simulate-drift", "--strict", "--format", "json"]
            )
        self.assertEqual(rc_drift, 1)
        drift_data = json.loads(buf_drift.getvalue())
        self.assertEqual(drift_data["status"], "drift")
        self.assertEqual(drift_data["drift_count"], 2)

        # Non-strict mode reports drift with exit code 0
        buf_non_strict = io.StringIO()
        with redirect_stdout(buf_non_strict):
            rc_non_strict = pin_drift.main(["--offline", "--simulate-drift", "--format", "json"])
        self.assertEqual(rc_non_strict, 0)
        self.assertEqual(buf_drift.getvalue(), buf_non_strict.getvalue())

    def test_cli_supports_local_manifest_and_output_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            manifest_file = root / "manifest.json"
            out_file = root / "report.md"
            manifest_file.write_text(
                json.dumps(
                    {
                        "pins": {
                            "fermix_sha": SHA_STALE,
                            "fermix_formal_sha": SHA_STALE,
                            "org_github_workflow_sha": SHA_STALE,
                        }
                    }
                ),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = pin_drift.main(
                    [
                        "--offline",
                        "--manifest",
                        str(manifest_file),
                        "--output",
                        str(out_file),
                        "--strict",
                    ]
                )
            self.assertEqual(rc, 1)
            written = out_file.read_text(encoding="utf-8")
            self.assertIn("DRIFT", written)
            self.assertEqual(written.strip(), buf.getvalue().strip())


if __name__ == "__main__":
    unittest.main()
