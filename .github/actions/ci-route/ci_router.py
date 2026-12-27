#!/usr/bin/env python3
"""Reusable Fail-Closed CI Manifest Router for fermix-lang repositories.

Evaluates changed paths against a caller-provided JSON manifest (default
`.github/ci-routes.json`) with strict fail-closed semantics:
- Repo-agnostic: supports any lane names defined in the caller's manifest.
- Zero external dependencies: pure Python 3.11+ standard library only.
- Fail-closed: non-PR / always-full events, missing diff bounds, git diff
  errors, empty diff results, matches in `always_full_paths`, or unknown
  top-level directories (when `known_top_level_paths` is non-empty) all force
  every lane in the manifest to `true` (`mode="full"`).
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import subprocess
from functools import cache
from pathlib import Path
from typing import Any

DEFAULT_SCHEMA = "ci-routes-v1"


def _has_traversal_segment(raw_path: str) -> bool:
    """Return True if *raw_path* contains a parent-directory traversal segment ``..``."""
    return ".." in raw_path.strip().replace("\\", "/").split("/")


def normalize_repo_path(raw_path: str) -> str:
    """Normalize a repository-relative POSIX path."""
    cleaned = raw_path.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/")


def match_pattern(path: str, pattern: str) -> bool:
    """Deterministically match a POSIX path against a glob pattern with `**`."""
    norm_path = normalize_repo_path(path)
    norm_pattern = normalize_repo_path(pattern)
    if not norm_path or not norm_pattern:
        return False

    p_parts = tuple(norm_path.split("/"))
    g_parts = tuple(norm_pattern.split("/"))

    @cache
    def _match(p_idx: int, g_idx: int) -> bool:
        if g_idx == len(g_parts):
            return p_idx == len(p_parts)
        token = g_parts[g_idx]
        if token == "**":
            if _match(p_idx, g_idx + 1):
                return True
            return p_idx < len(p_parts) and _match(p_idx + 1, g_idx)
        if p_idx == len(p_parts):
            return False
        if fnmatch.fnmatchcase(p_parts[p_idx], token):
            return _match(p_idx + 1, g_idx + 1)
        return False

    return _match(0, 0)


def load_manifest(manifest_path: Path) -> dict[str, Any]:
    """Load and validate a repo-agnostic CI routes manifest JSON."""
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Manifest root must be a JSON object")

    schema = data.get("schema", DEFAULT_SCHEMA)
    if not isinstance(schema, str) or not schema.strip():
        raise ValueError("Manifest field 'schema' must be a non-empty string when provided")

    for key in (
        "always_full_events",
        "always_full_paths",
        "known_top_level_paths",
        "docs_only_routable_events",
        "docs_only_patterns",
    ):
        val = data.get(key, [])
        if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
            raise ValueError(f"Manifest field {key!r} must be a list of strings")

    lanes = data.get("lanes")
    if not isinstance(lanes, dict) or not lanes:
        raise ValueError("Manifest field 'lanes' must be a non-empty object")

    for lane_name, lane_cfg in lanes.items():
        if not isinstance(lane_name, str) or not lane_name.strip():
            raise ValueError("Manifest lane names must be non-empty strings")
        if not isinstance(lane_cfg, dict):
            raise ValueError(f"Lane {lane_name!r} configuration must be a JSON object")
        patterns = lane_cfg.get("patterns", [])
        if not isinstance(patterns, list) or not all(isinstance(p, str) for p in patterns):
            raise ValueError(f"Lane {lane_name!r} patterns must be a list of strings")
        for flag in ("always_run", "always"):
            if flag in lane_cfg and not isinstance(lane_cfg[flag], bool):
                raise ValueError(f"Lane {lane_name!r} field {flag!r} must be a boolean")

    return {
        "schema": schema.strip(),
        "always_full_events": list(data.get("always_full_events", [])),
        "always_full_paths": list(data.get("always_full_paths", [])),
        "known_top_level_paths": list(data.get("known_top_level_paths", [])),
        "docs_only_routable_events": list(data.get("docs_only_routable_events", [])),
        "docs_only_patterns": list(data.get("docs_only_patterns", [])),
        "lanes": lanes,
    }


def _all_lanes_true(manifest: dict[str, Any]) -> dict[str, bool]:
    return {lane: True for lane in manifest["lanes"]}


def _git_diff_files(
    base_sha: str,
    head_sha: str,
    repo_root: Path | None = None,
) -> tuple[list[str] | None, str | None]:
    """Run `git diff --name-only <base> <head>` and return normalized paths or an error."""
    cmd = ["git", "diff", "--name-only", base_sha, head_sha]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(repo_root) if repo_root else None,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        return None, f"git diff invocation failed: {exc}"
    if proc.returncode != 0:
        err_lines = (proc.stderr or proc.stdout or "").strip().splitlines()
        detail = err_lines[0] if err_lines else f"exit code {proc.returncode}"
        return None, f"git diff failed ({proc.returncode}): {detail}"
    files = [
        normalize_repo_path(line)
        for line in proc.stdout.splitlines()
        if normalize_repo_path(line)
    ]
    return files, None


def compute_routes(
    manifest: dict[str, Any],
    *,
    event: str,
    base_sha: str | None = None,
    head_sha: str | None = None,
    files: list[str] | None = None,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Compute fail-closed CI lane decisions for the given event and changed files."""
    schema = str(manifest.get("schema") or DEFAULT_SCHEMA)
    always_full_events = set(manifest.get("always_full_events", []))
    always_full_paths = list(manifest.get("always_full_paths", []))
    known_top_level = set(manifest.get("known_top_level_paths", []))
    docs_only_routable_events = set(manifest.get("docs_only_routable_events", []))
    docs_only_patterns = list(manifest.get("docs_only_patterns", []))
    lanes_cfg: dict[str, dict[str, Any]] = manifest["lanes"]
    is_docs_only_candidate = bool(
        event and event in docs_only_routable_events and docs_only_patterns
    )

    def _full(reason: str, changed: list[str]) -> dict[str, Any]:
        return {
            "schema": schema,
            "event": event,
            "mode": "full",
            "reason": " ".join(reason.split()),
            "changed_files": changed,
            "lanes": _all_lanes_true(manifest),
        }

    raw_traversal = [p for p in (files or []) if _has_traversal_segment(p)]
    if raw_traversal:
        return _full(
            f"path '{raw_traversal[0]}' contains traversal segment '..' (fail-closed)",
            [normalize_repo_path(f) for f in (files or []) if normalize_repo_path(f)],
        )

    normalized_input_files: list[str] | None = None
    if files is not None:
        normalized_input_files = [
            normalize_repo_path(f) for f in files if normalize_repo_path(f)
        ]

    if not event or (event in always_full_events and not is_docs_only_candidate):
        return _full(
            f"event '{event or 'unknown'}' requires full CI",
            normalized_input_files or [],
        )

    if normalized_input_files is None:
        if not base_sha or not head_sha:
            return _full("missing base_sha or head_sha (fail-closed)", [])
        diff_files, diff_err = _git_diff_files(base_sha, head_sha, repo_root=repo_root)
        if diff_err is not None or diff_files is None:
            return _full(f"{diff_err or 'git diff failed'} (fail-closed)", [])
        if not diff_files:
            return _full("empty git diff file list (fail-closed)", [])
        changed_files = diff_files
    else:
        changed_files = normalized_input_files
        if not changed_files:
            return _full("empty changed files list (fail-closed)", [])

    for path in changed_files:
        if _has_traversal_segment(path):
            return _full(
                f"path '{path}' contains traversal segment '..' (fail-closed)",
                changed_files,
            )

    for path in changed_files:
        for full_pat in always_full_paths:
            if match_pattern(path, full_pat):
                return _full(
                    f"changed path '{path}' matches always_full_paths '{full_pat}'",
                    changed_files,
                )

    if known_top_level:
        for path in changed_files:
            top_level = path.split("/", 1)[0]
            if top_level not in known_top_level:
                return _full(
                    f"unknown top-level path '{top_level}' from '{path}' (fail-closed)",
                    changed_files,
                )

    if is_docs_only_candidate:
        non_doc = next(
            (
                path
                for path in changed_files
                if not any(match_pattern(path, pat) for pat in docs_only_patterns)
            ),
            None,
        )
        if non_doc is None:
            docs_lanes = {
                lane_name: bool(lane_cfg.get("always_run", False))
                or bool(lane_cfg.get("always", False))
                for lane_name, lane_cfg in lanes_cfg.items()
            }
            return {
                "schema": schema,
                "event": event,
                "mode": "merge-group-docs-only",
                "reason": (
                    f"all {len(changed_files)} changed file(s) matched docs_only_patterns "
                    f"on '{event}'"
                ),
                "changed_files": changed_files,
                "lanes": docs_lanes,
            }
        if event in always_full_events:
            return _full(
                f"event '{event}' touched non-docs path '{non_doc}' (fail-closed)",
                changed_files,
            )

    if known_top_level:
        all_rule_patterns = [
            pat
            for lane_cfg in lanes_cfg.values()
            for pat in lane_cfg.get("patterns", [])
        ] + docs_only_patterns
        for path in changed_files:
            if not any(match_pattern(path, pat) for pat in all_rule_patterns):
                return _full(
                    f"unmatched path '{path}' under known top-level directory (fail-closed)",
                    changed_files,
                )

    lane_decisions: dict[str, bool] = {}
    for lane_name, lane_cfg in lanes_cfg.items():
        if bool(lane_cfg.get("always_run", False)) or bool(lane_cfg.get("always", False)):
            lane_decisions[lane_name] = True
            continue
        patterns = lane_cfg.get("patterns", [])
        lane_decisions[lane_name] = any(
            match_pattern(path, pat) for path in changed_files for pat in patterns
        )

    return {
        "schema": schema,
        "event": event,
        "mode": "pr-routed",
        "reason": f"routed {len(changed_files)} changed file(s) via {schema}",
        "changed_files": changed_files,
        "lanes": lane_decisions,
    }


def write_github_output(output_path: Path, result: dict[str, Any]) -> None:
    """Append mode, reason, lanes_json, and per-lane booleans to a GitHub Actions output file."""
    reason_line = " ".join(str(result["reason"]).split())
    lanes_json = json.dumps(result["lanes"], sort_keys=True, separators=(",", ":"))
    lines = [
        f"mode={result['mode']}",
        f"reason={reason_line}",
        f"lanes_json={lanes_json}",
    ]
    for lane_name, enabled in result["lanes"].items():
        lines.append(f"{lane_name}={'true' if enabled else 'false'}")
    with output_path.open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def render_step_summary(result: dict[str, Any]) -> str:
    """Render a concise Markdown summary for GitHub Actions step summary."""
    rows = [
        "### CI Manifest Route",
        "",
        f"- **Event:** `{result['event']}`",
        f"- **Mode:** `{result['mode']}`",
        f"- **Reason:** {result['reason']}",
        f"- **Changed files:** {len(result['changed_files'])}",
        "",
        "| Lane | Run |",
        "| --- | --- |",
    ]
    for lane_name, enabled in result["lanes"].items():
        status = "yes (`true`)" if enabled else "skip (`false`)"
        rows.append(f"| `{lane_name}` | {status} |")
    rows.append("")
    return "\n".join(rows)


def write_step_summary(summary_path: Path, result: dict[str, Any]) -> None:
    """Append Markdown routing summary to a GitHub Actions step summary file."""
    with summary_path.open("a", encoding="utf-8") as fh:
        fh.write(render_step_summary(result))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Evaluate a repository CI routes manifest with fail-closed semantics."
    )
    parser.add_argument(
        "--manifest",
        default=".github/ci-routes.json",
        help="Path to the CI routes JSON manifest (default: .github/ci-routes.json)",
    )
    parser.add_argument(
        "--event",
        required=True,
        help="GitHub Actions event name (e.g. pull_request, push, merge_group)",
    )
    parser.add_argument(
        "--base-sha",
        default="",
        help="Base commit SHA for pull_request diff",
    )
    parser.add_argument(
        "--head-sha",
        default="",
        help="Head commit SHA for pull_request diff",
    )
    parser.add_argument(
        "--files",
        default=None,
        help="Comma-separated list of changed files (for deterministic unit/smoke testing)",
    )
    parser.add_argument(
        "--github-output",
        default="",
        help="Path to $GITHUB_OUTPUT file to append routing outputs",
    )
    parser.add_argument(
        "--step-summary",
        default="",
        help="Path to $GITHUB_STEP_SUMMARY file to append Markdown summary",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="emit_json",
        help="Print full routing decision as JSON to stdout",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    manifest = load_manifest(Path(args.manifest))

    files_list: list[str] | None = None
    if args.files is not None:
        files_list = [part for part in args.files.split(",") if part.strip()]

    result = compute_routes(
        manifest,
        event=args.event.strip(),
        base_sha=args.base_sha.strip() or None,
        head_sha=args.head_sha.strip() or None,
        files=files_list,
    )

    if args.github_output:
        write_github_output(Path(args.github_output), result)
    if args.step_summary:
        write_step_summary(Path(args.step_summary), result)

    if args.emit_json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        enabled = [k for k, v in result["lanes"].items() if v]
        print(
            f"CI route mode={result['mode']} ({result['reason']}): "
            f"enabled=[{', '.join(enabled)}]"
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
