#!/usr/bin/env python3
"""Mechanical governance gate for the fermix-lang/.github control plane."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

REQUIRED_FILES: tuple[str, ...] = (
    "LICENSE",
    "LICENSE-MULAN",
    "README.md",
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
    "scripts/sync_org_profile.py",
    "scripts/sync_issue_checklist.py",
    "scripts/sync_roadmap_drift.py",
    "scripts/pr_refresh_policy.py",
    "scripts/verify_docs.py",
    "scripts/verify_governance.py",
    ".github/actions/actionlint/action.yml",
    ".github/workflows/ci.yml",
    ".github/workflows/ci-refresh-open-prs.yml",
    ".github/workflows/org-sync.yml",
    ".github/workflows/notify-org-sync.yml",
    ".github/workflows/pr-governance.yml",
    ".github/workflows/sync-issue-checklist.yml",
    ".github/dependabot.yml",
)

PROFILE_FILES: tuple[str, ...] = (
    "profile/README.md",
    "profile/README.zh-CN.md",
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
    r"\b(?:Refs|Ref|Part\s+of|Closes|Close|Fixes|Fix|Relates\s+to)\s*:?\s*#\d+\b"
    r"|^\s*(?:Check|Done|Checklist)\s*:\s*.+$"
    r"|\(#\d+\)"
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


def check_actions_sha_pinning(root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    wf_dir = root / ".github" / "workflows"
    if not wf_dir.is_dir():
        return ["Missing .github/workflows/ directory."]

    for yml in sorted(wf_dir.glob("*.yml")):
        rel = yml.relative_to(root).as_posix()
        text = yml.read_text(encoding="utf-8")
        if "permissions:" not in text:
            errors.append(f"{rel}: missing explicit top-level `permissions:` block")
        for lineno, line in enumerate(text.splitlines(), start=1):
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


def check_pr_metadata(pr_title: str, pr_body: str, pr_author: str = "") -> list[str]:
    if pr_author.strip() == "dependabot[bot]":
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
        zh_match = re.search(r"(?m)^##\s+简体中文\s*$", pr_body)
        has_collapsed_zh = bool(
            re.search(r"(?m)^\s*<details\b[^>]*>\s*<summary>\s*简体中文\s*</summary>", pr_body)
        )
        if has_collapsed_zh:
            errors.append(
                "PR body must use a plain `## 简体中文` heading instead of "
                "`<details><summary>简体中文</summary>`."
            )
        elif zh_match is None:
            errors.append("PR body must include a top-level `## 简体中文` section.")
        if "## Summary" not in pr_body:
            errors.append("PR body must include an English `## Summary` section.")
        elif zh_match is not None:
            en_pos = pr_body.index("## Summary")
            if zh_match.start() > en_pos:
                errors.append("PR body must place `## 简体中文` before `## Summary`.")
        if "## Verification" not in pr_body or "- [" not in pr_body:
            errors.append("PR body must include a `## Verification` checklist with checkboxes.")

        if title_match is not None and title_match.group(1) in TRACKING_REQUIRED_TYPES:
            combined = f"{title}\n{pr_body}"
            if not TRACKING_REF_RE.search(combined):
                errors.append(
                    "PRs with type `feat`, `fix`, or `perf` must reference a tracking Issue "
                    "(e.g. `Refs: #123`, `Fixes #123`, `Check: #123 keyword`) or explicitly "
                    "declare `Tracking: none`."
                )
    return errors


def main() -> int:
    pr_only = "--pr-only" in sys.argv[1:]
    check_pr = "--check-pr" in sys.argv[1:] or pr_only

    all_errors: list[str] = []
    if not pr_only:
        all_errors.extend(check_required_and_forbidden_files())
        all_errors.extend(check_profile_markers())
        all_errors.extend(check_actions_sha_pinning())
        all_errors.extend(check_brand_hygiene())
    if check_pr:
        all_errors.extend(
            check_pr_metadata(
                pr_title=os.environ.get("PR_TITLE", ""),
                pr_body=os.environ.get("PR_BODY", ""),
                pr_author=os.environ.get("PR_AUTHOR", ""),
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
