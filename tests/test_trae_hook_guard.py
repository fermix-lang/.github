"""Unit tests for Trae Hook guard and verify_governance `.trae/hooks.json` validation."""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import trae_hook_guard as guard  # noqa: E402
import verify_governance as gov  # noqa: E402

BJ = timezone(timedelta(hours=8))


class SessionStartTests(unittest.TestCase):
    def test_session_start_emits_spec_output_with_redlines_and_claim_lock(self) -> None:
        out = guard.handle_session_start()
        hso = out["hookSpecificOutput"]
        self.assertEqual(hso["hookEventName"], "SessionStart")
        ctx = hso["additionalContext"]
        self.assertIn("status:in-progress", ctx)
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
            "gh pr merge 42 --squash",
            "GH_TOKEN=abc gh -R fermix-lang/fermix pr merge 10",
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
            "gh pr view 42 --json state",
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
            "todo.md",
            "./TODO.md",
            str(ROOT / "TODO.md"),
            ".trae/hooks.json",
            ".github/workflows/ci.yml",
            "scripts/verify_governance.py",
            "scripts/trae_hook_guard.py",
            "scripts/trae_hook_policy.json",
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


class DeclarativePolicyTests(unittest.TestCase):
    def test_repo_policy_file_loads_and_matches_defaults(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(guard.POLICY_ENV_VAR, None)
            policy = guard.load_policy(repo_root=ROOT)

        self.assertEqual(policy, guard.DEFAULT_POLICY)
        self.assertEqual(policy.repo, "fermix-lang/.github")
        self.assertIn("scripts/trae_hook_policy.json", policy.protected_exact_paths)
        self.assertEqual(policy.in_progress_label, "status:in-progress")
        with self.assertRaises(dataclasses.FrozenInstanceError):
            policy.repo = "other/repo"  # type: ignore[misc]

    def test_default_fallback_when_policy_file_absent(self) -> None:
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(guard.POLICY_ENV_VAR, None)
            policy = guard.load_policy(repo_root=Path(td))
            self.assertEqual(policy, guard.DEFAULT_POLICY)

    def test_custom_policy_overrides_globs_exemptions_branches_gates_and_label(self) -> None:
        custom = {
            "version": 1,
            "repo": "fermix-lang/fermix",
            "session_start_context": "Custom fermix-lang/fermix context.",
            "protected_exact_paths": ["Cargo.lock"],
            "protected_dir_prefixes": [".github/workflows/"],
            "protected_globs": ["crates/**/frozen/*.rs", "docs/*.lock"],
            "protected_exemptions": [
                ".github/workflows/sandbox-preview.yml",
                "crates/demo/frozen/ok_*.rs",
            ],
            "protected_branches": ["main", "release/v1"],
            "local_gate_commands": [
                {
                    "label": "echo pass",
                    "command": ["{python}", "-c", "import sys; sys.exit(0)"],
                    "timeout": 15,
                }
            ],
            "in_progress_label": "workflow:active",
        }
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            policy_file = root / "custom_policy.json"
            policy_file.write_text(json.dumps(custom), encoding="utf-8")

            policy = guard.load_policy(repo_root=root, policy_path=policy_file)
            self.assertEqual(policy.repo, "fermix-lang/fermix")
            self.assertEqual(
                guard.handle_session_start(policy=policy)["hookSpecificOutput"][
                    "additionalContext"
                ],
                "Custom fermix-lang/fermix context.",
            )

            # Exact, prefix, and glob protections
            self.assertIsNotNone(guard.check_file_path("Cargo.lock", root, policy=policy))
            self.assertIsNotNone(
                guard.check_file_path(".github/workflows/ci.yml", root, policy=policy)
            )
            self.assertIsNotNone(
                guard.check_file_path("crates/core/frozen/abi.rs", root, policy=policy)
            )
            self.assertIsNotNone(guard.check_file_path("docs/pins.lock", root, policy=policy))
            # Single-star glob does not cross directories
            self.assertIsNone(guard.check_file_path("docs/sub/pins.lock", root, policy=policy))
            # Exemptions override exact/prefix/glob rules
            self.assertIsNone(
                guard.check_file_path(".github/workflows/sandbox-preview.yml", root, policy=policy)
            )
            self.assertIsNone(
                guard.check_file_path("crates/demo/frozen/ok_stub.rs", root, policy=policy)
            )

            # Protected branches
            self.assertIsNotNone(
                guard.check_shell_command("git push origin release/v1", policy=policy)
            )
            self.assertIsNone(guard.check_shell_command("git push origin master", policy=policy))

            # Local gate command runs using {python}
            with mock.patch.dict(os.environ, {"TRAE_HOOK_SKIP_LOCAL_GATE": "0"}):
                self.assertEqual(guard.run_local_gate(root, policy=policy), [])

            # Custom in_progress_label is passed to gh fetcher
            with mock.patch.object(guard, "_fetch_pending_via_gh", return_value=[]) as mock_gh:
                guard.check_github_pending_tasks(root, policy=policy)
                mock_gh.assert_called_once_with(root, "workflow:active")

    def test_custom_local_gate_failure_reports_label(self) -> None:
        policy = guard.HookPolicy(
            local_gate_commands=(
                guard.LocalGateCommand(
                    label="custom check",
                    command=("{python}", "-c", "import sys; print('boom'); sys.exit(1)"),
                    timeout=15,
                ),
            )
        )
        with mock.patch.dict(os.environ, {"TRAE_HOOK_SKIP_LOCAL_GATE": "0"}):
            blockers = guard.run_local_gate(ROOT, policy=policy)
        self.assertEqual(len(blockers), 1)
        self.assertIn("custom check", blockers[0])
        self.assertIn("boom", blockers[0])

    def test_env_var_override_loads_policy(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            policy_file = Path(td) / "env_policy.json"
            policy_file.write_text(
                json.dumps({"version": 1, "session_start_context": "Loaded via env var."}),
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {guard.POLICY_ENV_VAR: str(policy_file)}):
                policy = guard.load_policy(repo_root=ROOT)
                self.assertEqual(policy.session_start_context, "Loaded via env var.")

    def test_missing_explicit_policy_file_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "does_not_exist.json"
            with self.assertRaises(guard.PolicyValidationError):
                guard.load_policy(repo_root=Path(td), policy_path=missing)
            with (
                mock.patch.dict(os.environ, {guard.POLICY_ENV_VAR: str(missing)}),
                self.assertRaises(guard.PolicyValidationError),
            ):
                guard.load_policy(repo_root=Path(td))

    def test_invalid_json_in_default_or_explicit_policy_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            default_policy = root / "scripts" / "trae_hook_policy.json"
            default_policy.parent.mkdir(parents=True, exist_ok=True)
            default_policy.write_text("{not valid json", encoding="utf-8")
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop(guard.POLICY_ENV_VAR, None)
                with self.assertRaises(guard.PolicyValidationError):
                    guard.load_policy(repo_root=root)

    def test_invalid_schema_variants_raise_policy_validation_error(self) -> None:
        bad_payloads: list[object] = [
            ["not-an-object"],
            {"unknown_key": 123},
            {"version": 2},
            {"version": True},
            {"repo": "   "},
            {"protected_exact_paths": "TODO.md"},
            {"protected_branches": [""]},
            {"protected_dir_prefixes": ["/"]},
            {"local_gate_commands": "not-a-list"},
            {"local_gate_commands": [{"label": "x", "command": []}]},
            {"local_gate_commands": [{"label": "x", "command": ["echo"], "timeout": 0}]},
            {"local_gate_commands": [{"label": "x", "command": ["echo"], "timeout": True}]},
            {"local_gate_commands": [{"label": "x", "command": ["echo"], "extra": 1}]},
            {"in_progress_label": ""},
        ]
        for payload in bad_payloads:
            with self.subTest(payload=payload), self.assertRaises(guard.PolicyValidationError):
                guard.parse_policy_dict(payload)

    def test_cli_policy_flag_and_fail_closed_on_invalid_policy(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            custom_path = Path(td) / "policy.json"
            custom_path.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "session_start_context": "CLI custom context",
                        "protected_globs": ["secrets/*.key"],
                    }
                ),
                encoding="utf-8",
            )
            proc_start = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "scripts" / "trae_hook_guard.py"),
                    "--event",
                    "SessionStart",
                    "--policy",
                    str(custom_path),
                ],
                input="{}",
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(
                json.loads(proc_start.stdout)["hookSpecificOutput"]["additionalContext"],
                "CLI custom context",
            )

            proc_glob = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "scripts" / "trae_hook_guard.py"),
                    "--event",
                    "PreToolUse",
                    "--policy",
                    str(custom_path),
                ],
                input=json.dumps(
                    {"tool_name": "Write", "tool_input": {"file_path": "secrets/a.key"}}
                ),
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(
                json.loads(proc_glob.stdout)["hookSpecificOutput"]["permissionDecision"],
                "deny",
            )

            # Fail-closed on invalid JSON for PreToolUse and Stop
            bad_path = Path(td) / "bad.json"
            bad_path.write_text("{broken", encoding="utf-8")

            proc_bad_pre = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "scripts" / "trae_hook_guard.py"),
                    "--event",
                    "PreToolUse",
                    "--policy",
                    str(bad_path),
                ],
                input=json.dumps({"tool_name": "Write", "tool_input": {"file_path": "docs/ok.md"}}),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_bad_pre.returncode, 2)
            self.assertEqual(
                json.loads(proc_bad_pre.stdout)["hookSpecificOutput"]["permissionDecision"],
                "deny",
            )

            proc_bad_stop = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "scripts" / "trae_hook_guard.py"),
                    "--event",
                    "Stop",
                    "--policy",
                    str(bad_path),
                ],
                input="{}",
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_bad_stop.returncode, 2)
            self.assertEqual(json.loads(proc_bad_stop.stdout)["decision"], "block")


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


class NightRelayAndSlotDecouplingTests(unittest.TestCase):
    def _base_env(self, state_file: Path, **overrides: str) -> dict[str, str]:
        env = {
            guard.NIGHT_RELAY_ENV_VAR: "1",
            guard.HOOK_STATE_FILE_ENV_VAR: str(state_file),
            guard.HOOK_MAX_CHAIN_ENV_VAR: "3",
            guard.HOOK_WAIT_TIMEOUT_ENV_VAR: "60",
            guard.HOOK_POLL_INTERVAL_ENV_VAR: "10",
        }
        env.update(overrides)
        return env

    def _healthy_pr(self, number: int = 100, **overrides: object) -> dict[str, object]:
        data: dict[str, object] = {
            "number": number,
            "state": "OPEN",
            "isDraft": False,
            "isCrossRepository": False,
            "mergeStateStatus": "CLEAN",
            "autoMergeRequest": {"enabledAt": "2026-12-19T00:00:00Z"},
            "labels": [],
            "headRefOid": "1" * 40,
            "headRefName": f"feat/pr-{number}",
            "title": f"feat: PR #{number}",
            "body": f"Closes #{number + 100}",
            "author": {"login": "octocat"},
            "commits": [],
            "files": [{"path": "docs/notes.md"}],
            "statusCheckRollup": [
                {"name": "ci", "status": "COMPLETED", "conclusion": "SUCCESS"}
            ],
        }
        data.update(overrides)
        return data

    def test_disabled_by_default_preserves_existing_stop_behavior(self) -> None:
        t_off = datetime(2026, 12, 16, 22, 0, tzinfo=BJ)
        relay_mock = mock.Mock(return_value={"decision": "block", "reason": "should not run"})
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(guard.NIGHT_RELAY_ENV_VAR, None)
            res = guard.handle_stop(
                ROOT,
                now=t_off,
                git_checker=lambda _r: [],
                github_checker=lambda _r: [],
                local_gate_runner=lambda _r: [],
                ci_checker=lambda _r, _p: [],
                relay_handler=relay_mock,
            )
        self.assertEqual(res, {})
        relay_mock.assert_not_called()

        with mock.patch.dict(os.environ, {guard.NIGHT_RELAY_ENV_VAR: "0"}):
            self.assertEqual(guard.handle_night_relay(ROOT), {})

    def test_human_review_slot_decoupling_dispatches_independent_sibling(self) -> None:
        current_pr = self._healthy_pr(
            number=101,
            labels=[{"name": "review:deep"}],
            body="Closes #201",
        )
        ready_issues = [
            {"number": 201, "title": "Already claimed", "body": "", "labels": []},
            {
                "number": 202,
                "title": "Depends on awaiting-human PR",
                "body": "Depends on #101",
                "labels": [],
            },
            {
                "number": 203,
                "title": "Blocked by linked issue",
                "body": "Blocked by #201",
                "labels": [],
            },
            {
                "number": 204,
                "title": "Independent sibling task",
                "body": "Ready to implement independently.",
                "labels": [],
            },
        ]
        with tempfile.TemporaryDirectory() as td:
            state_file = Path(td) / "state.json"
            with mock.patch.dict(os.environ, self._base_env(state_file)):
                res = guard.handle_night_relay(
                    ROOT,
                    current_pr_fetcher=lambda _r: current_pr,
                    open_prs_fetcher=lambda _r: [current_pr],
                    ready_issues_fetcher=lambda _r: ready_issues,
                    git_clean_checker=lambda _r: True,
                    git_head_getter=lambda _r: "1" * 40,
                )
            self.assertEqual(res.get("decision"), "block")
            relay = res.get("relay", {})
            self.assertEqual(relay.get("slot_action"), "release-slot-awaiting-human")
            self.assertEqual(relay.get("awaiting_human_pr"), 101)
            self.assertEqual(relay.get("gate_labels"), ["review:deep"])
            self.assertEqual(relay.get("next_issue"), 204)
            self.assertIn("origin/main", res.get("reason", ""))
            self.assertIn("#204", res.get("reason", ""))

    def test_trusted_seed_refresh_does_not_trigger_human_slot_release(self) -> None:
        seed_pr = self._healthy_pr(
            number=105,
            isDraft=False,
            isCrossRepository=False,
            headRefName="chore/seed-refresh",
            title="chore(seed): refresh bootstrap/seed/fermix1.c",
            author={"login": "github-actions[bot]"},
            commits=[{"authors": [{"login": "github-actions[bot]"}]}],
            files=[{"path": "bootstrap/seed/fermix1.c"}],
            labels=[{"name": "seed-break-glass"}, {"name": "review:deep"}],
        )
        self.assertTrue(guard._is_trusted_seed_refresh_pr(seed_pr))
        self.assertEqual(guard._evaluate_slot_release(seed_pr, "1" * 40), [])

    def test_human_review_with_failing_ci_does_not_release_slot(self) -> None:
        failing_pr = self._healthy_pr(
            number=106,
            labels=[{"name": "review:deep"}],
            statusCheckRollup=[
                {"name": "tests", "status": "COMPLETED", "conclusion": "FAILURE"}
            ],
        )
        self.assertEqual(guard._evaluate_slot_release(failing_pr, "1" * 40), [])

    def test_auto_merge_upstream_pr_polls_verifies_and_dispatches(self) -> None:
        merge_sha = "c" * 40
        open_upstream = self._healthy_pr(number=50, autoMergeRequest={"enabledAt": "t0"})
        merged_upstream = self._healthy_pr(
            number=50,
            state="MERGED",
            mergeCommit={"oid": merge_sha},
        )
        poll_responses = iter([open_upstream, merged_upstream])
        slept: list[float] = []
        clock = iter([0.0, 0.0, 10.0])
        verified: list[str] = []

        def fake_verify(_r: Path, sha: str) -> bool:
            verified.append(sha)
            return True

        ready_issues = [
            {"number": 300, "title": "Follow-up task", "body": "Depends on #50"},
        ]
        with tempfile.TemporaryDirectory() as td:
            state_file = Path(td) / "state.json"
            with mock.patch.dict(os.environ, self._base_env(state_file)):
                res = guard.handle_night_relay(
                    ROOT,
                    current_pr_fetcher=lambda _r: None,
                    pr_by_number_fetcher=lambda _r, _n: next(poll_responses),
                    open_prs_fetcher=lambda _r: [open_upstream],
                    ready_issues_fetcher=lambda _r: ready_issues,
                    git_clean_checker=lambda _r: True,
                    git_head_getter=lambda _r: "a" * 40,
                    git_fetch_verifier=fake_verify,
                    sleep_fn=slept.append,
                    monotonic_fn=lambda: next(clock),
                )
        self.assertEqual(slept, [10.0])
        self.assertEqual(verified, [merge_sha])
        self.assertEqual(res.get("decision"), "block")
        self.assertEqual(res.get("relay", {}).get("slot_action"), "after-auto-merge")
        self.assertEqual(res.get("relay", {}).get("next_issue"), 300)

    def test_upstream_pr_disqualifiers_exit_cleanly(self) -> None:
        cases = {
            "failing_ci": self._healthy_pr(
                number=60,
                statusCheckRollup=[
                    {"name": "build", "status": "COMPLETED", "conclusion": "FAILURE"}
                ],
            ),
            "draft": self._healthy_pr(number=60, isDraft=True),
            "conflicting": self._healthy_pr(number=60, mergeStateStatus="CONFLICTING"),
            "dirty_merge_state": self._healthy_pr(number=60, mergeStateStatus="DIRTY"),
            "no_automerge": self._healthy_pr(number=60, autoMergeRequest=None),
            "human_review": self._healthy_pr(number=60, labels=[{"name": "impact:tcb"}]),
        }
        ready_issues = [
            {"number": 310, "title": "Waiter", "body": "Blocked by #60"},
        ]
        for label, bad_pr in cases.items():
            with self.subTest(case=label), tempfile.TemporaryDirectory() as td:
                state_file = Path(td) / "state.json"
                def _fetch_bad_pr(
                    _r: Path, _n: int, captured: dict[str, object] = bad_pr
                ) -> dict[str, object]:
                    return captured

                def _fetch_open_prs(
                    _r: Path, captured: dict[str, object] = bad_pr
                ) -> list[dict[str, object]]:
                    return [captured]

                with mock.patch.dict(os.environ, self._base_env(state_file)):
                    res = guard.handle_night_relay(
                        ROOT,
                        current_pr_fetcher=lambda _r: None,
                        pr_by_number_fetcher=_fetch_bad_pr,
                        open_prs_fetcher=_fetch_open_prs,
                        ready_issues_fetcher=lambda _r: ready_issues,
                        git_clean_checker=lambda _r: True,
                        git_head_getter=lambda _r: "a" * 40,
                        git_fetch_verifier=lambda _r, _s: True,
                        sleep_fn=lambda _s: None,
                        monotonic_fn=lambda: 0.0,
                    )
                self.assertEqual(res, {})

    def test_wait_timeout_exits_cleanly(self) -> None:
        upstream = self._healthy_pr(number=70)
        ready_issues = [{"number": 320, "title": "Waiter", "body": "Depends on #70"}]
        clock = iter([0.0, 30.0, 61.0])
        with tempfile.TemporaryDirectory() as td:
            state_file = Path(td) / "state.json"
            with mock.patch.dict(os.environ, self._base_env(state_file)):
                res = guard.handle_night_relay(
                    ROOT,
                    current_pr_fetcher=lambda _r: None,
                    pr_by_number_fetcher=lambda _r, _n: upstream,
                    open_prs_fetcher=lambda _r: [upstream],
                    ready_issues_fetcher=lambda _r: ready_issues,
                    git_clean_checker=lambda _r: True,
                    git_head_getter=lambda _r: "a" * 40,
                    git_fetch_verifier=lambda _r, _s: True,
                    sleep_fn=lambda _s: None,
                    monotonic_fn=lambda: next(clock),
                )
        self.assertEqual(res, {})

    def test_safety_fuses_dirty_max_chain_and_no_progress(self) -> None:
        ready_issues = [{"number": 400, "title": "Next", "body": ""}]
        with tempfile.TemporaryDirectory() as td:
            state_file = Path(td) / "state.json"
            with mock.patch.dict(os.environ, self._base_env(state_file)):
                # Dirty workspace fuse
                self.assertEqual(
                    guard.handle_night_relay(
                        ROOT,
                        git_clean_checker=lambda _r: False,
                        ready_issues_fetcher=lambda _r: ready_issues,
                    ),
                    {},
                )

                # Max-chain fuse
                state_file.write_text(
                    json.dumps(
                        {
                            "completed_count": 3,
                            "completed_issues": [1, 2, 3],
                            "attempted_issues": {},
                            "last_head_sha": "old",
                            "last_relayed_issue": 3,
                            "consecutive_no_progress": 0,
                        }
                    ),
                    encoding="utf-8",
                )
                self.assertEqual(
                    guard.handle_night_relay(
                        ROOT,
                        git_clean_checker=lambda _r: True,
                        git_head_getter=lambda _r: "new",
                        ready_issues_fetcher=lambda _r: ready_issues,
                    ),
                    {},
                )

                # Infinite-loop no-progress fuse
                state_file.write_text(
                    json.dumps(
                        {
                            "completed_count": 1,
                            "completed_issues": [1],
                            "attempted_issues": {"1": 1},
                            "last_head_sha": "same_sha",
                            "last_relayed_issue": 1,
                            "consecutive_no_progress": 0,
                        }
                    ),
                    encoding="utf-8",
                )
                self.assertEqual(
                    guard.handle_night_relay(
                        ROOT,
                        git_clean_checker=lambda _r: True,
                        git_head_getter=lambda _r: "same_sha",
                        ready_issues_fetcher=lambda _r: ready_issues,
                    ),
                    {},
                )
                saved = json.loads(state_file.read_text(encoding="utf-8"))
                self.assertEqual(saved["consecutive_no_progress"], 1)


class SharedCoreHardeningTests(unittest.TestCase):
    def test_ci_rollup_deduplicates_superseded_cancelled_and_failed_runs(self) -> None:
        items: list[dict[str, Any]] = [
            {
                "name": "Build",
                "status": "COMPLETED",
                "conclusion": "CANCELLED",
                "completedAt": "2026-12-20T01:00:00Z",
            },
            {
                "name": "Build",
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "completedAt": "2026-12-20T01:05:00Z",
            },
            {
                "name": "Lint",
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "id": 10,
            },
            {
                "name": "Lint",
                "status": "COMPLETED",
                "conclusion": "FAILURE",
                "id": 20,
            },
            {
                "name": "NoTs",
                "status": "COMPLETED",
                "conclusion": "CANCELLED",
            },
            {
                "name": "NoTs",
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
            },
        ]
        failed, pending = guard._classify_ci_rollup(items)
        self.assertEqual(failed, ["Lint"])
        self.assertEqual(pending, [])

    def test_run_local_gate_sets_skip_env_to_prevent_recursion(self) -> None:
        captured: list[dict[str, str] | None] = []

        def fake_run_cmd(
            cmd: list[str],
            cwd: Path,
            timeout: int = 60,
            *,
            env: dict[str, str] | None = None,
        ) -> subprocess.CompletedProcess[str]:
            del cwd, timeout
            captured.append(env)
            return subprocess.CompletedProcess(cmd, 0, "", "")

        policy = guard.HookPolicy(
            local_gate_commands=(
                guard.LocalGateCommand(label="echo", command=("{python}", "-c", "pass"), timeout=5),
            )
        )
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TRAE_HOOK_SKIP_LOCAL_GATE", None)
            with mock.patch.object(guard, "_run_cmd", side_effect=fake_run_cmd):
                self.assertEqual(guard.run_local_gate(ROOT, policy=policy), [])
        self.assertEqual(len(captured), 1)
        self.assertIsNotNone(captured[0])
        assert captured[0] is not None
        self.assertEqual(captured[0].get("TRAE_HOOK_SKIP_LOCAL_GATE"), "1")

    def test_fetch_pending_via_gh_ignores_merged_or_closed_pr_checkboxes(self) -> None:
        def fake_run_cmd(
            cmd: list[str],
            cwd: Path,
            timeout: int = 60,
            *,
            env: dict[str, str] | None = None,
        ) -> subprocess.CompletedProcess[str]:
            del cwd, timeout, env
            if cmd[:3] == ["gh", "pr", "view"]:
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    json.dumps(
                        {
                            "number": 9,
                            "title": "done",
                            "body": "- [ ] stale task",
                            "state": "MERGED",
                            "isDraft": False,
                        }
                    ),
                    "",
                )
            return subprocess.CompletedProcess(cmd, 0, "[]", "")

        with mock.patch.object(guard, "_run_cmd", side_effect=fake_run_cmd):
            self.assertEqual(guard._fetch_pending_via_gh(ROOT), [])

    def test_check_trae_hook_guard_sync_detects_drift_and_accepts_mirror(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)
            scripts_dir = target / "scripts"
            scripts_dir.mkdir()
            canon_guard = (ROOT / "scripts" / "trae_hook_guard.py").read_bytes()
            canon_policy = (ROOT / "scripts" / "trae_hook_policy.json").read_bytes()
            (scripts_dir / "trae_hook_guard.py").write_bytes(canon_guard)
            (scripts_dir / "trae_hook_policy.json").write_bytes(canon_policy)
            self.assertEqual(gov.check_trae_hook_guard_sync(target, ROOT), [])

            (scripts_dir / "trae_hook_guard.py").write_text("# drifted\n", encoding="utf-8")
            errs = gov.check_trae_hook_guard_sync(target, ROOT)
            self.assertTrue(any("drifted" in e for e in errs))

            (scripts_dir / "trae_hook_guard.py").write_bytes(canon_guard)
            (scripts_dir / "trae_hook_policy.json").write_text("{bad", encoding="utf-8")
            errs = gov.check_trae_hook_guard_sync(target, ROOT)
            self.assertTrue(any("invalid policy" in e for e in errs))


if __name__ == "__main__":
    unittest.main()
