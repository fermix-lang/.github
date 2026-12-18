"""Unit tests for verify_governance.py Domino concurrency contract (Issue #46)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
