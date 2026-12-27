#!/usr/bin/env python3
"""Configurable CI anti-tamper gate for protected workflows and governance files.

Zero external runtime dependencies (Python 3.11+ standard library only):
Any ``pull_request`` modifying a protected path is blocked unless:
  - a maintainer applies the ``allow-gate-edit`` label, or
  - the PR matches an explicitly configured bot exemption (author + branch +
    every protected hit covered by the exemption's allowed paths).

Protected paths may be supplied via ``--protected-paths`` (comma-separated
exact paths or directory prefixes ending with ``/``) and/or ``--config`` /
``--protected-paths-file`` (JSON object or newline-delimited list with ``#``
comments).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

GATE_OVERRIDE_LABEL = "allow-gate-edit"

DEFAULT_PROTECTED_PREFIXES: tuple[str, ...] = (
    ".github/workflows/",
    ".github/actions/",
    ".trae/",
)

DEFAULT_PROTECTED_EXACT: tuple[str, ...] = (
    "AGENTS.md",
    "pyproject.toml",
    "scripts/verify_governance.py",
    "scripts/verify_docs.py",
    "scripts/trae_hook_guard.py",
    "scripts/check_actions_runtime.py",
    "scripts/check_anti_tamper.py",
)


@dataclass(frozen=True)
class BotExemption:
    author: str
    branch: str
    paths: tuple[str, ...]
    reason: str = ""


@dataclass(frozen=True)
class AntiTamperConfig:
    exact: frozenset[str]
    prefixes: tuple[str, ...]
    regexes: tuple[re.Pattern[str], ...] = ()
    bot_exemptions: tuple[BotExemption, ...] = ()


@dataclass(frozen=True)
class AntiTamperVerdict:
    ok: bool
    bypassed: bool
    protected_hits: tuple[str, ...] = field(default_factory=tuple)
    bypass_reason: str = ""
    reason: str = ""


def normalize_repo_path(raw_path: str) -> str:
    """Normalize a repository-relative POSIX path."""
    cleaned = raw_path.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/")


def parse_protected_path_entries(entries: Sequence[str]) -> tuple[list[str], list[str]]:
    """Split entries into ``(exact_paths, directory_prefixes)``."""
    exact: list[str] = []
    prefixes: list[str] = []
    for raw in entries:
        norm = normalize_repo_path(raw)
        if not norm or norm.startswith("#"):
            continue
        if norm.endswith("/"):
            prefixes.append(norm)
        else:
            exact.append(norm)
    return exact, prefixes


def _parse_bot_exemptions(raw_items: object) -> list[BotExemption]:
    if raw_items is None:
        return []
    if not isinstance(raw_items, list):
        raise ValueError("bot_exemptions must be a JSON array")
    exemptions: list[BotExemption] = []
    for item in raw_items:
        if not isinstance(item, dict):
            raise ValueError("Each bot exemption must be a JSON object")
        author = item.get("author")
        branch = item.get("branch")
        paths = item.get("paths")
        reason = item.get("reason", "")
        if not isinstance(author, str) or not author.strip():
            raise ValueError("Bot exemption requires non-empty string 'author'")
        if not isinstance(branch, str) or not branch.strip():
            raise ValueError("Bot exemption requires non-empty string 'branch'")
        if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
            raise ValueError("Bot exemption requires list of string 'paths'")
        norm_paths = tuple(p for raw_p in paths if (p := normalize_repo_path(raw_p)))
        if not norm_paths:
            raise ValueError("Bot exemption 'paths' must contain at least one valid path")
        exemptions.append(
            BotExemption(
                author=author.strip().lower(),
                branch=branch.strip(),
                paths=norm_paths,
                reason=str(reason).strip() if isinstance(reason, str) else "",
            )
        )
    return exemptions


def load_anti_tamper_config(
    *,
    protected_paths: str = "",
    config_file: str = "",
) -> AntiTamperConfig:
    """Build an ``AntiTamperConfig`` from defaults, optional config file, and CLI overrides."""
    exact_set: set[str] = {normalize_repo_path(p) for p in DEFAULT_PROTECTED_EXACT}
    prefix_set: set[str] = {normalize_repo_path(p) for p in DEFAULT_PROTECTED_PREFIXES}
    regexes: list[re.Pattern[str]] = []
    bot_exemptions: list[BotExemption] = []

    if config_file:
        raw = Path(config_file).read_text(encoding="utf-8").strip()
        if raw.startswith("{"):
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                raise ValueError("JSON config root must be an object")
            raw_exact = parsed.get("exact", [])
            raw_prefixes = parsed.get("prefixes", [])
            raw_regexes = parsed.get("regexes", [])
            if not isinstance(raw_exact, list) or not all(isinstance(x, str) for x in raw_exact):
                raise ValueError("Config field 'exact' must be a list of strings")
            if not isinstance(raw_prefixes, list) or not all(
                isinstance(x, str) for x in raw_prefixes
            ):
                raise ValueError("Config field 'prefixes' must be a list of strings")
            if not isinstance(raw_regexes, list) or not all(
                isinstance(x, str) for x in raw_regexes
            ):
                raise ValueError("Config field 'regexes' must be a list of strings")
            for entry in raw_exact:
                norm = normalize_repo_path(entry)
                if norm:
                    exact_set.add(norm)
            for entry in raw_prefixes:
                norm = normalize_repo_path(entry)
                if norm:
                    prefix_set.add(norm if norm.endswith("/") else f"{norm}/")
            for pattern in raw_regexes:
                regexes.append(re.compile(pattern))
            raw_exempt = parsed.get("bot_exemptions", parsed.get("botExemptions"))
            bot_exemptions.extend(_parse_bot_exemptions(raw_exempt))
        else:
            file_exact, file_prefixes = parse_protected_path_entries(raw.splitlines())
            exact_set.update(file_exact)
            prefix_set.update(file_prefixes)

    if protected_paths:
        cli_exact, cli_prefixes = parse_protected_path_entries(protected_paths.split(","))
        exact_set.update(cli_exact)
        prefix_set.update(cli_prefixes)

    return AntiTamperConfig(
        exact=frozenset(exact_set),
        prefixes=tuple(sorted(prefix_set)),
        regexes=tuple(regexes),
        bot_exemptions=tuple(bot_exemptions),
    )


def _matches_path_entry(path: str, entry: str) -> bool:
    norm_entry = normalize_repo_path(entry)
    if norm_entry.endswith("/"):
        return path.startswith(norm_entry)
    return path == norm_entry


def is_protected_path(path: str, config: AntiTamperConfig) -> bool:
    norm = normalize_repo_path(path)
    if not norm:
        return False
    if norm in config.exact:
        return True
    if any(norm.startswith(prefix) for prefix in config.prefixes):
        return True
    return any(regex.search(norm) for regex in config.regexes)


def evaluate_anti_tamper(
    *,
    changed_paths: Sequence[str],
    labels: Sequence[str] = (),
    event_name: str = "pull_request",
    author: str = "",
    head_ref: str = "",
    config: AntiTamperConfig | None = None,
) -> AntiTamperVerdict:
    """Evaluate whether a PR/event is permitted to modify the given changed paths."""
    if config is None:
        config = load_anti_tamper_config()

    if event_name != "pull_request":
        return AntiTamperVerdict(
            ok=True,
            bypassed=True,
            bypass_reason=f"event:{event_name}",
        )

    normalized_changed: list[str] = []
    seen: set[str] = set()
    for raw in changed_paths:
        norm = normalize_repo_path(raw)
        if norm and norm not in seen:
            seen.add(norm)
            normalized_changed.append(norm)

    # Traversal segments fail closed as protected hits to avoid prefix bypasses.
    protected_hits = tuple(
        path
        for path in normalized_changed
        if ".." in path.split("/") or is_protected_path(path, config)
    )
    if not protected_hits:
        return AntiTamperVerdict(ok=True, bypassed=False)

    label_set = {lbl.strip().lower() for lbl in labels if lbl.strip()}
    if GATE_OVERRIDE_LABEL in label_set:
        return AntiTamperVerdict(
            ok=True,
            bypassed=True,
            protected_hits=protected_hits,
            bypass_reason=f"label:{GATE_OVERRIDE_LABEL}",
        )

    norm_author = author.strip().lower()
    norm_branch = head_ref.strip()
    if norm_author and norm_branch:
        for exemption in config.bot_exemptions:
            if norm_author != exemption.author or norm_branch != exemption.branch:
                continue
            if all(
                any(_matches_path_entry(hit, allowed) for allowed in exemption.paths)
                for hit in protected_hits
            ):
                label = exemption.reason or f"bot-exemption:{exemption.author}:{exemption.branch}"
                return AntiTamperVerdict(
                    ok=True,
                    bypassed=True,
                    protected_hits=protected_hits,
                    bypass_reason=label,
                )

    hit_lines = "\n".join(f"  - {hit}" for hit in protected_hits)
    reason = "\n".join(
        [
            "[Anti-Tamper Gate Blocked] Protected workflow/governance file(s) modified:",
            hit_lines,
            "",
            f"Modifying protected files requires maintainer approval via the "
            f"`{GATE_OVERRIDE_LABEL}` label (or an explicit bot exemption).",
            "If this PR did not intend to alter CI or governance rules, revert them with "
            "`git checkout origin/main -- <files>` and fix the underlying code/test directly.",
            "",
            f"[防篡改门禁提示] 受保护的 CI/门禁文件需由维护者审阅并添加 `{GATE_OVERRIDE_LABEL}` "
            "标签后放行（普通业务代码、文档与单测不会被拦截）：",
            f"1. 若确需改进 CI/门禁规则，请等待维护者审阅并添加 `{GATE_OVERRIDE_LABEL}` 标签；",
            "2. 若为误改，请运行 `git checkout origin/main -- <上述文件>` 还原。",
        ]
    )
    return AntiTamperVerdict(
        ok=False,
        bypassed=False,
        protected_hits=protected_hits,
        reason=reason,
    )


def parse_labels_json(raw_json: str) -> list[str]:
    trimmed = raw_json.strip()
    if not trimmed:
        return []
    parsed = json.loads(trimmed)
    if not isinstance(parsed, list):
        raise ValueError("--labels-json / PR_LABELS_JSON must be a JSON array")
    labels: list[str] = []
    for item in parsed:
        if isinstance(item, str):
            labels.append(item)
        elif isinstance(item, dict) and isinstance(item.get("name"), str):
            labels.append(item["name"])
    return labels


def collect_changed_paths(
    *,
    base: str = "",
    repo: Path | None = None,
    paths_file: str = "",
    head: str = "HEAD",
) -> list[str]:
    if paths_file:
        text = Path(paths_file).read_text(encoding="utf-8")
        return [line.strip() for line in text.splitlines() if line.strip()]
    if not base:
        raise ValueError("check_anti_tamper: must provide --base <sha> or --paths-file <file>")
    cwd = str(repo) if repo is not None else None
    proc = subprocess.run(
        ["git", "diff", "--name-only", f"{base}...{head}"],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        proc = subprocess.run(
            ["git", "diff", "--name-only", f"{base}..{head}"],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=True,
        )
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Enforce anti-tamper protection on CI workflows and governance files."
    )
    parser.add_argument("--base", default="", help="Base commit SHA for git diff")
    parser.add_argument("--head", default="HEAD", help="Head commit SHA (default: HEAD)")
    parser.add_argument("--repo", default=".", help="Repository root directory (default: .)")
    parser.add_argument(
        "--paths-file",
        default="",
        help="File containing newline-delimited changed paths (alternative to --base)",
    )
    parser.add_argument(
        "--protected-paths",
        default="",
        help="Comma-separated extra protected exact paths or prefixes ending with '/'",
    )
    parser.add_argument(
        "--config",
        "--protected-paths-file",
        dest="config_file",
        default="",
        help="Path to JSON or newline-delimited anti-tamper config file",
    )
    parser.add_argument(
        "--event",
        default=os.environ.get("GITHUB_EVENT_NAME", "pull_request"),
        help="GitHub Actions event name",
    )
    parser.add_argument(
        "--labels-json",
        default=os.environ.get("PR_LABELS_JSON", "[]"),
        help="JSON array of PR label strings or {name: ...} objects",
    )
    parser.add_argument(
        "--author",
        default=os.environ.get("PR_AUTHOR", ""),
        help="PR author login",
    )
    parser.add_argument(
        "--head-ref",
        default=os.environ.get("PR_HEAD_REF", os.environ.get("GITHUB_HEAD_REF", "")),
        help="PR head branch name",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    config = load_anti_tamper_config(
        protected_paths=args.protected_paths,
        config_file=args.config_file,
    )
    changed_paths = collect_changed_paths(
        base=args.base,
        repo=Path(args.repo).resolve(),
        paths_file=args.paths_file,
        head=args.head,
    )
    labels = parse_labels_json(args.labels_json)
    verdict = evaluate_anti_tamper(
        changed_paths=changed_paths,
        labels=labels,
        event_name=args.event,
        author=args.author,
        head_ref=args.head_ref,
        config=config,
    )
    if not verdict.ok:
        print(verdict.reason, file=sys.stderr)
        return 1
    if verdict.bypassed:
        print(
            f"Anti-Tamper Gate: bypassed via `{verdict.bypass_reason}` "
            f"({len(verdict.protected_hits)} protected file(s))."
        )
    else:
        print(
            f"Anti-Tamper Gate: passed ({len(changed_paths)} changed file(s) checked, "
            "no protected gate touched)."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
