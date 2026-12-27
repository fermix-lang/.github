"""Offline fixture unit tests for scripts/arch_drift_audit.py."""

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

import arch_drift_audit as ada  # noqa: E402

NOW = "2026-12-27T00:00:00Z"


class ArchDriftAuditTests(unittest.TestCase):
    def test_empty_window_reports_empty_status(self) -> None:
        report = ada.audit_architecture_drift(pull_requests=[], issues=[], now=NOW)
        self.assertEqual(report.human_review.total_merged_prs, 0)
        self.assertEqual(report.human_review.status, "empty")
        md = ada.render_arch_drift_markdown(report)
        self.assertIn("NO_DATA", md)
        self.assertIn("None detected", md)

    def test_healthy_watch_and_alert_bands(self) -> None:
        # 1 / 60 = 1.67% -> healthy (<2%)
        prs_healthy = [
            {
                "number": i,
                "title": f"feat: item {i}",
                "mergedAt": "2026-12-20T00:00:00Z",
                "labels": ["review:deep"] if i == 1 else ["review:fast"],
                "additions": 100,
                "deletions": 20,
                "filesChanged": [f"src/m{i}.py"],
            }
            for i in range(1, 61)
        ]
        r_healthy = ada.audit_architecture_drift(pull_requests=prs_healthy, issues=[], now=NOW)
        self.assertEqual(r_healthy.human_review.status, "healthy")

        # 1 / 25 = 4.00% -> watch (2%-5%)
        r_watch = ada.audit_architecture_drift(pull_requests=prs_healthy[:25], issues=[], now=NOW)
        self.assertEqual(r_watch.human_review.status, "watch")

        # 1 / 10 = 10.00% -> alert (>5%)
        r_alert = ada.audit_architecture_drift(pull_requests=prs_healthy[:10], issues=[], now=NOW)
        self.assertEqual(r_alert.human_review.status, "alert")

    def test_false_positive_hotspots_oversized_and_stale_locks(self) -> None:
        prs = [
            # Outside 14-day window (ignored)
            {
                "number": 1,
                "title": "old pr",
                "mergedAt": "2026-11-01T00:00:00Z",
                "labels": ["impact:tcb"],
                "additions": 900,
                "deletions": 100,
                "filesChanged": ["src/core.py"],
            },
            # Docs-only & small churn -> false-positive candidate
            {
                "repo": "fermix",
                "number": 10,
                "title": "docs: fix typo",
                "mergedAt": "2026-12-22T00:00:00Z",
                "labels": [{"name": "review:deep"}],
                "additions": 5,
                "deletions": 2,
                "filesChanged": ["docs/abi.md", "tests/test_doc.py"],
                "url": "https://github.com/fermix-lang/fermix/pull/10",
            },
            # Oversized churn touching core file
            {
                "repo": "fermix",
                "number": 11,
                "title": "refactor: big core change",
                "mergedAt": "2026-12-23T00:00:00Z",
                "labels": ["human:architecture"],
                "additions": 420,
                "deletions": 130,
                "filesChanged": ["src/core.py", "src/other.py"],
            },
            # Touches core file #2
            {
                "repo": "fermix",
                "number": 12,
                "title": "fix: core edge",
                "mergedAt": "2026-12-24T00:00:00Z",
                "labels": [],
                "additions": 20,
                "deletions": 10,
                "filesChanged": ["src/core.py"],
            },
            # Touches core file #3 -> triggers hotspot (>= 3)
            {
                "repo": "fermix",
                "number": 13,
                "title": "perf: core fast path",
                "mergedAt": "2026-12-25T00:00:00Z",
                "labels": [],
                "additions": 30,
                "deletions": 5,
                "filesChanged": ["src/core.py"],
            },
        ]
        issues = [
            # Stale (>7 days)
            {
                "repo": "fermix",
                "number": 99,
                "title": "stuck lock",
                "state": "open",
                "labels": ["status:in-progress"],
                "updatedAt": "2026-12-15T00:00:00Z",
                "url": "https://github.com/fermix-lang/fermix/issues/99",
            },
            # Fresh (<=7 days)
            {
                "repo": "fermix",
                "number": 100,
                "title": "active lock",
                "state": "open",
                "labels": ["human:architecture"],
                "updatedAt": "2026-12-24T00:00:00Z",
            },
            # Closed (ignored)
            {
                "repo": "fermix",
                "number": 101,
                "title": "closed lock",
                "state": "closed",
                "labels": ["status:in-progress"],
                "updatedAt": "2026-12-01T00:00:00Z",
            },
        ]

        report = ada.audit_architecture_drift(pull_requests=prs, issues=issues, now=NOW)
        self.assertEqual(report.human_review.total_merged_prs, 4)
        self.assertEqual(report.human_review.human_gated_prs, 2)
        self.assertEqual(report.human_review.status, "alert")

        self.assertEqual(len(report.false_positive_candidates), 1)
        cand = report.false_positive_candidates[0]
        self.assertEqual(cand.number, 10)
        self.assertIn("docs/test-only diff", cand.reason)
        self.assertIn("small churn", cand.reason)

        self.assertEqual(len(report.drift_signals.core_file_hotspots), 1)
        self.assertEqual(report.drift_signals.core_file_hotspots[0].path, "fermix:src/core.py")
        self.assertEqual(report.drift_signals.core_file_hotspots[0].touch_count, 3)

        self.assertEqual(len(report.drift_signals.oversized_prs), 1)
        self.assertEqual(report.drift_signals.oversized_prs[0].number, 11)
        self.assertEqual(report.drift_signals.oversized_prs[0].total_churn, 550)

        self.assertEqual(len(report.drift_signals.stale_locks), 1)
        self.assertEqual(report.drift_signals.stale_locks[0].number, 99)
        self.assertEqual(report.drift_signals.stale_locks[0].age_days, 12)

    def test_cli_json_and_markdown_modes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fixture = Path(tmp) / "metrics.json"
            fixture.write_text(
                json.dumps(
                    {
                        "pullRequests": [
                            {
                                "number": 7,
                                "title": "fix: guard",
                                "mergedAt": "2026-12-26T00:00:00Z",
                                "labels": ["impact:tcb"],
                                "additions": 10,
                                "deletions": 2,
                                "filesChanged": ["docs/a.md"],
                            }
                        ],
                        "issues": [],
                    }
                ),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = ada.main(["--input", str(fixture), "--format", "json", "--now", NOW])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["human_review"]["human_gated_prs"], 1)

            md_buf = io.StringIO()
            with redirect_stdout(md_buf):
                rc_md = ada.main(["--input", str(fixture), "--format", "markdown", "--now", NOW])
            self.assertEqual(rc_md, 0)
            self.assertIn("Biweekly Architecture Drift", md_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
