#!/usr/bin/env python3
"""Cross-repo live docs <-> Issues/Discussions reference audit for fermix-lang.

Zero external runtime dependencies (Python 3.11+ standard library only):
1. Checks every ``https://github.com/fermix-lang/<repo>/(issues|discussions)/<N>``
   reference in org ``profile/README*.md``, ``CONTRIBUTING.md``, ``SUPPORT.md``,
   and the four core repositories' ``README*.md`` / ``CONTRIBUTING*.md`` exists
   and remains ``OPEN``.
2. Validates that pinned Discussions (and configured core Discussions) follow
   the bilingual format: English lead prose followed by a collapsible
   ``<details><summary>简体中文</summary>...</details>`` section.

Usage:
    GITHUB_TOKEN=<token> python3 scripts/verify_live_refs.py
    python3 scripts/verify_live_refs.py --offline-fixture <snapshot.json>
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent

ORG = "fermix-lang"
DISCUSSION_REPO = "fermix"
CORE_BILINGUAL_DISCUSSIONS: frozenset[int] = frozenset({33, 63})

LOCAL_AUDIT_DOCS: tuple[str, ...] = (
    "profile/README.md",
    "profile/README.zh-CN.md",
    "CONTRIBUTING.md",
    "SUPPORT.md",
)


@dataclass(frozen=True)
class RemoteDocSpec:
    repo: str
    ref: str
    path: str


REMOTE_AUDIT_DOCS: tuple[RemoteDocSpec, ...] = (
    RemoteDocSpec("fermix", "main", "README.md"),
    RemoteDocSpec("fermix", "main", "README.zh-CN.md"),
    RemoteDocSpec("fermix", "main", "CONTRIBUTING.md"),
    RemoteDocSpec("fermix", "main", "CONTRIBUTING.en.md"),
    RemoteDocSpec("fermix-formal", "main", "README.md"),
    RemoteDocSpec("fermix-formal", "main", "README.zh-CN.md"),
    RemoteDocSpec("fermix-wheels", "main", "README.md"),
    RemoteDocSpec("fermix-wheels", "main", "README.zh-CN.md"),
    RemoteDocSpec("fermix-os", "main", "README.md"),
    RemoteDocSpec("fermix-os", "main", "README.zh-CN.md"),
)

GITHUB_REF_RE = re.compile(
    rf"https://github\.com/{re.escape(ORG)}/([A-Za-z0-9_.-]+)/(issues|discussions)/(\d+)\b"
)
CODE_FENCE_RE = re.compile(r"```[\s\S]*?```")
ZH_DETAILS_RE = re.compile(
    r"<details\b[^>]*>\s*<summary>\s*简体中文\s*</summary>([\s\S]*?)</details>",
    re.IGNORECASE,
)
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
ENGLISH_WORD_RE = re.compile(r"[A-Za-z]{4,}")
MIN_LEAD_LENGTH = 40
MIN_ZH_CHARS = 10


@dataclass(frozen=True)
class GitHubRef:
    repo: str
    kind: str  # "issues" | "discussions"
    number: int
    url: str


@dataclass(frozen=True)
class AuditedDocument:
    doc_id: str
    content: str


@dataclass(frozen=True)
class LiveRefState:
    exists: bool
    open: bool
    title: str = ""


@dataclass(frozen=True)
class LiveDiscussionSummary:
    number: int
    title: str
    closed: bool
    body: str
    pinned: bool = False


def ref_key(repo: str, kind: str, number: int) -> str:
    return f"{repo}/{kind}/{number}"


def extract_github_refs(content: str) -> list[GitHubRef]:
    """Extract sorted, deduplicated ``fermix-lang`` Issue/Discussion URLs outside code fences."""
    prose = CODE_FENCE_RE.sub("", content)
    seen: dict[str, GitHubRef] = {}
    for match in GITHUB_REF_RE.finditer(prose):
        repo, kind, num_str = match.group(1), match.group(2), match.group(3)
        number = int(num_str)
        if number <= 0:
            continue
        url = f"https://github.com/{ORG}/{repo}/{kind}/{number}"
        key = ref_key(repo, kind, number)
        seen[key] = GitHubRef(repo=repo, kind=kind, number=number, url=url)
    return [seen[k] for k in sorted(seen)]


def validate_bilingual_discussion_body(discussion: LiveDiscussionSummary) -> list[str]:
    """Require English lead prose plus a collapsible Simplified Chinese details block."""
    errors: list[str] = []
    label = f"Discussion #{discussion.number} ({discussion.title})"
    match = ZH_DETAILS_RE.search(discussion.body)
    if match is None:
        errors.append(
            f"{label}: missing collapsible `<details><summary>简体中文</summary>...</details>` "
            "block"
        )
        return errors

    lead = discussion.body[: match.start()].strip()
    zh_inner = match.group(1).strip()

    if len(lead) < MIN_LEAD_LENGTH or ENGLISH_WORD_RE.search(lead) is None:
        errors.append(
            f"{label}: expected English lead prose (>={MIN_LEAD_LENGTH} chars) "
            "before `<details><summary>简体中文</summary>`"
        )

    cjk_count = len(CJK_RE.findall(zh_inner))
    if cjk_count < MIN_ZH_CHARS:
        errors.append(
            f"{label}: collapsible Simplified Chinese block must contain at least "
            f"{MIN_ZH_CHARS} CJK characters (found {cjk_count})"
        )

    return errors


def evaluate_live_audit(
    docs: list[AuditedDocument],
    states: dict[str, LiveRefState],
    live_discussions: list[LiveDiscussionSummary],
    *,
    core_bilingual_discussions: frozenset[int] = CORE_BILINGUAL_DISCUSSIONS,
) -> list[str]:
    """Pure evaluator verifying referenced link liveness and bilingual pinned Discussions."""
    errors: list[str] = []
    ref_sources: dict[str, tuple[GitHubRef, list[str]]] = {}

    for doc in docs:
        for ref in extract_github_refs(doc.content):
            key = ref_key(ref.repo, ref.kind, ref.number)
            if key not in ref_sources:
                ref_sources[key] = (ref, [])
            ref_sources[key][1].append(doc.doc_id)

    for key in sorted(ref_sources):
        ref, sources = ref_sources[key]
        state = states.get(key)
        src_list = ", ".join(sorted(set(sources)))
        if state is None or not state.exists:
            errors.append(f"{ref.url}: referenced in [{src_list}] but does not exist")
        elif not state.open:
            errors.append(f"{ref.url}: referenced in [{src_list}] but is CLOSED")

    for discussion in sorted(live_discussions, key=lambda d: d.number):
        if discussion.closed:
            continue
        if discussion.pinned or discussion.number in core_bilingual_discussions:
            errors.extend(validate_bilingual_discussion_body(discussion))

    return errors


def _github_request_json(
    url: str,
    token: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> Any:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "fermix-lang-verify-live-refs",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data: bytes | None = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_remote_doc(spec: RemoteDocSpec, token: str) -> AuditedDocument:
    url = f"https://api.github.com/repos/{ORG}/{spec.repo}/contents/{spec.path}?ref={spec.ref}"
    data = _github_request_json(url, token)
    if not isinstance(data, dict) or not isinstance(data.get("content"), str):
        raise ValueError(f"Unexpected response while fetching {spec.repo}:{spec.path}")
    decoded = base64.b64decode(data["content"]).decode("utf-8", errors="replace")
    return AuditedDocument(doc_id=f"{spec.repo}:{spec.path}", content=decoded)


def query_live_states(
    refs: list[GitHubRef],
    token: str,
) -> tuple[dict[str, LiveRefState], list[LiveDiscussionSummary]]:
    by_repo: dict[str, list[GitHubRef]] = {}
    for ref in refs:
        by_repo.setdefault(ref.repo, []).append(ref)
    by_repo.setdefault(DISCUSSION_REPO, [])

    repo_fragments: list[str] = []
    alias_map: dict[str, tuple[str, GitHubRef]] = {}
    for repo_idx, (repo, repo_refs) in enumerate(sorted(by_repo.items())):
        repo_alias = f"r{repo_idx}"
        fields: list[str] = []
        if repo == DISCUSSION_REPO:
            fields.append(
                "discussions(first: 30, states: [OPEN]) { nodes { number title closed body } }"
            )
            fields.append("pinnedDiscussions(first: 10) { nodes { discussion { number } } }")
        for ref_idx, ref in enumerate(repo_refs):
            field_alias = f"f{ref_idx}"
            alias_map[f"{repo_alias}:{field_alias}"] = (repo_alias, ref)
            if ref.kind == "issues":
                fields.append(f"{field_alias}: issue(number: {ref.number}) {{ state title }}")
            else:
                fields.append(f"{field_alias}: discussion(number: {ref.number}) {{ closed title }}")
        repo_fragments.append(
            f'{repo_alias}: repository(owner: "{ORG}", name: "{repo}") {{ {" ".join(fields)} }}'
        )

    query = "query { " + "\n".join(repo_fragments) + " }"
    response = _github_request_json(
        "https://api.github.com/graphql",
        token,
        method="POST",
        payload={"query": query},
    )
    if not isinstance(response, dict) or not isinstance(response.get("data"), dict):
        err_list = response.get("errors", []) if isinstance(response, dict) else []
        msg = "; ".join(str(e.get("message", "unknown")) for e in err_list if isinstance(e, dict))
        raise RuntimeError(f"GraphQL batch query failed: {msg or 'no data returned'}")

    data = response["data"]
    states: dict[str, LiveRefState] = {}
    live_discussions: list[LiveDiscussionSummary] = []

    for repo_node in data.values():
        if not isinstance(repo_node, dict):
            continue
        pinned_nums: set[int] = set()
        pinned_nodes = (repo_node.get("pinnedDiscussions") or {}).get("nodes") or []
        for pnode in pinned_nodes:
            disc = pnode.get("discussion") if isinstance(pnode, dict) else None
            if isinstance(disc, dict) and isinstance(disc.get("number"), int):
                pinned_nums.add(disc["number"])
        disc_nodes = (repo_node.get("discussions") or {}).get("nodes") or []
        for dnode in disc_nodes:
            if not isinstance(dnode, dict):
                continue
            live_discussions.append(
                LiveDiscussionSummary(
                    number=int(dnode.get("number", 0)),
                    title=str(dnode.get("title", "")),
                    closed=bool(dnode.get("closed", False)),
                    body=str(dnode.get("body", "")),
                    pinned=int(dnode.get("number", 0)) in pinned_nums,
                )
            )

    for compound, (repo_alias, ref) in alias_map.items():
        field_alias = compound.split(":", 1)[1]
        repo_node = data.get(repo_alias)
        item = repo_node.get(field_alias) if isinstance(repo_node, dict) else None
        key = ref_key(ref.repo, ref.kind, ref.number)
        if not isinstance(item, dict):
            states[key] = LiveRefState(exists=False, open=False)
        elif ref.kind == "issues":
            states[key] = LiveRefState(
                exists=True,
                open=item.get("state") == "OPEN",
                title=str(item.get("title", "")),
            )
        else:
            states[key] = LiveRefState(
                exists=True,
                open=item.get("closed") is False,
                title=str(item.get("title", "")),
            )

    return states, live_discussions


def load_offline_fixture(
    fixture_path: Path,
) -> tuple[list[AuditedDocument], dict[str, LiveRefState], list[LiveDiscussionSummary]]:
    raw = json.loads(fixture_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Offline fixture root must be a JSON object")

    docs = [
        AuditedDocument(doc_id=str(item["id"]), content=str(item["content"]))
        for item in raw.get("docs", [])
    ]
    states = {
        str(k): LiveRefState(
            exists=bool(v.get("exists", False)),
            open=bool(v.get("open", False)),
            title=str(v.get("title", "")),
        )
        for k, v in (raw.get("states") or {}).items()
    }
    discussions = [
        LiveDiscussionSummary(
            number=int(d["number"]),
            title=str(d.get("title", "")),
            closed=bool(d.get("closed", False)),
            body=str(d.get("body", "")),
            pinned=bool(d.get("pinned", False)),
        )
        for d in raw.get("discussions", [])
    ]
    return docs, states, discussions


def run_live_verification(root_dir: Path = ROOT, *, token: str = "") -> list[str]:
    docs: list[AuditedDocument] = [
        AuditedDocument(
            doc_id=f".github:{rel}",
            content=(root_dir / rel).read_text(encoding="utf-8"),
        )
        for rel in LOCAL_AUDIT_DOCS
        if (root_dir / rel).is_file()
    ]
    for spec in REMOTE_AUDIT_DOCS:
        docs.append(fetch_remote_doc(spec, token))

    unique_refs: dict[str, GitHubRef] = {}
    for doc in docs:
        for ref in extract_github_refs(doc.content):
            unique_refs[ref_key(ref.repo, ref.kind, ref.number)] = ref

    states, live_discussions = query_live_states(list(unique_refs.values()), token)
    return evaluate_live_audit(docs, states, live_discussions)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Verify live cross-repo Issue/Discussion links and bilingual pinned Discussions."
        )
    )
    parser.add_argument(
        "--root",
        default=str(ROOT),
        help="Local fermix-lang/.github repository root",
    )
    parser.add_argument(
        "--offline-fixture",
        default="",
        help="Path to JSON snapshot fixture for offline verification/testing",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.offline_fixture:
            docs, states, discussions = load_offline_fixture(Path(args.offline_fixture))
            errors = evaluate_live_audit(docs, states, discussions)
        else:
            token = os.environ.get("GITHUB_TOKEN", "").strip()
            if not token:
                print(
                    "verify_live_refs: GITHUB_TOKEN is required for live GraphQL audit "
                    "(or pass --offline-fixture <file>).",
                    file=sys.stderr,
                )
                return 1
            errors = run_live_verification(Path(args.root).resolve(), token=token)
    except (OSError, urllib.error.URLError, RuntimeError, ValueError) as exc:
        print(f"verify_live_refs: execution failed: {exc}", file=sys.stderr)
        return 1

    if errors:
        print(
            f"verify_live_refs: found {len(errors)} cross-repo live drift issue(s):",
            file=sys.stderr,
        )
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print("verify_live_refs: PASSED (all referenced Issues/Discussions open and bilingual valid).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
