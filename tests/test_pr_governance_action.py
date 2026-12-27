"""Contract tests for .github/actions/pr-governance/action.yml."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ACTION_PATH = ROOT / ".github" / "actions" / "pr-governance" / "action.yml"


def _extract_block_scalars(text: str, key_name: str) -> list[str]:
    pattern = re.compile(rf"^([ ]*){re.escape(key_name)}:\s*[|>][+-]?\s*$")
    lines = text.splitlines()
    blocks: list[str] = []
    idx = 0
    while idx < len(lines):
        match = pattern.match(lines[idx])
        if match is None:
            idx += 1
            continue
        base_indent = len(match.group(1))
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
            buf.append(ln)
            idx += 1
        blocks.append("\n".join(buf))
    return blocks


class PrGovernanceActionContractTests(unittest.TestCase):
    def test_composite_action_structure_and_supply_chain_hygiene(self) -> None:
        self.assertTrue(ACTION_PATH.is_file(), "Missing .github/actions/pr-governance/action.yml")
        text = ACTION_PATH.read_text(encoding="utf-8")

        self.assertIn("using: composite", text)
        self.assertNotIn("pull_request_target", text)

        for required_input in (
            "control-plane-ref:",
            "run-actionlint:",
            "check-workflows:",
            "validate-check-directives:",
            "check-yaml:",
            "check-repo-hygiene:",
            "pr-title:",
            "pr-body:",
            "pr-author:",
            "pr-labels:",
            "github-token:",
        ):
            self.assertIn(required_input, text)

        for required_output in ("workflows-changed:", "hooks-changed:"):
            self.assertIn(required_output, text)

        # All external uses must be 40-char SHA pinned and checkouts must disable creds.
        uses_matches = re.findall(r"^\s*-?\s*uses:\s*([^\s#]+)", text, flags=re.MULTILINE)
        self.assertGreaterEqual(len(uses_matches), 1)
        sha_re = re.compile(r"^[^@]+@[0-9a-f]{40}$")
        for target in uses_matches:
            self.assertRegex(target, sha_re)
        self.assertIn("persist-credentials: false", text)

        # Digest-pinned actionlint image
        self.assertIn("rhysd/actionlint:1.7.7@sha256:", text)

        # No ${{ ... }} interpolation inside run: shell blocks.
        run_blocks = _extract_block_scalars(text, "run")
        self.assertGreaterEqual(len(run_blocks), 5)
        for block in run_blocks:
            self.assertNotIn(
                "${{",
                block,
                "Composite action run blocks must pass inputs via env, not ${{ ... }}",
            )


if __name__ == "__main__":
    unittest.main()
