#!/usr/bin/env python3
"""Sync GitHub Issue checkboxes from Commit/PR Check:/Done:/Checklist: directives.

Supports both post-merge live syncing and pre-merge ``--dry-run --strict`` PR
validation. Zero runtime dependencies (Python 3.11+ standard library only).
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
from pathlib import Path
from typing import Any

ISSUE_REF_PATTERN = re.compile(
    r"\b(?:Refs|Ref|Part\s+of|Closes|Close|Fixes|Fix|Relates\s+to)\s*:?\s*#(\d+)\b",
    re.IGNORECASE,
)
PAREN_ISSUE_PATTERN = re.compile(r"\(#(\d+)\)")
DIRECTIVE_LINE_PATTERN = re.compile(r"^\s*(?:Check|Done|Checklist)\s*:\s*(.+)$", re.IGNORECASE)
SEGMENT_ISSUE_PREFIX_PATTERN = re.compile(r"^#(\d+)\s*(?:[:：-]\s*)?(.*)$")
UNCHECKED_LINE_PATTERN = re.compile(r"^(\s*[-*]\s+)\[ \](\s+.*)$")
CHECKBOX_LINE_PATTERN = re.compile(r"^(\s*[-*]\s+)\[([ xX])\](\s+.*)$")
BACKTICK_SPAN_PATTERN = re.compile(r"`([^`]+)`")
CODE_FENCE_PATTERN = re.compile(r"^\s*```")


@dataclass(frozen=True)
class CheckDirective:
    issue_number: int
    keyword: str
    short_sha: str


@dataclass(frozen=True)
class ChecklistItem:
    line_index: int
    prefix: str
    checked: bool
    rest: str
    lower_rest: str
    backtick_tokens: tuple[str, ...]


@dataclass(frozen=True)
class MatchedItem:
    line_index: int
    keyword: str
    short_sha: str


@dataclass(frozen=True)
class UnmatchedItem:
    keyword: str
    short_sha: str


@dataclass(frozen=True)
class ApplyResult:
    updated_body: str
    matched: tuple[MatchedItem, ...]
    already_checked: tuple[MatchedItem, ...]
    unmatched: tuple[UnmatchedItem, ...]


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: str

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    def json(self) -> Any:
        return json.loads(self.body) if self.body else {}


HttpFetcher = Callable[[str, str, dict[str, str], str | None], HttpResponse]


def extract_fallback_issue_numbers(message: str) -> list[int]:
    """Extract fallback issue numbers from Refs/Fixes/Closes/Part of or (#123)."""
    seen: set[int] = set()
    ordered: list[int] = []
    for pattern in (ISSUE_REF_PATTERN, PAREN_ISSUE_PATTERN):
        for match in pattern.finditer(message):
            num = int(match.group(1))
            if num > 0 and num not in seen:
                seen.add(num)
                ordered.append(num)
    return ordered


def parse_commit_check_directives(commits: list[dict[str, Any]]) -> list[CheckDirective]:
    """Parse Check:/Done:/Checklist: directives from commit or PR messages.

    Supported forms:
      - ``Check: #42 parser, lexer``
      - ``Done: #42 parser; #18 abi``
      - ``Check: parser, lexer`` combined with ``Refs: #42`` / ``Part of #42`` / ``(#42)``
    """
    directives: list[CheckDirective] = []
    for commit in commits:
        raw_sha = str(commit.get("id") or commit.get("sha") or "").strip()
        short_sha = raw_sha[:7]
        message = str(commit.get("message") or "")
        if not message.strip():
            continue

        fallback_issues = extract_fallback_issue_numbers(message)
        for line in message.splitlines():
            line_match = DIRECTIVE_LINE_PATTERN.match(line)
            if line_match is None:
                continue

            segments = [
                seg.strip() for seg in re.split(r"[;；]", line_match.group(1)) if seg.strip()
            ]
            for segment in segments:
                issue_match = SEGMENT_ISSUE_PREFIX_PATTERN.match(segment)
                if issue_match is not None:
                    target_issues = [int(issue_match.group(1))]
                    keyword_text = issue_match.group(2)
                else:
                    target_issues = fallback_issues
                    keyword_text = segment

                if not target_issues:
                    continue

                keywords = [kw.strip() for kw in re.split(r"[,，]", keyword_text) if kw.strip()]
                for issue_number in target_issues:
                    if issue_number <= 0:
                        continue
                    for keyword in keywords:
                        directives.append(
                            CheckDirective(
                                issue_number=issue_number,
                                keyword=keyword,
                                short_sha=short_sha,
                            )
                        )
    return directives


def collect_event_commits(event_payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Collect message sources from push or pull_request event payloads."""
    commits = event_payload.get("commits")
    if isinstance(commits, list) and commits:
        return [c for c in commits if isinstance(c, dict)]

    head_commit = event_payload.get("head_commit")
    if isinstance(head_commit, dict):
        return [head_commit]

    pr = event_payload.get("pull_request")
    if isinstance(pr, dict):
        title = str(pr.get("title") or "")
        body = str(pr.get("body") or "")
        merge_sha = str(pr.get("merge_commit_sha") or "")
        if not merge_sha:
            head = pr.get("head")
            if isinstance(head, dict):
                merge_sha = str(head.get("sha") or "")
        combined = f"{title}\n{body}".strip()
        if combined:
            return [{"sha": merge_sha, "message": combined}]

    return []


def apply_checklist_matches(
    issue_body: str,
    items: list[tuple[str, str]],
) -> ApplyResult:
    """Tick matching unchecked Markdown checklist items line by line.

    Prioritizes exact backticked span matches over case-insensitive substring matches,
    skips fenced code blocks, and distinguishes already-checked ``[x]`` items from
    truly unmatched keywords.
    """
    eol = "\r\n" if "\r\n" in issue_body else "\n"
    lines = issue_body.splitlines()

    candidates: list[ChecklistItem] = []
    checked_items: list[ChecklistItem] = []
    all_items: list[ChecklistItem] = []
    in_code_fence = False

    for idx, line in enumerate(lines):
        if CODE_FENCE_PATTERN.match(line):
            in_code_fence = not in_code_fence
            continue
        if in_code_fence:
            continue

        match = CHECKBOX_LINE_PATTERN.match(line)
        if match is None:
            continue

        checked = match.group(2).lower() == "x"
        rest = match.group(3)
        backtick_tokens = tuple(
            tok.strip().lower() for tok in BACKTICK_SPAN_PATTERN.findall(rest) if tok.strip()
        )
        entry = ChecklistItem(
            line_index=idx,
            prefix=match.group(1),
            checked=checked,
            rest=rest,
            lower_rest=rest.lower(),
            backtick_tokens=backtick_tokens,
        )
        all_items.append(entry)
        if checked:
            checked_items.append(entry)
        else:
            candidates.append(entry)

    assigned: dict[int, str] = {}
    matched: list[MatchedItem] = []
    already_checked: list[MatchedItem] = []
    unmatched: list[UnmatchedItem] = []

    for raw_keyword, raw_sha in items:
        keyword = raw_keyword.strip()
        short_sha = raw_sha.strip()
        if not keyword:
            continue

        lower_keyword = keyword.lower()
        has_exact_backtick_line = any(
            lower_keyword in entry.backtick_tokens for entry in all_items
        )

        target: ChecklistItem | None = None
        for candidate in candidates:
            if candidate.line_index not in assigned and lower_keyword in candidate.backtick_tokens:
                target = candidate
                break

        if target is None and not has_exact_backtick_line:
            for candidate in candidates:
                if candidate.line_index not in assigned and lower_keyword in candidate.lower_rest:
                    target = candidate
                    break

        if target is not None:
            assigned[target.line_index] = short_sha
            matched.append(
                MatchedItem(line_index=target.line_index, keyword=keyword, short_sha=short_sha)
            )
            continue

        checked_target: ChecklistItem | None = None
        for entry in checked_items:
            if lower_keyword in entry.backtick_tokens:
                checked_target = entry
                break
        if checked_target is None and not has_exact_backtick_line:
            for entry in checked_items:
                if lower_keyword in entry.lower_rest:
                    checked_target = entry
                    break

        if checked_target is not None:
            already_checked.append(
                MatchedItem(
                    line_index=checked_target.line_index,
                    keyword=keyword,
                    short_sha=short_sha,
                )
            )
            continue

        unmatched.append(UnmatchedItem(keyword=keyword, short_sha=short_sha))

    next_lines: list[str] = []
    for idx, line in enumerate(lines):
        if idx not in assigned:
            next_lines.append(line)
            continue
        short_sha = assigned[idx]
        unchecked_match = UNCHECKED_LINE_PATTERN.match(line)
        if unchecked_match is None:
            next_lines.append(line)
            continue
        rest = unchecked_match.group(2)
        sha_suffix = (
            f" `({short_sha})`" if short_sha and f"({short_sha})" not in rest else ""
        )
        next_lines.append(f"{unchecked_match.group(1)}[x]{rest}{sha_suffix}")

    return ApplyResult(
        updated_body=eol.join(next_lines),
        matched=tuple(matched),
        already_checked=tuple(already_checked),
        unmatched=tuple(unmatched),
    )


def default_http_fetch(
    url: str,
    method: str,
    headers: dict[str, str],
    body: str | None = None,
) -> HttpResponse:
    data = body.encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return HttpResponse(status=resp.status, body=resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        return HttpResponse(status=exc.code, body=err_body)


def sync_issue_checklists(
    event_payload: dict[str, Any],
    repository: str,
    token: str,
    fetcher: HttpFetcher = default_http_fetch,
    *,
    dry_run: bool = False,
    strict: bool = False,
) -> list[tuple[int, int]]:
    """Sync or pre-validate directives against the GitHub Issues REST API.

    In ``dry_run=True`` mode, performs read-only ``GET`` checks without patching.
    In ``strict=True`` mode, raises ``ValueError`` if any directive references a
    missing Issue, a Pull Request, or a keyword matching no checklist item.
    """
    commits = collect_event_commits(event_payload)
    directives = parse_commit_check_directives(commits)
    if not directives:
        print("[sync-issue-checklist] No Check:/Done:/Checklist: directives found.")
        return []

    by_issue: dict[int, list[tuple[str, str]]] = {}
    for directive in directives:
        by_issue.setdefault(directive.issue_number, []).append(
            (directive.keyword, directive.short_sha)
        )

    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "fermix-sync-issue-checklist",
    }

    errors: list[str] = []
    updated: list[tuple[int, int]] = []
    for issue_number, items in by_issue.items():
        issue_url = f"https://api.github.com/repos/{repository}/issues/{issue_number}"
        get_res = fetcher(issue_url, "GET", headers, None)
        if not get_res.ok:
            msg = f"Failed to fetch #{issue_number}: HTTP {get_res.status}"
            print(f"[sync-issue-checklist] {msg}", file=sys.stderr)
            errors.append(msg)
            continue

        issue = get_res.json()
        if not isinstance(issue, dict):
            continue
        if "pull_request" in issue:
            msg = f"#{issue_number} is a Pull Request, not an Issue"
            print(f"[sync-issue-checklist] Skipping {msg}.")
            errors.append(msg)
            continue

        body = issue.get("body")
        body_text = body if isinstance(body, str) else ""
        result = apply_checklist_matches(body_text, items)

        if result.unmatched:
            missing = ", ".join(item.keyword for item in result.unmatched)
            msg = f"#{issue_number} unmatched checklist keyword(s): {missing}"
            print(f"[sync-issue-checklist] {msg}", file=sys.stderr)
            errors.append(msg)

        if dry_run:
            print(
                f"[sync-issue-checklist] [dry-run] #{issue_number}: "
                f"{len(result.matched)} match(es), "
                f"{len(result.already_checked)} already checked, "
                f"{len(result.unmatched)} unmatched."
            )
            if result.matched:
                updated.append((issue_number, len(result.matched)))
            continue

        if not result.matched or result.updated_body == body_text:
            print(f"[sync-issue-checklist] #{issue_number} already up to date.")
            continue

        patch_headers = {**headers, "Content-Type": "application/json"}
        patch_res = fetcher(
            issue_url,
            "PATCH",
            patch_headers,
            json.dumps({"body": result.updated_body}),
        )
        if not patch_res.ok:
            raise RuntimeError(
                f"[sync-issue-checklist] Failed to update #{issue_number}: HTTP {patch_res.status}"
            )

        print(
            f"[sync-issue-checklist] Checked {len(result.matched)} item(s) on #{issue_number}."
        )
        updated.append((issue_number, len(result.matched)))

    if strict and errors:
        raise ValueError("; ".join(errors))

    return updated


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync or validate Issue checklist directives.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate directives against GitHub Issues without patching.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero if any directive references a missing Issue or unmatched keyword.",
    )
    args = parser.parse_args(argv)

    repository = os.environ.get("GITHUB_REPOSITORY", "").strip()
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    event_path = os.environ.get("GITHUB_EVENT_PATH", "").strip()
    pr_title = os.environ.get("PR_TITLE", "").strip()
    pr_body = os.environ.get("PR_BODY", "").strip()

    event_payload: dict[str, Any] = {}
    if pr_title or pr_body:
        event_payload = {"pull_request": {"title": pr_title, "body": pr_body}}
    elif event_path and Path(event_path).is_file():
        loaded = json.loads(Path(event_path).read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            event_payload = loaded

    if not event_payload:
        print("[sync-issue-checklist] No event payload or PR_TITLE/PR_BODY provided; skipping.")
        return 0

    if not repository or not token:
        print("[sync-issue-checklist] Missing GITHUB_REPOSITORY / GITHUB_TOKEN; skipping.")
        return 0

    try:
        sync_issue_checklists(
            event_payload=event_payload,
            repository=repository,
            token=token,
            dry_run=args.dry_run,
            strict=args.strict,
        )
    except ValueError as exc:
        print(f"[sync-issue-checklist] STRICT VALIDATION FAILED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
