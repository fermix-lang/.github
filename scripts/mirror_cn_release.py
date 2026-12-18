#!/usr/bin/env python3
"""Synchronize published GitHub Releases and binary assets to CNB (cnb.cool)."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_CNB_API = "https://api.cnb.cool"
DEFAULT_GITHUB_API = "https://api.github.com"
USER_AGENT = "fermix-cn-mirror/1.0"
CNB_ACCEPT = "application/vnd.cnb.api+json"


class ApiError(RuntimeError):
    """Raised when an upstream GitHub or CNB API request fails."""


def normalize_verify_url(api_base: str, verify_url: str) -> str:
    """Resolve verify_url against api_base, enforce same-origin, and ensure ttl=0."""
    base = api_base.rstrip("/")
    parsed_base = urllib.parse.urlsplit(base)
    resolved = urllib.parse.urljoin(f"{base}/", verify_url)
    parsed_ver = urllib.parse.urlsplit(resolved)
    if (
        parsed_ver.scheme != parsed_base.scheme
        or parsed_ver.netloc.lower() != parsed_base.netloc.lower()
    ):
        raise ValueError(
            f"Refusing to send CNB bearer token to off-origin verify_url: {resolved}"
        )
    query_pairs = urllib.parse.parse_qsl(parsed_ver.query, keep_blank_values=True)
    if not any(k == "ttl" for k, _ in query_pairs):
        query_pairs.append(("ttl", "0"))
    new_query = urllib.parse.urlencode(query_pairs)
    return urllib.parse.urlunsplit(
        (parsed_ver.scheme, parsed_ver.netloc, parsed_ver.path, new_query, "")
    )


def build_cnb_release_payload(gh_release: dict[str, Any]) -> dict[str, Any]:
    """Convert a GitHub Release JSON object into a CNB create-release payload."""
    tag_name = str(gh_release["tag_name"])
    name = str(gh_release.get("name") or tag_name)
    raw_body = str(gh_release.get("body") or "")
    html_url = str(gh_release.get("html_url") or "")
    mirror_note = f"\n\n---\nMirrored from GitHub Release: {html_url}" if html_url else ""
    prerelease = bool(gh_release.get("prerelease", False))
    return {
        "tag_name": tag_name,
        "target_commitish": str(gh_release.get("target_commitish") or "main"),
        "name": name,
        "body": f"{raw_body}{mirror_note}".strip(),
        "draft": False,
        "prerelease": prerelease,
        "make_latest": "false" if prerelease else "true",
    }


def asset_needs_upload(cnb_assets: list[dict[str, Any]], name: str, size: int) -> bool:
    """Return True unless CNB already has an asset with the same name and byte size."""
    for item in cnb_assets:
        if str(item.get("name") or "") == name and int(item.get("size") or -1) == size:
            return False
    return True


def _http_json(
    method: str,
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any] | None = None,
    timeout: int = 60,
) -> tuple[int, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req_headers = {"User-Agent": USER_AGENT, **headers}
    if data is not None:
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            body: Any = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            body = raw
        return exc.code, body


def _download_file(url: str, dest: Path, headers: dict[str, str]) -> int:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **headers})
    with urllib.request.urlopen(req, timeout=300) as resp, dest.open("wb") as out:
        total = 0
        while True:
            chunk = resp.read(1024 * 256)
            if not chunk:
                break
            out.write(chunk)
            total += len(chunk)
    return total


def _upload_binary_put(upload_url: str, src: Path) -> None:
    data = src.read_bytes()
    req = urllib.request.Request(
        upload_url,
        data=data,
        headers={
            "User-Agent": USER_AGENT,
            "Content-Type": "application/octet-stream",
            "Content-Length": str(len(data)),
        },
        method="PUT",
    )
    try:
        with urllib.request.urlopen(req, timeout=600) as resp:
            if resp.status not in (200, 201, 204):
                raise ApiError(f"CNB asset PUT failed with HTTP {resp.status}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise ApiError(f"CNB asset PUT failed with HTTP {exc.code}: {detail}") from exc


def fetch_github_releases(
    gh_repo: str,
    gh_token: str,
    tag: str | None = None,
    gh_api: str = DEFAULT_GITHUB_API,
) -> list[dict[str, Any]]:
    """Fetch published (non-draft) GitHub Releases for a repository."""
    headers = {"Accept": "application/vnd.github+json"}
    if gh_token:
        headers["Authorization"] = f"Bearer {gh_token}"
    base = gh_api.rstrip("/")
    if tag:
        quoted = urllib.parse.quote(tag, safe="")
        status, data = _http_json("GET", f"{base}/repos/{gh_repo}/releases/tags/{quoted}", headers)
        if status == 404:
            print(f"[mirror-cn] GitHub release tag '{tag}' not found; skipping.", flush=True)
            return []
        if status != 200 or not isinstance(data, dict):
            raise ApiError(f"Failed to fetch GitHub release '{tag}': HTTP {status} {data}")
        if data.get("draft"):
            print(f"[mirror-cn] GitHub release '{tag}' is draft; skipping.", flush=True)
            return []
        return [data]

    status, data = _http_json("GET", f"{base}/repos/{gh_repo}/releases?per_page=20", headers)
    if status != 200 or not isinstance(data, list):
        raise ApiError(f"Failed to list GitHub releases for {gh_repo}: HTTP {status} {data}")
    published = [rel for rel in data if isinstance(rel, dict) and not rel.get("draft")]
    published.reverse()
    return published


def sync_single_release(
    gh_release: dict[str, Any],
    cnb_repo: str,
    cnb_token: str,
    gh_token: str,
    api_base: str = DEFAULT_CNB_API,
    dry_run: bool = False,
) -> None:
    """Create or update a single CNB Release and upload any missing assets."""
    payload = build_cnb_release_payload(gh_release)
    tag = str(payload["tag_name"])
    assets = [a for a in (gh_release.get("assets") or []) if isinstance(a, dict)]
    if dry_run:
        print(
            f"[mirror-cn][dry-run] Would sync release {tag} to {cnb_repo} ({len(assets)} assets)",
            flush=True,
        )
        return

    base = api_base.rstrip("/")
    cnb_headers = {
        "Accept": CNB_ACCEPT,
        "Authorization": f"Bearer {cnb_token}",
    }
    quoted_tag = urllib.parse.quote(tag, safe="")
    status, rel_data = _http_json(
        "GET", f"{base}/{cnb_repo}/-/releases/tags/{quoted_tag}", cnb_headers
    )
    if status == 404:
        status, rel_data = _http_json(
            "POST", f"{base}/{cnb_repo}/-/releases", cnb_headers, payload=payload
        )
        if status not in (200, 201) or not isinstance(rel_data, dict):
            raise ApiError(f"CNB create release '{tag}' failed: HTTP {status} {rel_data}")
        print(f"[mirror-cn] Created CNB release {cnb_repo}@{tag}", flush=True)
    elif status == 200 and isinstance(rel_data, dict):
        rid = str(rel_data.get("id") or "")
        if not rid:
            raise ApiError(f"CNB release '{tag}' response missing 'id'")
        patch_payload = {
            "name": payload["name"],
            "body": payload["body"],
            "prerelease": payload["prerelease"],
        }
        p_status, p_data = _http_json(
            "PATCH", f"{base}/{cnb_repo}/-/releases/{rid}", cnb_headers, payload=patch_payload
        )
        if p_status not in (200, 204):
            raise ApiError(f"CNB patch release '{tag}' failed: HTTP {p_status} {p_data}")
        print(f"[mirror-cn] Updated CNB release metadata {cnb_repo}@{tag}", flush=True)
    else:
        raise ApiError(f"CNB lookup release '{tag}' failed: HTTP {status} {rel_data}")

    release_id = str(rel_data.get("id") or "")
    if not release_id:
        raise ApiError(f"CNB release '{tag}' response missing 'id'")
    existing_assets = [a for a in (rel_data.get("assets") or []) if isinstance(a, dict)]

    gh_dl_headers = {"Accept": "application/octet-stream"}
    if gh_token:
        gh_dl_headers["Authorization"] = f"Bearer {gh_token}"

    with tempfile.TemporaryDirectory(prefix="cnb_rel_") as tmp_dir:
        tmp_root = Path(tmp_dir)
        for asset in assets:
            name = str(asset.get("name") or "")
            expected_size = int(asset.get("size") or 0)
            dl_url = str(asset.get("browser_download_url") or asset.get("url") or "")
            if not name or not dl_url:
                continue
            if not asset_needs_upload(existing_assets, name, expected_size):
                print(
                    f"[mirror-cn] Asset {name} ({expected_size}B) already synced on {tag}",
                    flush=True,
                )
                continue

            local_path = tmp_root / Path(name).name
            actual_size = _download_file(dl_url, local_path, gh_dl_headers)
            u_status, u_data = _http_json(
                "POST",
                f"{base}/{cnb_repo}/-/releases/{release_id}/asset-upload-url",
                cnb_headers,
                payload={
                    "asset_name": name,
                    "size": actual_size,
                    "overwrite": True,
                    "ttl": 0,
                },
            )
            if u_status not in (200, 201) or not isinstance(u_data, dict):
                raise ApiError(
                    f"CNB asset-upload-url for '{name}' failed: HTTP {u_status} {u_data}"
                )
            upload_url = str(u_data.get("upload_url") or "")
            verify_url = str(u_data.get("verify_url") or "")
            if not upload_url or not verify_url:
                raise ApiError(f"CNB asset-upload-url missing upload_url/verify_url for '{name}'")

            _upload_binary_put(upload_url, local_path)
            safe_verify = normalize_verify_url(base, verify_url)
            v_status, v_data = _http_json("POST", safe_verify, cnb_headers)
            if v_status not in (200, 201, 204):
                raise ApiError(f"CNB asset verify for '{name}' failed: HTTP {v_status} {v_data}")
            print(f"[mirror-cn] Uploaded CNB asset {name} ({actual_size} bytes)", flush=True)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--github-repo", required=True, help="Source GitHub owner/repo")
    parser.add_argument("--cnb-repo", required=True, help="Target CNB group/repo")
    parser.add_argument("--tag", default="", help="Optional single release tag to sync")
    parser.add_argument("--api-base", default=DEFAULT_CNB_API, help="CNB OpenAPI base URL")
    parser.add_argument("--dry-run", action="store_true", help="Print actions without mutating CNB")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    cnb_token = os.environ.get("CNB_MIRROR_TOKEN", "").strip()
    gh_token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not cnb_token and not args.dry_run:
        print("[mirror-cn] CNB_MIRROR_TOKEN is empty; skipping release sync.", flush=True)
        return 0

    tag = args.tag.strip() or None
    releases = fetch_github_releases(args.github_repo, gh_token, tag=tag)
    if not releases:
        print(f"[mirror-cn] No published releases to sync for {args.github_repo}.", flush=True)
        return 0

    for rel in releases:
        sync_single_release(
            gh_release=rel,
            cnb_repo=args.cnb_repo,
            cnb_token=cnb_token,
            gh_token=gh_token,
            api_base=args.api_base,
            dry_run=args.dry_run,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
