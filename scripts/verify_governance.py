#!/usr/bin/env python3
"""Mechanical governance gate for the fermix-lang/.github control plane."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

REQUIRED_FILES: tuple[str, ...] = (
    "LICENSE",
    "LICENSE-MULAN",
    "README.md",
    "AGENTS.md",
    "GOVERNANCE.md",
    "CONTRIBUTING.md",
    "CODE_OF_CONDUCT.md",
    "SECURITY.md",
    "SUPPORT.md",
    "TRADEMARK.md",
    "FUNDING.yml",
    "PULL_REQUEST_TEMPLATE.md",
    ".gitattributes",
    "profile/README.md",
    "profile/README.zh-CN.md",
    "governance/doc-tavern/README.md",
    "governance/doc-tavern/SOP.md",
    "governance/doc-tavern/DOMAIN_PLUGINS.md",
    "governance/doc-tavern/RUBRIC.md",
    "governance/doc-tavern/personas/00_dispatch_router.md",
    "governance/doc-tavern/personas/01_tavern_keeper.md",
    "governance/doc-tavern/personas/02_novice_reader.md",
    "governance/doc-tavern/personas/03_systems_veteran.md",
    "governance/doc-tavern/personas/04_rust_integrator.md",
    "governance/doc-tavern/personas/05_hn_red_team.md",
    "governance/doc-tavern/personas/06_meta_governance_critic.md",
    "governance/doc-tavern/personas/07_fact_checker.md",
    "governance/doc-tavern/personas/08_cicd_test_entropy_critic.md",
    "governance/doc-tavern/personas/12_abi_binary_layout_auditor.md",
    "governance/doc-tavern/personas/13_crypto_pq_gm_interop_auditor.md",
    "governance/doc-tavern/personas/14_capability_privilege_boundary_auditor.md",
    "governance/doc-tavern/personas/15_formal_spec_code_alignment_auditor.md",
    "governance/doc-tavern/personas/16_embedded_kernel_host_integrator.md",
    "scripts/sync_org_profile.py",
    "scripts/sync_issue_checklist.py",
    "scripts/sync_roadmap_drift.py",
    "scripts/sync_agent_labels.py",
    "scripts/sync_cross_repo_pins.py",
    "scripts/sync_pin_drift.py",
    "scripts/pr_refresh_policy.py",
    "scripts/trae_hook_guard.py",
    "scripts/verify_docs.py",
    "scripts/verify_governance.py",
    ".github/actions/actionlint/action.yml",
    ".github/workflows/_reusable-release.yml",
    ".github/workflows/ci.yml",
    ".github/workflows/ci-refresh-open-prs.yml",
    ".github/workflows/org-sync.yml",
    ".github/workflows/notify-org-sync.yml",
    ".github/workflows/pr-governance.yml",
    ".github/workflows/sync-agent-labels.yml",
    ".github/workflows/sync-cross-repo-pins.yml",
    ".github/workflows/sync-issue-checklist.yml",
    ".github/dependabot.yml",
)

PROFILE_FILES: tuple[str, ...] = (
    "profile/README.md",
    "profile/README.zh-CN.md",
)

VALID_TRAE_HOOK_EVENTS: frozenset[str] = frozenset(
    {
        "SessionStart",
        "SessionEnd",
        "UserPromptSubmit",
        "PreToolUse",
        "PostToolUse",
        "PostToolUseFailure",
        "Stop",
        "SubagentStart",
        "SubagentStop",
        "PreCompact",
        "Notification",
    }
)

START_MARKER = "<!-- AUTO:START -->"
END_MARKER = "<!-- AUTO:END -->"
USES_RE = re.compile(r"^\s*-?\s*uses:\s*([^\s#]+)")
SHA_PIN_RE = re.compile(r"^[^@]+@(?:[0-9a-f]{40}|[0-9a-f]{64})$")
CONVENTIONAL_TITLE_RE = re.compile(
    r"^(feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)(\([a-z0-9._/-]+\))?!?: .+"
)
TRACKING_REQUIRED_TYPES: frozenset[str] = frozenset({"feat", "fix", "perf"})
TRACKING_REF_RE = re.compile(
    r"(?im)(?:"
    r"\b(?:Refs|Ref|Part\s+of|Closes|Close|Fixes|Fix|Relates\s+to)\s*:?\s*"
    r"(?:fermix-lang/[A-Za-z0-9_.-]+)?#\d+\b"
    r"|^\s*(?:Check|Done|Checklist)\s*:\s*.+$"
    r"|\((?:fermix-lang/[A-Za-z0-9_.-]+)?#\d+\)"
    r"|https://github\.com/fermix-lang/[A-Za-z0-9_.-]+/(?:issues|discussions)/\d+"
    r"|^\s*Tracking\s*:\s*none\b"
    r")"
)
FORBIDDEN_BRAND_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("stale Qedium org reference", re.compile(r"\bQedium\b")),
    ("stale personal repo URL", re.compile(r"3y3y3y-huaiji/fermix")),
)


def check_required_and_forbidden_files(root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    for rel in REQUIRED_FILES:
        if not (root / rel).is_file():
            errors.append(f"Missing required control-plane file: {rel}")
    if (root / "TODO.md").exists():
        errors.append("Root TODO.md is forbidden (track work in GitHub Issues/Discussions).")
    return errors


def check_profile_markers(root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    for rel in PROFILE_FILES:
        path = root / rel
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        start_idx = text.find(START_MARKER)
        end_idx = text.find(END_MARKER)
        if start_idx == -1 or end_idx == -1 or end_idx < start_idx:
            errors.append(f"{rel}: missing or misordered {START_MARKER} .. {END_MARKER} markers")
    return errors


ACTION_TAG_COMMENT_RE = re.compile(r"#\s*(v[0-9][0-9A-Za-z.\-_]*)\s*$")
TOP_LEVEL_PERMISSIONS_RE = re.compile(r"(?m)^permissions:[ \t]*(?:\S|$)")
RUNS_ON_RE = re.compile(r"(?m)^[ \t]*runs-on:[ \t]*\S")
TIMEOUT_MINUTES_RE = re.compile(r"(?m)^[ \t]*timeout-minutes:[ \t]*\d+")
PULL_REQUEST_TARGET_RE = re.compile(
    r"(?:^|\n)[ \t]*(?:-[ \t]*)?pull_request_target[ \t]*(?::|$)"
)
CHECKOUT_ACTION_RE = re.compile(r"(?:^|/)checkout@")
PERSIST_CRED_FALSE_RE = re.compile(r"persist-credentials:[ \t]*false")

TagMap = tuple[dict[str, str], dict[str, str]]
TagFetcher = Callable[[str], TagMap | None]


def _strip_yaml_comments(text: str) -> str:
    return re.sub(r"(?m)^[ \t]*#.*", "", text)


def _extract_step_block(lines: list[str], start_idx: int) -> str:
    key_col = lines[start_idx].index("uses:")
    out: list[str] = []
    for line in lines[start_idx + 1 :]:
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" \t"))
        if indent < key_col:
            break
        out.append(line)
    return "\n".join(out)


def _fetch_upstream_tags(repo: str) -> TagMap | None:
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"}
    try:
        proc = subprocess.run(
            ["git", "ls-remote", "--tags", f"https://github.com/{repo}"],
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    by_tag: dict[str, str] = {}
    tag_of_sha: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        parts = line.split("\t", 1)
        if len(parts) != 2:
            continue
        sha, ref_name = parts
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            continue
        match = re.match(r"^refs/tags/(.+?)(\^\{\})?$", ref_name)
        if not match:
            continue
        tag, is_deref = match.group(1), bool(match.group(2))
        if is_deref or tag not in by_tag:
            by_tag[tag] = sha
            tag_of_sha.setdefault(sha, tag)
    return by_tag, tag_of_sha


def _major_tag(tag: str) -> str:
    match = re.match(r"^(v\d+)", tag)
    return match.group(1) if match else tag


def verify_action_tag_pins(
    tasks: list[tuple[str, int, str, str, str]],
    fetcher: TagFetcher = _fetch_upstream_tags,
) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    cache: dict[str, TagMap | None] = {}

    for rel, lineno, repo, pin, tag in tasks:
        if repo not in cache:
            cache[repo] = fetcher(repo)
        info = cache[repo]
        if info is None:
            warnings.append(
                f"{rel}:{lineno}: skipped upstream tag check for `{repo}` (network unavailable)"
            )
            continue
        by_tag, tag_of_sha = info
        exact = by_tag.get(tag)
        if exact is not None:
            if exact == pin:
                continue
            actual = tag_of_sha.get(pin)
            if actual is None:
                errors.append(
                    f"{rel}:{lineno}: `{repo}@{pin[:12]}...` is not any published tag commit "
                    f"on `{repo}` (comment claims `{tag}`)"
                )
            elif _major_tag(actual) == _major_tag(tag):
                warnings.append(
                    f"{rel}:{lineno}: `{repo}` pin resolves to `{actual}` "
                    f"while comment says `{tag}`"
                )
            else:
                errors.append(
                    f"{rel}:{lineno}: `{repo}` pin resolves to `{actual}`, "
                    f"mismatching major of comment `{tag}`"
                )
            continue

        actual = tag_of_sha.get(pin)
        if actual is not None:
            errors.append(
                f"{rel}:{lineno}: tag `{tag}` does not exist on `{repo}`; "
                f"pin resolves to `{actual}`"
            )
        else:
            warnings.append(
                f"{rel}:{lineno}: could not verify tag `{tag}` or pin "
                f"`{pin[:12]}...` on `{repo}`"
            )
    return errors, warnings


def check_actions_sha_pinning(
    root: Path = ROOT,
    *,
    skip_pin_check: bool | None = None,
    tag_fetcher: TagFetcher = _fetch_upstream_tags,
) -> list[str]:
    errors: list[str] = []
    wf_dir = root / ".github" / "workflows"
    if not wf_dir.is_dir():
        return ["Missing .github/workflows/ directory."]

    if skip_pin_check is None:
        skip_pin_check = os.environ.get("SKIP_PIN_CHECK") == "1"

    pin_tasks: list[tuple[str, int, str, str, str]] = []

    for yml in sorted(wf_dir.glob("*.yml")):
        rel = yml.relative_to(root).as_posix()
        text = yml.read_text(encoding="utf-8")
        stripped = _strip_yaml_comments(text)

        if not TOP_LEVEL_PERMISSIONS_RE.search(stripped):
            errors.append(f"{rel}: missing explicit top-level `permissions:` block")
        if RUNS_ON_RE.search(stripped) and not TIMEOUT_MINUTES_RE.search(stripped):
            errors.append(f"{rel}: jobs using `runs-on:` must declare `timeout-minutes:`")
        if PULL_REQUEST_TARGET_RE.search(stripped):
            errors.append(f"{rel}: `pull_request_target` is forbidden by supply-chain governance")

        lines = text.splitlines()
        for idx, line in enumerate(lines):
            lineno = idx + 1
            if line.lstrip().startswith("#"):
                continue
            match = USES_RE.match(line)
            if match is None:
                continue
            target = match.group(1)
            if target.startswith("./"):
                continue
            if not SHA_PIN_RE.match(target):
                errors.append(
                    f"{rel}:{lineno}: GitHub Action `{target}` must be pinned to a "
                    "40-char (SHA-1) or 64-char (SHA-256) commit SHA"
                )
                continue

            if CHECKOUT_ACTION_RE.search(target):
                step_body = _extract_step_block(lines, idx)
                if not PERSIST_CRED_FALSE_RE.search(step_body):
                    errors.append(
                        f"{rel}:{lineno}: `{target}` step must explicitly set "
                        "`persist-credentials: false`"
                    )

            tag_match = ACTION_TAG_COMMENT_RE.search(line)
            if tag_match and not skip_pin_check:
                action_path, pin = target.rsplit("@", 1)
                parts = action_path.split("/")
                if len(parts) >= 2 and len(pin) == 40:
                    pin_tasks.append(
                        (rel, lineno, f"{parts[0]}/{parts[1]}", pin, tag_match.group(1))
                    )

    if pin_tasks and not skip_pin_check:
        pin_errors, pin_warnings = verify_action_tag_pins(pin_tasks, fetcher=tag_fetcher)
        for warning in pin_warnings:
            print(f"Governance warning: {warning}", file=sys.stderr)
        errors.extend(pin_errors)

    return errors


def validate_trae_hooks(
    repo_root: Path = ROOT,
    *,
    require_present: bool = False,
) -> list[str]:
    """Validate `.trae/hooks.json` schema when present (or required in full CI checkouts)."""
    hooks_path = repo_root / ".trae" / "hooks.json"
    rel = ".trae/hooks.json"
    if not hooks_path.is_file():
        if require_present:
            return [f"{rel}: missing required Trae hook configuration in full CI checkout"]
        return []

    try:
        data = json.loads(hooks_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"{rel}: failed to parse JSON ({exc})"]

    if not isinstance(data, dict):
        return [f"{rel}: root JSON value must be an object"]

    errors: list[str] = []
    version = data.get("version")
    if isinstance(version, bool) or version != 1:
        errors.append(f"{rel}: `version` must be integer `1`")

    hooks = data.get("hooks")
    if not isinstance(hooks, dict) or not hooks:
        errors.append(f"{rel}: `hooks` must be a non-empty object")
        return errors

    for event_name, groups in hooks.items():
        if event_name not in VALID_TRAE_HOOK_EVENTS:
            errors.append(f"{rel}: invalid hook event `{event_name}`")
            continue
        if not isinstance(groups, list) or not groups:
            errors.append(f"{rel}: event `{event_name}` must map to a non-empty list of groups")
            continue
        for g_idx, group in enumerate(groups):
            g_label = f"{rel}: hooks.{event_name}[{g_idx}]"
            if not isinstance(group, dict):
                errors.append(f"{g_label} must be an object")
                continue
            if event_name == "Stop":
                loop_limit = group.get("loop_limit")
                if (
                    isinstance(loop_limit, bool)
                    or not isinstance(loop_limit, int)
                    or loop_limit <= 0
                ):
                    errors.append(f"{g_label} must declare a positive integer `loop_limit`")
            entries = group.get("hooks")
            if not isinstance(entries, list) or not entries:
                errors.append(f"{g_label}.hooks must be a non-empty list")
                continue
            for h_idx, entry in enumerate(entries):
                h_label = f"{g_label}.hooks[{h_idx}]"
                if not isinstance(entry, dict):
                    errors.append(f"{h_label} must be an object")
                    continue
                cmd = entry.get("command")
                if not isinstance(cmd, str) or not cmd.strip():
                    errors.append(f"{h_label} must declare a non-empty string `command`")
                if "timeout" in entry and entry["timeout"] is not None:
                    timeout = entry["timeout"]
                    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
                        errors.append(f"{h_label}.timeout must be a positive integer")

    return errors


def check_brand_hygiene(root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    for ext in ("*.md", "*.yml", "*.yaml", "*.py"):
        for path in sorted(root.rglob(ext)):
            rel = path.relative_to(root).as_posix()
            if rel.startswith(".git/") or rel == "scripts/verify_governance.py":
                continue
            text = path.read_text(encoding="utf-8")
            for label, pattern in FORBIDDEN_BRAND_PATTERNS:
                for match in pattern.finditer(text):
                    lineno = text.count("\n", 0, match.start()) + 1
                    errors.append(f"{rel}:{lineno}: forbidden {label}")
    return errors


HUMAN_FAST_TRACK_LABEL = "human:fast-track"


def parse_pr_labels(raw_labels: str) -> set[str]:
    return {lbl.strip() for lbl in raw_labels.split(",") if lbl.strip()}


def check_pr_metadata(
    pr_title: str,
    pr_body: str,
    pr_author: str = "",
    pr_labels: set[str] | None = None,
) -> list[str]:
    if pr_author.strip() == "dependabot[bot]":
        return []
    if pr_labels and HUMAN_FAST_TRACK_LABEL in pr_labels:
        return []
    errors: list[str] = []
    title = pr_title.strip()
    title_match = CONVENTIONAL_TITLE_RE.match(title) if title else None
    if title and title_match is None:
        errors.append(
            f"PR title `{title}` must follow English Conventional Commits "
            "(e.g. `docs(profile): ...`)."
        )
    if pr_body:
        details_zh_match = re.search(
            r"(?ms)^\s*<details\b[^>]*>\s*<summary>\s*简体中文\s*</summary>.*?</details>",
            pr_body,
        )
        legacy_zh_match = re.search(r"(?m)^##\s+简体中文\s*$", pr_body)
        zh_match = details_zh_match or legacy_zh_match
        if zh_match is None:
            errors.append(
                "PR body must include a `<details><summary>简体中文</summary>` section "
                "(or legacy `## 简体中文` heading) before `## Summary`."
            )
        if "## Summary" not in pr_body:
            errors.append("PR body must include an English `## Summary` section.")
        elif zh_match is not None:
            en_pos = pr_body.index("## Summary")
            if zh_match.start() > en_pos:
                errors.append(
                    "PR body must place `<details><summary>简体中文</summary>` "
                    "(or legacy `## 简体中文`) before `## Summary`."
                )
        if "## Verification" not in pr_body or "- [" not in pr_body:
            errors.append("PR body must include a `## Verification` checklist with checkboxes.")

        if title_match is not None and title_match.group(1) in TRACKING_REQUIRED_TYPES:
            combined = f"{title}\n{pr_body}"
            if not TRACKING_REF_RE.search(combined):
                errors.append(
                    "PRs with type `feat`, `fix`, or `perf` must reference a tracking Issue "
                    "(e.g. `Refs: #123`, `Refs fermix-lang/fermix#123`, `Fixes #123`, "
                    "`Check: #123 keyword`) or explicitly declare `Tracking: none`."
                )
    return errors


DOMINO_PUSH_PATHS_RE = re.compile(
    r"(?ms)^on:\s*\n(?:.*?\n)*?\s{2}push:\s*\n(?:\s{4}.*\n)*?\s{4}(?:paths|paths-ignore):"
)
CONCURRENCY_HEADER_RE = re.compile(r"^([ \t]*)concurrency:[ \t]*(?:#.*)?$")
CANCEL_IN_PROGRESS_FALSE_RE = re.compile(
    r"(?m)^[ \t]+cancel-in-progress:[ \t]*false(?:[ \t]*#.*)?$"
)
CANCEL_IN_PROGRESS_TRUE_RE = re.compile(
    r"(?m)^[ \t]+cancel-in-progress:[ \t]*true(?:[ \t]*#.*)?$"
)


def _extract_concurrency_blocks(text: str) -> list[str]:
    """Extract indented body blocks for all `concurrency:` mappings in YAML text."""
    lines = _strip_yaml_comments(text).splitlines()
    blocks: list[str] = []
    idx = 0
    while idx < len(lines):
        match = CONCURRENCY_HEADER_RE.match(lines[idx])
        if match is None:
            idx += 1
            continue
        header_indent = len(match.group(1))
        idx += 1
        body: list[str] = []
        while idx < len(lines):
            line = lines[idx]
            if not line.strip():
                idx += 1
                continue
            indent = len(line) - len(line.lstrip(" \t"))
            if indent <= header_indent:
                break
            body.append(line)
            idx += 1
        blocks.append("\n".join(body))
    return blocks


def check_domino_refresh_contract(repo_root: Path | None = None) -> list[str]:
    """Ensure caller ci-refresh-open-prs.yml does not block Domino refresh."""
    root = ROOT if repo_root is None else repo_root
    wf_path = root / ".github" / "workflows" / "ci-refresh-open-prs.yml"
    if not wf_path.is_file():
        return []
    text = wf_path.read_text(encoding="utf-8")
    if "fermix-lang/.github/.github/workflows/ci-refresh-open-prs.yml@" not in text:
        return []
    errors: list[str] = []
    if DOMINO_PUSH_PATHS_RE.search(text):
        errors.append(
            ".github/workflows/ci-refresh-open-prs.yml must not declare `paths:` or "
            "`paths-ignore:` under `on.push:` because ordinary merges must trigger "
            "Domino single-head PR refresh."
        )
    if (
        "ci_bot_token: ${{ secrets.CI_BOT_TOKEN }}" in text
        and "FERMIX_ORG_SYNC_TOKEN" not in text
    ):
        errors.append(
            ".github/workflows/ci-refresh-open-prs.yml must include "
            "`FERMIX_ORG_SYNC_TOKEN` fallback for `ci_bot_token` "
            "(`${{ secrets.CI_BOT_TOKEN || secrets.FERMIX_ORG_SYNC_TOKEN }}`)."
        )
    concurrency_blocks = _extract_concurrency_blocks(text)
    if not concurrency_blocks:
        errors.append(
            ".github/workflows/ci-refresh-open-prs.yml must declare a `concurrency:` "
            "block with `cancel-in-progress: false` so consecutive merges serialize "
            "instead of cancelling Domino PR refresh."
        )
    elif any(CANCEL_IN_PROGRESS_TRUE_RE.search(blk) for blk in concurrency_blocks):
        errors.append(
            ".github/workflows/ci-refresh-open-prs.yml must set `cancel-in-progress: false` "
            "(found `cancel-in-progress: true`, which cancels in-flight Domino PR refreshes)."
        )
    elif not any(CANCEL_IN_PROGRESS_FALSE_RE.search(blk) for blk in concurrency_blocks):
        errors.append(
            ".github/workflows/ci-refresh-open-prs.yml `concurrency:` block must explicitly "
            "set `cancel-in-progress: false`."
        )
    return errors


def main() -> int:
    args = sys.argv[1:]
    pr_only = "--pr-only" in args
    check_pr = "--check-pr" in args or pr_only
    check_workflows = "--check-workflows" in args

    all_errors: list[str] = []
    if check_workflows:
        wf_idx = args.index("--check-workflows")
        target_root = (
            Path(args[wf_idx + 1]).resolve()
            if wf_idx + 1 < len(args) and not args[wf_idx + 1].startswith("--")
            else Path.cwd()
        )
        if (target_root / ".github" / "workflows").is_dir():
            all_errors.extend(check_actions_sha_pinning(target_root))
            all_errors.extend(check_domino_refresh_contract(target_root))
        all_errors.extend(validate_trae_hooks(target_root))
    elif not pr_only:
        all_errors.extend(check_required_and_forbidden_files())
        all_errors.extend(check_profile_markers())
        all_errors.extend(check_actions_sha_pinning())
        all_errors.extend(check_brand_hygiene())
        all_errors.extend(
            validate_trae_hooks(require_present=os.environ.get("GITHUB_ACTIONS") == "true")
        )
    if check_pr:
        all_errors.extend(
            check_pr_metadata(
                pr_title=os.environ.get("PR_TITLE", ""),
                pr_body=os.environ.get("PR_BODY", ""),
                pr_author=os.environ.get("PR_AUTHOR", ""),
                pr_labels=parse_pr_labels(os.environ.get("PR_LABELS", "")),
            )
        )

    if all_errors:
        print("Governance check FAILED:", file=sys.stderr)
        for err in all_errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    if pr_only:
        print("PR governance check PASSED.")
    else:
        print(
            "Governance check PASSED: dual licenses, bilingual org profiles, AUTO markers, "
            "SHA-pinned Actions, and clean fermix-lang branding."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
