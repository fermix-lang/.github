#!/usr/bin/env python3
"""Roadmap & Discussion drift detector and optional auto-syncer for fermix-lang.

Scans unchecked ``- [ ]`` items in configured GitHub Discussions / roadmap Issues
that reference explicit Issue or PR numbers (``#N``, ``PR #M``, or full GitHub
URLs), verifies whether the referenced Issue is ``CLOSED`` (completed) or the
PR is ``MERGED``, and either emits warnings (``--check``) or auto-ticks drifted
items (``--apply``).

Zero external runtime dependencies (Python 3.11+ standard library only).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

ORG = "fermix-lang"
DEFAULT_DISCUSSION_TARGETS: tuple[tuple[str, int], ...] = (("fermix", 33),)

CODE_FENCE_RE = re.compile(r"^\s*```")
UNCHECKED_LINE_RE = re.compile(r"^(\s*[-*]\s+)\[ \](\s+.*)$")
FULL_URL_REF_RE = re.compile(
    r"https://github\.com/fermix-lang/([A-Za-z0-9_.-]+)/(issues|pull)/(\d+)"
)
PR_SHORT_REF_RE = re.compile(r"\bPR\s*#(\d+)\b", re.IGNORECASE)
ISSUE_SHORT_REF_RE = re.compile(r"(?<![A-Za-z0-9_/-])#(\d+)\b")


@dataclass(frozen=True)
class RefTarget:
    repo: str
    kind: str  # "issue" | "pull"
    number: int


@dataclass(frozen=True)
class RefState:
    closed_completed: bool
    label: str


@dataclass(frozen=True)
class DriftItem:
    line_index: int
    line_text: str
    refs: tuple[RefTarget, ...]
    resolved_labels: tuple[str, ...]


@dataclass(frozen=True)
class DriftScanResult:
    updated_body: str
    drifted: tuple[DriftItem, ...]


RefResolver = Callable[[RefTarget], RefState]


def extract_line_refs(line_rest: str, default_repo: str) -> tuple[RefTarget, ...]:
    """Extract explicit Issue and PR references from a single checklist line."""
    refs: list[RefTarget] = []
    seen: set[tuple[str, str, int]] = set()

    def _add(repo: str, kind: str, number: int) -> None:
        key = (repo, kind, number)
        if number > 0 and key not in seen:
            seen.add(key)
            refs.append(RefTarget(repo=repo, kind=kind, number=number))

    for match in FULL_URL_REF_RE.finditer(line_rest):
        repo = match.group(1)
        kind = "pull" if match.group(2) == "pull" else "issue"
        _add(repo, kind, int(match.group(3)))

    pr_numbers: set[int] = set()
    for match in PR_SHORT_REF_RE.finditer(line_rest):
        num = int(match.group(1))
        pr_numbers.add(num)
        _add(default_repo, "pull", num)

    for match in ISSUE_SHORT_REF_RE.finditer(line_rest):
        num = int(match.group(1))
        if num in pr_numbers:
            continue
        _add(default_repo, "issue", num)

    return tuple(refs)


def scan_and_fix_drift(
    body: str,
    default_repo: str,
    resolver: RefResolver,
) -> DriftScanResult:
    """Detect unchecked checklist items whose referenced Issues/PRs are all completed."""
    eol = "\r\n" if "\r\n" in body else "\n"
    lines = body.splitlines()
    in_code_fence = False
    drifted: list[DriftItem] = []
    next_lines: list[str] = []

    for idx, line in enumerate(lines):
        if CODE_FENCE_RE.match(line):
            in_code_fence = not in_code_fence
            next_lines.append(line)
            continue
        if in_code_fence:
            next_lines.append(line)
            continue

        match = UNCHECKED_LINE_RE.match(line)
        if match is None:
            next_lines.append(line)
            continue

        rest = match.group(2)
        refs = extract_line_refs(rest, default_repo)
        if not refs:
            next_lines.append(line)
            continue

        states = [resolver(ref) for ref in refs]
        if all(state.closed_completed for state in states):
            labels = tuple(state.label for state in states)
            drifted.append(
                DriftItem(
                    line_index=idx,
                    line_text=line.strip(),
                    refs=refs,
                    resolved_labels=labels,
                )
            )
            next_lines.append(f"{match.group(1)}[x]{rest}")
        else:
            next_lines.append(line)

    return DriftScanResult(updated_body=eol.join(next_lines), drifted=tuple(drifted))


def _github_request(
    url: str,
    token: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "fermix-sync-roadmap-drift",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data: bytes | None = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=30) as resp:
        loaded = json.loads(resp.read().decode("utf-8"))
        return loaded if isinstance(loaded, dict) else {}


def _github_graphql(query: str, variables: dict[str, Any], token: str) -> dict[str, Any]:
    return _github_request(
        "https://api.github.com/graphql",
        token,
        method="POST",
        payload={"query": query, "variables": variables},
    )


def build_live_resolver(token: str) -> RefResolver:
    cache: dict[RefTarget, RefState] = {}

    def _resolve(ref: RefTarget) -> RefState:
        if ref in cache:
            return cache[ref]
        if ref.kind == "pull":
            url = f"https://api.github.com/repos/{ORG}/{ref.repo}/pulls/{ref.number}"
            try:
                data = _github_request(url, token)
            except urllib.error.HTTPError:
                state = RefState(False, f"{ref.repo} PR #{ref.number} (unreachable)")
            else:
                merged = bool(data.get("merged_at"))
                state = RefState(
                    merged,
                    f"{ref.repo} PR #{ref.number} ({'MERGED' if merged else data.get('state')})",
                )
        else:
            url = f"https://api.github.com/repos/{ORG}/{ref.repo}/issues/{ref.number}"
            try:
                data = _github_request(url, token)
            except urllib.error.HTTPError:
                state = RefState(False, f"{ref.repo}#{ref.number} (unreachable)")
            else:
                is_pr = "pull_request" in data
                if is_pr:
                    pr_info = data.get("pull_request")
                    merged = isinstance(pr_info, dict) and bool(pr_info.get("merged_at"))
                    state = RefState(
                        merged,
                        f"{ref.repo}#{ref.number} ({'MERGED' if merged else data.get('state')})",
                    )
                else:
                    closed = data.get("state") == "closed"
                    reason = str(data.get("state_reason") or "completed")
                    completed = closed and reason != "not_planned"
                    state = RefState(
                        completed,
                        f"{ref.repo}#{ref.number} ({data.get('state')}/{reason})",
                    )
        cache[ref] = state
        return state

    return _resolve


def check_discussion_drift(
    repo: str,
    number: int,
    token: str,
    *,
    apply: bool = False,
) -> int:
    query = """
    query($owner: String!, $repo: String!, $number: Int!) {
      repository(owner: $owner, name: $repo) {
        discussion(number: $number) {
          id
          title
          body
        }
      }
    }
    """
    resp = _github_graphql(query, {"owner": ORG, "repo": repo, "number": number}, token)
    disc = resp.get("data", {}).get("repository", {}).get("discussion")
    if not isinstance(disc, dict):
        print(f"[roadmap-drift] Could not load {repo} Discussion #{number}; skipping.")
        return 0

    body = str(disc.get("body") or "")
    disc_id = str(disc.get("id") or "")
    resolver = build_live_resolver(token)
    result = scan_and_fix_drift(body, default_repo=repo, resolver=resolver)

    if not result.drifted:
        print(f"[roadmap-drift] {repo} Discussion #{number}: clean (0 drifted items).")
        return 0

    for item in result.drifted:
        joined = ", ".join(item.resolved_labels)
        print(
            f"::warning title=Roadmap Drift ({repo} Discussion #{number})::"
            f"Unchecked item references completed work ({joined}): {item.line_text}"
        )

    if apply and disc_id and result.updated_body != body:
        mutation = """
        mutation($id: ID!, $body: String!) {
          updateDiscussion(input: { discussionId: $id, body: $body }) {
            discussion { url }
          }
        }
        """
        try:
            _github_graphql(mutation, {"id": disc_id, "body": result.updated_body}, token)
            print(
                f"[roadmap-drift] Auto-ticked {len(result.drifted)} item(s) on "
                f"{repo} Discussion #{number}."
            )
        except urllib.error.HTTPError as exc:
            print(
                f"[roadmap-drift] Unable to auto-update {repo} Discussion #{number} "
                f"(HTTP {exc.code}); warning emitted.",
                file=sys.stderr,
            )

    return len(result.drifted)


def run_offline_self_test() -> int:
    sample = (
        "## Roadmap\n"
        "- [ ] Finish task — #29 (PR #28)\n"
        "- [ ] Open task — #30\n"
    )

    def _mock_resolver(ref: RefTarget) -> RefState:
        if ref.number in {28, 29}:
            return RefState(True, f"{ref.repo}#{ref.number} (closed/completed)")
        return RefState(False, f"{ref.repo}#{ref.number} (open)")

    result = scan_and_fix_drift(sample, default_repo="fermix", resolver=_mock_resolver)
    if len(result.drifted) != 1 or "- [x] Finish task — #29 (PR #28)" not in result.updated_body:
        print("[roadmap-drift] Offline self-test FAILED.", file=sys.stderr)
        return 1
    print("[roadmap-drift] Offline dry-run PASSED (1 simulated drift detected & resolved).")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Detect or fix roadmap/discussion checklist drift."
    )
    parser.add_argument("--offline", action="store_true", help="Run deterministic offline check.")
    parser.add_argument("--dry-run", action="store_true", help="Alias for check-only mode.")
    parser.add_argument(
        "--check", action="store_true", help="Check live targets and emit warnings."
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Auto-tick drifted checkboxes when token has write permission.",
    )
    parser.add_argument(
        "--fail-on-drift",
        action="store_true",
        help="Exit non-zero if any drift is detected.",
    )
    args = parser.parse_args(argv)

    if args.offline:
        return run_offline_self_test()

    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        print("[roadmap-drift] GITHUB_TOKEN not set; skipping live drift check.")
        return 0

    total_drift = 0
    for repo, number in DEFAULT_DISCUSSION_TARGETS:
        total_drift += check_discussion_drift(
            repo=repo,
            number=number,
            token=token,
            apply=args.apply and not args.dry_run,
        )

    if args.fail_on_drift and total_drift > 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
