"""Unit tests for Trae Hook guard and verify_governance `.trae/hooks.json` validation."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import trae_hook_guard as guard  # noqa: E402
import verify_governance as gov  # noqa: E402

BJ = timezone(timedelta(hours=8))


class SessionStartTests(unittest.TestCase):
    def test_session_start_emits_spec_output_with_redlines_and_four_lanes(self) -> None:
        out = guard.handle_session_start()
        hso = out["hookSpecificOutput"]
        self.assertEqual(hso["hookEventName"], "SessionStart")
        ctx = hso["additionalContext"]
        self.assertIn("lane:agent-1", ctx)
        self.assertIn("human:architecture", ctx)
        self.assertIn("agent:ready", ctx)
        self.assertIn("TODO.md", ctx)
        self.assertIn("governance/doc-tavern/", ctx)


class PreToolUseTests(unittest.TestCase):
    def test_blocks_destructive_shell_commands(self) -> None:
        dangerous = (
            "rm -rf /",
            "rm -rf /*",
            "rm -fr ~",
            "rm -r -f $HOME",
            "rm --recursive --force /home/spark",
            "git push --force origin feat/test",
            "git push -f origin feat/test",
            "git push --force-with-lease origin feat/test",
            "git push origin main",
            "git push origin HEAD:main",
            "git push upstream master",
            "git push origin refs/heads/main",
            "git reset --hard HEAD~1",
            "echo ok && git -C /tmp/repo reset --hard",
        )
        for cmd in dangerous:
            with self.subTest(cmd=cmd):
                res = guard.handle_pre_tool_use(
                    {"tool_name": "Bash", "tool_input": {"command": cmd}},
                    repo_root=ROOT,
                )
                hso = res.get("hookSpecificOutput", {})
                self.assertEqual(hso.get("hookEventName"), "PreToolUse")
                self.assertEqual(hso.get("permissionDecision"), "deny")
                self.assertTrue(hso.get("permissionDecisionReason"))

    def test_allows_safe_shell_commands(self) -> None:
        safe = (
            "rm -rf /tmp/wave_org_github",
            "git status -s",
            "git push origin feat/org-doc-tavern-and-trae-hooks",
            "python3 -m unittest discover -s tests -v",
        )
        for cmd in safe:
            with self.subTest(cmd=cmd):
                res = guard.handle_pre_tool_use(
                    {"tool_name": "Bash", "tool_input": {"command": cmd}},
                    repo_root=ROOT,
                )
                self.assertEqual(res, {})

    def test_blocks_protected_file_paths_for_writes(self) -> None:
        protected = (
            "TODO.md",
            "./TODO.md",
            str(ROOT / "TODO.md"),
            ".trae/hooks.json",
            ".github/workflows/ci.yml",
            "scripts/verify_governance.py",
            "scripts/trae_hook_guard.py",
        )
        for path in protected:
            with self.subTest(path=path):
                res = guard.handle_pre_tool_use(
                    {"tool_name": "Write", "tool_input": {"file_path": path}},
                    repo_root=ROOT,
                )
                hso = res.get("hookSpecificOutput", {})
                self.assertEqual(hso.get("hookEventName"), "PreToolUse")
                self.assertEqual(hso.get("permissionDecision"), "deny")
                self.assertTrue(hso.get("permissionDecisionReason"))

    def test_allows_normal_paths_and_read_only_tools(self) -> None:
        self.assertEqual(
            guard.handle_pre_tool_use(
                {"tool_name": "Write", "tool_input": {"file_path": "docs/notes.md"}},
                repo_root=ROOT,
            ),
            {},
        )
        self.assertEqual(
            guard.handle_pre_tool_use(
                {"tool_name": "Read", "tool_input": {"file_path": "scripts/verify_governance.py"}},
                repo_root=ROOT,
            ),
            {},
        )


class StopHookScheduleAndGateTests(unittest.TestCase):
    def test_classify_beijing_windows(self) -> None:
        # Wednesday 2026-12-16
        self.assertEqual(
            guard.classify_beijing_window(datetime(2026, 12, 16, 9, 0, tzinfo=BJ)),
            "peak",
        )
        self.assertEqual(
            guard.classify_beijing_window(datetime(2026, 12, 16, 11, 59, tzinfo=BJ)),
            "peak",
        )
        self.assertEqual(
            guard.classify_beijing_window(datetime(2026, 12, 16, 14, 30, tzinfo=BJ)),
            "peak",
        )
        self.assertEqual(
            guard.classify_beijing_window(datetime(2026, 12, 16, 17, 59, tzinfo=BJ)),
            "peak",
        )
        self.assertEqual(
            guard.classify_beijing_window(datetime(2026, 12, 16, 8, 30, tzinfo=BJ)),
            "wrap_up",
        )
        self.assertEqual(
            guard.classify_beijing_window(datetime(2026, 12, 16, 13, 45, tzinfo=BJ)),
            "wrap_up",
        )
        self.assertEqual(
            guard.classify_beijing_window(datetime(2026, 12, 16, 8, 29, tzinfo=BJ)),
            "off_peak",
        )
        self.assertEqual(
            guard.classify_beijing_window(datetime(2026, 12, 16, 12, 30, tzinfo=BJ)),
            "off_peak",
        )
        self.assertEqual(
            guard.classify_beijing_window(datetime(2026, 12, 16, 18, 0, tzinfo=BJ)),
            "off_peak",
        )
        # Saturday 2026-12-19 at 10:00 Beijing time is off_peak
        self.assertEqual(
            guard.classify_beijing_window(datetime(2026, 12, 19, 10, 0, tzinfo=BJ)),
            "off_peak",
        )

    def test_peak_window_always_allows_and_omits_decision(self) -> None:
        res = guard.handle_stop(
            ROOT,
            now=datetime(2026, 12, 16, 10, 0, tzinfo=BJ),
            git_checker=lambda _r: ["dirty"],
            github_checker=lambda _r: ["pending"],
            local_gate_runner=lambda _r: ["failed"],
        )
        self.assertEqual(res, {})
        self.assertNotIn("decision", res)

    def test_wrap_up_blocks_only_when_git_dirty_or_unpushed(self) -> None:
        t_wrap = datetime(2026, 12, 16, 8, 45, tzinfo=BJ)
        clean = guard.handle_stop(
            ROOT,
            now=t_wrap,
            git_checker=lambda _r: [],
            github_checker=lambda _r: ["ignored in wrap_up"],
            local_gate_runner=lambda _r: ["ignored in wrap_up"],
            ci_checker=lambda _r, _p: [],
        )
        self.assertEqual(clean, {})

        dirty = guard.handle_stop(
            ROOT,
            now=t_wrap,
            git_checker=lambda _r: ["Git working tree has 1 uncommitted change(s)."],
            ci_checker=lambda _r, _p: [],
        )
        self.assertEqual(dirty.get("decision"), "block")
        self.assertIn("uncommitted change", dirty.get("reason", ""))

    def test_off_peak_blocks_on_pending_tasks_local_gate_or_dirty_git(self) -> None:
        t_off = datetime(2026, 12, 16, 22, 0, tzinfo=BJ)
        clean = guard.handle_stop(
            ROOT,
            now=t_off,
            git_checker=lambda _r: [],
            github_checker=lambda _r: [],
            local_gate_runner=lambda _r: [],
            ci_checker=lambda _r, _p: [],
        )
        self.assertEqual(clean, {})

        blocked = guard.handle_stop(
            ROOT,
            now=t_off,
            git_checker=lambda _r: ["Current branch has 1 unpushed commit(s)."],
            github_checker=lambda _r: ["Open PR #12 has 2 unchecked `- [ ]` task(s)."],
            local_gate_runner=lambda _r: ["Local gate `verify_docs` failed: broken link"],
            ci_checker=lambda _r, _p: [],
        )
        self.assertEqual(blocked.get("decision"), "block")
        reason = blocked.get("reason", "")
        self.assertIn("PR #12", reason)
        self.assertIn("verify_docs", reason)
        self.assertIn("unpushed commit", reason)


    def test_ci_watchman_blocks_failing_and_pending_checks_and_allows_green(self) -> None:
        head_sha = "a" * 40
        with (
            mock.patch.object(guard, "_get_local_head_sha", return_value=head_sha),
            mock.patch.object(
                guard,
                "_fetch_pr_ci_via_gh",
                return_value={
                    "number": 42,
                    "state": "OPEN",
                    "headRefOid": head_sha,
                    "statusCheckRollup": [
                        {"name": "Verify Wheels", "status": "COMPLETED", "conclusion": "FAILURE"},
                        {"name": "Lint", "status": "COMPLETED", "conclusion": "SUCCESS"},
                    ],
                },
            ),
        ):
            blockers = guard.check_pr_ci_status(ROOT, block_on_pending=True, poll_budget_seconds=0)
            self.assertEqual(len(blockers), 1)
            self.assertIn("PR #42", blockers[0])
            self.assertIn("Verify Wheels", blockers[0])

        with (
            mock.patch.object(guard, "_get_local_head_sha", return_value=head_sha),
            mock.patch.object(
                guard,
                "_fetch_pr_ci_via_gh",
                return_value={
                    "number": 42,
                    "state": "OPEN",
                    "headRefOid": head_sha,
                    "statusCheckRollup": [
                        {"name": "QEMU Boot", "status": "IN_PROGRESS", "conclusion": ""},
                    ],
                },
            ),
        ):
            self.assertEqual(
                len(guard.check_pr_ci_status(ROOT, block_on_pending=True, poll_budget_seconds=0)),
                1,
            )
            self.assertEqual(
                guard.check_pr_ci_status(ROOT, block_on_pending=False, poll_budget_seconds=0),
                [],
            )

        with (
            mock.patch.object(guard, "_get_local_head_sha", return_value=head_sha),
            mock.patch.object(
                guard,
                "_fetch_pr_ci_via_gh",
                return_value={
                    "number": 42,
                    "state": "OPEN",
                    "headRefOid": head_sha,
                    "statusCheckRollup": [
                        {"name": "Lint", "status": "COMPLETED", "conclusion": "SUCCESS"},
                        {"name": "Optional", "status": "COMPLETED", "conclusion": "SKIPPED"},
                    ],
                },
            ),
        ):
            self.assertEqual(
                guard.check_pr_ci_status(ROOT, block_on_pending=True, poll_budget_seconds=0),
                [],
            )

    def test_ci_watchman_detects_head_mismatch_and_handles_skip_and_fail_open(self) -> None:
        with (
            mock.patch.object(guard, "_get_local_head_sha", return_value="a" * 40),
            mock.patch.object(
                guard,
                "_fetch_pr_ci_via_gh",
                return_value={
                    "number": 7,
                    "state": "OPEN",
                    "headRefOid": "b" * 40,
                    "statusCheckRollup": [],
                },
            ),
        ):
            blockers = guard.check_pr_ci_status(ROOT, block_on_pending=True, poll_budget_seconds=0)
            self.assertEqual(len(blockers), 1)
            self.assertIn("does not match local HEAD", blockers[0])

        with (
            mock.patch.object(guard, "_get_local_head_sha", return_value="a" * 40),
            mock.patch.object(guard, "_fetch_pr_ci_via_gh", return_value=None),
            mock.patch.object(guard, "_fetch_commit_ci_via_public_rest", return_value=None),
        ):
            self.assertEqual(
                guard.check_pr_ci_status(ROOT, block_on_pending=True, poll_budget_seconds=0),
                [],
            )

        with mock.patch.dict(os.environ, {"TRAE_HOOK_SKIP_CI": "1"}):
            self.assertEqual(guard.check_pr_ci_status(ROOT, poll_budget_seconds=0), [])

    def test_local_gate_respects_skip_env(self) -> None:
        with mock.patch.dict(os.environ, {"TRAE_HOOK_SKIP_LOCAL_GATE": "1"}):
            self.assertEqual(guard.run_local_gate(ROOT), [])

    def test_cli_invocation_outputs_valid_json(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts" / "trae_hook_guard.py"),
                "--event",
                "SessionStart",
            ],
            input="{}",
            capture_output=True,
            text=True,
            check=True,
        )
        parsed = json.loads(proc.stdout)
        self.assertEqual(parsed["hookSpecificOutput"]["hookEventName"], "SessionStart")

        proc_deny = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "trae_hook_guard.py"), "--event", "PreToolUse"],
            input=json.dumps({"tool_name": "Bash", "tool_input": {"command": "git push -f"}}),
            capture_output=True,
            text=True,
            check=True,
        )
        parsed_deny = json.loads(proc_deny.stdout)
        self.assertEqual(parsed_deny["hookSpecificOutput"]["permissionDecision"], "deny")


class VerifyGovernanceTraeHooksTests(unittest.TestCase):
    def _write_hooks(self, root: Path, payload: object) -> None:
        trae_dir = root / ".trae"
        trae_dir.mkdir(parents=True, exist_ok=True)
        (trae_dir / "hooks.json").write_text(json.dumps(payload), encoding="utf-8")

    def test_valid_hooks_config_passes(self) -> None:
        valid_config = {
            "version": 1,
            "hooks": {
                "SessionStart": [
                    {
                        "hooks": [
                            {
                                "type": "command",
                                "command": (
                                    "python3 scripts/trae_hook_guard.py --event SessionStart"
                                ),
                                "timeout": 30,
                            }
                        ]
                    }
                ],
                "PreToolUse": [
                    {
                        "matcher": ".*",
                        "hooks": [
                            {
                                "type": "command",
                                "command": "python3 scripts/trae_hook_guard.py --event PreToolUse",
                                "timeout": 30,
                            }
                        ]
                    }
                ],
                "Stop": [
                    {
                        "loop_limit": 20,
                        "hooks": [
                            {
                                "type": "command",
                                "command": "python3 scripts/trae_hook_guard.py --event Stop",
                                "timeout": 120,
                            }
                        ]
                    }
                ],
            },
        }
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._write_hooks(root, valid_config)
            self.assertEqual(gov.validate_trae_hooks(root), [])

    def test_missing_hooks_file_returns_no_errors(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(gov.validate_trae_hooks(Path(td)), [])

    def test_invalid_hooks_configs_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._write_hooks(
                root,
                {
                    "version": 2,
                    "hooks": {
                        "UnknownEvent": [{"hooks": [{"command": "echo hi"}]}],
                        "Stop": [
                            {
                                "loop_limit": 0,
                                "hooks": [{"command": "   ", "timeout": -5}],
                            }
                        ],
                    },
                },
            )
            errors = gov.validate_trae_hooks(root)
            self.assertTrue(any("version" in e for e in errors), errors)
            self.assertTrue(any("invalid hook event" in e for e in errors), errors)
            self.assertTrue(any("loop_limit" in e for e in errors), errors)
            self.assertTrue(any("command" in e for e in errors), errors)
            self.assertTrue(any("timeout" in e for e in errors), errors)

    def test_workspace_trae_hooks_passes_if_present(self) -> None:
        self.assertEqual(gov.validate_trae_hooks(ROOT), [])


if __name__ == "__main__":
    unittest.main()
