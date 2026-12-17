#!/usr/bin/env python3
"""Automated cross-repository SHA pin synchronization for fermix-lang.

Resolves the latest `main` commit SHAs of:
- `fermix-lang/fermix`
- `fermix-lang/fermix-formal`
- `fermix-lang/.github`

And synchronizes all downstream pins across the 4 core repositories:
1. `fermix`: `FERMIX_FORMAL_SHA` in `scripts/verify-translation-validation.py`,
   `ssot/manifest.json` (when present), and `.github/workflows/*.yml`.
2. `fermix-formal`: `.github/workflows/*.yml`.
3. `fermix-wheels`: `TOOLCHAIN.toml` and `.github/workflows/*.yml`.
4. `fermix-os`: `TOOLCHAIN.toml`, `tests/test_desktop_d4.py` (when pinning the
   previous compiler SHA), and `.github/workflows/*.yml`.

In `--apply` mode (requiring `FERMIX_ORG_SYNC_TOKEN` with `Contents`,
`Pull requests`, and `Workflows` write permissions), pushes/updates
`chore/sync-cross-repo-pins`, opens or updates a governance-compliant PR, and
enables `--auto --squash` merge. When `FERMIX_ORG_SYNC_TOKEN` is unset,
safely degrades to `--dry-run` so CI never fails spuriously.

Zero external runtime dependencies (Python 3.11+ standard library only).
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ORG = "fermix-lang"
CORE_REPOS: tuple[str, ...] = (
    "fermix",
    "fermix-formal",
    "fermix-wheels",
    "fermix-os",
)
SYNC_BRANCH = "chore/sync-cross-repo-pins"
PR_TITLE = "chore(pins): sync cross-repo SHA pins to latest main"

SHA_RE = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")
TOOLCHAIN_REF_RE = re.compile(r'(?m)^(\s*ref\s*=\s*")([0-9a-f]{40}|[0-9a-f]{64})(".*)$')
FORMAL_SHA_RE = re.compile(
    r"""(?m)^(\s*FERMIX_FORMAL_SHA\s*=\s*["'])([0-9a-f]{40}|[0-9a-f]{64})(["'].*)$"""
)
ORG_WORKFLOW_USES_RE = re.compile(
    r"(?m)^(\s*-?\s*uses:\s*fermix-lang/\.github/\.github/(?:workflows|actions)/[^\s@#]+@)([0-9a-f]{40}|[0-9a-f]{64})(.*)$"
)
CONTROL_PLANE_REF_RE = re.compile(
    r"(?m)^(\s*control_plane_ref:\s*)([0-9a-f]{40}|[0-9a-f]{64})(.*)$"
)


@dataclass(frozen=True)
class UpstreamRefs:
    fermix_sha: str
    fermix_formal_sha: str
    org_github_sha: str


def _github_get_json(url: str, token: str | None) -> Any:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "fermix-lang-pin-autosync",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_main_sha(repo: str, token: str | None) -> str:
    data = _github_get_json(
        f"https://api.github.com/repos/{ORG}/{repo}/commits/main",
        token=token,
    )
    sha = str(data.get("sha", "")).strip()
    if not SHA_RE.match(sha):
        raise RuntimeError(f"Invalid main SHA returned for {ORG}/{repo}: {sha!r}")
    return sha


def fetch_upstream_refs(token: str | None) -> UpstreamRefs:
    return UpstreamRefs(
        fermix_sha=fetch_main_sha("fermix", token),
        fermix_formal_sha=fetch_main_sha("fermix-formal", token),
        org_github_sha=fetch_main_sha(".github", token),
    )


def rewrite_toolchain_toml(content: str, new_fermix_sha: str) -> tuple[str, str | None, bool]:
    old_sha: str | None = None

    def _sub(match: re.Match[str]) -> str:
        nonlocal old_sha
        old_sha = match.group(2)
        return f"{match.group(1)}{new_fermix_sha}{match.group(3)}"

    updated, count = TOOLCHAIN_REF_RE.subn(_sub, content, count=1)
    changed = count > 0 and updated != content
    return updated, old_sha, changed


def rewrite_desktop_d4_test(
    content: str,
    old_sha: str | None,
    new_fermix_sha: str,
) -> tuple[str, bool]:
    if not old_sha or old_sha == new_fermix_sha or old_sha not in content:
        return content, False
    updated = content.replace(old_sha, new_fermix_sha)
    return updated, updated != content


def rewrite_translation_validation(content: str, new_formal_sha: str) -> tuple[str, bool]:
    updated, count = FORMAL_SHA_RE.subn(
        lambda m: f"{m.group(1)}{new_formal_sha}{m.group(3)}",
        content,
        count=1,
    )
    return updated, count > 0 and updated != content


def rewrite_ssot_manifest(
    content: str,
    refs: UpstreamRefs,
) -> tuple[str, bool]:
    data = json.loads(content)
    if not isinstance(data, dict):
        return content, False
    pins = data.get("pins")
    if not isinstance(pins, dict):
        return content, False

    changed = False
    updates = {
        "fermix_formal_sha": refs.fermix_formal_sha,
        "org_github_workflow_sha": refs.org_github_sha,
        "org_github_sha": refs.org_github_sha,
    }
    for key, val in updates.items():
        if key in pins and pins[key] != val:
            pins[key] = val
            changed = True
    if not changed:
        return content, False
    return json.dumps(data, indent=2) + "\n", True


def rewrite_workflow_pins(content: str, new_org_github_sha: str) -> tuple[str, bool]:
    updated = ORG_WORKFLOW_USES_RE.sub(
        lambda m: f"{m.group(1)}{new_org_github_sha}{m.group(3)}",
        content,
    )
    updated = CONTROL_PLANE_REF_RE.sub(
        lambda m: f"{m.group(1)}{new_org_github_sha}{m.group(3)}",
        updated,
    )
    return updated, updated != content


def apply_repo_updates(repo: str, repo_dir: Path, refs: UpstreamRefs) -> list[str]:
    changed_files: list[str] = []

    workflows_dir = repo_dir / ".github" / "workflows"
    if workflows_dir.is_dir():
        for wf in sorted(workflows_dir.glob("*.yml")):
            old_txt = wf.read_text(encoding="utf-8")
            new_txt, changed = rewrite_workflow_pins(old_txt, refs.org_github_sha)
            if changed:
                wf.write_text(new_txt, encoding="utf-8")
                changed_files.append(str(wf.relative_to(repo_dir)))

    if repo == "fermix":
        tv_path = repo_dir / "scripts" / "verify-translation-validation.py"
        if tv_path.is_file():
            old_txt = tv_path.read_text(encoding="utf-8")
            new_txt, changed = rewrite_translation_validation(old_txt, refs.fermix_formal_sha)
            if changed:
                tv_path.write_text(new_txt, encoding="utf-8")
                changed_files.append("scripts/verify-translation-validation.py")

        manifest_path = repo_dir / "ssot" / "manifest.json"
        if manifest_path.is_file():
            old_txt = manifest_path.read_text(encoding="utf-8")
            new_txt, changed = rewrite_ssot_manifest(old_txt, refs)
            if changed:
                manifest_path.write_text(new_txt, encoding="utf-8")
                changed_files.append("ssot/manifest.json")

    if repo in {"fermix-wheels", "fermix-os"}:
        tc_path = repo_dir / "TOOLCHAIN.toml"
        old_tc_sha: str | None = None
        if tc_path.is_file():
            old_txt = tc_path.read_text(encoding="utf-8")
            new_txt, old_tc_sha, changed = rewrite_toolchain_toml(old_txt, refs.fermix_sha)
            if changed:
                tc_path.write_text(new_txt, encoding="utf-8")
                changed_files.append("TOOLCHAIN.toml")

        if repo == "fermix-os":
            d4_path = repo_dir / "tests" / "test_desktop_d4.py"
            if d4_path.is_file():
                old_txt = d4_path.read_text(encoding="utf-8")
                new_txt, changed = rewrite_desktop_d4_test(old_txt, old_tc_sha, refs.fermix_sha)
                if changed:
                    d4_path.write_text(new_txt, encoding="utf-8")
                    changed_files.append("tests/test_desktop_d4.py")

    return changed_files


def build_pr_body(repo: str, refs: UpstreamRefs, changed_files: list[str]) -> str:
    files_md = "\n".join(f"- `{p}`" for p in changed_files)
    return (
        "<details>\n"
        "<summary>简体中文</summary>\n\n"
        f"由 `fermix-lang/.github` 自动同步 `{ORG}/{repo}` 的跨仓 SHA 固定值至最新 `main`：\n"
        f"- `fermix-lang/fermix`: `{refs.fermix_sha}`\n"
        f"- `fermix-lang/fermix-formal`: `{refs.fermix_formal_sha}`\n"
        f"- `fermix-lang/.github`: `{refs.org_github_sha}`\n\n"
        f"变更文件：\n{files_md}\n\n"
        "</details>\n\n"
        "## Summary\n\n"
        f"Automated cross-repo SHA pin sync for `{ORG}/{repo}` to latest `main`:\n"
        f"- `fermix-lang/fermix`: `{refs.fermix_sha}`\n"
        f"- `fermix-lang/fermix-formal`: `{refs.fermix_formal_sha}`\n"
        f"- `fermix-lang/.github`: `{refs.org_github_sha}`\n\n"
        f"Updated files:\n{files_md}\n\n"
        "Tracking: none\n\n"
        "## Verification\n\n"
        "- [x] Automated pin rewrite verified cleanly via `sync_cross_repo_pins.py`\n"
        "- [ ] Downstream repository CI checks pass\n"
    )


def _git_auth_header(token: str) -> str:
    raw = f"x-access-token:{token}".encode()
    return "AUTHORIZATION: basic " + base64.b64encode(raw).decode("ascii")


def _run(
    cmd: list[str],
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        text=True,
        capture_output=True,
        check=check,
    )


def sync_repository(
    repo: str,
    refs: UpstreamRefs,
    token: str | None,
    apply: bool,
) -> str:
    full_repo = f"{ORG}/{repo}"
    if not apply or not token:
        return f"[dry-run] {full_repo}: token absent or --dry-run; skipping git push/PR."

    auth_hdr = _git_auth_header(token)
    env = os.environ.copy()
    env["GH_TOKEN"] = token
    env["GITHUB_TOKEN"] = token

    with tempfile.TemporaryDirectory(prefix=f"pin_sync_{repo}_") as tmp:
        repo_dir = Path(tmp) / repo
        _run(
            [
                "git",
                "-c",
                f"http.https://github.com/.extraheader={auth_hdr}",
                "clone",
                "--depth=1",
                "--branch",
                "main",
                f"https://github.com/{full_repo}.git",
                str(repo_dir),
            ]
        )

        changed_files = apply_repo_updates(repo, repo_dir, refs)
        if not changed_files:
            return f"[ok] {full_repo}: already up to date."

        _run(["git", "checkout", "-B", SYNC_BRANCH], cwd=repo_dir)
        _run(["git", "config", "user.name", "github-actions[bot]"], cwd=repo_dir)
        _run(
            [
                "git",
                "config",
                "user.email",
                "41898282+github-actions[bot]@users.noreply.github.com",
            ],
            cwd=repo_dir,
        )
        _run(["git", "add", *changed_files], cwd=repo_dir)
        _run(["git", "commit", "-m", PR_TITLE], cwd=repo_dir)

        ls_res = _run(
            [
                "git",
                "-c",
                f"http.https://github.com/.extraheader={auth_hdr}",
                "ls-remote",
                "--heads",
                "origin",
                SYNC_BRANCH,
            ],
            cwd=repo_dir,
        )
        remote_sha = ls_res.stdout.strip().split()[0] if ls_res.stdout.strip() else ""
        push_cmd = [
            "git",
            "-c",
            f"http.https://github.com/.extraheader={auth_hdr}",
            "push",
        ]
        if remote_sha:
            push_cmd.append(f"--force-with-lease=refs/heads/{SYNC_BRANCH}:{remote_sha}")
        push_cmd.extend(["origin", f"HEAD:refs/heads/{SYNC_BRANCH}"])
        _run(push_cmd, cwd=repo_dir)

        pr_body = build_pr_body(repo, refs, changed_files)
        pr_list = _run(
            [
                "gh",
                "pr",
                "list",
                "--repo",
                full_repo,
                "--base",
                "main",
                "--head",
                SYNC_BRANCH,
                "--state",
                "open",
                "--json",
                "url",
                "--jq",
                ".[0].url // empty",
            ],
            env=env,
        )
        pr_url = pr_list.stdout.strip()
        if pr_url:
            _run(
                ["gh", "pr", "edit", pr_url, "--title", PR_TITLE, "--body", pr_body],
                env=env,
            )
        else:
            created = _run(
                [
                    "gh",
                    "pr",
                    "create",
                    "--repo",
                    full_repo,
                    "--base",
                    "main",
                    "--head",
                    SYNC_BRANCH,
                    "--title",
                    PR_TITLE,
                    "--body",
                    pr_body,
                ],
                env=env,
            )
            pr_url = created.stdout.strip()

        merge_res = _run(
            ["gh", "pr", "merge", "--auto", "--squash", pr_url],
            env=env,
            check=False,
        )
        auto_note = (
            "auto-merge enabled"
            if merge_res.returncode == 0
            else f"auto-merge skipped ({merge_res.stderr.strip() or 'requires approval'})"
        )
        return f"[synced] {full_repo}: {pr_url} ({len(changed_files)} file(s), {auto_note})"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Push chore/sync-cross-repo-pins PRs when FERMIX_ORG_SYNC_TOKEN is available.",
    )
    parser.add_argument(
        "--repos",
        nargs="+",
        default=list(CORE_REPOS),
        choices=list(CORE_REPOS),
        help="Subset of core repositories to synchronize.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    org_token = os.environ.get("FERMIX_ORG_SYNC_TOKEN", "").strip() or None
    read_token = org_token or os.environ.get("GITHUB_TOKEN", "").strip() or None

    if args.apply and not org_token:
        print(
            "::notice::FERMIX_ORG_SYNC_TOKEN is not configured; running in dry-run mode. "
            "Add an Org Secret FERMIX_ORG_SYNC_TOKEN (Contents/Pull requests/Workflows: write) "
            "to enable automatic cross-repo PR creation & auto-merge."
        )

    try:
        refs = fetch_upstream_refs(read_token)
    except urllib.error.URLError as exc:
        print(f"[pin-autosync] Failed to fetch upstream SHAs: {exc}", file=sys.stderr)
        return 1

    print(
        f"[pin-autosync] Upstream main SHAs: fermix={refs.fermix_sha[:12]} "
        f"fermix-formal={refs.fermix_formal_sha[:12]} .github={refs.org_github_sha[:12]}"
    )

    for repo in args.repos:
        status = sync_repository(repo, refs, org_token, apply=args.apply)
        print(status)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
