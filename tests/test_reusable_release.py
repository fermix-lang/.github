"""Unit tests for org-wide reusable release workflow (.github/workflows/_reusable-release.yml)."""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "_reusable-release.yml"
SHA_PIN_RE = re.compile(r"^[^@]+@[0-9a-f]{40}$")


def _assert_no_duplicate_yaml_keys(path: Path) -> None:
    """Verify no duplicate YAML mapping keys using PyYAML if available, else stdlib checker."""
    text = path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore[import-untyped]
    except ModuleNotFoundError:
        yaml = None

    if yaml is not None:

        class UniqueKeyLoader(yaml.SafeLoader):  # type: ignore[misc]
            pass

        def _construct_mapping(
            loader: Any,
            node: Any,
            deep: bool = False,
        ) -> dict[Any, Any]:
            mapping: dict[Any, Any] = {}
            for key_node, value_node in node.value:
                key = loader.construct_object(key_node, deep=deep)
                if key in mapping:
                    raise AssertionError(f"Duplicate YAML key {key!r} in {path}")
                mapping[key] = loader.construct_object(value_node, deep=deep)
            return mapping

        UniqueKeyLoader.add_constructor(
            yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
            _construct_mapping,
        )
        yaml.load(text, Loader=UniqueKeyLoader)
        return

    key_re = re.compile(r"^([ ]*)([A-Za-z0-9_.-]+):(?:\s|$)")
    block_scalar_re = re.compile(r":\s*[|>][+-]?\s*(?:#.*)?$")
    list_item_re = re.compile(r"^([ ]*)-\s*(.*)$")

    scopes: list[tuple[int, set[str]]] = []
    block_indent: int | None = None

    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if block_indent is not None:
            if indent > block_indent:
                continue
            block_indent = None

        list_m = list_item_re.match(line)
        if list_m:
            item_indent = len(list_m.group(1))
            while scopes and scopes[-1][0] >= item_indent:
                scopes.pop()
            rest = list_m.group(2)
            key_m = key_re.match(" " * (item_indent + 2) + rest)
            if key_m:
                k_indent = item_indent + 2
                scopes.append((k_indent, {key_m.group(2)}))
                if block_scalar_re.search(line):
                    block_indent = k_indent
            continue

        key_m = key_re.match(line)
        if not key_m:
            continue
        k_indent = len(key_m.group(1))
        key_name = key_m.group(2)
        while scopes and scopes[-1][0] > k_indent:
            scopes.pop()
        if not scopes or scopes[-1][0] < k_indent:
            scopes.append((k_indent, set()))
        if key_name in scopes[-1][1]:
            raise AssertionError(f"Duplicate YAML key {key_name!r} at {path}:{lineno}")
        scopes[-1][1].add(key_name)
        if block_scalar_re.search(line):
            block_indent = k_indent


def _extract_block_scalars(text: str, key_name: str) -> list[str]:
    """Extract all YAML block scalar bodies (`key: |` or `key: >`) for a given key."""
    pattern = re.compile(rf"^([ ]*){re.escape(key_name)}:\s*[|>][+-]?\s*$")
    lines = text.splitlines()
    blocks: list[str] = []
    idx = 0
    while idx < len(lines):
        m = pattern.match(lines[idx])
        if not m:
            idx += 1
            continue
        base_indent = len(m.group(1))
        idx += 1
        buf: list[str] = []
        while idx < len(lines):
            ln = lines[idx]
            if not ln.strip():
                buf.append("")
                idx += 1
                continue
            cur_indent = len(ln) - len(ln.lstrip(" "))
            if cur_indent <= base_indent:
                break
            buf.append(ln[base_indent + 2 :] if ln.startswith(" " * (base_indent + 2)) else ln)
            idx += 1
        blocks.append("\n".join(buf))
    return blocks


class ReusableReleaseWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = WORKFLOW_PATH.read_text(encoding="utf-8")

    def test_valid_yaml_and_no_duplicate_keys(self) -> None:
        _assert_no_duplicate_yaml_keys(WORKFLOW_PATH)

    def test_workflow_call_inputs_and_defaults(self) -> None:
        self.assertIn("\n  workflow_call:\n", self.text)
        expected_inputs = (
            "tag:",
            "release_mode:",
            "prerelease:",
            "artifact_name:",
            "asset_glob:",
            "release_name:",
            "release_notes:",
            "generate_notes:",
            "attest:",
            "checksum_filename:",
            "dry_run:",
        )
        for inp in expected_inputs:
            self.assertIn(f"\n      {inp}\n", self.text, f"Missing input {inp}")

        self.assertIn('default: "semver"', self.text)
        self.assertIn('default: "SHA256SUMS"', self.text)
        self.assertIn("type: boolean\n        default: false", self.text)

    def test_least_privilege_permissions_and_non_canceling_concurrency(self) -> None:
        top_perm_match = re.search(r"(?ms)^permissions:\n((?:  [^\n]+\n)+)", self.text)
        self.assertIsNotNone(top_perm_match)
        assert top_perm_match is not None
        self.assertEqual(top_perm_match.group(1).strip(), "contents: read")

        for perm in ("contents: write", "id-token: write", "attestations: write"):
            self.assertIn(f"      {perm}", self.text)

        self.assertIn("timeout-minutes: 15", self.text)
        self.assertIn("concurrency:", self.text)
        self.assertIn("cancel-in-progress: false", self.text)
        self.assertIn(
            "group: release-${{ github.repository }}-${{ inputs.release_mode }}-",
            self.text,
        )

    def test_all_actions_sha_pinned_and_ci_redlines_respected(self) -> None:
        uses_matches = re.findall(r"^\s*-?\s*uses:\s*([^\s#]+)", self.text, flags=re.MULTILINE)
        self.assertGreaterEqual(len(uses_matches), 2)
        for target in uses_matches:
            self.assertRegex(target, SHA_PIN_RE, f"Action not pinned to full SHA: {target}")
            self.assertFalse(
                target.startswith("actions/checkout@"),
                "Reusable release workflow should not check out repository code",
            )

        self.assertNotIn("env.HOME", self.text)
        self.assertNotIn("merge_group", self.text)

        run_blocks = _extract_block_scalars(self.text, "run")
        self.assertEqual(len(run_blocks), 3)
        for idx, block in enumerate(run_blocks):
            self.assertNotIn(
                "${{",
                block,
                f"run block #{idx} must pass inputs via env, not ${{{{ ... }}}} interpolation",
            )

    def test_dry_run_and_release_guards_wired(self) -> None:
        self.assertIn(
            "if: ${{ inputs.attest && !inputs.dry_run && github.event_name != 'pull_request' }}",
            self.text,
        )
        self.assertIn("INPUT_DRY_RUN: ${{ inputs.dry_run }}", self.text)
        self.assertIn('if [ "${INPUT_DRY_RUN}" = "true" ]; then', self.text)
        self.assertIn("gh release upload -R", self.text)
        self.assertIn("gh release edit -R", self.text)
        self.assertIn("gh release create -R", self.text)
        self.assertIn("already exists and is immutable", self.text)
        self.assertIn("LC_ALL=C sort", self.text)
        self.assertIn("sha256sum -c", self.text)

    def test_metadata_validation_step_behavior(self) -> None:
        run_blocks = _extract_block_scalars(self.text, "run")
        script = run_blocks[0]

        def run_meta(**overrides: str) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
            with tempfile.TemporaryDirectory() as td:
                gh_out = Path(td) / "github_output.txt"
                env = {
                    **os.environ,
                    "GITHUB_OUTPUT": str(gh_out),
                    "INPUT_TAG": "",
                    "INPUT_RELEASE_MODE": "semver",
                    "INPUT_PRERELEASE": "false",
                    "INPUT_RELEASE_NAME": "",
                    "INPUT_CHECKSUM_FILENAME": "SHA256SUMS",
                    "GH_REF_NAME": "v1.2.3",
                    "GH_SHA": "abcdef1234567890abcdef1234567890abcdef12",
                    **overrides,
                }
                proc = subprocess.run(
                    ["bash", "-c", script],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                outputs: dict[str, str] = {}
                if gh_out.exists():
                    for line in gh_out.read_text(encoding="utf-8").splitlines():
                        k, v = line.split("=", 1)
                        outputs[k] = v
                return proc, outputs

        proc, out = run_meta()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(out["tag"], "v1.2.3")
        self.assertEqual(out["release_mode"], "semver")
        self.assertEqual(out["is_prerelease"], "false")
        self.assertEqual(out["short_sha"], "abcdef1")

        proc, out = run_meta(INPUT_RELEASE_MODE="nightly", INPUT_PRERELEASE="false")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(out["tag"], "nightly")
        self.assertEqual(out["is_prerelease"], "true")
        self.assertEqual(out["release_name"], "Nightly (abcdef1)")

        proc, _ = run_meta(INPUT_TAG="not-a-tag", INPUT_RELEASE_MODE="semver")
        self.assertNotEqual(proc.returncode, 0)

        for bad_name in ("sub/SHA256SUMS", ".", ".."):
            proc, _ = run_meta(INPUT_CHECKSUM_FILENAME=bad_name)
            self.assertNotEqual(proc.returncode, 0, f"Should reject {bad_name!r}")


if __name__ == "__main__":
    unittest.main()
