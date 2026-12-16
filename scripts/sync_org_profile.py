#!/usr/bin/env python3
"""Organization profile live-signal sync engine for fermix-lang.

Zero external runtime dependencies (Python 3.11+ standard library only).
Discovers public non-archived repositories in `fermix-lang` (excluding `.github`),
fetches open/pinned community Discussions and open `help wanted` / `wheel-testing` /
`good first issue` Issues across all 4 core repositories (`fermix`, `fermix-formal`,
`fermix-wheels`, `fermix-os`), and refreshes only the region between
`<!-- AUTO:START -->` and `<!-- AUTO:END -->` in `profile/README.md` and
`profile/README.zh-CN.md`.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

ROOT = Path(__file__).resolve().parent.parent

ORG = "fermix-lang"
DISCUSSION_REPO = "fermix"
DEFAULT_REPOS: tuple[str, ...] = (
    "fermix",
    "fermix-formal",
    "fermix-wheels",
    "fermix-os",
)
LABELS: tuple[str, ...] = ("help wanted", "wheel-testing", "good first issue")
MAX_ITEMS = 8
MAX_DISCUSSIONS = 6
MAX_TITLE_LENGTH = 110
START_MARKER = "<!-- AUTO:START -->"
END_MARKER = "<!-- AUTO:END -->"

Lang = Literal["en", "zh"]


@dataclass(frozen=True)
class Target:
    file: str
    lang: Lang


@dataclass(frozen=True)
class OrgIssue:
    repo: str
    number: int
    title: str
    html_url: str
    labels: tuple[str, ...]
    updated_at: str
    architecture_gated: bool = False


@dataclass(frozen=True)
class OrgDiscussion:
    repo: str
    number: int
    title: str
    url: str
    category: str
    updated_at: str
    pinned: bool = False
    locked: bool = False


@dataclass(frozen=True)
class EcosystemMetrics:
    abi_version: str
    stage1_stdlib_count: int
    wheels_count: int
    kernel_modules_count: int
    formal_modules_count: int = 27
    compiler_version: str = "v1.0.0-beta.1"


TARGETS: tuple[Target, ...] = (
    Target(file="profile/README.md", lang="en"),
    Target(file="profile/README.zh-CN.md", lang="zh"),
)

SAMPLE_ISSUES: tuple[OrgIssue, ...] = (
    OrgIssue(
        repo="fermix",
        number=101,
        title="[Wheel-Testing] Stress-test HTTP/2 frame decoder under ASan + UBSan + TSan",
        html_url="https://github.com/fermix-lang/fermix/issues/101",
        labels=("help wanted", "wheel-testing"),
        updated_at="2026-12-10T00:00:00Z",
    ),
    OrgIssue(
        repo="fermix-formal",
        number=1,
        title="roadmap(proofs): extend Lean 4 metatheory for BitVec ops and multi-cap raw/MMIO",
        html_url="https://github.com/fermix-lang/fermix-formal/issues/1",
        labels=("help wanted",),
        updated_at="2026-12-10T00:00:00Z",
    ),
    OrgIssue(
        repo="fermix-wheels",
        number=2,
        title="roadmap(wheels): build pure-Fermix UTF-8/JSON/crypto/SPSC/ELF64 wheels",
        html_url="https://github.com/fermix-lang/fermix-wheels/issues/2",
        labels=("help wanted", "wheel-testing"),
        updated_at="2026-12-10T00:00:00Z",
    ),
    OrgIssue(
        repo="fermix-os",
        number=2,
        title="roadmap(kernel): language-isolated modular kernel milestones (M1-M3)",
        html_url="https://github.com/fermix-lang/fermix-os/issues/2",
        labels=("help wanted",),
        updated_at="2026-12-10T00:00:00Z",
    ),
)

SAMPLE_METRICS = EcosystemMetrics(
    abi_version="ABI v1.0.0-beta.1 (1.0.0-beta.1)",
    stage1_stdlib_count=2,
    wheels_count=42,
    kernel_modules_count=27,
    formal_modules_count=27,
    compiler_version="v1.0.0-beta.1",
)

SPEC_ABI_RE = re.compile(
    r"(?m)^###\s+\d+\.\d+\s+(ABI v[0-9.]+(?:-[A-Za-z0-9.]+|\s+RC)?)\s+\(`([^`]+)`\)"
)

SAMPLE_DISCUSSIONS: tuple[OrgDiscussion, ...] = (
    OrgDiscussion(
        repo="fermix",
        number=1,
        title="Roadmap & Real-World Wheel Proposals · 路线图与真实轮子征集",
        url="https://github.com/fermix-lang/fermix/discussions/1",
        category="Announcements",
        updated_at="2026-12-10T00:00:00Z",
        pinned=True,
    ),
)

DISCUSSIONS_QUERY = """
query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    hasDiscussionsEnabled
    discussions(first: 20, states: [OPEN], orderBy: { field: UPDATED_AT, direction: DESC }) {
      nodes {
        number
        title
        url
        closed
        locked
        updatedAt
        category { name }
      }
    }
    pinnedDiscussions(first: 10) {
      nodes {
        discussion { number }
      }
    }
  }
}
"""

# Internal Doc Tavern audit threads are locked immediately after creation and must not
# leak into the public organization storefront.
EXCLUDED_DISCUSSION_CATEGORIES: frozenset[str] = frozenset({"Doc Tavern (文档酒馆)"})


def is_public_discussion(discussion: OrgDiscussion) -> bool:
    return not discussion.locked and discussion.category not in EXCLUDED_DISCUSSION_CATEGORIES


def log(message: str) -> None:
    print(f"[org-sync] {message}")


def sanitize_title(text: str | None) -> str:
    collapsed = re.sub(r"\s+", " ", (text or "")).strip()
    escaped = collapsed.replace("[", r"\[").replace("]", r"\]")
    if len(escaped) <= MAX_TITLE_LENGTH:
        return escaped
    truncated = escaped[: MAX_TITLE_LENGTH - 1].rstrip()
    if truncated.endswith("\\"):
        truncated = truncated[:-1].rstrip()
    return f"{truncated}…"


def parse_timestamp(raw: str) -> float:
    normalized = raw.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(normalized).timestamp()
    except ValueError:
        return 0.0


def normalize_labels(labels: Sequence[str]) -> tuple[str, ...]:
    present = {label.lower() for label in labels}
    return tuple(label for label in LABELS if label in present)


def merge_issues(
    groups: Sequence[Sequence[OrgIssue]],
    limit: int = MAX_ITEMS,
) -> list[OrgIssue]:
    by_key: dict[str, OrgIssue] = {}
    for group in groups:
        for issue in group:
            key = f"{issue.repo}#{issue.number}"
            existing = by_key.get(key)
            if existing is not None:
                merged_labels = normalize_labels((*existing.labels, *issue.labels))
                by_key[key] = OrgIssue(
                    repo=existing.repo,
                    number=existing.number,
                    title=existing.title,
                    html_url=existing.html_url,
                    labels=merged_labels,
                    updated_at=max(existing.updated_at, issue.updated_at),
                    architecture_gated=existing.architecture_gated or issue.architecture_gated,
                )
            else:
                by_key[key] = OrgIssue(
                    repo=issue.repo,
                    number=issue.number,
                    title=issue.title,
                    html_url=issue.html_url,
                    labels=normalize_labels(issue.labels),
                    updated_at=issue.updated_at,
                    architecture_gated=issue.architecture_gated,
                )

    ordered = sorted(
        by_key.values(),
        key=lambda item: (parse_timestamp(item.updated_at), item.repo, item.number),
        reverse=True,
    )
    if limit <= 0 or len(ordered) <= limit:
        return ordered[: max(limit, 0)]

    # Guarantee at least one newest issue per represented repository before filling
    # remaining slots globally, so high-activity repos cannot starve sibling repos.
    selected: list[OrgIssue] = []
    selected_keys: set[str] = set()
    seen_repos: set[str] = set()
    for item in ordered:
        if item.repo not in seen_repos:
            selected.append(item)
            selected_keys.add(f"{item.repo}#{item.number}")
            seen_repos.add(item.repo)
            if len(selected) == limit:
                break

    if len(selected) < limit:
        for item in ordered:
            key = f"{item.repo}#{item.number}"
            if key not in selected_keys:
                selected.append(item)
                selected_keys.add(key)
                if len(selected) == limit:
                    break

    selected.sort(
        key=lambda item: (parse_timestamp(item.updated_at), item.repo, item.number),
        reverse=True,
    )
    return selected


def select_discussions(
    discussions: Sequence[OrgDiscussion],
    limit: int = MAX_DISCUSSIONS,
    include_internal: bool = False,
) -> list[OrgDiscussion]:
    by_key: dict[tuple[str, int], OrgDiscussion] = {}
    for discussion in discussions:
        if not include_internal and not is_public_discussion(discussion):
            continue
        by_key[(discussion.repo, discussion.number)] = discussion
    ordered = sorted(
        by_key.values(),
        key=lambda item: (
            1 if item.pinned else 0,
            parse_timestamp(item.updated_at),
            item.repo,
            -item.number,
        ),
        reverse=True,
    )
    return ordered[:limit]


def render_block(
    lang: Lang,
    issues: Sequence[OrgIssue],
    discussions: Sequence[OrgDiscussion],
    metrics: EcosystemMetrics | None = None,
) -> str:
    lines: list[str] = [START_MARKER]
    if lang == "en":
        lines.append(
            "<!-- Generated by scripts/sync_org_profile.py — do not edit inside the markers. -->"
        )
        lines.append("")
        lines.append("### Live Signals · Open Community Work")
        lines.append("")
        if metrics is not None:
            lines.append("#### Ecosystem Live Snapshot (SSOT)")
            lines.append("")
            lines.append(
                f"- **Release & Compiler ABI**: `{metrics.compiler_version}` · "
                f"`{metrics.abi_version}` (`\"FMX1\"`) · "
                f"`{metrics.stage1_stdlib_count}` Stage-1 stdlib modules "
                "(`bootstrap/stage1/stdlib_*.fmx`)"
            )
            lines.append(
                f"- **Formal Proofs (Lean 4)**: `{metrics.formal_modules_count}` verified "
                "`.lean` modules "
                "([`fermix-formal/FermixFormal/`]"
                "(https://github.com/fermix-lang/fermix-formal/tree/main/FermixFormal))"
            )
            lines.append(
                f"- **Pure-Fermix Systems Wheels**: `{metrics.wheels_count}` verified wheels "
                "([`fermix-wheels/wheels/`](https://github.com/fermix-lang/fermix-wheels/tree/main/wheels))"
            )
            lines.append(
                f"- **Bare-Metal Kernel Modules**: `{metrics.kernel_modules_count}` "
                "pure-Fermix modules "
                "([`fermix-os/kernel/src/`]"
                "(https://github.com/fermix-lang/fermix-os/tree/main/kernel/src))"
            )
            lines.append("")
        if not discussions and not issues:
            lines.append(
                "No open Discussions or `help wanted` / `wheel-testing` issues are currently "
                "queued across `fermix-lang` repositories."
            )
            lines.append("")
            lines.append(
                "- Start a design thread, Q&A, or wheel proposal in "
                "[fermix-lang/fermix Discussions](https://github.com/fermix-lang/fermix/discussions)"
            )
            lines.append(
                "- Report a minimal compiler reproduction or claim an issue in "
                "[fermix-lang/fermix Issues](https://github.com/fermix-lang/fermix/issues)"
            )
            lines.append("")
        else:
            if discussions:
                lines.append("#### Community Discussions")
                lines.append("")
                for disc in discussions:
                    cat = f" · `{disc.category}`" if disc.category else ""
                    title = sanitize_title(disc.title)
                    lines.append(f"- [{disc.repo}#{disc.number} — {title}]({disc.url}){cat}")
                lines.append("")
            if issues:
                lines.append("#### Open Help-Wanted & Wheel-Testing Issues")
                lines.append("")
                for issue in issues:
                    tags = " · ".join(f"`{lbl}`" for lbl in issue.labels)
                    suffix = f" · {tags}" if tags else ""
                    if issue.architecture_gated:
                        suffix += (
                            " · **architecture-gated (`human:architecture`)** — "
                            "maintainer decision required before claiming"
                        )
                    title = sanitize_title(issue.title)
                    lines.append(
                        f"- [{issue.repo}#{issue.number} — {title}]({issue.html_url}){suffix}"
                    )
                lines.append("")
        lines.append(
            "_Refreshed automatically from GitHub Discussions & Issues across public "
            "`fermix-lang` repositories._"
        )
    else:
        lines.append("<!-- 由 scripts/sync_org_profile.py 自动生成，请勿修改标记内部内容。 -->")
        lines.append("")
        lines.append("### 实时动态 · 开放中的社区协作")
        lines.append("")
        if metrics is not None:
            lines.append("#### 生态实时快照（跨仓 SSOT）")
            lines.append("")
            lines.append(
                f"- **发行版与编译器 ABI**：`{metrics.compiler_version}` · "
                f"`{metrics.abi_version}`（`\"FMX1\"`）· "
                f"`{metrics.stage1_stdlib_count}` 个 Stage-1 标准库模块"
                "（`bootstrap/stage1/stdlib_*.fmx`）"
            )
            lines.append(
                f"- **形式化证明（Lean 4）**：`{metrics.formal_modules_count}` 个已验证 "
                "`.lean` 模块（[`fermix-formal/FermixFormal/`]"
                "(https://github.com/fermix-lang/fermix-formal/tree/main/FermixFormal)）"
            )
            lines.append(
                f"- **纯 Fermix 系统轮子**：`{metrics.wheels_count}` 个已验证轮子"
                "（[`fermix-wheels/wheels/`](https://github.com/fermix-lang/fermix-wheels/tree/main/wheels)）"
            )
            lines.append(
                f"- **裸机内核模块**：`{metrics.kernel_modules_count}` 个纯 Fermix 模块"
                "（[`fermix-os/kernel/src/`](https://github.com/fermix-lang/fermix-os/tree/main/kernel/src)）"
            )
            lines.append("")
        if not discussions and not issues:
            lines.append(
                "当前 `fermix-lang` 组织下暂无待认领的开放讨论或 `help wanted` / "
                "`wheel-testing` 悬赏任务。"
            )
            lines.append("")
            lines.append(
                "- 发起语言设计讨论、问答或真实轮子提案：前往 "
                "[fermix-lang/fermix Discussions](https://github.com/fermix-lang/fermix/discussions)"
            )
            lines.append(
                "- 提交造轮子暴露的编译器最小复现或认领工程任务：前往 "
                "[fermix-lang/fermix Issues](https://github.com/fermix-lang/fermix/issues)"
            )
            lines.append("")
        else:
            if discussions:
                lines.append("#### 开放中的社区讨论（Discussions）")
                lines.append("")
                for disc in discussions:
                    cat = f" · `{disc.category}`" if disc.category else ""
                    title = sanitize_title(disc.title)
                    lines.append(f"- [{disc.repo}#{disc.number} — {title}]({disc.url}){cat}")
                lines.append("")
            if issues:
                lines.append("#### 开放中的工程与轮子压测悬赏（Issues）")
                lines.append("")
                for issue in issues:
                    tags = " · ".join(f"`{lbl}`" for lbl in issue.labels)
                    suffix = f" · {tags}" if tags else ""
                    if issue.architecture_gated:
                        suffix += (
                            " · **架构门控（`human:architecture`）** — "
                            "需先由维护者裁决后方可认领"
                        )
                    title = sanitize_title(issue.title)
                    lines.append(
                        f"- [{issue.repo}#{issue.number} — {title}]({issue.html_url}){suffix}"
                    )
                lines.append("")
        lines.append(
            "_本区块由 `fermix-lang` 组织下所有公开仓库的 Discussions 与 Issues 自动刷新。_"
        )

    lines.append(END_MARKER)
    return "\n".join(lines)


def replace_block(content: str, rendered: str, file_label: str) -> str:
    start_idx = content.find(START_MARKER)
    end_idx = content.find(END_MARKER)
    if start_idx == -1 or end_idx == -1 or end_idx < start_idx:
        raise ValueError(
            f"{file_label}: missing or malformed {START_MARKER} .. {END_MARKER} markers"
        )
    return content[:start_idx] + rendered + content[end_idx + len(END_MARKER) :]


def _github_headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "fermix-lang-org-sync",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def github_get_json(path: str) -> Any:
    url = f"https://api.github.com{path}"
    req = urllib.request.Request(url, headers=_github_headers(), method="GET")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def github_graphql(query: str, variables: dict[str, Any]) -> dict[str, Any]:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        raise RuntimeError("GITHUB_TOKEN is required for live GraphQL Discussions queries")
    payload = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    headers = _github_headers()
    headers["Content-Type"] = "application/json"
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        data: dict[str, Any] = json.loads(resp.read().decode("utf-8"))
        return data


def discover_org_repos(offline: bool) -> list[str]:
    if offline:
        return list(DEFAULT_REPOS)
    payload = github_get_json(f"/orgs/{ORG}/repos?type=public&per_page=100&sort=updated")
    if not isinstance(payload, list):
        raise RuntimeError(f"/orgs/{ORG}/repos: expected list response")
    repos = [
        str(item["name"])
        for item in payload
        if isinstance(item, dict)
        and isinstance(item.get("name"), str)
        and item["name"] != ".github"
        and not item.get("archived", False)
    ]
    return repos or list(DEFAULT_REPOS)


def fetch_issues(offline: bool, repos: Sequence[str]) -> list[OrgIssue]:
    if offline:
        log("offline mode: using deterministic sample issues")
        return merge_issues([SAMPLE_ISSUES])

    groups: list[list[OrgIssue]] = []
    for repo in repos:
        for label in LABELS:
            query = urllib.parse.urlencode(
                {
                    "state": "open",
                    "labels": label,
                    "per_page": "20",
                    "sort": "updated",
                    "direction": "desc",
                }
            )
            payload = github_get_json(f"/repos/{ORG}/{repo}/issues?{query}")
            if not isinstance(payload, list):
                raise RuntimeError(f"/repos/{ORG}/{repo}/issues: expected list response")
            issues: list[OrgIssue] = []
            for item in payload:
                if not isinstance(item, dict) or "pull_request" in item:
                    continue
                raw_labels = item.get("labels") or []
                label_names = [
                    lbl["name"]
                    for lbl in raw_labels
                    if isinstance(lbl, dict) and isinstance(lbl.get("name"), str)
                ]
                normalized = normalize_labels(label_names)
                if not normalized:
                    continue
                architecture_gated = any(
                    name.lower() == "human:architecture" for name in label_names
                )
                issues.append(
                    OrgIssue(
                        repo=repo,
                        number=int(item["number"]),
                        title=str(item["title"]),
                        html_url=str(item["html_url"]),
                        labels=normalized,
                        updated_at=str(item["updated_at"]),
                        architecture_gated=architecture_gated,
                    )
                )
            groups.append(issues)
    return merge_issues(groups)


def fetch_discussions(
    offline: bool,
    repos: Sequence[str] = (DISCUSSION_REPO,),
) -> list[OrgDiscussion]:
    if offline:
        log("offline mode: using deterministic sample discussions")
        return select_discussions(SAMPLE_DISCUSSIONS)

    open_discussions: list[OrgDiscussion] = []
    for repo in repos:
        payload = github_graphql(DISCUSSIONS_QUERY, {"owner": ORG, "name": repo})
        errors = payload.get("errors")
        if isinstance(errors, list) and errors:
            messages = "; ".join(str(err.get("message", "unknown error")) for err in errors)
            raise RuntimeError(f"GraphQL discussions query failed for {repo}: {messages}")

        repo_data = (payload.get("data") or {}).get("repository") or {}
        if not repo_data.get("hasDiscussionsEnabled", False):
            continue

        pinned_nodes = (repo_data.get("pinnedDiscussions") or {}).get("nodes") or []
        pinned_numbers: set[int] = {
            int(node["discussion"]["number"])
            for node in pinned_nodes
            if isinstance(node, dict)
            and isinstance(node.get("discussion"), dict)
            and isinstance(node["discussion"].get("number"), int)
        }

        discussion_nodes = (repo_data.get("discussions") or {}).get("nodes") or []
        for node in discussion_nodes:
            if not isinstance(node, dict) or node.get("closed"):
                continue
            category_obj = node.get("category")
            category_name = (
                str(category_obj["name"])
                if isinstance(category_obj, dict) and isinstance(category_obj.get("name"), str)
                else ""
            )
            if bool(node.get("locked", False)):
                continue
            if category_name in EXCLUDED_DISCUSSION_CATEGORIES:
                continue
            num = int(node["number"])
            open_discussions.append(
                OrgDiscussion(
                    repo=repo,
                    number=num,
                    title=str(node["title"]),
                    url=str(node["url"]),
                    category=category_name,
                    updated_at=str(node["updatedAt"]),
                    pinned=num in pinned_numbers,
                    locked=bool(node.get("locked", False)),
                )
            )
    return select_discussions(open_discussions)


def fetch_ecosystem_metrics(offline: bool) -> EcosystemMetrics | None:
    if offline:
        log("offline mode: using deterministic sample ecosystem SSOT metrics")
        return SAMPLE_METRICS

    try:
        compiler_version = "v1.0.0-beta.1"
        abi_version = "ABI v1.0.0-beta.1 (1.0.0-beta.1)"

        try:
            manifest_payload = github_get_json(f"/repos/{ORG}/fermix/contents/ssot/manifest.json")
            if isinstance(manifest_payload, dict) and isinstance(
                manifest_payload.get("content"), str
            ):
                raw_manifest = json.loads(
                    base64.b64decode(manifest_payload["content"]).decode("utf-8", errors="replace")
                )
                if isinstance(raw_manifest, dict):
                    if isinstance(raw_manifest.get("compiler_version"), str):
                        compiler_version = raw_manifest["compiler_version"].strip()
                    if isinstance(raw_manifest.get("abi_version"), str):
                        raw_abi = raw_manifest["abi_version"].strip()
                        abi_version = (
                            raw_abi if raw_abi.startswith("ABI ") else f"ABI v{raw_abi} ({raw_abi})"
                        )
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise

        spec_payload = github_get_json(f"/repos/{ORG}/fermix/contents/SPEC.md")
        if isinstance(spec_payload, dict) and isinstance(spec_payload.get("content"), str):
            raw_spec = base64.b64decode(spec_payload["content"]).decode("utf-8", errors="replace")
            match = SPEC_ABI_RE.search(raw_spec)
            if match:
                abi_version = f"{match.group(1)} ({match.group(2)})"

        stage1_payload = github_get_json(f"/repos/{ORG}/fermix/contents/bootstrap/stage1")
        stage1_stdlib_count = (
            sum(
                1
                for item in stage1_payload
                if isinstance(item, dict)
                and item.get("type") == "file"
                and isinstance(item.get("name"), str)
                and item["name"].startswith("stdlib_")
                and item["name"].endswith(".fmx")
            )
            if isinstance(stage1_payload, list)
            else 0
        )

        formal_payload = github_get_json(f"/repos/{ORG}/fermix-formal/contents/FermixFormal")
        formal_modules_count = (
            sum(
                1
                for item in formal_payload
                if isinstance(item, dict)
                and item.get("type") == "file"
                and isinstance(item.get("name"), str)
                and item["name"].endswith(".lean")
            )
            if isinstance(formal_payload, list)
            else 0
        )

        wheels_payload = github_get_json(f"/repos/{ORG}/fermix-wheels/contents/wheels")
        wheels_count = (
            sum(
                1
                for item in wheels_payload
                if isinstance(item, dict) and item.get("type") == "dir"
            )
            if isinstance(wheels_payload, list)
            else 0
        )

        kernel_payload = github_get_json(f"/repos/{ORG}/fermix-os/contents/kernel/src")
        kernel_modules_count = (
            sum(
                1
                for item in kernel_payload
                if isinstance(item, dict)
                and item.get("type") == "file"
                and isinstance(item.get("name"), str)
                and item["name"].endswith(".fmx")
            )
            if isinstance(kernel_payload, list)
            else 0
        )

        return EcosystemMetrics(
            abi_version=abi_version,
            stage1_stdlib_count=stage1_stdlib_count,
            wheels_count=wheels_count,
            kernel_modules_count=kernel_modules_count,
            formal_modules_count=formal_modules_count,
            compiler_version=compiler_version,
        )
    except (OSError, RuntimeError, ValueError, urllib.error.URLError) as exc:
        log(f"warning: skipping live ecosystem SSOT metrics ({exc})")
        return None


def sync_profile(root: Path, dry_run: bool, offline: bool) -> None:
    repos = discover_org_repos(offline=offline)
    issues = fetch_issues(offline=offline, repos=repos)
    discussions = fetch_discussions(offline=offline, repos=repos)
    metrics = fetch_ecosystem_metrics(offline=offline)
    log(
        f"scanned {len(repos)} repo(s) ({', '.join(repos)}): fetched {len(discussions)} "
        f"open discussion(s) and {len(issues)} open issue(s)"
    )

    for target in TARGETS:
        file_path = root / target.file
        original = file_path.read_text(encoding="utf-8")
        rendered = render_block(
            target.lang, issues=issues, discussions=discussions, metrics=metrics
        )
        updated = replace_block(original, rendered, target.file)

        if dry_run:
            print(f"\n===== {target.file} (dry-run) =====\n{rendered}\n")
            continue

        if updated == original:
            log(f"{target.file}: unchanged, skipped")
            continue

        file_path.write_text(updated, encoding="utf-8", newline="\n")
        log(f"{target.file}: updated")


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Sync fermix-lang organization profile signals.")
    parser.add_argument("--dry-run", action="store_true", help="Render without writing files.")
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Use deterministic sample data without calling GitHub API.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        sync_profile(root=ROOT, dry_run=args.dry_run, offline=args.offline)
    except (OSError, RuntimeError, ValueError, urllib.error.URLError) as exc:
        print(f"[org-sync] failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
