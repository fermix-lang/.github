#!/usr/bin/env python3
"""Cross-repository SSOT pin-drift auditor for fermix-lang.

Audits pinned SHA alignment across the four core repositories
(`fermix`, `fermix-formal`, `fermix-wheels`, `fermix-os`):

1. `TOOLCHAIN.toml` compiler commit SHA alignment across `fermix-wheels` and `fermix-os`
   (against `fermix`'s `ssot/manifest.json` when present, and cross-checked with each other).
2. `FERMIX_FORMAL_SHA` in `fermix/scripts/verify-translation-validation.py` alignment with
   `fermix-formal` `main` (and `ssot/manifest.json` when present).
3. `fermix-lang/.github` reusable workflow `@<sha>` alignment across all 4 core repositories.

Produces a deterministic JSON or Markdown drift report and exits non-zero under `--strict`
whenever drift is detected.

Zero external runtime dependencies (Python 3.11+ standard library only).
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import tomllib
import urllib.error
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

ORG = "fermix-lang"
CORE_REPOS: tuple[str, ...] = (
    "fermix",
    "fermix-formal",
    "fermix-wheels",
    "fermix-os",
)
TOOLCHAIN_REPOS: tuple[str, ...] = ("fermix-wheels", "fermix-os")
TV_SCRIPT_PATH = "scripts/verify-translation-validation.py"
MANIFEST_PATH = "ssot/manifest.json"

SHA_RE = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")
FORMAL_SHA_RE = re.compile(
    r"""(?m)^\s*FERMIX_FORMAL_SHA\s*=\s*["']([0-9a-f]{40}|[0-9a-f]{64})["']"""
)
ORG_WORKFLOW_USES_RE = re.compile(
    r"^\s*-?\s*uses:\s*(fermix-lang/\.github/\.github/(?:workflows|actions)/[^\s@#]+)@([^\s#]+)"
)

ReportFormat = Literal["markdown", "json"]


@dataclass(frozen=True)
class ManifestPins:
    compiler_version: str | None = None
    abi_version: str | None = None
    fermix_sha: str | None = None
    fermix_formal_sha: str | None = None
    org_github_sha: str | None = None
    lean_obligation_schema: str | None = None
    lean_bridge_schema: str | None = None


@dataclass(frozen=True)
class WorkflowPinRef:
    repo: str
    workflow: str
    target: str
    sha: str
    line: int


@dataclass(frozen=True)
class RepoPinSnapshot:
    fermix_main_sha: str | None
    fermix_formal_main_sha: str | None
    org_github_main_sha: str | None
    manifest: ManifestPins | None
    toolchain_refs: dict[str, str | None]
    fermix_formal_sha_in_fermix: str | None
    workflow_pins: tuple[WorkflowPinRef, ...]


@dataclass(frozen=True)
class DriftFinding:
    category: str
    repo: str
    location: str
    expected: str
    actual: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {
            "actual": self.actual,
            "category": self.category,
            "expected": self.expected,
            "location": self.location,
            "message": self.message,
            "repo": self.repo,
        }


@dataclass(frozen=True)
class PinDriftReport:
    manifest_source: str
    expected_toolchain_sha: str | None
    expected_formal_sha: str | None
    expected_workflow_sha: str | None
    findings: tuple[DriftFinding, ...]
    checked_repos: tuple[str, ...] = CORE_REPOS

    @property
    def has_drift(self) -> bool:
        return bool(self.findings)

    def to_dict(self) -> dict[str, Any]:
        return {
            "checked_repos": list(self.checked_repos),
            "drift_count": len(self.findings),
            "expected": {
                "fermix_formal_sha": self.expected_formal_sha,
                "org_github_workflow_sha": self.expected_workflow_sha,
                "toolchain_sha": self.expected_toolchain_sha,
            },
            "findings": [item.to_dict() for item in self.findings],
            "manifest_source": self.manifest_source,
            "status": "drift" if self.has_drift else "clean",
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, sort_keys=True)

    def to_markdown(self) -> str:
        status_label = f"DRIFT ({len(self.findings)} finding(s))" if self.has_drift else "CLEAN"
        lines: list[str] = [
            "## Cross-Repo SSOT Pin-Drift Audit",
            "",
            f"- **Status**: `{status_label}`",
            f"- **Reference Source**: `{self.manifest_source}`",
            f"- **Checked Repositories**: {', '.join(f'`{r}`' for r in self.checked_repos)}",
            "",
            "| Pin Target | Expected SHA |",
            "| --- | --- |",
            f"| `TOOLCHAIN.toml` (`fermix`) | `{_fmt_sha(self.expected_toolchain_sha)}` |",
            f"| `FERMIX_FORMAL_SHA` (`fermix-formal`) | `{_fmt_sha(self.expected_formal_sha)}` |",
            f"| `.github` Reusable Workflows | `{_fmt_sha(self.expected_workflow_sha)}` |",
            "",
        ]
        if not self.findings:
            lines.append("All audited cross-repository SHA pins are aligned.")
        else:
            lines.append("### Drift Findings")
            lines.append("")
            lines.append("| Category | Repo | Location | Expected | Actual |")
            lines.append("| --- | --- | --- | --- | --- |")
            for item in self.findings:
                lines.append(
                    f"| `{item.category}` | `{item.repo}` | `{item.location}` | "
                    f"`{_short_sha(item.expected)}` | `{_short_sha(item.actual)}` |"
                )
        return "\n".join(lines)


def _fmt_sha(sha: str | None) -> str:
    return sha if sha else "unpinned / peer-aligned"


def _short_sha(sha: str) -> str:
    if SHA_RE.match(sha):
        return sha[:12]
    return sha


def _valid_sha(value: Any) -> str | None:
    if isinstance(value, str):
        stripped = value.strip().lower()
        if SHA_RE.match(stripped):
            return stripped
    return None


def _pick_sha(mapping: dict[str, Any], keys: Sequence[str]) -> str | None:
    for key in keys:
        candidate = _valid_sha(mapping.get(key))
        if candidate is not None:
            return candidate
    return None


def _opt_str(mapping: dict[str, Any], key: str) -> str | None:
    value = mapping.get(key)
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return None


def parse_manifest(raw: dict[str, Any]) -> ManifestPins:
    """Parse `ssot/manifest.json` tolerating both flat and nested pin layouts."""
    raw_pins = raw.get("pins")
    pins: dict[str, Any] = raw_pins if isinstance(raw_pins, dict) else {}
    raw_repos = raw.get("repos")
    repos: dict[str, Any] = raw_repos if isinstance(raw_repos, dict) else {}

    def _repo_sha(repo_name: str) -> str | None:
        entry = repos.get(repo_name)
        if isinstance(entry, str):
            return _valid_sha(entry)
        if isinstance(entry, dict):
            return _pick_sha(entry, ("sha", "commit", "ref", "head"))
        return None

    fermix_sha = (
        _pick_sha(pins, ("fermix", "fermix_sha", "compiler_sha", "toolchain_sha"))
        or _pick_sha(raw, ("fermix_sha", "compiler_sha", "toolchain_sha"))
        or _repo_sha("fermix")
    )
    formal_sha = (
        _pick_sha(pins, ("fermix_formal", "fermix_formal_sha", "formal_sha"))
        or _pick_sha(raw, ("fermix_formal_sha", "formal_sha"))
        or _repo_sha("fermix-formal")
    )
    org_github_sha = (
        _pick_sha(
            pins,
            (
                "org_github_workflow_sha",
                "org_github",
                "org_github_sha",
                "github_workflow_sha",
                "dot_github_sha",
            ),
        )
        or _pick_sha(
            raw,
            (
                "org_github_workflow_sha",
                "org_github_sha",
                "github_workflow_sha",
                "dot_github_sha",
            ),
        )
        or _repo_sha(".github")
    )

    legacy_lean_schema = _opt_str(raw, "lean_schema")
    lean_obligation_schema = _opt_str(raw, "lean_obligation_schema") or legacy_lean_schema
    lean_bridge_schema = _opt_str(raw, "lean_bridge_schema") or legacy_lean_schema

    return ManifestPins(
        compiler_version=_opt_str(raw, "compiler_version"),
        abi_version=_opt_str(raw, "abi_version"),
        fermix_sha=fermix_sha,
        fermix_formal_sha=formal_sha,
        org_github_sha=org_github_sha,
        lean_obligation_schema=lean_obligation_schema,
        lean_bridge_schema=lean_bridge_schema,
    )


def parse_toolchain_ref(toml_text: str) -> str | None:
    """Extract `[compiler].ref` from a `TOOLCHAIN.toml` document."""
    try:
        data = tomllib.loads(toml_text)
    except tomllib.TOMLDecodeError:
        return None
    compiler = data.get("compiler")
    if not isinstance(compiler, dict):
        return None
    ref = compiler.get("ref")
    if not isinstance(ref, str):
        return None
    stripped = ref.strip()
    return stripped or None


def parse_fermix_formal_sha(py_text: str) -> str | None:
    """Extract `FERMIX_FORMAL_SHA` from `scripts/verify-translation-validation.py`."""
    match = FORMAL_SHA_RE.search(py_text)
    return match.group(1) if match else None


def extract_org_workflow_pins(
    repo: str,
    workflow_name: str,
    yml_text: str,
) -> list[WorkflowPinRef]:
    """Extract all `fermix-lang/.github` reusable workflow references from a YAML file."""
    refs: list[WorkflowPinRef] = []
    for idx, line in enumerate(yml_text.splitlines(), start=1):
        if line.lstrip().startswith("#"):
            continue
        match = ORG_WORKFLOW_USES_RE.match(line)
        if match is None:
            continue
        refs.append(
            WorkflowPinRef(
                repo=repo,
                workflow=workflow_name,
                target=match.group(1),
                sha=match.group(2),
                line=idx,
            )
        )
    return refs


def audit_pin_drift(
    snapshot: RepoPinSnapshot,
    *,
    manifest_source: str = "live-repo-metadata",
) -> PinDriftReport:
    """Compare all observed cross-repo pins and return a deterministic drift report."""
    findings: list[DriftFinding] = []
    manifest = snapshot.manifest

    # 1. TOOLCHAIN.toml alignment across fermix-wheels and fermix-os
    expected_toolchain_sha = (
        manifest.fermix_sha
        if manifest is not None and manifest.fermix_sha is not None
        else snapshot.fermix_main_sha
    )
    if expected_toolchain_sha is not None:
        for repo in TOOLCHAIN_REPOS:
            actual = snapshot.toolchain_refs.get(repo)
            if actual != expected_toolchain_sha:
                actual_label = actual or "<missing>"
                findings.append(
                    DriftFinding(
                        category="toolchain",
                        repo=repo,
                        location="TOOLCHAIN.toml",
                        expected=expected_toolchain_sha,
                        actual=actual_label,
                        message=(
                            f"{repo}/TOOLCHAIN.toml pins `{actual_label}` "
                            f"but expected `{expected_toolchain_sha}`"
                        ),
                    )
                )
    else:
        wheels_ref = snapshot.toolchain_refs.get("fermix-wheels")
        os_ref = snapshot.toolchain_refs.get("fermix-os")
        if wheels_ref is None:
            findings.append(
                DriftFinding(
                    category="toolchain",
                    repo="fermix-wheels",
                    location="TOOLCHAIN.toml",
                    expected=os_ref or "<40/64-char sha>",
                    actual="<missing>",
                    message="fermix-wheels/TOOLCHAIN.toml is missing `[compiler].ref`",
                )
            )
        if os_ref is None:
            findings.append(
                DriftFinding(
                    category="toolchain",
                    repo="fermix-os",
                    location="TOOLCHAIN.toml",
                    expected=wheels_ref or "<40/64-char sha>",
                    actual="<missing>",
                    message="fermix-os/TOOLCHAIN.toml is missing `[compiler].ref`",
                )
            )
        if wheels_ref is not None and os_ref is not None and wheels_ref != os_ref:
            findings.append(
                DriftFinding(
                    category="toolchain",
                    repo="fermix-os",
                    location="TOOLCHAIN.toml",
                    expected=wheels_ref,
                    actual=os_ref,
                    message=(
                        "TOOLCHAIN.toml divergence between fermix-wheels "
                        f"(`{wheels_ref}`) and fermix-os (`{os_ref}`)"
                    ),
                )
            )

    # 2. FERMIX_FORMAL_SHA alignment with fermix-formal main (and manifest if present)
    expected_formal_sha = (
        manifest.fermix_formal_sha
        if manifest is not None and manifest.fermix_formal_sha is not None
        else snapshot.fermix_formal_main_sha
    )
    if (
        manifest is not None
        and manifest.fermix_formal_sha is not None
        and snapshot.fermix_formal_main_sha is not None
        and manifest.fermix_formal_sha != snapshot.fermix_formal_main_sha
    ):
        findings.append(
            DriftFinding(
                category="fermix-formal",
                repo="fermix",
                location=MANIFEST_PATH,
                expected=snapshot.fermix_formal_main_sha,
                actual=manifest.fermix_formal_sha,
                message=(
                    f"fermix/{MANIFEST_PATH} pins fermix-formal `{manifest.fermix_formal_sha}` "
                    f"which trails fermix-formal main `{snapshot.fermix_formal_main_sha}`"
                ),
            )
        )
    if expected_formal_sha is not None:
        actual_formal = snapshot.fermix_formal_sha_in_fermix
        if actual_formal != expected_formal_sha:
            actual_label = actual_formal or "<missing>"
            findings.append(
                DriftFinding(
                    category="fermix-formal",
                    repo="fermix",
                    location=TV_SCRIPT_PATH,
                    expected=expected_formal_sha,
                    actual=actual_label,
                    message=(
                        f"fermix/{TV_SCRIPT_PATH} pins FERMIX_FORMAL_SHA `{actual_label}` "
                        f"but expected `{expected_formal_sha}`"
                    ),
                )
            )

    # 3. .github reusable workflow @<sha> alignment across all 4 core repos
    expected_workflow_sha = (
        manifest.org_github_sha
        if manifest is not None and manifest.org_github_sha is not None
        else snapshot.org_github_main_sha
    )
    sorted_pins = sorted(
        snapshot.workflow_pins,
        key=lambda ref: (ref.repo, ref.workflow, ref.line, ref.target),
    )
    if expected_workflow_sha is None and sorted_pins:
        expected_workflow_sha = sorted_pins[0].sha

    if expected_workflow_sha is not None:
        for pin in sorted_pins:
            if pin.sha != expected_workflow_sha:
                findings.append(
                    DriftFinding(
                        category="workflow-pin",
                        repo=pin.repo,
                        location=f".github/workflows/{pin.workflow}:{pin.line}",
                        expected=expected_workflow_sha,
                        actual=pin.sha,
                        message=(
                            f"{pin.repo}/.github/workflows/{pin.workflow}:{pin.line} uses "
                            f"`{pin.target}@{pin.sha}` (expected `{expected_workflow_sha}`)"
                        ),
                    )
                )

    return PinDriftReport(
        manifest_source=manifest_source,
        expected_toolchain_sha=expected_toolchain_sha,
        expected_formal_sha=expected_formal_sha,
        expected_workflow_sha=expected_workflow_sha,
        findings=tuple(findings),
    )


def _github_headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "fermix-lang-pin-drift-audit",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _github_get_json(path: str) -> Any:
    url = f"https://api.github.com{path}"
    req = urllib.request.Request(url, headers=_github_headers(), method="GET")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _github_get_text_file(repo: str, file_path: str) -> str | None:
    try:
        payload = _github_get_json(f"/repos/{ORG}/{repo}/contents/{file_path}")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise
    if not isinstance(payload, dict) or not isinstance(payload.get("content"), str):
        return None
    return base64.b64decode(payload["content"]).decode("utf-8", errors="replace")


def _github_get_head_sha(repo: str, branch: str = "main") -> str | None:
    payload = _github_get_json(f"/repos/{ORG}/{repo}/commits/{branch}")
    if isinstance(payload, dict):
        return _valid_sha(payload.get("sha"))
    return None


def collect_live_snapshot(manifest_path: Path | None = None) -> tuple[RepoPinSnapshot, str]:
    """Fetch live cross-repo pin metadata via the GitHub REST API."""
    manifest: ManifestPins | None = None
    manifest_source = "live-repo-metadata"

    if manifest_path is not None:
        raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(raw_manifest, dict):
            raise ValueError(f"{manifest_path}: manifest root must be a JSON object")
        manifest = parse_manifest(raw_manifest)
        manifest_source = str(manifest_path)
    else:
        remote_manifest = _github_get_text_file("fermix", MANIFEST_PATH)
        if remote_manifest is not None:
            raw_manifest = json.loads(remote_manifest)
            if isinstance(raw_manifest, dict):
                manifest = parse_manifest(raw_manifest)
                manifest_source = f"fermix/{MANIFEST_PATH}"

    fermix_main_sha = _github_get_head_sha("fermix")
    formal_main_sha = _github_get_head_sha("fermix-formal")
    org_github_main_sha = _github_get_head_sha(".github")

    toolchain_refs: dict[str, str | None] = {}
    for repo in TOOLCHAIN_REPOS:
        toml_text = _github_get_text_file(repo, "TOOLCHAIN.toml")
        toolchain_refs[repo] = parse_toolchain_ref(toml_text) if toml_text is not None else None

    tv_text = _github_get_text_file("fermix", TV_SCRIPT_PATH)
    formal_sha_in_fermix = parse_fermix_formal_sha(tv_text) if tv_text is not None else None

    workflow_pins: list[WorkflowPinRef] = []
    for repo in CORE_REPOS:
        try:
            wf_entries = _github_get_json(f"/repos/{ORG}/{repo}/contents/.github/workflows")
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                continue
            raise
        if not isinstance(wf_entries, list):
            continue
        for entry in wf_entries:
            if not isinstance(entry, dict) or entry.get("type") != "file":
                continue
            name = entry.get("name")
            if not isinstance(name, str) or not name.endswith((".yml", ".yaml")):
                continue
            yml_text = _github_get_text_file(repo, f".github/workflows/{name}")
            if yml_text is not None:
                workflow_pins.extend(extract_org_workflow_pins(repo, name, yml_text))

    snapshot = RepoPinSnapshot(
        fermix_main_sha=fermix_main_sha,
        fermix_formal_main_sha=formal_main_sha,
        org_github_main_sha=org_github_main_sha,
        manifest=manifest,
        toolchain_refs=toolchain_refs,
        fermix_formal_sha_in_fermix=formal_sha_in_fermix,
        workflow_pins=tuple(workflow_pins),
    )
    return snapshot, manifest_source


def build_offline_sample_snapshot(*, simulate_drift: bool = False) -> RepoPinSnapshot:
    """Build a deterministic offline snapshot for CI and unit verification."""
    fermix_sha = "bc38c7a33cd621a8a26fc303207d3312b7c76237"
    formal_sha = "668ecb836db627a4a1652a47d80687df992f734c"
    github_sha = "fb7c5560a403f23f1f82c1bf2488f8099eb71b26"
    stale_sha = "12bdb80c571065082bf6f29d070e12348d6c3dff"

    manifest = ManifestPins(
        compiler_version="v1.0.0-beta.1",
        abi_version="1.0.0-beta.1",
        fermix_sha=fermix_sha,
        fermix_formal_sha=formal_sha,
        org_github_sha=github_sha,
        lean_obligation_schema="fmx-lean-v1",
        lean_bridge_schema="fmx-lean-v2",
    )
    wf_pins = tuple(
        WorkflowPinRef(
            repo=repo,
            workflow="pr-governance.yml",
            target="fermix-lang/.github/.github/workflows/pr-governance.yml",
            sha=stale_sha if (simulate_drift and repo == "fermix-os") else github_sha,
            line=18,
        )
        for repo in CORE_REPOS
    )
    return RepoPinSnapshot(
        fermix_main_sha=fermix_sha,
        fermix_formal_main_sha=formal_sha,
        org_github_main_sha=github_sha,
        manifest=manifest,
        toolchain_refs={
            "fermix-wheels": fermix_sha,
            "fermix-os": stale_sha if simulate_drift else fermix_sha,
        },
        fermix_formal_sha_in_fermix=formal_sha,
        workflow_pins=wf_pins,
    )


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Audit cross-repo SSOT SHA pin alignment across fermix-lang."
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Run against a deterministic offline sample snapshot without calling GitHub API.",
    )
    parser.add_argument(
        "--simulate-drift",
        action="store_true",
        help="With --offline, inject deterministic pin drift to exercise strict failure paths.",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="Optional local path to ssot/manifest.json.",
    )
    parser.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
        help="Output report format (default: markdown).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional path to write the rendered drift report.",
    )
    parser.add_argument(
        "--strict",
        "--fail-on-drift",
        dest="strict",
        action="store_true",
        help="Exit non-zero (1) when any pin drift is detected.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Read-only compatibility flag (auditor never mutates remote repositories).",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        if args.offline:
            snapshot = build_offline_sample_snapshot(simulate_drift=args.simulate_drift)
            if args.manifest is not None:
                raw_manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
                if not isinstance(raw_manifest, dict):
                    raise ValueError(f"{args.manifest}: manifest root must be a JSON object")
                snapshot = RepoPinSnapshot(
                    fermix_main_sha=snapshot.fermix_main_sha,
                    fermix_formal_main_sha=snapshot.fermix_formal_main_sha,
                    org_github_main_sha=snapshot.org_github_main_sha,
                    manifest=parse_manifest(raw_manifest),
                    toolchain_refs=snapshot.toolchain_refs,
                    fermix_formal_sha_in_fermix=snapshot.fermix_formal_sha_in_fermix,
                    workflow_pins=snapshot.workflow_pins,
                )
                source = str(args.manifest)
            else:
                source = "offline-sample"
        else:
            snapshot, source = collect_live_snapshot(manifest_path=args.manifest)

        report = audit_pin_drift(snapshot, manifest_source=source)
        rendered = report.to_json() if args.format == "json" else report.to_markdown()

        if args.output is not None:
            args.output.write_text(rendered + "\n", encoding="utf-8", newline="\n")
        print(rendered)

        if args.strict and report.has_drift:
            return 1
        return 0
    except (OSError, RuntimeError, ValueError, urllib.error.URLError) as exc:
        print(f"[pin-drift] failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
