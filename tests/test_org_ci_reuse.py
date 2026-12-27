"""Unit tests for org-wide reusable CI & governance primitives (fermix-lang/.github#34)."""

from __future__ import annotations

import importlib.util
import io
import json
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import ModuleType
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import sync_agent_labels as sal  # noqa: E402

CI_ROUTER_PATH = ROOT / ".github" / "actions" / "ci-route" / "ci_router.py"
CI_ROUTE_ACTION_PATH = ROOT / ".github" / "actions" / "ci-route" / "action.yml"
REUSABLE_PR_COMMENT_PATH = ROOT / ".github" / "workflows" / "_reusable-pr-comment.yml"


def _load_ci_router() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ci_router_reusable", CI_ROUTER_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _assert_no_duplicate_yaml_keys(path: Path) -> None:
    """Verify no duplicate YAML mapping keys using PyYAML if available, else stdlib checker."""
    text = path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore[import-untyped]
    except ModuleNotFoundError:
        yaml = None

    if yaml is not None:

        class UniqueKeyLoader(yaml.SafeLoader):  # type: ignore[misc]
            pass

        def _construct_mapping(
            loader: Any,
            node: Any,
            deep: bool = False,
        ) -> dict[Any, Any]:
            mapping: dict[Any, Any] = {}
            for key_node, value_node in node.value:
                key = loader.construct_object(key_node, deep=deep)
                if key in mapping:
                    raise AssertionError(f"Duplicate YAML key {key!r} in {path}")
                mapping[key] = loader.construct_object(value_node, deep=deep)
            return mapping

        UniqueKeyLoader.add_constructor(
            yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
            _construct_mapping,
        )
        yaml.load(text, Loader=UniqueKeyLoader)
        return

    # Pure-stdlib fallback: track mapping keys per indentation level, skipping block scalars.
    key_re = re.compile(r"^([ ]*)([A-Za-z0-9_.-]+):(?:\s|$)")
    block_scalar_re = re.compile(r":\s*[|>][+-]?\s*(?:#.*)?$")
    list_item_re = re.compile(r"^([ ]*)-\s*(.*)$")

    scopes: list[tuple[int, set[str]]] = []
    block_indent: int | None = None

    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if block_indent is not None:
            if indent > block_indent:
                continue
            block_indent = None

        list_m = list_item_re.match(line)
        if list_m:
            item_indent = len(list_m.group(1))
            while scopes and scopes[-1][0] >= item_indent:
                scopes.pop()
            rest = list_m.group(2)
            key_m = key_re.match(" " * (item_indent + 2) + rest)
            if key_m:
                k_indent = item_indent + 2
                scopes.append((k_indent, {key_m.group(2)}))
                if block_scalar_re.search(line):
                    block_indent = k_indent
            continue

        key_m = key_re.match(line)
        if not key_m:
            continue
        k_indent = len(key_m.group(1))
        key_name = key_m.group(2)
        while scopes and scopes[-1][0] > k_indent:
            scopes.pop()
        if not scopes or scopes[-1][0] < k_indent:
            scopes.append((k_indent, set()))
        if key_name in scopes[-1][1]:
            raise AssertionError(f"Duplicate YAML key {key_name!r} at {path}:{lineno}")
        scopes[-1][1].add(key_name)
        if block_scalar_re.search(line):
            block_indent = k_indent


def _extract_block_scalars(text: str, key_name: str) -> list[str]:
    """Extract all YAML block scalar bodies (`key: |` or `key: >`) for a given key."""
    pattern = re.compile(rf"^([ ]*){re.escape(key_name)}:\s*[|>][+-]?\s*$")
    lines = text.splitlines()
    blocks: list[str] = []
    idx = 0
    while idx < len(lines):
        m = pattern.match(lines[idx])
        if not m:
            idx += 1
            continue
        base_indent = len(m.group(1))
        idx += 1
        buf: list[str] = []
        while idx < len(lines):
            ln = lines[idx]
            if not ln.strip():
                buf.append("")
                idx += 1
                continue
            cur_indent = len(ln) - len(ln.lstrip(" "))
            if cur_indent <= base_indent:
                break
            buf.append(ln)
            idx += 1
        blocks.append("\n".join(buf))
    return blocks


class ReviewImpactLabelCatalogTests(unittest.TestCase):
    def test_six_org_review_impact_labels_defined_without_size_labels(self) -> None:
        expected_colors = {
            "review:fast": "0E8A16",
            "review:standard": "1D76DB",
            "review:deep": "D93F0B",
            "impact:abi": "5319E7",
            "impact:tcb": "B60205",
            "impact:seed": "FBCA04",
        }
        self.assertEqual(sal.PR_REVIEW_IMPACT_LABELS, set(expected_colors))
        self.assertEqual(set(sal.PR_REVIEW_IMPACT_LABEL_MAP), set(expected_colors))
        self.assertEqual(len(sal.PR_REVIEW_IMPACT_LABEL_SPECS), 6)

        for name, expected_color in expected_colors.items():
            spec = sal.PR_REVIEW_IMPACT_LABEL_MAP[name]
            self.assertEqual(spec.color, expected_color)
            self.assertTrue(spec.description.strip())

        all_known = sal.ALLOWED_LABELS | sal.PR_REVIEW_IMPACT_LABELS
        self.assertFalse(any(lbl.startswith("size:") for lbl in all_known))

    def test_sync_pr_review_impact_labels_respects_repo_scope(self) -> None:
        expected_by_repo = {
            "fermix-lang/fermix": [
                "review:fast",
                "review:standard",
                "review:deep",
                "impact:abi",
                "impact:tcb",
                "impact:seed",
            ],
            "fermix-lang/fermix-formal": [
                "review:fast",
                "review:standard",
                "review:deep",
                "impact:tcb",
            ],
            "fermix-lang/fermix-os": [
                "review:fast",
                "review:standard",
                "review:deep",
                "impact:tcb",
            ],
            "fermix-lang/fermix-wheels": [
                "review:fast",
                "review:standard",
                "review:deep",
            ],
            "fermix-lang/.github": [
                "review:fast",
                "review:standard",
                "review:deep",
            ],
            "fermix-lang/future-repo": [
                "review:fast",
                "review:standard",
                "review:deep",
            ],
        }

        class RecordingClient(sal.GitHubApiClient):
            def __init__(self) -> None:
                super().__init__(token="dummy")
                self.ensured: list[sal.LabelSpec] = []

            def ensure_label(self, target_repo: str, spec: sal.LabelSpec) -> None:
                self.assert_repo = target_repo
                self.ensured.append(spec)

        for repo, expected_names in expected_by_repo.items():
            client = RecordingClient()
            synced = sal.sync_pr_review_impact_labels(client, repo)
            self.assertEqual([s.name for s in synced], expected_names, msg=repo)
            self.assertEqual([s.name for s in client.ensured], expected_names, msg=repo)

        self.assertIn("track:no-seed", sal.REPO_SCOPED_COMPILER_ONLY_LABELS["fermix"])
        self.assertIn("good first issue", sal.HUMAN_PRESERVED_LABELS)
        self.assertIn("question", sal.HUMAN_PRESERVED_LABELS)
        self.assertTrue(sal.HUMAN_PRESERVED_LABELS.isdisjoint(sal.RETIRED_NOISE_LABELS))


class CiRouterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.router = _load_ci_router()
        self.generic_manifest: dict[str, Any] = {
            "schema": "custom-repo-ci-v1",
            "always_full_events": ["push", "merge_group", "schedule"],
            "always_full_paths": [
                ".github/workflows/**",
                ".github/ci-routes.json",
                "Makefile",
            ],
            "known_top_level_paths": ["docs", "kernel", "pkg", "tests", ".github"],
            "lanes": {
                "lint_gate": {"always_run": True, "patterns": []},
                "kernel_lane": {"patterns": ["kernel/**", "tests/kernel/**"]},
                "pkg_lane": {"patterns": ["pkg/**/*.py", "tests/pkg/**"]},
                "docs_lane": {"patterns": ["docs/**/*.md"]},
            },
        }

    def test_always_full_event_forces_all_lanes_true(self) -> None:
        res = self.router.compute_routes(
            self.generic_manifest,
            event="push",
            files=["docs/guide.md"],
        )
        self.assertEqual(res["mode"], "full")
        self.assertIn("push", res["reason"])
        self.assertEqual(
            res["lanes"],
            {
                "lint_gate": True,
                "kernel_lane": True,
                "pkg_lane": True,
                "docs_lane": True,
            },
        )

    def test_always_full_paths_forces_all_lanes_true(self) -> None:
        res = self.router.compute_routes(
            self.generic_manifest,
            event="pull_request",
            files=["docs/index.md", ".github/workflows/ci.yml"],
        )
        self.assertEqual(res["mode"], "full")
        self.assertIn("always_full_paths", res["reason"])
        self.assertTrue(all(res["lanes"].values()))

    def test_unknown_top_level_path_fails_closed(self) -> None:
        res = self.router.compute_routes(
            self.generic_manifest,
            event="pull_request",
            files=["brand_new_dir/foo.rs"],
        )
        self.assertEqual(res["mode"], "full")
        self.assertIn("unknown top-level path", res["reason"])
        self.assertTrue(all(res["lanes"].values()))

    def test_missing_shas_fails_closed(self) -> None:
        res = self.router.compute_routes(
            self.generic_manifest,
            event="pull_request",
            base_sha=None,
            head_sha=None,
        )
        self.assertEqual(res["mode"], "full")
        self.assertIn("missing base_sha or head_sha", res["reason"])
        self.assertTrue(all(res["lanes"].values()))

    def test_git_diff_error_fails_closed(self) -> None:
        res = self.router.compute_routes(
            self.generic_manifest,
            event="pull_request",
            base_sha="0" * 40,
            head_sha="1" * 40,
            repo_root=ROOT,
        )
        self.assertEqual(res["mode"], "full")
        self.assertIn("fail-closed", res["reason"])
        self.assertTrue(all(res["lanes"].values()))

    def test_empty_files_fails_closed(self) -> None:
        res = self.router.compute_routes(
            self.generic_manifest,
            event="pull_request",
            files=[],
        )
        self.assertEqual(res["mode"], "full")
        self.assertIn("empty", res["reason"])
        self.assertTrue(all(res["lanes"].values()))

    def test_pr_routed_selective_lanes_and_recursive_globs(self) -> None:
        res = self.router.compute_routes(
            self.generic_manifest,
            event="pull_request",
            files=["pkg/a/b/mod.py", "docs/sub/page.md"],
        )
        self.assertEqual(res["mode"], "pr-routed")
        self.assertEqual(
            res["lanes"],
            {
                "lint_gate": True,
                "kernel_lane": False,
                "pkg_lane": True,
                "docs_lane": True,
            },
        )

    def test_empty_known_top_level_paths_allows_normal_routing(self) -> None:
        manifest: dict[str, Any] = {**self.generic_manifest, "known_top_level_paths": []}
        res = self.router.compute_routes(
            manifest,
            event="pull_request",
            files=["anything/else.txt"],
        )
        self.assertEqual(res["mode"], "pr-routed")
        self.assertEqual(
            res["lanes"],
            {
                "lint_gate": True,
                "kernel_lane": False,
                "pkg_lane": False,
                "docs_lane": False,
            },
        )

    def test_cli_writes_github_output_lanes_json_summary_and_stdout_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            manifest_file = tmp_dir / "ci-routes.json"
            gh_output = tmp_dir / "github_output.txt"
            step_summary = tmp_dir / "step_summary.md"
            manifest_file.write_text(json.dumps(self.generic_manifest), encoding="utf-8")

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = self.router.main(
                    [
                        "--manifest",
                        str(manifest_file),
                        "--event",
                        "pull_request",
                        "--files",
                        "kernel/arch/x86/boot.S",
                        "--github-output",
                        str(gh_output),
                        "--step-summary",
                        str(step_summary),
                        "--json",
                    ]
                )
            self.assertEqual(rc, 0)

            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["mode"], "pr-routed")
            self.assertTrue(payload["lanes"]["kernel_lane"])
            self.assertFalse(payload["lanes"]["pkg_lane"])

            out_map: dict[str, str] = {}
            for line in gh_output.read_text(encoding="utf-8").splitlines():
                k, v = line.split("=", 1)
                out_map[k] = v
            self.assertEqual(out_map["mode"], "pr-routed")
            self.assertEqual(out_map["lint_gate"], "true")
            self.assertEqual(out_map["kernel_lane"], "true")
            self.assertEqual(out_map["pkg_lane"], "false")
            self.assertEqual(out_map["docs_lane"], "false")
            self.assertEqual(json.loads(out_map["lanes_json"]), payload["lanes"])

            summary_md = step_summary.read_text(encoding="utf-8")
            self.assertIn("### CI Manifest Route", summary_md)
            self.assertIn("`kernel_lane`", summary_md)


    def test_merge_group_docs_only_fast_path_and_fail_closed(self) -> None:
        manifest: dict[str, Any] = {
            "schema": "custom-ci-routes-v1",
            "always_full_events": ["push", "merge_group", "workflow_dispatch"],
            "always_full_paths": [".github/ci-routes.json"],
            "known_top_level_paths": [".github", "docs", "src", "README.md"],
            "docs_only_routable_events": ["merge_group"],
            "docs_only_patterns": ["docs/**", "*.md"],
            "lanes": {
                "governance": {"always_run": True, "patterns": []},
                "heavy_build": {"patterns": ["src/**"]},
            },
        }
        docs_res = self.router.compute_routes(
            manifest,
            event="merge_group",
            files=["README.md", "docs/guide.md"],
        )
        self.assertEqual(docs_res["mode"], "merge-group-docs-only")
        self.assertEqual(docs_res["lanes"], {"governance": True, "heavy_build": False})

        mixed_res = self.router.compute_routes(
            manifest,
            event="merge_group",
            files=["README.md", "src/main.py"],
        )
        self.assertEqual(mixed_res["mode"], "full")
        self.assertEqual(mixed_res["lanes"], {"governance": True, "heavy_build": True})

        missing_sha_res = self.router.compute_routes(
            manifest,
            event="merge_group",
        )
        self.assertEqual(missing_sha_res["mode"], "full")
        self.assertEqual(missing_sha_res["lanes"], {"governance": True, "heavy_build": True})

        push_docs_res = self.router.compute_routes(
            manifest,
            event="push",
            files=["README.md"],
        )
        self.assertEqual(push_docs_res["mode"], "full")
        self.assertEqual(push_docs_res["lanes"], {"governance": True, "heavy_build": True})

    def test_pull_request_docs_only_falls_through_to_pr_routed(self) -> None:
        manifest: dict[str, Any] = {
            "schema": "custom-ci-routes-v1",
            "always_full_events": ["push", "merge_group", "workflow_dispatch"],
            "always_full_paths": [".github/ci-routes.json"],
            "known_top_level_paths": [".github", "docs", "leaf", "root", "README.md"],
            "docs_only_routable_events": ["pull_request", "merge_group"],
            "docs_only_patterns": ["docs/**", "*.md"],
            "lanes": {
                "governance": {"always_run": True, "patterns": []},
                "leaf_lane": {"patterns": ["leaf/**"]},
                "root_lane": {"patterns": ["root/**"]},
            },
        }
        pr_docs_res = self.router.compute_routes(
            manifest,
            event="pull_request",
            files=["README.md", "docs/guide.md"],
        )
        self.assertEqual(pr_docs_res["mode"], "merge-group-docs-only")
        self.assertEqual(
            pr_docs_res["lanes"],
            {"governance": True, "leaf_lane": False, "root_lane": False},
        )

        pr_leaf_res = self.router.compute_routes(
            manifest,
            event="pull_request",
            files=["README.md", "leaf/mod.py"],
        )
        self.assertEqual(pr_leaf_res["mode"], "pr-routed")
        self.assertEqual(
            pr_leaf_res["lanes"],
            {"governance": True, "leaf_lane": True, "root_lane": False},
        )

        pr_root_res = self.router.compute_routes(
            manifest,
            event="pull_request",
            files=["root/core.py"],
        )
        self.assertEqual(pr_root_res["mode"], "pr-routed")
        self.assertEqual(
            pr_root_res["lanes"],
            {"governance": True, "leaf_lane": False, "root_lane": True},
        )

        mg_non_doc_res = self.router.compute_routes(
            manifest,
            event="merge_group",
            files=["README.md", "leaf/mod.py"],
        )
        self.assertEqual(mg_non_doc_res["mode"], "full")
        self.assertEqual(
            mg_non_doc_res["lanes"],
            {"governance": True, "leaf_lane": True, "root_lane": True},
        )

    def test_path_traversal_segments_fail_closed(self) -> None:
        for bad_path in ("../secret.txt", "docs/../kernel/boot.S", "docs\\..\\secret.md"):
            with self.subTest(bad_path=bad_path):
                res = self.router.compute_routes(
                    self.generic_manifest,
                    event="pull_request",
                    files=[bad_path],
                )
                self.assertEqual(res["mode"], "full")
                self.assertIn("traversal", res["reason"])
                self.assertTrue(all(res["lanes"].values()))

    def test_unmatched_file_under_known_top_level_dir_fails_closed(self) -> None:
        res = self.router.compute_routes(
            self.generic_manifest,
            event="pull_request",
            files=["pkg/new_unmatched_file.rs"],
        )
        self.assertEqual(res["mode"], "full")
        self.assertIn("unmatched path", res["reason"])
        self.assertTrue(all(res["lanes"].values()))


class WorkflowAndActionInvariantsTests(unittest.TestCase):
    def test_ci_route_action_structure_and_no_shell_interpolation(self) -> None:
        _assert_no_duplicate_yaml_keys(CI_ROUTE_ACTION_PATH)
        text = CI_ROUTE_ACTION_PATH.read_text(encoding="utf-8")

        self.assertIn("using: composite", text)
        for inp in ("manifest:", "event:", "base-sha:", "head-sha:", "write-step-summary:"):
            self.assertIn(inp, text)
        for out in ("mode:", "reason:", "lanes-json:"):
            self.assertIn(out, text)
        self.assertIn("value: ${{ steps.route.outputs.lanes_json }}", text)

        run_blocks = _extract_block_scalars(text, "run")
        self.assertEqual(len(run_blocks), 1)
        self.assertNotIn(
            "${{",
            run_blocks[0],
            "Composite action run block must pass inputs via env, not ${{ ... }} interpolation",
        )

    def test_reusable_pr_comment_zero_checkout_sha_pins_and_no_unsafe_interpolation(self) -> None:
        _assert_no_duplicate_yaml_keys(REUSABLE_PR_COMMENT_PATH)
        text = REUSABLE_PR_COMMENT_PATH.read_text(encoding="utf-8")

        self.assertIn("workflow_call:", text)
        for inp in (
            "run-id:",
            "artifact-name:",
            "summary-file:",
            "metadata-file:",
            "marker:",
            "allowed-labels:",
            "exclusive-prefix:",
            "apply-labels:",
        ):
            self.assertIn(inp, text)

        for perm in (
            "contents: read",
            "pull-requests: write",
            "issues: write",
            "actions: read",
        ):
            self.assertIn(perm, text)

        # Strict Minimal-TCB: zero checkout steps
        self.assertNotIn("actions/checkout", text)
        self.assertNotIn("size:", text)
        self.assertIn("timeout-minutes:", text)

        uses_matches = re.findall(r"^\s*-?\s*uses:\s*([^\s#]+)", text, flags=re.MULTILINE)
        self.assertGreaterEqual(len(uses_matches), 2)
        sha_re = re.compile(r"^[^@]+@[0-9a-f]{40}$")
        for target in uses_matches:
            self.assertRegex(target, sha_re)

        script_blocks = _extract_block_scalars(text, "script")
        self.assertEqual(len(script_blocks), 1)
        self.assertNotIn(
            "${{",
            script_blocks[0],
            "github-script body must read inputs from process.env, not ${{ ... }}",
        )

    def test_reusable_pr_comment_enforces_pr_ownership_and_scoped_permissions(self) -> None:
        text = REUSABLE_PR_COMMENT_PATH.read_text(encoding="utf-8")
        # Top-level permissions must be strictly read-only (`contents: read`)
        top_perm_match = re.search(
            r"(?ms)^permissions:\n((?:  [^\n]+\n)+)",
            text,
        )
        self.assertIsNotNone(top_perm_match)
        assert top_perm_match is not None
        self.assertEqual(top_perm_match.group(1).strip(), "contents: read")

        # Fail-closed PR ownership guard via workflow_run API
        self.assertIn("RUN_ID: ${{ inputs.run-id }}", text)
        self.assertIn("github.rest.actions.getWorkflowRun", text)
        self.assertIn("runData.pull_requests", text)
        self.assertIn("github.rest.pulls.get", text)
        self.assertIn("head_sha", text)
        self.assertIn("prOwnershipVerified", text)

    def test_setup_elan_action_and_hardened_workflows(self) -> None:
        setup_elan_path = ROOT / ".github" / "actions" / "setup-elan" / "action.yml"
        _assert_no_duplicate_yaml_keys(setup_elan_path)
        elan_text = setup_elan_path.read_text(encoding="utf-8")
        self.assertIn("using: composite", elan_text)
        self.assertIn("a39a93da45933cf1244b1cda1a300b5804366a15", elan_text)
        self.assertIn(
            "4e745b036b1b79a11c88efd607032cf10bf81ed51eada7a8428078975cb26727",
            elan_text,
        )
        self.assertIn("sha256sum -c -", elan_text)
        run_blocks = _extract_block_scalars(elan_text, "run")
        self.assertEqual(len(run_blocks), 1)
        self.assertNotIn("${{", run_blocks[0])

        # Verify all 6 hardened workflows declare strictly `contents: read` at top level
        for wf_name in (
            "_reusable-pr-comment.yml",
            "_reusable-release.yml",
            "ci-refresh-open-prs.yml",
            "org-sync.yml",
            "sync-agent-labels.yml",
            "sync-issue-checklist.yml",
        ):
            wf_path = ROOT / ".github" / "workflows" / wf_name
            _assert_no_duplicate_yaml_keys(wf_path)
            wf_text = wf_path.read_text(encoding="utf-8")
            m = re.search(r"(?ms)^permissions:\n((?:  [^\n]+\n)+)", wf_text)
            self.assertIsNotNone(m, f"{wf_name}: missing top-level permissions")
            assert m is not None
            self.assertEqual(
                m.group(1).strip(),
                "contents: read",
                f"{wf_name}: top-level permissions must be strictly contents: read",
            )

        # Verify sync-agent-labels wires --sync-review-impact-labels
        sal_wf = (ROOT / ".github" / "workflows" / "sync-agent-labels.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("sync_review_impact_labels:", sal_wf)
        self.assertIn("--sync-review-impact-labels", sal_wf)


if __name__ == "__main__":
    unittest.main()
