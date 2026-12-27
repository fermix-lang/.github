"""Unit tests for scripts/verify_live_refs.py."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import verify_live_refs as vlr  # noqa: E402

VALID_BILINGUAL_BODY = (
    "This pinned discussion tracks the official cross-repo roadmap and public milestones "
    "for Fermix compiler, proofs, wheels, and OS kernel.\n\n"
    "<details>\n<summary>简体中文</summary>\n\n"
    "本置顶讨论用于追踪 Fermix 编译器、形式化证明、轮子与内核的跨仓路线图。\n\n"
    "</details>\n"
)


class ExtractAndValidateRefsTests(unittest.TestCase):
    def test_extracts_unique_refs_and_skips_code_fences(self) -> None:
        md = """
See https://github.com/fermix-lang/fermix/discussions/33 and
https://github.com/fermix-lang/fermix/issues/32 and duplicate
https://github.com/fermix-lang/fermix/discussions/33.

```markdown
https://github.com/fermix-lang/fermix/issues/999
```
"""
        refs = vlr.extract_github_refs(md)
        self.assertEqual(
            [(r.repo, r.kind, r.number) for r in refs],
            [
                ("fermix", "discussions", 33),
                ("fermix", "issues", 32),
            ],
        )

    def test_validate_bilingual_discussion_body_positive_and_negative(self) -> None:
        ok_disc = vlr.LiveDiscussionSummary(
            number=33, title="Roadmap", closed=False, body=VALID_BILINGUAL_BODY, pinned=True
        )
        self.assertEqual(vlr.validate_bilingual_discussion_body(ok_disc), [])

        missing_details = vlr.LiveDiscussionSummary(
            number=33, title="Roadmap", closed=False, body="English only body." * 5, pinned=True
        )
        self.assertTrue(
            any(
                "missing collapsible" in e
                for e in vlr.validate_bilingual_discussion_body(missing_details)
            )
        )

        missing_en = vlr.LiveDiscussionSummary(
            number=33,
            title="Roadmap",
            closed=False,
            body="<details><summary>简体中文</summary>\n这里有足够多的中文内容说明。\n</details>",
            pinned=True,
        )
        self.assertTrue(
            any(
                "English lead prose" in e
                for e in vlr.validate_bilingual_discussion_body(missing_en)
            )
        )

        short_zh = vlr.LiveDiscussionSummary(
            number=33,
            title="Roadmap",
            closed=False,
            body=(
                "Long enough English lead prose describing this roadmap discussion.\n\n"
                "<details><summary>简体中文</summary>太短</details>"
            ),
            pinned=True,
        )
        self.assertTrue(
            any("at least 10 CJK" in e for e in vlr.validate_bilingual_discussion_body(short_zh))
        )


class EvaluateAndCliTests(unittest.TestCase):
    def test_evaluate_live_audit_reports_missing_closed_and_unformatted_pinned(self) -> None:
        docs = [
            vlr.AuditedDocument(
                ".github:profile/README.md",
                (
                    "https://github.com/fermix-lang/fermix/discussions/33\n"
                    "https://github.com/fermix-lang/fermix/issues/32\n"
                    "https://github.com/fermix-lang/fermix-os/issues/77\n"
                ),
            ),
        ]
        states = {
            "fermix/discussions/33": vlr.LiveRefState(exists=True, open=True, title="Roadmap"),
            "fermix/issues/32": vlr.LiveRefState(exists=True, open=False, title="Old issue"),
            # fermix-os/issues/77 intentionally absent
        }
        discussions = [
            vlr.LiveDiscussionSummary(
                number=33, title="Roadmap", closed=False, body=VALID_BILINGUAL_BODY, pinned=True
            ),
            vlr.LiveDiscussionSummary(
                number=200,
                title="Unformatted pinned",
                closed=False,
                body="English only without collapsible Chinese section.",
                pinned=True,
            ),
            vlr.LiveDiscussionSummary(
                number=201,
                title="Regular non-pinned",
                closed=False,
                body="English only is fine for unpinned discussions.",
                pinned=False,
            ),
        ]
        errors = vlr.evaluate_live_audit(docs, states, discussions)
        self.assertEqual(len(errors), 3)
        joined = "\n".join(errors)
        self.assertIn("fermix/issues/32", joined)
        self.assertIn("CLOSED", joined)
        self.assertIn("fermix-os/issues/77", joined)
        self.assertIn("does not exist", joined)
        self.assertIn("Discussion #200", joined)
        self.assertNotIn("Discussion #201", joined)

    def test_cli_offline_fixture_pass_and_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ok_fixture = Path(tmp) / "ok.json"
            ok_fixture.write_text(
                json.dumps(
                    {
                        "docs": [
                            {
                                "id": ".github:profile/README.md",
                                "content": "https://github.com/fermix-lang/fermix/discussions/33",
                            }
                        ],
                        "states": {
                            "fermix/discussions/33": {
                                "exists": True,
                                "open": True,
                                "title": "Roadmap",
                            }
                        },
                        "discussions": [
                            {
                                "number": 33,
                                "title": "Roadmap",
                                "closed": False,
                                "body": VALID_BILINGUAL_BODY,
                                "pinned": True,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            out_buf = io.StringIO()
            with redirect_stdout(out_buf):
                rc = vlr.main(["--offline-fixture", str(ok_fixture)])
            self.assertEqual(rc, 0)
            self.assertIn("PASSED", out_buf.getvalue())

            bad_fixture = Path(tmp) / "bad.json"
            bad_fixture.write_text(
                json.dumps(
                    {
                        "docs": [
                            {
                                "id": "fermix-os:README.md",
                                "content": "https://github.com/fermix-lang/fermix/issues/32",
                            }
                        ],
                        "states": {
                            "fermix/issues/32": {"exists": True, "open": False, "title": "Closed"}
                        },
                        "discussions": [],
                    }
                ),
                encoding="utf-8",
            )
            err_buf = io.StringIO()
            with redirect_stderr(err_buf):
                rc_bad = vlr.main(["--offline-fixture", str(bad_fixture)])
            self.assertEqual(rc_bad, 1)
            self.assertIn("CLOSED", err_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
