#!/usr/bin/env python3
"""Mechanical governance gate for the fermix-lang/.github control plane."""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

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
    r"\b(?:Refs|Ref|Part\s+of|Closes|Close|Fixes|Fix|Resolves|Resolve|Relates\s+to)\s*:?\s*"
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
PULL_REQUEST_TARGET_RE = re.compile(r"(?:^|\n)[ \t]*(?:-[ \t]*)?pull_request_target[ \t]*(?::|$)")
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
    unique_repos = list(dict.fromkeys(repo for _, _, repo, _, _ in tasks))
    if len(unique_repos) > 1 and fetcher is _fetch_upstream_tags:
        with ThreadPoolExecutor(max_workers=min(8, len(unique_repos))) as pool:
            fetched = list(pool.map(fetcher, unique_repos))
        cache.update(zip(unique_repos, fetched, strict=True))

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
                f"{rel}:{lineno}: could not verify tag `{tag}` or pin `{pin[:12]}...` on `{repo}`"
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


def _validate_trae_hook_policy_file(repo_root: Path) -> list[str]:
    """Validate `scripts/trae_hook_policy.json` when present using the canonical parser."""
    policy_path = repo_root / "scripts" / "trae_hook_policy.json"
    if not policy_path.is_file():
        return []
    guard_path = Path(__file__).resolve().parent / "trae_hook_guard.py"
    spec = importlib.util.spec_from_file_location("_fermix_trae_hook_guard", guard_path)
    if spec is None or spec.loader is None:
        return ["scripts/trae_hook_policy.json: unable to load canonical trae_hook_guard.py"]
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    try:
        raw = json.loads(policy_path.read_text(encoding="utf-8"))
        mod.parse_policy_dict(raw)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        return [f"scripts/trae_hook_policy.json: invalid policy ({exc})"]
    return []


def check_trae_hook_guard_sync(target_root: Path, canonical_root: Path = ROOT) -> list[str]:
    """Verify a child repository mirrors the canonical hook engine and has a valid policy JSON."""
    errors: list[str] = []
    canonical_guard = canonical_root / "scripts" / "trae_hook_guard.py"
    target_guard = target_root / "scripts" / "trae_hook_guard.py"
    target_policy = target_root / "scripts" / "trae_hook_policy.json"
    if not canonical_guard.is_file():
        return ["Missing canonical scripts/trae_hook_guard.py in control plane."]
    if not target_guard.is_file():
        errors.append("Missing scripts/trae_hook_guard.py (expected mirror of .github core).")
    else:
        canon_hash = hashlib.sha256(canonical_guard.read_bytes()).hexdigest()
        target_hash = hashlib.sha256(target_guard.read_bytes()).hexdigest()
        if canon_hash != target_hash:
            errors.append(
                f"scripts/trae_hook_guard.py ({target_hash[:12]}) drifted from canonical "
                f"fermix-lang/.github engine ({canon_hash[:12]})."
            )
    if not target_policy.is_file():
        errors.append("Missing required declarative scripts/trae_hook_policy.json.")
    else:
        errors.extend(_validate_trae_hook_policy_file(target_root))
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


TRADEMARK_POLICY_URL = "https://github.com/fermix-lang/.github/blob/main/TRADEMARK.md"
BARE_DUAL_LICENSE_RE = re.compile(r"Apache-2\.0\s+OR\s+MulanPSL-2\.0")
LICENSE_HYGIENE_ROOT_FILES: tuple[str, ...] = (
    "TRADEMARK.md",
    "README.md",
    "README.zh-CN.md",
    "SECURITY.md",
    "CONTRIBUTING.md",
    "CONTRIBUTING.en.md",
    "CITATION.cff",
    "GOVERNANCE.md",
    "profile/README.md",
    "profile/README.zh-CN.md",
)
SKIP_PACKAGE_JSON_DIRS: frozenset[str] = frozenset(
    {".git", "node_modules", ".fermix-control-plane"}
)


def check_license_and_trademark_hygiene(root: Path = ROOT) -> list[str]:
    """Enforce full dual-license SPDX expression and child-repo trademark policy links."""
    errors: list[str] = []
    targets: list[Path] = []
    seen: set[Path] = set()

    for rel in LICENSE_HYGIENE_ROOT_FILES:
        path = root / rel
        if path.is_file():
            targets.append(path)
            seen.add(path)

    for pkg_path in sorted(root.rglob("package.json")):
        rel_parts = pkg_path.relative_to(root).parts
        if any(part in SKIP_PACKAGE_JSON_DIRS for part in rel_parts):
            continue
        if pkg_path.is_file() and pkg_path not in seen:
            targets.append(pkg_path)
            seen.add(pkg_path)

    for path in targets:
        rel = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8")
        for match in BARE_DUAL_LICENSE_RE.finditer(text):
            lineno = text.count("\n", 0, match.start()) + 1
            errors.append(
                f"{rel}:{lineno}: bare `Apache-2.0 OR MulanPSL-2.0` is missing "
                "`WITH LLVM-exception` (use `Apache-2.0 WITH LLVM-exception OR MulanPSL-2.0`)"
            )

    readme = root / "README.md"
    trademark = root / "TRADEMARK.md"
    if readme.is_file() and not trademark.is_file():
        for rel in ("README.md", "README.zh-CN.md"):
            doc = root / rel
            if not doc.is_file():
                continue
            text = doc.read_text(encoding="utf-8")
            if TRADEMARK_POLICY_URL not in text:
                errors.append(
                    f"{rel}: child repository must link to org trademark policy "
                    f"({TRADEMARK_POLICY_URL})"
                )

    return errors


HUMAN_FAST_TRACK_LABEL = "human:fast-track"


def parse_pr_labels(raw_labels: str) -> set[str]:
    return {lbl.strip() for lbl in raw_labels.split(",") if lbl.strip()}


HTML_COMMENT_RE = re.compile(r"<!--[\s\S]*?-->")
CODE_FENCE_RE = re.compile(r"```[\s\S]*?```")
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_CODE_OR_COMMENT_RE = re.compile(r"(```[\s\S]*?```|`[^`\n]+`)|(<!--[\s\S]*?-->)")
PR_PLACEHOLDER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "[TODO]/[TBD]/[FIXME]",
        re.compile(r"\[(?:TODO|TBD|FIXME|Insert\b[^\]]*|待补充|待填写)\]", re.IGNORECASE),
    ),
    ("TBD/FIXME/PLACEHOLDER", re.compile(r"\b(?:TBD|FIXME|PLACEHOLDER)\b")),
    ("Lorem ipsum", re.compile(r"\bLorem ipsum\b", re.IGNORECASE)),
)


def _strip_html_comments(text: str) -> str:
    """Remove HTML comments while leaving fenced and inline code spans untouched."""
    return _CODE_OR_COMMENT_RE.sub(
        lambda m: m.group(1) if m.group(1) is not None else "",
        text,
    )


def _strip_comments_and_code(text: str) -> str:
    cleaned = CODE_FENCE_RE.sub("", text)
    cleaned = INLINE_CODE_RE.sub("", cleaned)
    return HTML_COMMENT_RE.sub("", cleaned)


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
        effective_body = _strip_html_comments(pr_body)
        prose_body = _strip_comments_and_code(pr_body)
        for label, pattern in PR_PLACEHOLDER_PATTERNS:
            if pattern.search(prose_body):
                errors.append(f"PR body contains unresolved placeholder ({label}).")

        details_zh_match = re.search(
            r"(?ms)^\s*<details\b[^>]*>\s*<summary>\s*简体中文\s*</summary>.*?</details>",
            effective_body,
        )
        if details_zh_match is None:
            errors.append(
                "PR body must include a `<details><summary>简体中文</summary>` section "
                "before `## Summary`."
            )
        if "## Summary" not in effective_body:
            errors.append("PR body must include an English `## Summary` section.")
        elif details_zh_match is not None:
            en_pos = effective_body.index("## Summary")
            if details_zh_match.start() > en_pos:
                errors.append(
                    "PR body must place `<details><summary>简体中文</summary>` before `## Summary`."
                )
        if "## Verification" not in effective_body or "- [" not in effective_body:
            errors.append("PR body must include a `## Verification` checklist with checkboxes.")

        if title_match is not None and title_match.group(1) in TRACKING_REQUIRED_TYPES:
            combined = f"{title}\n{effective_body}"
            if not TRACKING_REF_RE.search(combined):
                errors.append(
                    "PRs with type `feat`, `fix`, or `perf` must reference a tracking Issue "
                    "(e.g. `Refs: #123`, `Refs fermix-lang/fermix#123`, `Fixes #123`, "
                    "`Check: #123 keyword`) or explicitly declare `Tracking: none`."
                )
    return errors


AGENT_READY_LABEL = "agent:ready"
IssueFetcher = Callable[[str, int], dict[str, Any] | None]

_ISSUE_TARGET_PATTERN = (
    r"(?:"
    r"https?://github\.com/(?P<url_repo>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/issues/(?P<url_num>\d+)(?!\d)"
    r"|(?P<cross_repo>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#(?P<cross_num>\d+)\b"
    r"|#(?P<bare_num>\d+)\b"
    r")"
)
ISSUE_REF_SCAN_RE = re.compile(
    r"(?:"
    r"https?://github\.com/(?P<url_repo>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/issues/(?P<url_num>\d+)(?!\d)"
    r"|(?<![A-Za-z0-9_./-])(?P<cross_repo>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#(?P<cross_num>\d+)\b"
    r"|(?<![A-Za-z0-9_./-])#(?P<bare_num>\d+)\b"
    r")"
)
CLOSING_REF_RE = re.compile(
    r"(?i)\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)(?:\s*:\s*|\s+)" + _ISSUE_TARGET_PATTERN
)
KEEP_OPEN_REF_RE = re.compile(r"(?i)\bkeep-open(?:\s*:\s*|\s+)" + _ISSUE_TARGET_PATTERN)


def _extract_issue_refs(
    text: str,
    pattern: re.Pattern[str],
    default_repo: str,
) -> list[tuple[str, int]]:
    """Extract ordered, deduplicated ``(repo, issue_number)`` pairs from text."""
    seen: set[tuple[str, int]] = set()
    ordered: list[tuple[str, int]] = []
    for match in pattern.finditer(text):
        url_repo = match.group("url_repo")
        cross_repo = match.group("cross_repo")
        if url_repo is not None:
            ref_repo = url_repo
            issue_num = int(match.group("url_num"))
        elif cross_repo is not None:
            ref_repo = cross_repo
            issue_num = int(match.group("cross_num"))
        else:
            if not default_repo:
                continue
            ref_repo = default_repo
            issue_num = int(match.group("bare_num"))

        if issue_num <= 0:
            continue
        key = (ref_repo.lower(), issue_num)
        if key not in seen:
            seen.add(key)
            ordered.append((ref_repo, issue_num))
    return ordered


def _fetch_github_issue(repo: str, issue_number: int, token: str) -> dict[str, Any] | None:
    """Fetch issue metadata from the GitHub REST API using stdlib urllib."""
    url = f"https://api.github.com/repos/{repo}/issues/{issue_number}"
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "User-Agent": "fermix-lang-governance",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8")
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError):
        return None


def check_agent_ready_closing_refs(
    pr_title: str,
    pr_body: str,
    repo: str = "",
    pr_author: str = "",
    pr_labels: set[str] | None = None,
    github_token: str = "",
    issue_fetcher: IssueFetcher | None = None,
) -> list[str]:
    """Require a GitHub auto-closing keyword for referenced open ``agent:ready`` issues."""
    if pr_author.strip() == "dependabot[bot]":
        return []
    if pr_labels and HUMAN_FAST_TRACK_LABEL in pr_labels:
        return []

    combined = f"{pr_title}\n{_strip_html_comments(pr_body)}"
    default_repo = repo.strip()
    referenced = _extract_issue_refs(combined, ISSUE_REF_SCAN_RE, default_repo)
    if not referenced:
        return []

    covered: set[tuple[str, int]] = set()
    for ref_repo, issue_num in _extract_issue_refs(combined, CLOSING_REF_RE, default_repo):
        covered.add((ref_repo.lower(), issue_num))
    for ref_repo, issue_num in _extract_issue_refs(combined, KEEP_OPEN_REF_RE, default_repo):
        covered.add((ref_repo.lower(), issue_num))

    unclosed = [
        (ref_repo, issue_num)
        for ref_repo, issue_num in referenced
        if (ref_repo.lower(), issue_num) not in covered
    ]
    if not unclosed:
        return []

    fetcher: IssueFetcher
    if issue_fetcher is not None:
        fetcher = issue_fetcher
    else:
        token = github_token.strip()
        if not token:
            print(
                "Governance warning: GITHUB_TOKEN not set; skipping agent:ready closing-ref check.",
                file=sys.stderr,
            )
            return []

        def _default_fetcher(target_repo: str, target_num: int) -> dict[str, Any] | None:
            return _fetch_github_issue(target_repo, target_num, token)

        fetcher = _default_fetcher

    errors: list[str] = []
    for ref_repo, issue_num in unclosed:
        ref_display = (
            f"#{issue_num}"
            if default_repo and ref_repo.lower() == default_repo.lower()
            else f"{ref_repo}#{issue_num}"
        )
        data = fetcher(ref_repo, issue_num)
        if data is None:
            print(
                f"Governance warning: could not fetch issue {ref_display}; "
                "skipping agent:ready closing-ref check.",
                file=sys.stderr,
            )
            continue
        if "pull_request" in data:
            continue
        if data.get("state") != "open":
            continue

        raw_labels = data.get("labels")
        issue_labels: set[str] = set()
        if isinstance(raw_labels, list):
            for item in raw_labels:
                if isinstance(item, dict):
                    name = item.get("name")
                    if isinstance(name, str):
                        issue_labels.add(name)
                elif isinstance(item, str):
                    issue_labels.add(item)

        if AGENT_READY_LABEL in issue_labels:
            errors.append(
                f"PR references open `{AGENT_READY_LABEL}` issue {ref_display} without a GitHub "
                f"auto-closing keyword. Add `Closes {ref_display}` (or `Fixes {ref_display}` / "
                f"`Resolves {ref_display}`) to auto-close it on merge, or add "
                f"`Keep-open: {ref_display}` if this PR is intentionally partial."
            )
    return errors


DOMINO_PUSH_PATHS_RE = re.compile(
    r"(?ms)^on:\s*\n(?:.*?\n)*?\s{2}push:\s*\n(?:\s{4}.*\n)*?\s{4}(?:paths|paths-ignore):"
)
CONCURRENCY_HEADER_RE = re.compile(r"^([ \t]*)concurrency:[ \t]*(?:#.*)?$")
CANCEL_IN_PROGRESS_FALSE_RE = re.compile(
    r"(?m)^[ \t]+cancel-in-progress:[ \t]*false(?:[ \t]*#.*)?$"
)
CANCEL_IN_PROGRESS_TRUE_RE = re.compile(r"(?m)^[ \t]+cancel-in-progress:[ \t]*true(?:[ \t]*#.*)?$")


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
    if "ci_bot_token: ${{ secrets.CI_BOT_TOKEN }}" in text and "FERMIX_ORG_SYNC_TOKEN" not in text:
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



_YAML_SKIP_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".fermix-control-plane",
        ".lake",
        ".mypy_cache",
        ".ruff_cache",
        ".venv",
        "__pycache__",
        "node_modules",
        "target",
    }
)
_YAML_TAB_INDENT_RE = re.compile(r"^[ ]*\t")


def _discover_yaml_files(root: Path) -> list[Path]:
    """Return tracked (or workspace) .yml/.yaml files under *root*, sorted."""
    if (root / ".git").exists():
        proc = subprocess.run(
            ["git", "-C", str(root), "ls-files", "*.yml", "*.yaml"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            found: list[Path] = []
            for rel in proc.stdout.splitlines():
                rel_clean = rel.strip()
                if not rel_clean:
                    continue
                candidate = root / rel_clean
                if candidate.is_file():
                    found.append(candidate)
            return sorted(found)

    files: list[Path] = []
    for ext in ("*.yml", "*.yaml"):
        for candidate in root.rglob(ext):
            if not candidate.is_file():
                continue
            rel_parts = candidate.relative_to(root).parts
            if any(part in _YAML_SKIP_DIRS for part in rel_parts[:-1]):
                continue
            files.append(candidate)
    return sorted(set(files))


def _check_yaml_files_with_pyyaml(root: Path, files: list[Path], yaml_mod: Any) -> list[str]:
    class _UniqueKeySafeLoader(yaml_mod.SafeLoader):  # type: ignore[misc]
        pass

    def _construct_mapping(loader: Any, node: Any, deep: bool = False) -> dict[Any, Any]:
        mapping: dict[Any, Any] = {}
        for key_node, value_node in node.value:
            key = loader.construct_object(key_node, deep=deep)
            if key in mapping:
                raise yaml_mod.constructor.ConstructorError(
                    "while constructing a mapping",
                    node.start_mark,
                    f"found duplicate key {key!r}",
                    key_node.start_mark,
                )
            mapping[key] = loader.construct_object(value_node, deep=deep)
        return mapping

    _UniqueKeySafeLoader.add_constructor(
        yaml_mod.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
        _construct_mapping,
    )

    errors: list[str] = []
    for path in files:
        rel = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), start=1):
            if _YAML_TAB_INDENT_RE.match(line):
                errors.append(
                    f"{rel}:{lineno}: leading tab character in YAML indentation is forbidden"
                )
                break
        try:
            docs = list(yaml_mod.load_all(text, Loader=_UniqueKeySafeLoader))
        except Exception as exc:
            msg = " | ".join(part.strip() for part in str(exc).splitlines() if part.strip())
            errors.append(f"{rel}: YAML syntax/duplicate-key error: {msg}")
            continue

        if rel.startswith(".github/workflows/"):
            if not docs or not isinstance(docs[0], dict):
                errors.append(f"{rel}: workflow root document must be a YAML mapping")
            else:
                doc = docs[0]
                if "jobs" not in doc:
                    errors.append(f"{rel}: workflow is missing top-level `jobs` key")
                if "on" not in doc and True not in doc:
                    errors.append(f"{rel}: workflow is missing top-level `on` key")
    return errors


def check_yaml_syntax(root: Path = ROOT) -> list[str]:
    """Validate all .yml/.yaml files under *root* for syntax, duplicate keys, and tab indents."""
    files = _discover_yaml_files(root)
    if not files:
        return []

    try:
        yaml_mod: Any = importlib.import_module("yaml")
    except ModuleNotFoundError:
        sys_py = Path("/usr/bin/python3")
        if sys_py.is_file() and Path(sys.executable).resolve() != sys_py.resolve():
            helper = (
                "import json, sys; from pathlib import Path; "
                f"sys.path.insert(0, {str(Path(__file__).resolve().parent)!r}); "
                "import verify_governance as vg; "
                "print(json.dumps(vg.check_yaml_syntax(Path(sys.argv[1]))))"
            )
            proc = subprocess.run(
                [str(sys_py), "-c", helper, str(root)],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                loaded = json.loads(proc.stdout)
                if isinstance(loaded, list):
                    return [str(item) for item in loaded]
        return [
            "PyYAML is not installed in the active Python environment; "
            "cannot run full-repository YAML static syntax validation."
        ]

    return _check_yaml_files_with_pyyaml(root, files, yaml_mod)


def main() -> int:
    args = sys.argv[1:]
    pr_only = "--pr-only" in args
    check_pr = "--check-pr" in args or pr_only
    check_workflows = "--check-workflows" in args
    check_hook_sync = "--check-hook-sync" in args
    repo_hygiene = "--repo-hygiene" in args
    check_yaml = "--check-yaml" in args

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
        all_errors.extend(_validate_trae_hook_policy_file(target_root))
    if check_hook_sync:
        sync_idx = args.index("--check-hook-sync")
        sync_root = (
            Path(args[sync_idx + 1]).resolve()
            if sync_idx + 1 < len(args) and not args[sync_idx + 1].startswith("--")
            else Path.cwd()
        )
        all_errors.extend(check_trae_hook_guard_sync(sync_root))
    if check_yaml:
        yaml_idx = args.index("--check-yaml")
        yaml_root = (
            Path(args[yaml_idx + 1]).resolve()
            if yaml_idx + 1 < len(args) and not args[yaml_idx + 1].startswith("--")
            else Path.cwd()
        )
        all_errors.extend(check_yaml_syntax(yaml_root))
    if repo_hygiene:
        rh_idx = args.index("--repo-hygiene")
        rh_root = (
            Path(args[rh_idx + 1]).resolve()
            if rh_idx + 1 < len(args) and not args[rh_idx + 1].startswith("--")
            else Path.cwd()
        )
        all_errors.extend(check_license_and_trademark_hygiene(rh_root))
    elif not check_workflows and not check_hook_sync and not pr_only and not check_yaml:
        all_errors.extend(check_required_and_forbidden_files())
        all_errors.extend(check_profile_markers())
        all_errors.extend(check_actions_sha_pinning())
        all_errors.extend(check_yaml_syntax(ROOT))
        all_errors.extend(check_brand_hygiene())
        all_errors.extend(check_license_and_trademark_hygiene())
        all_errors.extend(
            validate_trae_hooks(require_present=os.environ.get("GITHUB_ACTIONS") == "true")
        )
        all_errors.extend(_validate_trae_hook_policy_file(ROOT))
    if check_pr:
        pr_title = os.environ.get("PR_TITLE", "")
        pr_body = os.environ.get("PR_BODY", "")
        pr_author = os.environ.get("PR_AUTHOR", "")
        pr_labels = parse_pr_labels(os.environ.get("PR_LABELS", ""))
        all_errors.extend(
            check_pr_metadata(
                pr_title=pr_title,
                pr_body=pr_body,
                pr_author=pr_author,
                pr_labels=pr_labels,
            )
        )
        all_errors.extend(
            check_agent_ready_closing_refs(
                pr_title=pr_title,
                pr_body=pr_body,
                repo=os.environ.get("GITHUB_REPOSITORY", ""),
                pr_author=pr_author,
                pr_labels=pr_labels,
                github_token=os.environ.get("GITHUB_TOKEN", ""),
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
