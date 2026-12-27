#!/usr/bin/env python3
"""Standalone GitHub Actions runtime, supply-chain hygiene, and SHA pinning gate.

Zero external runtime dependencies (Python 3.11+ standard library only):
1. All external ``uses:`` references (including YAML flow-mappings and quoted
   keys/values) must be pinned to a full 40-char (SHA-1) or 64-char (SHA-256)
   commit SHA. Mutable tags such as ``@v4`` or ``@main`` are rejected.
2. Deprecated Node 20 major versions of official ``actions/*`` are rejected
   based on trailing ``# vN`` version comments.
3. Workflow supply-chain hygiene (after stripping comments): explicit top-level
   ``permissions:``, ``timeout-minutes:`` on workflows with ``runs-on:``,
   forbidding ``pull_request_target``, and requiring explicit
   ``persist-credentials: false`` on every ``actions/checkout@`` step.
4. Optional upstream tag cross-check via ``git ls-remote --tags`` (degrades to
   a warning when offline; disable via ``--skip-pin-check`` or
   ``SKIP_PIN_CHECK=1``).
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

SHA_REF_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$", re.IGNORECASE)
BLOCK_USES_RE = re.compile(
    r"""^\s*(?:-\s*)?(?:"uses"|'uses'|uses)\s*:\s*['"]?([^\s'"#,{}\]]+)['"]?(?:\s*#\s*(.*))?$"""
)
FLOW_USES_RE = re.compile(
    r"""[{,]\s*(?:"uses"|'uses'|uses)\s*:\s*['"]?([^\s'"#,{}\]]+)['"]?"""
)
INLINE_COMMENT_RE = re.compile(r"""#(.*)$""")
BLOCK_SCALAR_HEADER_RE = re.compile(r":\s*[|>][+-]?\s*(?:#.*)?$")
TAG_COMMENT_RE = re.compile(r"^(v[0-9][0-9A-Za-z.\-_]*)\b", re.IGNORECASE)
TOP_LEVEL_PERMISSIONS_RE = re.compile(r"(?m)^permissions:[ \t]*(?:\S|$)")
RUNS_ON_RE = re.compile(r"(?m)^[ \t]*runs-on:[ \t]*\S")
TIMEOUT_MINUTES_RE = re.compile(r"(?m)^[ \t]*timeout-minutes:[ \t]*\d+")
PULL_REQUEST_TARGET_RE = re.compile(
    r"""(?:^|\n)[ \t]*(?:on:[ \t]*\[[^\]]*\b|on:[ \t]*|-[ \t]*)?"""
    r"""pull_request_target[ \t]*(?::|,|\]|\r?$)""",
    re.MULTILINE,
)
CHECKOUT_ACTION_RE = re.compile(r"(?:^|/)checkout@")
PERSIST_CRED_FALSE_RE = re.compile(
    r"""(?:"persist-credentials"|'persist-credentials'|persist-credentials)\s*:\s*false\b"""
)
LEADING_KEY_COL_RE = re.compile(r"""(?:"uses"|'uses'|uses)\s*:""")

# Minimum major version with native Node 24+ runtime support for official actions.
MIN_NODE24_MAJOR: dict[str, int] = {
    "actions/checkout": 6,
    "actions/setup-node": 6,
    "actions/cache": 5,
    "actions/upload-artifact": 6,
    "actions/download-artifact": 7,
    "actions/github-script": 8,
    "actions/setup-python": 6,
}


@dataclass(frozen=True)
class PinTask:
    file: str
    line: int
    repo: str
    pin: str
    tag: str


@dataclass(frozen=True)
class UpstreamTagsResult:
    ok: bool
    by_tag: dict[str, str]
    tag_of_sha: dict[str, str]
    error: str = ""


@dataclass(frozen=True)
class GithubDirAuditResult:
    files_count: int
    pins_checked: int
    errors: list[str]
    warnings: list[str]


TagFetcher = Callable[[str], UpstreamTagsResult]


def _collect_yaml_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    found: list[Path] = []
    for path in sorted(directory.rglob("*")):
        if path.is_file() and path.suffix.lower() in {".yml", ".yaml"}:
            found.append(path)
    return found


def _strip_yaml_comments(content: str) -> str:
    return re.sub(r"(?m)^[ \t]*#.*", "", content)


def _iter_non_scalar_lines(content: str) -> list[tuple[int, str]]:
    """Return ``(1-based lineno, line)`` pairs skipping YAML block scalar bodies."""
    result: list[tuple[int, str]] = []
    block_indent: int | None = None

    for lineno, line in enumerate(content.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            result.append((lineno, line))
            continue

        indent = len(line) - len(line.lstrip(" \t"))
        if block_indent is not None:
            if indent > block_indent:
                continue
            block_indent = None

        if stripped.startswith("#"):
            continue

        result.append((lineno, line))
        if BLOCK_SCALAR_HEADER_RE.search(line):
            block_indent = indent

    return result


def _extract_uses_from_line(line: str) -> tuple[str, str, bool] | None:
    """Extract ``(target, trailing_comment, is_flow)`` from a single YAML line."""
    block_match = BLOCK_USES_RE.match(line)
    if block_match is not None:
        return block_match.group(1), (block_match.group(2) or "").strip(), False

    flow_match = FLOW_USES_RE.search(line)
    if flow_match is not None:
        comment_match = INLINE_COMMENT_RE.search(line[flow_match.end() :])
        comment = comment_match.group(1).strip() if comment_match else ""
        return flow_match.group(1), comment, True

    return None


def _extract_step_block(lines: list[str], start_idx: int) -> str:
    start_line = lines[start_idx]
    key_match = LEADING_KEY_COL_RE.search(start_line)
    key_col = key_match.start() if key_match else 0
    block: list[str] = []
    for line in lines[start_idx + 1 :]:
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" \t"))
        if indent < key_col:
            break
        block.append(line)
    return "\n".join(block)


def _extract_flow_block(lines: list[str], start_idx: int) -> str:
    """Collect a flow-mapping step from ``start_idx`` until matching ``}``."""
    parts: list[str] = []
    depth = 0
    started = False
    for line in lines[start_idx:]:
        parts.append(line)
        for ch in line:
            if ch == "{":
                depth += 1
                started = True
            elif ch == "}":
                depth -= 1
                if started and depth <= 0:
                    return "\n".join(parts)
    return "\n".join(parts)


def _major_of(tag: str) -> str:
    match = re.match(r"^v\d+", tag, re.IGNORECASE)
    return (match.group(0) if match else tag).lower()


def _parse_tag_major(tag: str) -> int | None:
    match = re.match(r"^v(\d+)", tag, re.IGNORECASE)
    return int(match.group(1)) if match else None


def fetch_upstream_tags(repo: str) -> UpstreamTagsResult:
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    try:
        proc = subprocess.run(
            ["git", "ls-remote", "--tags", f"https://github.com/{repo}"],
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
            check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return UpstreamTagsResult(ok=False, by_tag={}, tag_of_sha={}, error=str(exc))

    by_tag: dict[str, str] = {}
    tag_of_sha: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        parts = line.split("\t", 1)
        if len(parts) != 2:
            continue
        sha, ref_name = parts
        if not SHA_REF_RE.match(sha):
            continue
        match = re.match(r"^refs/tags/(.+?)(\^\{\})?$", ref_name)
        if match is None:
            continue
        tag, is_deref = match.group(1), bool(match.group(2))
        if is_deref or tag not in by_tag:
            by_tag[tag] = sha
            tag_of_sha.setdefault(sha, tag)

    return UpstreamTagsResult(ok=True, by_tag=by_tag, tag_of_sha=tag_of_sha)


def audit_workflow_content(content: str, rel_path: str) -> list[str]:
    """Validate SHA pinning and Node 24+ major versions for all external ``uses:``."""
    errors: list[str] = []
    for lineno, line in _iter_non_scalar_lines(content):
        if not line.strip():
            continue
        extracted = _extract_uses_from_line(line)
        if extracted is None:
            continue
        target, comment, _is_flow = extracted
        if target.startswith("./"):
            continue
        if "@" not in target:
            errors.append(
                f"{rel_path}:{lineno}: external action `{target}` must be pinned to a "
                "40-char (SHA-1) or 64-char (SHA-256) commit SHA"
            )
            continue

        action_path, ref = target.rsplit("@", 1)
        if not SHA_REF_RE.match(ref):
            errors.append(
                f"{rel_path}:{lineno}: GitHub Action `{target}` must be pinned to a "
                "40-char (SHA-1) or 64-char (SHA-256) commit SHA"
            )
            continue

        parts = action_path.split("/")
        repo_key = f"{parts[0]}/{parts[1]}" if len(parts) >= 2 else action_path
        min_major = MIN_NODE24_MAJOR.get(repo_key)
        if min_major is not None and comment:
            tag_match = TAG_COMMENT_RE.match(comment)
            if tag_match is not None:
                major = _parse_tag_major(tag_match.group(1))
                if major is not None and major < min_major:
                    errors.append(
                        f"{rel_path}:{lineno}: `{repo_key}` comment `{tag_match.group(1)}` "
                        f"targets deprecated Node 20 runtime (minimum Node 24+ major is "
                        f"v{min_major})"
                    )
    return errors


def audit_workflow_hygiene(content: str, rel_path: str) -> list[str]:
    """Enforce workflow-level permissions, timeout, pull_request_target, and checkout hygiene."""
    errors: list[str] = []
    stripped = _strip_yaml_comments(content)

    if not TOP_LEVEL_PERMISSIONS_RE.search(stripped):
        errors.append(f"{rel_path}: missing explicit top-level `permissions:` block")
    if RUNS_ON_RE.search(stripped) and not TIMEOUT_MINUTES_RE.search(stripped):
        errors.append(f"{rel_path}: jobs using `runs-on:` must declare `timeout-minutes:`")
    if PULL_REQUEST_TARGET_RE.search(stripped):
        errors.append(f"{rel_path}: `pull_request_target` is forbidden by supply-chain governance")

    lines = content.splitlines()
    for lineno, line in _iter_non_scalar_lines(content):
        if not line.strip():
            continue
        extracted = _extract_uses_from_line(line)
        if extracted is None:
            continue
        target, _comment, is_flow = extracted
        if not CHECKOUT_ACTION_RE.search(target):
            continue
        idx = lineno - 1
        step_body = _extract_flow_block(lines, idx) if is_flow else _extract_step_block(lines, idx)
        if not PERSIST_CRED_FALSE_RE.search(step_body):
            errors.append(
                f"{rel_path}:{lineno}: `{target}` step must explicitly set "
                "`persist-credentials: false`"
            )
    return errors


def extract_pin_tasks(content: str, rel_path: str) -> list[PinTask]:
    tasks: list[PinTask] = []
    for lineno, line in _iter_non_scalar_lines(content):
        if not line.strip():
            continue
        extracted = _extract_uses_from_line(line)
        if extracted is None:
            continue
        target, comment, _is_flow = extracted
        if target.startswith("./") or "@" not in target or not comment:
            continue
        tag_match = TAG_COMMENT_RE.match(comment)
        if tag_match is None:
            continue
        action_path, pin = target.rsplit("@", 1)
        if len(pin) != 40 or not SHA_REF_RE.match(pin):
            continue
        parts = action_path.split("/")
        if len(parts) < 2:
            continue
        tasks.append(
            PinTask(
                file=rel_path,
                line=lineno,
                repo=f"{parts[0]}/{parts[1]}",
                pin=pin.lower(),
                tag=tag_match.group(1),
            )
        )
    return tasks


def verify_pinned_action_tags(
    tasks: list[PinTask],
    *,
    tag_fetcher: TagFetcher = fetch_upstream_tags,
) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    cache: dict[str, UpstreamTagsResult] = {}

    unique_repos = list(dict.fromkeys(task.repo for task in tasks))
    if len(unique_repos) > 1 and tag_fetcher is fetch_upstream_tags:
        with ThreadPoolExecutor(max_workers=min(8, len(unique_repos))) as pool:
            fetched = list(pool.map(tag_fetcher, unique_repos))
        cache.update(zip(unique_repos, fetched, strict=True))

    for task in tasks:
        if task.repo not in cache:
            cache[task.repo] = tag_fetcher(task.repo)
        info = cache[task.repo]
        if not info.ok:
            warnings.append(
                f"{task.file}:{task.line} unable to verify upstream tag for {task.repo} "
                f"({info.error}); skipped"
            )
            continue

        exact = info.by_tag.get(task.tag)
        if exact is not None:
            if exact.lower() == task.pin:
                continue
            actual = info.tag_of_sha.get(task.pin)
            if actual is None:
                errors.append(
                    f"{task.file}:{task.line} {task.repo}@{task.pin[:12]}... is not any "
                    f"published tag commit on {task.repo} (comment says {task.tag})"
                )
            elif _major_of(actual) == _major_of(task.tag):
                warnings.append(
                    f"{task.file}:{task.line} {task.repo} pin resolves to {actual}, "
                    f"while comment specifies {task.tag}"
                )
            else:
                errors.append(
                    f"{task.file}:{task.line} {task.repo} pin resolves to {actual}, "
                    f"mismatching comment major {task.tag}"
                )
            continue

        actual = info.tag_of_sha.get(task.pin)
        if actual is not None:
            errors.append(
                f"{task.file}:{task.line} {task.repo} has no tag {task.tag}; "
                f"pin resolves to {actual}"
            )
        else:
            warnings.append(
                f"{task.file}:{task.line} tag {task.tag} not found on {task.repo}, "
                f"and pin {task.pin[:12]}... origin could not be confirmed"
            )

    return errors, warnings


def audit_github_dir(
    root_dir: Path,
    *,
    skip_pin_check: bool | None = None,
    tag_fetcher: TagFetcher = fetch_upstream_tags,
) -> GithubDirAuditResult:
    if skip_pin_check is None:
        skip_pin_check = os.environ.get("SKIP_PIN_CHECK") == "1"

    github_dir = root_dir / ".github"
    workflow_files = _collect_yaml_files(github_dir / "workflows")
    action_files = _collect_yaml_files(github_dir / "actions")
    workflow_set = set(workflow_files)
    all_files = [*workflow_files, *action_files]

    errors: list[str] = []
    warnings: list[str] = []
    pin_tasks: list[PinTask] = []

    for path in all_files:
        rel = path.relative_to(root_dir).as_posix()
        content = path.read_text(encoding="utf-8")
        errors.extend(audit_workflow_content(content, rel))
        if path in workflow_set:
            errors.extend(audit_workflow_hygiene(content, rel))
        if not skip_pin_check:
            pin_tasks.extend(extract_pin_tasks(content, rel))

    if not skip_pin_check and pin_tasks:
        pin_errors, pin_warnings = verify_pinned_action_tags(pin_tasks, tag_fetcher=tag_fetcher)
        errors.extend(pin_errors)
        warnings.extend(pin_warnings)

    return GithubDirAuditResult(
        files_count=len(all_files),
        pins_checked=len(pin_tasks),
        errors=errors,
        warnings=warnings,
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Audit GitHub Actions workflows and composite actions for SHA pinning, "
            "Node 24+ runtime majors, and supply-chain hygiene."
        )
    )
    parser.add_argument(
        "--root",
        default=".",
        help="Repository root directory containing .github/ (default: current directory)",
    )
    parser.add_argument(
        "--skip-pin-check",
        action="store_true",
        default=os.environ.get("SKIP_PIN_CHECK") == "1",
        help="Skip online git ls-remote upstream tag verification",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    result = audit_github_dir(Path(args.root).resolve(), skip_pin_check=args.skip_pin_check)

    if result.warnings:
        print("[Actions Runtime Gate Warnings]", file=sys.stderr)
        for warning in result.warnings:
            print(f"  ~ {warning}", file=sys.stderr)

    if result.errors:
        print(
            "[Actions Runtime Gate Blocked] Non-compliant GitHub Actions references "
            "or hygiene issues found:",
            file=sys.stderr,
        )
        for err in result.errors:
            print(f"  - {err}", file=sys.stderr)
        print(
            "Upgrade to Node 24+ action majors, pin full 40-char SHA-1 or 64-char SHA-256 "
            "commit SHAs, and satisfy least-privilege permissions and persist-credentials: false.",
            file=sys.stderr,
        )
        return 1

    print(
        f"Actions Runtime Gate: passed ({result.files_count} workflow/action file(s), "
        f"{result.pins_checked} upstream pin mapping(s) verified)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
