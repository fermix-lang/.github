#!/usr/bin/env python3
"""Trae Hook guard for fermix-lang/.github control plane (pure Python 3 stdlib)."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time as _time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
BEIJING_TZ = timezone(timedelta(hours=8))

DEFAULT_POLICY_RELPATH = Path("scripts") / "trae_hook_policy.json"
POLICY_ENV_VAR = "TRAE_HOOK_POLICY"
SUPPORTED_POLICY_VERSION = 1

DEFAULT_REPO = "fermix-lang/.github"
DEFAULT_IN_PROGRESS_LABEL = "status:in-progress"

SESSION_START_CONTEXT = (
    "fermix-lang/.github control-plane redlines: "
    "(1) Never push directly to main/master, never force-push, and never run `git reset --hard`. "
    "(2) Never create root `TODO.md`; track work in GitHub Issues/Discussions. "
    "(3) Protected control-plane files (`.trae/**`, `.github/workflows/**`, "
    "`scripts/verify_governance.py`, `scripts/trae_hook_guard.py`, "
    "`scripts/trae_hook_policy.json`) require explicit maintainer authorization. "
    "(4) Org-wide Doc Tavern SSOT lives in `governance/doc-tavern/` (Dynamic Routing default; "
    "Full-House owner-triggered only). "
    "(5) Dual-layer 4-lane Trae cloud rules: Roundtable/Human decides `human:architecture`; "
    "cloud agents (2 accounts x 2 agents = `lane:agent-1`..`lane:agent-4`) claim only spec-locked "
    "`agent:ready` tasks (prefer `track:no-seed`) with `status:in-progress` / `status:blocked` "
    "claim locks. "
    "(6) CI/CD Watchman: never stop while your open PR has failing CI checks; "
    "reproduce, fix, push, and verify green checks first."
)

READ_ONLY_TOOLS: frozenset[str] = frozenset(
    {
        "read",
        "read_file",
        "view",
        "view_file",
        "grep",
        "glob",
        "ls",
        "list_dir",
        "search",
        "find",
    }
)

PROTECTED_EXACT_PATHS: frozenset[str] = frozenset(
    {
        "TODO.md",
        "scripts/verify_governance.py",
        "scripts/trae_hook_guard.py",
        "scripts/trae_hook_policy.json",
    }
)

PROTECTED_DIR_PREFIXES: tuple[str, ...] = (
    ".trae",
    ".github/workflows",
)

PROTECTED_BRANCHES: frozenset[str] = frozenset({"main", "master"})

UNCHECKED_BOX_RE = re.compile(r"(?m)^\s*-\s*\[\s\]\s+(.+)$")
GITHUB_REMOTE_RE = re.compile(
    r"(?:github\.com[:/])([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?$"
)
HOME_OR_ROOT_TARGET_RE = re.compile(
    r"^(?:/+|/\*+|~(?:/.*)?|\$HOME(?:/.*)?|\$\{HOME\}(?:/.*)?|/home(?:/[^/\s]+)?/?|/root/?)$"
)


class PolicyValidationError(ValueError):
    """Raised when a declarative hook policy file is missing (explicit) or invalid."""


@dataclass(frozen=True)
class LocalGateCommand:
    """Single local verification command executed by the Stop hook."""

    label: str
    command: tuple[str, ...]
    timeout: int = 90


@dataclass(frozen=True)
class HookPolicy:
    """Typed, immutable repository-specific configuration for Trae hook guards."""

    repo: str = DEFAULT_REPO
    session_start_context: str = SESSION_START_CONTEXT
    protected_exact_paths: frozenset[str] = PROTECTED_EXACT_PATHS
    protected_dir_prefixes: tuple[str, ...] = PROTECTED_DIR_PREFIXES
    protected_globs: tuple[str, ...] = ()
    protected_exemptions: tuple[str, ...] = ()
    protected_branches: frozenset[str] = PROTECTED_BRANCHES
    local_gate_commands: tuple[LocalGateCommand, ...] = (
        LocalGateCommand(
            label="unit tests",
            command=("{python}", "-m", "unittest", "discover", "-s", "tests"),
            timeout=90,
        ),
        LocalGateCommand(
            label="verify_docs",
            command=("{python}", "scripts/verify_docs.py"),
            timeout=90,
        ),
    )
    in_progress_label: str = DEFAULT_IN_PROGRESS_LABEL


DEFAULT_POLICY = HookPolicy()

_ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(
    {
        "version",
        "repo",
        "session_start_context",
        "protected_exact_paths",
        "protected_dir_prefixes",
        "protected_globs",
        "protected_exemptions",
        "protected_branches",
        "local_gate_commands",
        "in_progress_label",
    }
)
_ALLOWED_LOCAL_GATE_KEYS: frozenset[str] = frozenset({"label", "command", "timeout"})


def _normalize_policy_path(raw: str) -> str:
    cleaned = raw.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def _require_non_empty_str(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PolicyValidationError(f"Policy field `{field}` must be a non-empty string.")
    return value.strip()


def _require_str_list(
    value: Any,
    field: str,
    *,
    normalize_path: bool = False,
    strip_trailing_slash: bool = False,
) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise PolicyValidationError(f"Policy field `{field}` must be a list of strings.")
    result: list[str] = []
    for idx, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            raise PolicyValidationError(
                f"Policy field `{field}[{idx}]` must be a non-empty string."
            )
        text = _normalize_policy_path(item) if normalize_path else item.strip()
        if strip_trailing_slash:
            text = text.rstrip("/")
        if not text:
            raise PolicyValidationError(
                f"Policy field `{field}[{idx}]` must not be empty after normalization."
            )
        result.append(text)
    return tuple(result)


def _parse_local_gate_commands(value: Any) -> tuple[LocalGateCommand, ...]:
    if not isinstance(value, list):
        raise PolicyValidationError("Policy field `local_gate_commands` must be a list.")
    parsed: list[LocalGateCommand] = []
    for idx, entry in enumerate(value):
        if not isinstance(entry, dict):
            raise PolicyValidationError(
                f"Policy field `local_gate_commands[{idx}]` must be an object."
            )
        unknown = sorted(set(entry.keys()) - _ALLOWED_LOCAL_GATE_KEYS)
        if unknown:
            raise PolicyValidationError(
                f"Policy field `local_gate_commands[{idx}]` has unknown key(s): "
                f"{', '.join(unknown)}."
            )
        label = _require_non_empty_str(
            entry.get("label"), f"local_gate_commands[{idx}].label"
        )
        raw_cmd = entry.get("command")
        if not isinstance(raw_cmd, list) or not raw_cmd:
            raise PolicyValidationError(
                f"Policy field `local_gate_commands[{idx}].command` must be a non-empty "
                "list of strings."
            )
        cmd_tokens = _require_str_list(raw_cmd, f"local_gate_commands[{idx}].command")
        raw_timeout = entry.get("timeout", 90)
        if isinstance(raw_timeout, bool) or not isinstance(raw_timeout, int) or raw_timeout <= 0:
            raise PolicyValidationError(
                f"Policy field `local_gate_commands[{idx}].timeout` must be a positive integer."
            )
        parsed.append(LocalGateCommand(label=label, command=cmd_tokens, timeout=raw_timeout))
    return tuple(parsed)


def parse_policy_dict(data: Any) -> HookPolicy:
    """Validate a decoded JSON object and construct an immutable `HookPolicy`."""
    if not isinstance(data, dict):
        raise PolicyValidationError("Policy root must be a JSON object.")

    unknown_keys = sorted(set(data.keys()) - _ALLOWED_POLICY_KEYS)
    if unknown_keys:
        raise PolicyValidationError(
            f"Policy contains unknown top-level key(s): {', '.join(unknown_keys)}."
        )

    if "version" in data:
        version = data["version"]
        if isinstance(version, bool) or not isinstance(version, int):
            raise PolicyValidationError("Policy field `version` must be an integer.")
        if version != SUPPORTED_POLICY_VERSION:
            raise PolicyValidationError(
                f"Unsupported policy version {version}; expected {SUPPORTED_POLICY_VERSION}."
            )

    repo = (
        _require_non_empty_str(data["repo"], "repo")
        if "repo" in data
        else DEFAULT_POLICY.repo
    )
    session_start_context = (
        _require_non_empty_str(data["session_start_context"], "session_start_context")
        if "session_start_context" in data
        else DEFAULT_POLICY.session_start_context
    )
    protected_exact_paths = (
        frozenset(
            _require_str_list(
                data["protected_exact_paths"],
                "protected_exact_paths",
                normalize_path=True,
            )
        )
        if "protected_exact_paths" in data
        else DEFAULT_POLICY.protected_exact_paths
    )
    protected_dir_prefixes = (
        _require_str_list(
            data["protected_dir_prefixes"],
            "protected_dir_prefixes",
            normalize_path=True,
            strip_trailing_slash=True,
        )
        if "protected_dir_prefixes" in data
        else DEFAULT_POLICY.protected_dir_prefixes
    )
    protected_globs = (
        _require_str_list(
            data["protected_globs"],
            "protected_globs",
            normalize_path=True,
        )
        if "protected_globs" in data
        else DEFAULT_POLICY.protected_globs
    )
    protected_exemptions = (
        _require_str_list(
            data["protected_exemptions"],
            "protected_exemptions",
            normalize_path=True,
        )
        if "protected_exemptions" in data
        else DEFAULT_POLICY.protected_exemptions
    )
    protected_branches = (
        frozenset(_require_str_list(data["protected_branches"], "protected_branches"))
        if "protected_branches" in data
        else DEFAULT_POLICY.protected_branches
    )
    local_gate_commands = (
        _parse_local_gate_commands(data["local_gate_commands"])
        if "local_gate_commands" in data
        else DEFAULT_POLICY.local_gate_commands
    )
    in_progress_label = (
        _require_non_empty_str(data["in_progress_label"], "in_progress_label")
        if "in_progress_label" in data
        else DEFAULT_POLICY.in_progress_label
    )

    return HookPolicy(
        repo=repo,
        session_start_context=session_start_context,
        protected_exact_paths=protected_exact_paths,
        protected_dir_prefixes=protected_dir_prefixes,
        protected_globs=protected_globs,
        protected_exemptions=protected_exemptions,
        protected_branches=protected_branches,
        local_gate_commands=local_gate_commands,
        in_progress_label=in_progress_label,
    )


def _resolve_explicit_policy_path(raw_path: str | Path, repo_root: Path) -> Path:
    candidate = Path(raw_path)
    if candidate.is_absolute():
        return candidate
    if candidate.exists():
        return candidate
    repo_candidate = repo_root / candidate
    if repo_candidate.exists():
        return repo_candidate
    return candidate


def load_policy(
    repo_root: Path = ROOT,
    policy_path: str | Path | None = None,
) -> HookPolicy:
    """Load and validate a `HookPolicy` from JSON, or return `DEFAULT_POLICY`.

    Resolution order:
    1. Explicit `policy_path` argument (fail-closed if missing or invalid).
    2. `TRAE_HOOK_POLICY` environment variable (fail-closed if missing or invalid).
    3. `<repo_root>/scripts/trae_hook_policy.json` if present (fail-closed if invalid).
    4. Built-in `DEFAULT_POLICY` fallback when no policy file is present.
    """
    explicit_raw: str | Path | None = policy_path
    if explicit_raw is None:
        env_val = os.environ.get(POLICY_ENV_VAR, "").strip()
        if env_val:
            explicit_raw = env_val

    if explicit_raw is not None:
        target = _resolve_explicit_policy_path(explicit_raw, repo_root)
        if not target.is_file():
            raise PolicyValidationError(f"Explicit policy file not found: {explicit_raw}")
    else:
        target = repo_root / DEFAULT_POLICY_RELPATH
        if not target.exists():
            return DEFAULT_POLICY
        if not target.is_file():
            raise PolicyValidationError(f"Default policy path is not a file: {target}")

    try:
        raw_text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise PolicyValidationError(f"Unable to read policy file `{target}`: {exc}") from exc

    try:
        decoded = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise PolicyValidationError(f"Invalid JSON in policy file `{target}`: {exc}") from exc

    return parse_policy_dict(decoded)


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Compile a POSIX-style glob pattern supporting `*`, `?`, and `**` into a regex."""
    i = 0
    n = len(pattern)
    parts: list[str] = ["^"]
    while i < n:
        ch = pattern[i]
        if ch == "*":
            if i + 1 < n and pattern[i + 1] == "*":
                if i + 2 < n and pattern[i + 2] == "/":
                    parts.append("(?:.*/)?")
                    i += 3
                else:
                    parts.append(".*")
                    i += 2
            else:
                parts.append("[^/]*")
                i += 1
        elif ch == "?":
            parts.append("[^/]")
            i += 1
        else:
            parts.append(re.escape(ch))
            i += 1
    parts.append("$")
    return re.compile("".join(parts))


def _matches_glob(rel_path: str, pattern: str) -> bool:
    return _glob_to_regex(pattern).match(rel_path) is not None


def classify_beijing_window(now: datetime | None = None) -> str:
    """Classify current UTC+8 Beijing time into 'peak', 'wrap_up', or 'off_peak'."""
    dt = datetime.now(BEIJING_TZ) if now is None else now.astimezone(BEIJING_TZ)
    if dt.weekday() >= 5:
        return "off_peak"
    t = dt.time()
    if (time(9, 0) <= t < time(12, 0)) or (time(14, 0) <= t < time(18, 0)):
        return "peak"
    if (time(8, 30) <= t < time(9, 0)) or (time(13, 30) <= t < time(14, 0)):
        return "wrap_up"
    return "off_peak"


def _split_shell_segments(command: str) -> list[list[str]]:
    """Split a shell command string into token lists separated by shell operators."""
    try:
        lexer = shlex.shlex(command, posix=True)
        lexer.whitespace_split = True
        lexer.commenters = ""
        tokens = list(lexer)
    except ValueError:
        tokens = command.split()

    segments: list[list[str]] = []
    current: list[str] = []
    for tok in tokens:
        if tok in {"&&", "||", ";", "|"}:
            if current:
                segments.append(current)
                current = []
        else:
            current.append(tok)
    if current:
        segments.append(current)
    return segments


def _extract_git_subcommand(tokens: list[str]) -> tuple[str, list[str]] | None:
    """Return (subcommand, remaining_args) if tokens invoke git."""
    if not tokens:
        return None
    idx = 0
    while idx < len(tokens) and "=" in tokens[idx] and not tokens[idx].startswith("-"):
        idx += 1
    if idx >= len(tokens):
        return None
    exe = os.path.basename(tokens[idx])
    if exe != "git":
        return None
    idx += 1
    opts_with_value = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"}
    while idx < len(tokens):
        tok = tokens[idx]
        if tok in opts_with_value:
            idx += 2
            continue
        if tok.startswith("-"):
            idx += 1
            continue
        return tok, tokens[idx + 1 :]
    return None


def _is_protected_branch_refspec(
    refspec: str,
    protected_branches: frozenset[str] = PROTECTED_BRANCHES,
) -> bool:
    clean = refspec.lstrip("+")
    target = clean.split(":", 1)[1] if ":" in clean else clean
    if target.startswith("refs/heads/"):
        target = target[len("refs/heads/") :]
    return target in protected_branches


def check_shell_command(
    command: str,
    *,
    policy: HookPolicy | None = None,
) -> str | None:
    """Return a denial reason if a shell command violates control-plane redlines."""
    if not command.strip():
        return None

    active_policy = policy if policy is not None else DEFAULT_POLICY

    for seg in _split_shell_segments(command):
        if not seg:
            continue
        exe = os.path.basename(seg[0])

        if exe == "rm":
            has_r = False
            has_f = False
            targets: list[str] = []
            parsing_flags = True
            for tok in seg[1:]:
                if parsing_flags and tok == "--":
                    parsing_flags = False
                    continue
                if parsing_flags and tok.startswith("--"):
                    if tok == "--recursive":
                        has_r = True
                    elif tok == "--force":
                        has_f = True
                    continue
                if parsing_flags and tok.startswith("-") and len(tok) > 1:
                    flags = tok[1:]
                    if "r" in flags or "R" in flags:
                        has_r = True
                    if "f" in flags:
                        has_f = True
                    continue
                targets.append(tok)
            if has_r and has_f:
                for target in targets:
                    if HOME_OR_ROOT_TARGET_RE.match(target):
                        return f"Blocked destructive `rm -rf` targeting root/home path: `{target}`."

        git_info = _extract_git_subcommand(seg)
        if git_info is None:
            continue
        subcmd, args = git_info

        if subcmd == "reset" and "--hard" in args:
            return "Blocked `git reset --hard` on control-plane repository."

        if subcmd == "push":
            for arg in args:
                if arg in {"-f", "--force", "--force-with-lease"} or arg.startswith(
                    "--force-with-lease="
                ):
                    return f"Blocked force push (`{arg}`) on control-plane repository."
            positional: list[str] = []
            skip_next = False
            push_value_flags = {"-o", "--push-option", "--receive-pack", "--exec", "--repo"}
            for arg in args:
                if skip_next:
                    skip_next = False
                    continue
                if arg in push_value_flags:
                    skip_next = True
                    continue
                if arg.startswith("-"):
                    continue
                positional.append(arg)
            # Check refspecs (either `git push origin main` or `git push main`)
            for ref in positional:
                if _is_protected_branch_refspec(ref, active_policy.protected_branches):
                    return (
                        f"Blocked direct push to protected branch (`{ref}`). "
                        "Use a feature branch and PR."
                    )

    return None


def _normalize_repo_relative_path(raw_path: str, repo_root: Path) -> str:
    candidate = raw_path.strip().replace("\\", "/")
    if not candidate:
        return ""
    p = Path(candidate)
    if p.is_absolute():
        try:
            rel = p.resolve().relative_to(repo_root.resolve()).as_posix()
            return rel
        except ValueError:
            return candidate
    while candidate.startswith("./"):
        candidate = candidate[2:]
    return candidate


def check_file_path(
    raw_path: str,
    repo_root: Path = ROOT,
    *,
    policy: HookPolicy | None = None,
) -> str | None:
    """Return a denial reason if a file path is protected by control-plane redlines."""
    rel = _normalize_repo_relative_path(raw_path, repo_root)
    if not rel:
        return None
    active_policy = policy if policy is not None else DEFAULT_POLICY

    for exemption in active_policy.protected_exemptions:
        if rel == exemption or _matches_glob(rel, exemption):
            return None

    if rel in active_policy.protected_exact_paths:
        return f"Blocked modification of protected control-plane file: `{rel}`."
    for prefix in active_policy.protected_dir_prefixes:
        if rel == prefix or rel.startswith(f"{prefix}/"):
            return f"Blocked modification under protected directory `{prefix}/`: `{rel}`."
    for pattern in active_policy.protected_globs:
        if _matches_glob(rel, pattern):
            return f"Blocked modification matching protected glob `{pattern}`: `{rel}`."
    return None


def _extract_payload_commands_and_paths(payload: dict[str, Any]) -> tuple[list[str], list[str]]:
    commands: list[str] = []
    paths: list[str] = []

    def _walk(obj: Any) -> None:
        if isinstance(obj, dict):
            for key, val in obj.items():
                key_l = str(key).lower()
                if key_l in {"command", "cmd", "script"} and isinstance(val, str):
                    commands.append(val)
                elif key_l in {
                    "file_path",
                    "filepath",
                    "path",
                    "target_file",
                    "target_path",
                    "filename",
                } and isinstance(val, str):
                    paths.append(val)
                elif key_l in {"files", "paths", "file_paths"} and isinstance(val, list):
                    for item in val:
                        if isinstance(item, str):
                            paths.append(item)
                        else:
                            _walk(item)
                else:
                    _walk(val)
        elif isinstance(obj, list):
            for item in obj:
                _walk(item)

    _walk(payload)
    return commands, paths


def handle_session_start(*, policy: HookPolicy | None = None) -> dict[str, Any]:
    active_policy = policy if policy is not None else DEFAULT_POLICY
    return {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": active_policy.session_start_context,
        }
    }


def handle_pre_tool_use(
    payload: dict[str, Any],
    repo_root: Path = ROOT,
    *,
    policy: HookPolicy | None = None,
) -> dict[str, Any]:
    active_policy = policy if policy is not None else DEFAULT_POLICY
    tool_name = str(payload.get("tool_name") or payload.get("tool") or "").strip().lower()
    commands, paths = _extract_payload_commands_and_paths(payload)

    for cmd in commands:
        reason = check_shell_command(cmd, policy=active_policy)
        if reason is not None:
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            }

    if tool_name not in READ_ONLY_TOOLS:
        for path_str in paths:
            reason = check_file_path(path_str, repo_root=repo_root, policy=active_policy)
            if reason is not None:
                return {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": reason,
                    }
                }

    return {}


def _run_cmd(cmd: list[str], cwd: Path, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def check_git_dirty_or_unpushed(repo_root: Path = ROOT) -> list[str]:
    """Return blockers if the git working tree is dirty or has unpushed commits."""
    issues: list[str] = []
    try:
        status = _run_cmd(["git", "status", "--porcelain"], cwd=repo_root, timeout=15)
        if status.returncode == 0 and status.stdout.strip():
            changed = len(status.stdout.strip().splitlines())
            issues.append(f"Git working tree has {changed} uncommitted change(s).")

        ahead = _run_cmd(["git", "rev-list", "--count", "@{u}..HEAD"], cwd=repo_root, timeout=15)
        if ahead.returncode == 0:
            count = int(ahead.stdout.strip() or "0")
            if count > 0:
                issues.append(f"Current branch has {count} unpushed commit(s).")
        else:
            branch = _run_cmd(["git", "branch", "--show-current"], cwd=repo_root, timeout=15)
            branch_name = branch.stdout.strip()
            if branch.returncode == 0 and branch_name:
                # Check if any local commits exist ahead of origin/main or no upstream
                origin_check = _run_cmd(
                    ["git", "rev-list", "--count", "origin/HEAD..HEAD"],
                    cwd=repo_root,
                    timeout=15,
                )
                if origin_check.returncode == 0:
                    count = int(origin_check.stdout.strip() or "0")
                    if count > 0:
                        issues.append(
                            f"Branch `{branch_name}` has {count} unpushed commit(s) "
                            "(no upstream configured)."
                        )
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return issues


def _detect_github_repo(repo_root: Path) -> str | None:
    try:
        proc = _run_cmd(["git", "remote", "get-url", "origin"], cwd=repo_root, timeout=10)
        if proc.returncode != 0:
            return None
        match = GITHUB_REMOTE_RE.search(proc.stdout.strip())
        if match:
            return f"{match.group(1)}/{match.group(2)}"
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def _count_unchecked_items(text: str) -> int:
    return len(UNCHECKED_BOX_RE.findall(text or ""))


def _fetch_pending_via_gh(
    repo_root: Path,
    in_progress_label: str = DEFAULT_IN_PROGRESS_LABEL,
) -> list[str] | None:
    """Check current branch PR and in-progress issues via `gh` CLI; None if gh unavailable."""
    try:
        pr_proc = _run_cmd(
            ["gh", "pr", "view", "--json", "number,title,body"],
            cwd=repo_root,
            timeout=15,
        )
    except OSError:
        return None
    except subprocess.SubprocessError:
        return None

    blockers: list[str] = []
    if pr_proc.returncode == 0 and pr_proc.stdout.strip():
        try:
            pr_data = json.loads(pr_proc.stdout)
            unchecked = _count_unchecked_items(str(pr_data.get("body") or ""))
            if unchecked > 0:
                blockers.append(
                    f"Open PR #{pr_data.get('number')} has {unchecked} unchecked `- [ ]` task(s)."
                )
        except json.JSONDecodeError:
            pass
    elif "gh: command not found" in pr_proc.stderr or "not logged" in pr_proc.stderr.lower():
        return None

    try:
        issue_proc = _run_cmd(
            [
                "gh",
                "issue",
                "list",
                "--label",
                in_progress_label,
                "--state",
                "open",
                "--json",
                "number,title,body",
            ],
            cwd=repo_root,
            timeout=15,
        )
        if issue_proc.returncode == 0 and issue_proc.stdout.strip():
            items = json.loads(issue_proc.stdout)
            if isinstance(items, list):
                for item in items:
                    unchecked = _count_unchecked_items(str(item.get("body") or ""))
                    if unchecked > 0:
                        blockers.append(
                            f"In-progress Issue #{item.get('number')} has {unchecked} "
                            "unchecked `- [ ]` task(s)."
                        )
        elif issue_proc.returncode != 0:
            return None
    except (OSError, json.JSONDecodeError, subprocess.SubprocessError):
        return None

    return blockers


def _fetch_pending_via_rest(
    repo_root: Path,
    in_progress_label: str = DEFAULT_IN_PROGRESS_LABEL,
) -> list[str]:
    """Fallback GitHub REST API check for unchecked `- [ ]` items on in-progress issues/PRs."""
    slug = _detect_github_repo(repo_root)
    if not slug:
        return []

    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "fermix-trae-hook-guard/1.0",
    }
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    blockers: list[str] = []
    query = urllib.parse.urlencode({"state": "open", "labels": in_progress_label})
    url = f"https://api.github.com/repos/{slug}/issues?{query}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if isinstance(data, list):
            for item in data:
                unchecked = _count_unchecked_items(str(item.get("body") or ""))
                if unchecked > 0:
                    kind = "PR" if "pull_request" in item else "Issue"
                    blockers.append(
                        f"In-progress {kind} #{item.get('number')} has {unchecked} "
                        "unchecked `- [ ]` task(s)."
                    )
    except (OSError, urllib.error.URLError, json.JSONDecodeError, ValueError):
        return []
    return blockers


def check_github_pending_tasks(
    repo_root: Path = ROOT,
    *,
    policy: HookPolicy | None = None,
) -> list[str]:
    """Check GitHub PR/Issue unchecked `- [ ]` items via `gh`, falling back to REST API."""
    if os.environ.get("TRAE_HOOK_SKIP_GITHUB") == "1":
        return []
    active_policy = policy if policy is not None else DEFAULT_POLICY
    gh_result = _fetch_pending_via_gh(repo_root, active_policy.in_progress_label)
    if gh_result is not None:
        return gh_result
    return _fetch_pending_via_rest(repo_root, active_policy.in_progress_label)


CI_FAILURE_CONCLUSIONS: frozenset[str] = frozenset(
    {
        "FAILURE",
        "TIMED_OUT",
        "CANCELLED",
        "ACTION_REQUIRED",
        "STARTUP_FAILURE",
        "STALE",
        "ERROR",
    }
)
CI_PENDING_STATES: frozenset[str] = frozenset(
    {
        "QUEUED",
        "IN_PROGRESS",
        "PENDING",
        "WAITING",
        "REQUESTED",
        "EXPECTED",
    }
)


def _get_local_head_sha(repo_root: Path) -> str | None:
    try:
        proc = _run_cmd(["git", "rev-parse", "HEAD"], cwd=repo_root, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    sha = proc.stdout.strip()
    return sha if len(sha) >= 40 else None


def _classify_ci_rollup(items: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    """Return (failed_check_names, pending_check_names) from GitHub check-run/status items."""
    failed: list[str] = []
    pending: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("context") or "unnamed-check").strip()
        status = str(item.get("status") or "").upper()
        conclusion = str(item.get("conclusion") or "").upper()
        state = str(item.get("state") or "").upper()

        if conclusion in CI_FAILURE_CONCLUSIONS or state in CI_FAILURE_CONCLUSIONS:
            failed.append(name)
        elif (
            status in CI_PENDING_STATES
            or state in CI_PENDING_STATES
            or (status and status != "COMPLETED" and not conclusion)
        ):
            pending.append(name)
    return failed, pending


def _fetch_pr_ci_via_gh(repo_root: Path) -> dict[str, Any] | None:
    """Query current branch PR CI rollup via sandbox-passthrough `gh` CLI."""
    try:
        proc = _run_cmd(
            ["gh", "pr", "view", "--json", "number,state,headRefOid,statusCheckRollup"],
            cwd=repo_root,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    if proc.returncode == 0 and proc.stdout.strip():
        try:
            data = json.loads(proc.stdout)
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            return None

    stderr_low = (proc.stderr or "").lower()
    if "no pull requests found" in stderr_low or "could not resolve to a pullrequest" in stderr_low:
        return {"state": "NONE"}
    return None


def _fetch_commit_ci_via_public_rest(repo_root: Path, head_sha: str) -> list[dict[str, Any]] | None:
    """Read-only public fallback for commit check-runs when `gh` is unavailable (fail-open)."""
    slug = _detect_github_repo(repo_root)
    if not slug:
        return None
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "fermix-trae-hook-guard/1.0",
    }
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    url = f"https://api.github.com/repos/{slug}/commits/{head_sha}/check-runs"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        runs = data.get("check_runs") if isinstance(data, dict) else None
        if isinstance(runs, list):
            return [r for r in runs if isinstance(r, dict)]
    except (OSError, urllib.error.URLError, json.JSONDecodeError, ValueError):
        return None
    return None


def check_pr_ci_status(
    repo_root: Path = ROOT,
    block_on_pending: bool = True,
    *,
    poll_budget_seconds: float | None = None,
    poll_interval_seconds: float = 10.0,
) -> list[str]:
    """Block Stop if the current branch's open PR has failing (or pending) CI checks.

    Uses the sandbox-passthrough `gh` CLI first, falling back to public read-only
    check-runs if `gh` is unavailable, and fails open on offline/rate-limit errors.
    """
    if (
        os.environ.get("TRAE_HOOK_SKIP_CI") == "1"
        or os.environ.get("TRAE_HOOK_SKIP_GITHUB") == "1"
    ):
        return []

    if poll_budget_seconds is None:
        raw_budget = os.environ.get("TRAE_HOOK_CI_POLL_SECONDS", "60")
        try:
            poll_budget_seconds = max(0.0, float(raw_budget))
        except ValueError:
            poll_budget_seconds = 60.0

    deadline = _time.monotonic() + (poll_budget_seconds if block_on_pending else 0.0)
    local_head = _get_local_head_sha(repo_root)

    while True:
        pr_data = _fetch_pr_ci_via_gh(repo_root)
        pr_label = "current commit"
        rollup: list[dict[str, Any]] | None = None

        if pr_data is not None:
            state = str(pr_data.get("state") or "").upper()
            if state != "OPEN":
                return []
            pr_num = pr_data.get("number")
            pr_label = f"Open PR #{pr_num}"
            pr_head = str(pr_data.get("headRefOid") or "").strip()
            if local_head and pr_head and local_head != pr_head:
                return [
                    f"{pr_label} head SHA ({pr_head[:12]}) does not match local HEAD "
                    f"({local_head[:12]}); push your commit and wait for CI checks."
                ]
            raw_rollup = pr_data.get("statusCheckRollup")
            if isinstance(raw_rollup, list):
                rollup = [item for item in raw_rollup if isinstance(item, dict)]
        elif local_head:
            rollup = _fetch_commit_ci_via_public_rest(repo_root, local_head)

        if rollup is None:
            return []

        failed, pending = _classify_ci_rollup(rollup)
        if failed:
            names = ", ".join(failed[:5])
            extra = f" (+{len(failed) - 5} more)" if len(failed) > 5 else ""
            return [
                f"{pr_label} has {len(failed)} failing CI check(s): {names}{extra}. "
                "Reproduce and fix locally, push, and confirm CI is green before stopping."
            ]

        if pending and block_on_pending:
            remaining = deadline - _time.monotonic()
            if remaining > 0:
                _time.sleep(min(poll_interval_seconds, remaining))
                continue
            names = ", ".join(pending[:5])
            extra = f" (+{len(pending) - 5} more)" if len(pending) > 5 else ""
            return [
                f"{pr_label} still has {len(pending)} pending/running CI check(s): "
                f"{names}{extra}. Wait for CI completion before stopping."
            ]

        return []


def run_local_gate(
    repo_root: Path = ROOT,
    *,
    policy: HookPolicy | None = None,
) -> list[str]:
    """Run configured local gate commands unless TRAE_HOOK_SKIP_LOCAL_GATE=1."""
    if os.environ.get("TRAE_HOOK_SKIP_LOCAL_GATE") == "1":
        return []

    active_policy = policy if policy is not None else DEFAULT_POLICY
    blockers: list[str] = []
    for gate in active_policy.local_gate_commands:
        cmd = [sys.executable if token == "{python}" else token for token in gate.command]
        try:
            proc = _run_cmd(cmd, cwd=repo_root, timeout=gate.timeout)
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout).strip().splitlines()
                tail = detail[-1] if detail else f"exit code {proc.returncode}"
                blockers.append(f"Local gate `{gate.label}` failed: {tail}")
        except (OSError, subprocess.SubprocessError) as exc:
            blockers.append(f"Local gate `{gate.label}` error: {exc}")
    return blockers


def handle_stop(
    repo_root: Path = ROOT,
    *,
    now: datetime | None = None,
    git_checker: Callable[[Path], list[str]] = check_git_dirty_or_unpushed,
    github_checker: Callable[[Path], list[str]] | None = None,
    local_gate_runner: Callable[[Path], list[str]] | None = None,
    ci_checker: Callable[[Path, bool], list[str]] = check_pr_ci_status,
    policy: HookPolicy | None = None,
) -> dict[str, Any]:
    active_policy = policy if policy is not None else DEFAULT_POLICY
    window = classify_beijing_window(now)
    if window == "peak":
        return {}

    if window == "wrap_up":
        blockers = []
        blockers.extend(git_checker(repo_root))
        blockers.extend(ci_checker(repo_root, False))
        if blockers:
            return {
                "decision": "block",
                "reason": (
                    "UTC+8 wrap-up window: clean up, push, and resolve failing CI before pausing. "
                    + " ".join(blockers)
                ),
            }
        return {}

    # off_peak
    blockers = []
    if github_checker is None:
        blockers.extend(check_github_pending_tasks(repo_root, policy=active_policy))
    else:
        blockers.extend(github_checker(repo_root))
    if local_gate_runner is None:
        blockers.extend(run_local_gate(repo_root, policy=active_policy))
    else:
        blockers.extend(local_gate_runner(repo_root))
    blockers.extend(git_checker(repo_root))
    blockers.extend(ci_checker(repo_root, True))
    if blockers:
        return {
            "decision": "block",
            "reason": "UTC+8 off-peak stop gate blocked: " + " ".join(blockers),
        }
    return {}


def _read_stdin_json() -> dict[str, Any]:
    if sys.stdin is None or sys.stdin.isatty():
        return {}
    raw = sys.stdin.read().strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


def _fail_closed_policy_response(event: str, error: PolicyValidationError) -> dict[str, Any]:
    if event == "PreToolUse":
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": f"Blocked due to invalid hook policy: {error}",
            }
        }
    if event == "Stop":
        return {
            "decision": "block",
            "reason": f"Stop gate blocked due to invalid hook policy: {error}",
        }
    return {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": f"WARNING: invalid hook policy ({error}).",
        }
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Trae Hook guard for fermix-lang/.github")
    parser.add_argument(
        "--event",
        required=True,
        choices=("SessionStart", "PreToolUse", "Stop"),
        help="Trae hook event name",
    )
    parser.add_argument(
        "--repo-root",
        default=str(ROOT),
        help="Repository root directory",
    )
    parser.add_argument(
        "--policy",
        default=None,
        help=(
            "Path to declarative hook policy JSON file "
            f"(overrides {POLICY_ENV_VAR} and {DEFAULT_POLICY_RELPATH.as_posix()})"
        ),
    )
    args = parser.parse_args(argv)
    repo_root = Path(args.repo_root).resolve()
    payload = _read_stdin_json()

    try:
        policy = load_policy(repo_root=repo_root, policy_path=args.policy)
    except PolicyValidationError as exc:
        print(f"trae_hook_guard policy error: {exc}", file=sys.stderr)
        print(json.dumps(_fail_closed_policy_response(args.event, exc), ensure_ascii=False))
        return 2

    if args.event == "SessionStart":
        result = handle_session_start(policy=policy)
    elif args.event == "PreToolUse":
        result = handle_pre_tool_use(payload, repo_root=repo_root, policy=policy)
    else:
        result = handle_stop(repo_root=repo_root, policy=policy)

    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
