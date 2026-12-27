#!/usr/bin/env python3
"""Biweekly architecture drift & human-review rate audit for fermix-lang.

Zero external runtime dependencies (Python 3.11+ standard library only).

Computes:
  1. Human-review rate (``review:deep`` / ``impact:tcb`` / ``human:architecture``)
     against target (<2%) and escalation threshold (>5%).
  2. Potential false-positive candidates for allowlist tuning (docs/test-only
     or small-churn diffs).
  3. Architecture drift signals: repeatedly churned core files, oversized PRs,
     and stale ``status:in-progress`` / ``human:architecture`` locks (>7 days).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ORG = "fermix-lang"
DEFAULT_REPOS: tuple[str, ...] = (
    "fermix",
    "fermix-formal",
    "fermix-wheels",
    "fermix-os",
)

HUMAN_GATE_LABELS: tuple[str, ...] = (
    "review:deep",
    "impact:tcb",
    "human:architecture",
)
STALE_LOCK_LABELS: tuple[str, ...] = (
    "status:in-progress",
    "human:architecture",
)


@dataclass(frozen=True)
class AuditThresholds:
    window_days: int = 14
    target_human_review_rate: float = 0.02
    alert_human_review_rate: float = 0.05
    false_positive_max_churn: int = 80
    core_file_touch_threshold: int = 3
    oversized_pr_churn: int = 500
    stale_lock_days: int = 7


@dataclass(frozen=True)
class HumanReviewSummary:
    total_merged_prs: int
    human_gated_prs: int
    human_review_rate: float
    status: str  # empty | healthy | watch | alert


@dataclass(frozen=True)
class FalsePositiveCandidate:
    number: int
    title: str
    matched_labels: tuple[str, ...]
    reason: str
    total_churn: int
    file_count: int
    url: str = ""
    repo: str = ""


@dataclass(frozen=True)
class CoreFileHotspot:
    path: str
    touch_count: int


@dataclass(frozen=True)
class OversizedPrSignal:
    number: int
    title: str
    total_churn: int
    file_count: int
    url: str = ""
    repo: str = ""


@dataclass(frozen=True)
class StaleLockSignal:
    number: int
    title: str
    labels: tuple[str, ...]
    age_days: int
    url: str = ""
    repo: str = ""


@dataclass(frozen=True)
class DriftSignals:
    core_file_hotspots: tuple[CoreFileHotspot, ...]
    oversized_prs: tuple[OversizedPrSignal, ...]
    stale_locks: tuple[StaleLockSignal, ...]


@dataclass(frozen=True)
class ArchDriftReport:
    window_start: str
    window_end: str
    window_days: int
    thresholds: AuditThresholds
    human_review: HumanReviewSummary
    false_positive_candidates: tuple[FalsePositiveCandidate, ...]
    drift_signals: DriftSignals


def _parse_iso(raw: str) -> datetime | None:
    text = raw.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def _format_iso(dt: datetime) -> str:
    return dt.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _normalize_labels(raw_labels: object) -> list[str]:
    if not isinstance(raw_labels, list):
        return []
    seen: set[str] = set()
    ordered: list[str] = []
    for item in raw_labels:
        name = ""
        if isinstance(item, str):
            name = item.strip().lower()
        elif isinstance(item, dict) and isinstance(item.get("name"), str):
            name = item["name"].strip().lower()
        if name and name not in seen:
            seen.add(name)
            ordered.append(name)
    return ordered


def _is_doc_or_test_path(raw_path: str) -> bool:
    norm = raw_path.strip().replace("\\", "/").lstrip("./").lower()
    if not norm:
        return False
    if norm.endswith((".md", ".mdx", ".txt", ".rst")):
        return True
    if norm.startswith(("docs/", "tests/", "test/")):
        return True
    if "/tests/" in norm or "/test/" in norm:
        return True
    filename = norm.rsplit("/", 1)[-1]
    return filename.startswith("test_") or ".test." in filename or "_test." in filename


def audit_architecture_drift(
    *,
    pull_requests: list[dict[str, Any]],
    issues: list[dict[str, Any]],
    now: datetime | str | None = None,
    thresholds: AuditThresholds | None = None,
) -> ArchDriftReport:
    cfg = thresholds if thresholds is not None else AuditThresholds()
    if isinstance(now, datetime):
        now_dt = now.astimezone(UTC) if now.tzinfo is not None else now.replace(tzinfo=UTC)
    elif isinstance(now, str) and now.strip():
        parsed = _parse_iso(now)
        if parsed is None:
            raise ValueError(f"Invalid ISO timestamp for --now: {now!r}")
        now_dt = parsed.astimezone(UTC)
    else:
        now_dt = datetime.now(UTC)

    window_start_dt = now_dt - timedelta(days=cfg.window_days)
    human_gate_set = set(HUMAN_GATE_LABELS)
    stale_lock_set = set(STALE_LOCK_LABELS)

    merged_in_window: list[dict[str, Any]] = []
    for pr in pull_requests:
        merged_raw = str(pr.get("mergedAt") or pr.get("merged_at") or "")
        merged_dt = _parse_iso(merged_raw)
        if merged_dt is None:
            continue
        if window_start_dt <= merged_dt <= now_dt:
            merged_in_window.append(pr)

    total_merged = len(merged_in_window)
    human_gated = 0
    false_positives: list[FalsePositiveCandidate] = []
    oversized: list[OversizedPrSignal] = []
    file_touches: Counter[str] = Counter()

    for pr in merged_in_window:
        number = int(pr.get("number", 0))
        title = str(pr.get("title", "")).strip()
        url = str(pr.get("url") or pr.get("html_url") or "").strip()
        repo = str(pr.get("repo", "")).strip()
        labels = _normalize_labels(pr.get("labels"))
        raw_files = pr.get("filesChanged") or pr.get("files_changed") or []
        files = [str(f).strip().replace("\\", "/") for f in raw_files if str(f).strip()]
        additions = int(pr.get("additions") or 0)
        deletions = int(pr.get("deletions") or 0)
        total_churn = max(0, additions) + max(0, deletions)

        for path in set(files):
            key = f"{repo}:{path}" if repo else path
            file_touches[key] += 1

        if total_churn >= cfg.oversized_pr_churn:
            oversized.append(
                OversizedPrSignal(
                    number=number,
                    title=title,
                    total_churn=total_churn,
                    file_count=len(files),
                    url=url,
                    repo=repo,
                )
            )

        matched_gate = tuple(lbl for lbl in labels if lbl in human_gate_set)
        if matched_gate:
            human_gated += 1
            reasons: list[str] = []
            if files and all(_is_doc_or_test_path(p) for p in files):
                reasons.append("docs/test-only diff")
            if total_churn <= cfg.false_positive_max_churn and (files or total_churn > 0):
                reasons.append(
                    f"small churn ({total_churn} lines <= {cfg.false_positive_max_churn})"
                )
            if reasons:
                false_positives.append(
                    FalsePositiveCandidate(
                        number=number,
                        title=title,
                        matched_labels=matched_gate,
                        reason="; ".join(reasons),
                        total_churn=total_churn,
                        file_count=len(files),
                        url=url,
                        repo=repo,
                    )
                )

    rate = (human_gated / total_merged) if total_merged > 0 else 0.0
    if total_merged == 0:
        status = "empty"
    elif rate > cfg.alert_human_review_rate:
        status = "alert"
    elif rate >= cfg.target_human_review_rate:
        status = "watch"
    else:
        status = "healthy"

    hotspots = tuple(
        CoreFileHotspot(path=path, touch_count=count)
        for path, count in sorted(file_touches.items(), key=lambda kv: (-kv[1], kv[0]))
        if count >= cfg.core_file_touch_threshold
    )
    oversized_sorted = tuple(
        sorted(oversized, key=lambda item: (-item.total_churn, item.repo, item.number))
    )

    stale_locks: list[StaleLockSignal] = []
    for issue in issues:
        state = str(issue.get("state", "open")).strip().lower()
        if state == "closed":
            continue
        labels = _normalize_labels(issue.get("labels"))
        matched_lock = tuple(lbl for lbl in labels if lbl in stale_lock_set)
        if not matched_lock:
            continue
        ts_raw = str(
            issue.get("updatedAt")
            or issue.get("updated_at")
            or issue.get("createdAt")
            or issue.get("created_at")
            or ""
        )
        ts_dt = _parse_iso(ts_raw)
        if ts_dt is None:
            continue
        age_days = int((now_dt - ts_dt).total_seconds() // 86400)
        if age_days > cfg.stale_lock_days:
            stale_locks.append(
                StaleLockSignal(
                    number=int(issue.get("number", 0)),
                    title=str(issue.get("title", "")).strip(),
                    labels=matched_lock,
                    age_days=age_days,
                    url=str(issue.get("url") or issue.get("html_url") or "").strip(),
                    repo=str(issue.get("repo", "")).strip(),
                )
            )
    stale_locks_sorted = tuple(
        sorted(stale_locks, key=lambda item: (-item.age_days, item.repo, item.number))
    )

    return ArchDriftReport(
        window_start=_format_iso(window_start_dt),
        window_end=_format_iso(now_dt),
        window_days=cfg.window_days,
        thresholds=cfg,
        human_review=HumanReviewSummary(
            total_merged_prs=total_merged,
            human_gated_prs=human_gated,
            human_review_rate=round(rate, 6),
            status=status,
        ),
        false_positive_candidates=tuple(false_positives),
        drift_signals=DriftSignals(
            core_file_hotspots=hotspots,
            oversized_prs=oversized_sorted,
            stale_locks=stale_locks_sorted,
        ),
    )


def _fmt_pct(rate: float) -> str:
    return f"{rate * 100:.2f}%"


def _fmt_ref(number: int, url: str, repo: str) -> str:
    label = f"{repo}#{number}" if repo else f"#{number}"
    return f"[{label}]({url})" if url else label


def render_arch_drift_markdown(report: ArchDriftReport) -> str:
    status_badges = {
        "empty": "NO_DATA (0 merged PRs)",
        "healthy": "HEALTHY (<2% target)",
        "watch": "WATCH (2%-5% band)",
        "alert": "ALERT (>5% escalation)",
    }
    hr = report.human_review
    cfg = report.thresholds

    lines = [
        f"## Biweekly Architecture Drift & Human-Review Rate Audit ({report.window_days}d)",
        "",
        f"- Window: `{report.window_start}` -> `{report.window_end}`",
        f"- Status: **{status_badges[hr.status]}**",
        f"- Human-gated PRs: **{hr.human_gated_prs} / {hr.total_merged_prs}** "
        f"({_fmt_pct(hr.human_review_rate)})",
        f"- Target: `< {_fmt_pct(cfg.target_human_review_rate)}` | "
        f"Escalation threshold: `> {_fmt_pct(cfg.alert_human_review_rate)}`",
        "",
        "### Potential False-Positive Candidates (Allowlist Tuning)",
        "",
    ]

    if not report.false_positive_candidates:
        lines.append("- None detected in this window.")
    else:
        for cand in report.false_positive_candidates:
            ref = _fmt_ref(cand.number, cand.url, cand.repo)
            lbls = ", ".join(cand.matched_labels)
            lines.append(f"- {ref} {cand.title} — labels: `{lbls}` ({cand.reason})")

    lines.extend(["", "### Architecture Drift Signals", ""])
    lines.extend([f"**Core File Hotspots (>= {cfg.core_file_touch_threshold} PR touches)**", ""])
    if not report.drift_signals.core_file_hotspots:
        lines.append("- None detected.")
    else:
        for hotspot in report.drift_signals.core_file_hotspots:
            lines.append(f"- `{hotspot.path}`: {hotspot.touch_count} PRs")

    lines.extend(["", f"**Oversized PR Churn (>= {cfg.oversized_pr_churn} lines)**", ""])
    if not report.drift_signals.oversized_prs:
        lines.append("- None detected.")
    else:
        for pr in report.drift_signals.oversized_prs:
            ref = _fmt_ref(pr.number, pr.url, pr.repo)
            lines.append(f"- {ref} {pr.title}: {pr.total_churn} lines ({pr.file_count} files)")

    lines.extend(["", f"**Stale Locks (> {cfg.stale_lock_days} days)**", ""])
    if not report.drift_signals.stale_locks:
        lines.append("- None detected.")
    else:
        for lock in report.drift_signals.stale_locks:
            ref = _fmt_ref(lock.number, lock.url, lock.repo)
            lbls = ", ".join(lock.labels)
            lines.append(f"- {ref} {lock.title}: `{lbls}` stale for {lock.age_days} days")

    return "\n".join(lines) + "\n"


def _github_get_json(url: str, token: str) -> Any:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "fermix-lang-arch-drift-audit",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_org_metrics(
    *,
    repos: tuple[str, ...] = DEFAULT_REPOS,
    window_days: int = 14,
    token: str = "",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Fetch recent merged PRs and open lock-labeled issues via GitHub REST API."""
    cutoff = datetime.now(UTC) - timedelta(days=window_days)
    pull_requests: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []

    for repo in repos:
        try:
            prs_data = _github_get_json(
                f"https://api.github.com/repos/{ORG}/{repo}/pulls"
                "?state=closed&sort=updated&direction=desc&per_page=100",
                token,
            )
            if isinstance(prs_data, list):
                for item in prs_data:
                    if not isinstance(item, dict):
                        continue
                    merged_at = item.get("merged_at")
                    if not isinstance(merged_at, str):
                        continue
                    dt = _parse_iso(merged_at)
                    if dt is None or dt < cutoff:
                        continue
                    number = int(item.get("number", 0))
                    additions = 0
                    deletions = 0
                    files_changed: list[str] = []
                    try:
                        detail = _github_get_json(
                            f"https://api.github.com/repos/{ORG}/{repo}/pulls/{number}",
                            token,
                        )
                        if isinstance(detail, dict):
                            additions = int(detail.get("additions") or 0)
                            deletions = int(detail.get("deletions") or 0)
                        files_data = _github_get_json(
                            f"https://api.github.com/repos/{ORG}/{repo}/pulls/{number}/files"
                            "?per_page=100",
                            token,
                        )
                        if isinstance(files_data, list):
                            files_changed = [
                                str(f["filename"])
                                for f in files_data
                                if isinstance(f, dict) and isinstance(f.get("filename"), str)
                            ]
                    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
                        pass

                    pull_requests.append(
                        {
                            "repo": repo,
                            "number": number,
                            "title": item.get("title", ""),
                            "mergedAt": merged_at,
                            "labels": item.get("labels", []),
                            "filesChanged": files_changed,
                            "additions": additions,
                            "deletions": deletions,
                            "url": item.get("html_url", ""),
                        }
                    )

            for lock_label in STALE_LOCK_LABELS:
                issues_data = _github_get_json(
                    f"https://api.github.com/repos/{ORG}/{repo}/issues"
                    f"?state=open&labels={lock_label}&per_page=100",
                    token,
                )
                if not isinstance(issues_data, list):
                    continue
                for item in issues_data:
                    if not isinstance(item, dict) or "pull_request" in item:
                        continue
                    issues.append(
                        {
                            "repo": repo,
                            "number": item.get("number", 0),
                            "title": item.get("title", ""),
                            "state": item.get("state", "open"),
                            "labels": item.get("labels", []),
                            "updatedAt": item.get("updated_at", ""),
                            "createdAt": item.get("created_at", ""),
                            "url": item.get("html_url", ""),
                        }
                    )
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError):
            continue

    return pull_requests, issues


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run biweekly architecture drift & human-review rate audit."
    )
    parser.add_argument(
        "--input",
        default="",
        help="Path to offline JSON fixture with pullRequests/issues arrays",
    )
    parser.add_argument(
        "--fetch-org",
        action="store_true",
        help="Fetch live metrics across fermix-lang core repositories via GitHub API",
    )
    parser.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
        help="Output format (default: markdown)",
    )
    parser.add_argument(
        "--now",
        default="",
        help="Override current timestamp (ISO-8601) for deterministic runs",
    )
    parser.add_argument(
        "--window-days",
        type=int,
        default=14,
        help="Audit lookback window in days (default: 14)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if bool(args.input) == bool(args.fetch_org):
        print(
            "Usage: arch_drift_audit.py (--input <metrics.json> | --fetch-org) "
            "[--format markdown|json] [--now <iso>] [--window-days <n>]",
            file=sys.stderr,
        )
        return 1

    if args.input:
        raw = Path(args.input).read_text(encoding="utf-8")
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise ValueError("Input JSON root must be an object")
        prs = parsed.get("pullRequests", parsed.get("pull_requests", []))
        issues = parsed.get("issues", [])
        if not isinstance(prs, list) or not isinstance(issues, list):
            raise ValueError("Input JSON pullRequests/issues must be arrays")
    else:
        token = os.environ.get("GITHUB_TOKEN", "").strip()
        prs, issues = fetch_org_metrics(window_days=args.window_days, token=token)

    report = audit_architecture_drift(
        pull_requests=prs,
        issues=issues,
        now=args.now or None,
        thresholds=AuditThresholds(window_days=args.window_days),
    )

    if args.format == "json":
        print(json.dumps(asdict(report), indent=2))
    else:
        print(render_arch_drift_markdown(report), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
