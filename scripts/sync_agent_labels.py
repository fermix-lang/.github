#!/usr/bin/env python3
"""Minimal-TCB allowlisted label & mutual-exclusion claim controller.

Designed to run inside `fermix-lang/.github` reusable workflows using the
short-lived `GITHUB_TOKEN` (no static PATs in agent sandboxes).

Hard invariants:
1. Strict label allowlist: ONLY `status:in-progress`, `status:blocked`, and
   `lane:agent-1`..`lane:agent-4` may ever be added or removed by the claim
   controller. Protected labels (`human:architecture`, `agent:ready`,
   `stage0-break-glass`, etc.) are never mutated.
2. Mutual exclusion: If a target issue is already claimed (`status:in-progress`
   with a different `lane:agent-M`), a conflicting claim is rejected without
   overwriting the existing lock, and a diagnostic comment is posted.
3. Architecture guard: Issues carrying `human:architecture` without
   `agent:ready` cannot be claimed by automated lanes.
4. Org-wide PR review/impact label catalog: Defines and provisions the 6
   canonical `review:*` and `impact:*` labels (intentionally excluding
   `size:*` labels) for reusable PR triage workflows.

Zero external runtime dependencies (Python 3.11+ standard library only).
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class LabelSpec:
    name: str
    color: str
    description: str


LANE_LABELS: frozenset[str] = frozenset(
    {
        "lane:agent-1",
        "lane:agent-2",
        "lane:agent-3",
        "lane:agent-4",
    }
)
STATUS_LABELS: frozenset[str] = frozenset(
    {
        "status:in-progress",
        "status:blocked",
    }
)
ALLOWED_LABELS: frozenset[str] = LANE_LABELS | STATUS_LABELS

REVIEW_LABELS: frozenset[str] = frozenset(
    {
        "review:fast",
        "review:standard",
        "review:deep",
    }
)
IMPACT_LABELS: frozenset[str] = frozenset(
    {
        "impact:abi",
        "impact:tcb",
        "impact:seed",
    }
)
PR_REVIEW_IMPACT_LABELS: frozenset[str] = REVIEW_LABELS | IMPACT_LABELS

PR_REVIEW_IMPACT_LABEL_SPECS: tuple[LabelSpec, ...] = (
    LabelSpec(
        name="review:fast",
        color="0E8A16",
        description="Low-risk docs/tests/config PR suitable for fast review",
    ),
    LabelSpec(
        name="review:standard",
        color="1D76DB",
        description="Standard code/tooling change requiring normal review",
    ),
    LabelSpec(
        name="review:deep",
        color="D93F0B",
        description="High-risk compiler, ABI, TCB, or seed change requiring deep review",
    ),
    LabelSpec(
        name="impact:abi",
        color="5319E7",
        description="Touches public ABI, FFI headers, layout contracts, or golden snapshots",
    ),
    LabelSpec(
        name="impact:tcb",
        color="B60205",
        description="Touches TCB, formal verification, capability/crypto security, or CI workflows",
    ),
    LabelSpec(
        name="impact:seed",
        color="FBCA04",
        description="Touches bootstrap compiler seed or self-hosting toolchain",
    ),
)
PR_REVIEW_IMPACT_LABEL_MAP: dict[str, LabelSpec] = {
    spec.name: spec for spec in PR_REVIEW_IMPACT_LABEL_SPECS
}

# Repo-scoped impact labels prevent compiler-only labels (impact:abi, impact:seed)
# from bleeding into non-compiler repositories during org-wide label sync.
REPO_SCOPED_IMPACT_LABELS: dict[str, frozenset[str]] = {
    "fermix": frozenset({"impact:abi", "impact:tcb", "impact:seed"}),
    "fermix-formal": frozenset({"impact:tcb"}),
    "fermix-os": frozenset({"impact:tcb"}),
    "fermix-wheels": frozenset(),
    ".github": frozenset(),
}

# Compiler-only execution/override labels that must never be synced to other repos.
REPO_SCOPED_COMPILER_ONLY_LABELS: dict[str, frozenset[str]] = {
    "fermix": frozenset(
        {
            "track:no-seed",
            "seed-break-glass",
            "stage0-break-glass",
            "wheel-testing",
        }
    ),
}

# Human-facing community & triage labels preserved across all repos.
HUMAN_PRESERVED_LABELS: frozenset[str] = frozenset(
    {
        "bug",
        "enhancement",
        "documentation",
        "help wanted",
        "good first issue",
        "question",
        "human:architecture",
        "human:fast-track",
    }
)

# Default GitHub boilerplate labels retired across the org (replaced by native
# Close reasons or irrelevant to non-web repositories).
RETIRED_NOISE_LABELS: frozenset[str] = frozenset(
    {
        "accessibility",
        "duplicate",
        "invalid",
        "wontfix",
    }
)

PROTECTED_HUMAN_LABEL = "human:architecture"
READY_LABEL = "agent:ready"
IN_PROGRESS_LABEL = "status:in-progress"
BLOCKED_LABEL = "status:blocked"

AUTHORIZED_COMMENT_ASSOCIATIONS: frozenset[str] = frozenset(
    {"OWNER", "MEMBER", "COLLABORATOR"}
)

ISSUE_REF_RE = re.compile(
    r"(?im)(?:"
    r"\b(?:Refs|Ref|Part\s+of|Closes|Close|Fixes|Fix|Relates\s+to)\s*:?\s*"
    r"(?:(?P<repo>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+))?#(?P<num>\d+)\b"
    r"|https://github\.com/(?P<url_repo>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/issues/(?P<url_num>\d+)"
    r")"
)
LANE_DIRECTIVE_RE = re.compile(
    r"(?im)(?:\b(?:Lane|Claim)\s*[:=]\s*|\blane:)(?:agent[-_])?(?P<num>[1-4])\b"
)
BRANCH_LANE_RE = re.compile(r"(?i)(?:^|[/._-])(?:lane|agent)[-_]?(?P<num>[1-4])(?:$|[/._-])")
BLOCKED_DIRECTIVE_RE = re.compile(r"(?im)^\s*Status\s*[:=]\s*blocked\b|\bstatus:blocked\b")
SLASH_CLAIM_RE = re.compile(r"(?im)^\s*/claim(?:\s+(?:lane:)?(?:agent[-_])?(?P<num>[1-4]))?\s*$")
SLASH_BLOCKED_RE = re.compile(r"(?im)^\s*/blocked\b")
SLASH_UNCLAIM_RE = re.compile(r"(?im)^\s*/unclaim\b")


@dataclass(frozen=True)
class LabelAction:
    issue_number: int
    add: tuple[str, ...]
    remove: tuple[str, ...]
    comment_target: int | None = None
    comment_body: str | None = None


class GitHubApiClient:
    """Minimal GitHub REST API v3 client using stdlib urllib."""

    def __init__(self, token: str, api_url: str = "https://api.github.com") -> None:
        self.token = token
        self.api_url = api_url.rstrip("/")

    def request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | list[Any] | None = None,
    ) -> Any:
        url = f"{self.api_url}{path}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self.token}",
            "User-Agent": "fermix-lang-agent-label-controller",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            if method == "DELETE" and exc.code == 404:
                return None
            raise RuntimeError(f"GitHub API {method} {path} failed ({exc.code}): {body}") from exc

    def get_issue_labels(self, repo: str, issue_number: int) -> set[str]:
        data = self.request("GET", f"/repos/{repo}/issues/{issue_number}")
        if not isinstance(data, dict):
            return set()
        labels = data.get("labels") or []
        return {
            str(lbl["name"])
            for lbl in labels
            if isinstance(lbl, dict) and isinstance(lbl.get("name"), str)
        }

    def add_labels(self, repo: str, issue_number: int, labels: list[str]) -> None:
        safe = sorted(lbl for lbl in labels if lbl in ALLOWED_LABELS)
        if not safe:
            return
        self.request("POST", f"/repos/{repo}/issues/{issue_number}/labels", {"labels": safe})

    def remove_label(self, repo: str, issue_number: int, label: str) -> None:
        if label not in ALLOWED_LABELS:
            raise ValueError(f"Refusing to remove non-allowlisted label: {label}")
        encoded = urllib.parse.quote(label, safe="")
        self.request("DELETE", f"/repos/{repo}/issues/{issue_number}/labels/{encoded}")

    def ensure_label(self, repo: str, spec: LabelSpec) -> None:
        payload = {
            "name": spec.name,
            "color": spec.color,
            "description": spec.description,
        }
        try:
            self.request("POST", f"/repos/{repo}/labels", payload)
        except RuntimeError as exc:
            if "(422)" not in str(exc):
                raise
            encoded = urllib.parse.quote(spec.name, safe="")
            self.request(
                "PATCH",
                f"/repos/{repo}/labels/{encoded}",
                {
                    "new_name": spec.name,
                    "color": spec.color,
                    "description": spec.description,
                },
            )

    def list_recent_comments(self, repo: str, issue_number: int) -> list[str]:
        data = self.request("GET", f"/repos/{repo}/issues/{issue_number}/comments?per_page=30")
        if not isinstance(data, list):
            return []
        return [
            str(item.get("body", ""))
            for item in data
            if isinstance(item, dict) and isinstance(item.get("body"), str)
        ]

    def post_comment(self, repo: str, issue_number: int, body: str) -> None:
        recent = self.list_recent_comments(repo, issue_number)
        if any(body.strip() == existing.strip() for existing in recent):
            return
        self.request("POST", f"/repos/{repo}/issues/{issue_number}/comments", {"body": body})


def review_impact_specs_for_repo(repo: str) -> tuple[LabelSpec, ...]:
    """Return canonical review:* and repo-scoped impact:* labels for ``repo``.

    Always includes the 3 mutually exclusive ``review:*`` labels. Adds only the
    ``impact:*`` labels declared for that repository in
    ``REPO_SCOPED_IMPACT_LABELS`` (unknown repos default to ``review:*`` only).
    """
    repo_short = repo.rsplit("/", 1)[-1].strip().lower()
    allowed_impacts = REPO_SCOPED_IMPACT_LABELS.get(repo_short, frozenset())
    allowed_names = REVIEW_LABELS | allowed_impacts
    return tuple(spec for spec in PR_REVIEW_IMPACT_LABEL_SPECS if spec.name in allowed_names)


def sync_pr_review_impact_labels(client: GitHubApiClient, repo: str) -> list[LabelSpec]:
    """Ensure repo-scoped PR review/impact labels exist with canonical colors/descriptions."""
    synced: list[LabelSpec] = []
    for spec in review_impact_specs_for_repo(repo):
        client.ensure_label(repo, spec)
        synced.append(spec)
    return synced


def extract_same_repo_issues(text: str, current_repo: str) -> list[int]:
    seen: set[int] = set()
    ordered: list[int] = []
    for match in ISSUE_REF_RE.finditer(text):
        ref_repo = match.group("repo") or match.group("url_repo")
        if ref_repo and ref_repo.lower() != current_repo.lower():
            continue
        num_str = match.group("num") or match.group("url_num")
        if not num_str:
            continue
        num = int(num_str)
        if num > 0 and num not in seen:
            seen.add(num)
            ordered.append(num)
    return ordered


def extract_lane_label(title: str, body: str, branch: str = "") -> str | None:
    for text in (body, title):
        m = LANE_DIRECTIVE_RE.search(text)
        if m:
            return f"lane:agent-{m.group('num')}"
    if branch:
        bm = BRANCH_LANE_RE.search(branch)
        if bm:
            return f"lane:agent-{bm.group('num')}"
    return None


def compute_claim_transition(
    issue_number: int,
    current_labels: set[str],
    requested_lane: str | None,
    blocked: bool,
    comment_target: int,
) -> LabelAction:
    if requested_lane is not None and requested_lane not in LANE_LABELS:
        raise ValueError(f"Invalid lane label: {requested_lane}")

    if PROTECTED_HUMAN_LABEL in current_labels and READY_LABEL not in current_labels:
        return LabelAction(
            issue_number=issue_number,
            add=(),
            remove=(),
            comment_target=comment_target,
            comment_body=(
                f"Cannot claim `#{issue_number}`: issue carries `{PROTECTED_HUMAN_LABEL}` "
                f"without `{READY_LABEL}`."
            ),
        )

    existing_lanes = sorted(lbl for lbl in current_labels if lbl in LANE_LABELS)
    if (
        BLOCKED_LABEL in current_labels
        and not blocked
        and (not existing_lanes or requested_lane is None or requested_lane not in existing_lanes)
    ):
        return LabelAction(
            issue_number=issue_number,
            add=(),
            remove=(),
            comment_target=comment_target,
            comment_body=(
                f"Cannot claim `#{issue_number}`: issue is currently marked `{BLOCKED_LABEL}`."
            ),
        )

    if (
        IN_PROGRESS_LABEL in current_labels
        and existing_lanes
        and (requested_lane is None or any(lbl != requested_lane for lbl in existing_lanes))
    ):
        holders = ", ".join(f"`{lbl}`" for lbl in existing_lanes)
        req_desc = f"`{requested_lane}`" if requested_lane else "an unspecified lane"
        return LabelAction(
            issue_number=issue_number,
            add=(),
            remove=(),
            comment_target=comment_target,
            comment_body=(
                f"Mutual-exclusion claim conflict on `#{issue_number}`: already locked by "
                f"{holders} (`{IN_PROGRESS_LABEL}`); refusing overwrite for {req_desc}."
            ),
        )

    to_add: list[str] = []
    to_remove: list[str] = []
    if blocked:
        if BLOCKED_LABEL not in current_labels:
            to_add.append(BLOCKED_LABEL)
        if IN_PROGRESS_LABEL in current_labels:
            to_remove.append(IN_PROGRESS_LABEL)
    else:
        if IN_PROGRESS_LABEL not in current_labels:
            to_add.append(IN_PROGRESS_LABEL)
        if BLOCKED_LABEL in current_labels:
            to_remove.append(BLOCKED_LABEL)

    if requested_lane and requested_lane not in current_labels:
        to_add.append(requested_lane)

    return LabelAction(
        issue_number=issue_number,
        add=tuple(sorted(lbl for lbl in to_add if lbl in ALLOWED_LABELS)),
        remove=tuple(sorted(lbl for lbl in to_remove if lbl in ALLOWED_LABELS)),
    )


def compute_release_transition(
    issue_number: int,
    current_labels: set[str],
    requested_lane: str | None,
) -> LabelAction:
    to_remove: list[str] = []
    for status_lbl in (IN_PROGRESS_LABEL, BLOCKED_LABEL):
        if status_lbl in current_labels:
            to_remove.append(status_lbl)
    if requested_lane is not None:
        if requested_lane in current_labels:
            to_remove.append(requested_lane)
    else:
        for lane_lbl in sorted(LANE_LABELS):
            if lane_lbl in current_labels:
                to_remove.append(lane_lbl)
    return LabelAction(
        issue_number=issue_number,
        add=(),
        remove=tuple(sorted(lbl for lbl in to_remove if lbl in ALLOWED_LABELS)),
    )


def apply_action(client: GitHubApiClient, repo: str, action: LabelAction) -> None:
    if action.add:
        client.add_labels(repo, action.issue_number, list(action.add))
    for lbl in action.remove:
        client.remove_label(repo, action.issue_number, lbl)
    if action.comment_target is not None and action.comment_body:
        client.post_comment(repo, action.comment_target, action.comment_body)


def handle_pull_request_event(
    client: GitHubApiClient,
    repo: str,
    payload: dict[str, Any],
) -> list[LabelAction]:
    action_name = str(payload.get("action", ""))
    pr = payload.get("pull_request")
    if not isinstance(pr, dict):
        return []

    pr_number = int(pr.get("number", 0))
    title = str(pr.get("title") or "")
    body = str(pr.get("body") or "")
    raw_head = pr.get("head")
    head: dict[str, Any] = raw_head if isinstance(raw_head, dict) else {}
    branch = str(head.get("ref") or "")

    issues = extract_same_repo_issues(f"{title}\n{body}", repo)
    if not issues:
        return []

    lane = extract_lane_label(title, body, branch)
    is_blocked = bool(BLOCKED_DIRECTIVE_RE.search(f"{title}\n{body}"))
    actions: list[LabelAction] = []

    planned: list[LabelAction] = []
    for issue_num in issues:
        if issue_num == pr_number:
            continue
        current_labels = client.get_issue_labels(repo, issue_num)
        if action_name == "closed":
            act = compute_release_transition(issue_num, current_labels, lane)
        elif action_name in {
            "opened",
            "reopened",
            "edited",
            "ready_for_review",
            "converted_to_draft",
        }:
            act = compute_claim_transition(
                issue_number=issue_num,
                current_labels=current_labels,
                requested_lane=lane,
                blocked=is_blocked,
                comment_target=pr_number,
            )
        else:
            continue
        planned.append(act)

    has_valid_claim = any(act.comment_body is None for act in planned)
    for act in planned:
        if (
            has_valid_claim
            and act.comment_body is not None
            and PROTECTED_HUMAN_LABEL in act.comment_body
        ):
            act = LabelAction(
                issue_number=act.issue_number,
                add=act.add,
                remove=act.remove,
            )
        apply_action(client, repo, act)
        actions.append(act)
    return actions


def handle_issue_comment_event(
    client: GitHubApiClient,
    repo: str,
    payload: dict[str, Any],
) -> list[LabelAction]:
    if str(payload.get("action", "")) != "created":
        return []
    issue = payload.get("issue")
    comment = payload.get("comment")
    if not isinstance(issue, dict) or not isinstance(comment, dict):
        return []
    if "pull_request" in issue:
        return []

    raw_user = comment.get("user")
    user: dict[str, Any] = raw_user if isinstance(raw_user, dict) else {}
    login = str(user.get("login") or "")
    if login.endswith("[bot]"):
        return []
    assoc = str(comment.get("author_association") or "")
    if assoc not in AUTHORIZED_COMMENT_ASSOCIATIONS:
        return []

    issue_number = int(issue.get("number", 0))
    body = str(comment.get("body") or "")
    current_labels = {
        str(lbl["name"])
        for lbl in (issue.get("labels") or [])
        if isinstance(lbl, dict) and isinstance(lbl.get("name"), str)
    }

    claim_m = SLASH_CLAIM_RE.search(body)
    if claim_m:
        lane_num = claim_m.group("num")
        lane = f"lane:agent-{lane_num}" if lane_num else None
        act = compute_claim_transition(
            issue_number=issue_number,
            current_labels=current_labels,
            requested_lane=lane,
            blocked=False,
            comment_target=issue_number,
        )
        apply_action(client, repo, act)
        return [act]

    if SLASH_BLOCKED_RE.search(body):
        act = compute_claim_transition(
            issue_number=issue_number,
            current_labels=current_labels,
            requested_lane=None,
            blocked=True,
            comment_target=issue_number,
        )
        apply_action(client, repo, act)
        return [act]

    if SLASH_UNCLAIM_RE.search(body):
        act = compute_release_transition(issue_number, current_labels, requested_lane=None)
        apply_action(client, repo, act)
        return [act]

    return []


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()

    if "--sync-review-impact-labels" in args:
        if not token or not repo:
            print(
                "[sync-agent-labels] Missing GITHUB_TOKEN or GITHUB_REPOSITORY",
                file=sys.stderr,
            )
            return 1
        client = GitHubApiClient(token=token)
        synced = sync_pr_review_impact_labels(client, repo)
        print(f"[sync-agent-labels] Synced {len(synced)} PR review/impact label(s) in {repo}.")
        return 0

    event_name = os.environ.get("GITHUB_EVENT_NAME", "").strip()
    event_path = os.environ.get("GITHUB_EVENT_PATH", "").strip()

    if not token or not repo or not event_path:
        print(
            "[sync-agent-labels] Missing GITHUB_TOKEN, GITHUB_REPOSITORY, or GITHUB_EVENT_PATH",
            file=sys.stderr,
        )
        return 1

    payload = json.loads(Path(event_path).read_text(encoding="utf-8"))
    client = GitHubApiClient(token=token)

    if event_name in {"pull_request", "pull_request_target"}:
        actions = handle_pull_request_event(client, repo, payload)
    elif event_name == "issue_comment":
        actions = handle_issue_comment_event(client, repo, payload)
    else:
        print(f"[sync-agent-labels] Unsupported event '{event_name}'; skipping.")
        return 0

    print(f"[sync-agent-labels] Processed {len(actions)} label action(s) in {repo}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
