"""Unit tests for sync_agent_labels.py and sync_cross_repo_pins.py."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import sync_agent_labels as sal  # noqa: E402
import sync_cross_repo_pins as scsp  # noqa: E402


class FakeClient(sal.GitHubApiClient):
    def __init__(self, issue_labels: dict[int, set[str]]) -> None:
        super().__init__(token="dummy")
        self.issue_labels = issue_labels
        self.comments: list[tuple[int, str]] = []
        self.added: list[tuple[int, list[str]]] = []
        self.removed: list[tuple[int, str]] = []

    def get_issue_labels(self, repo: str, issue_number: int) -> set[str]:
        return set(self.issue_labels.get(issue_number, set()))

    def add_labels(self, repo: str, issue_number: int, labels: list[str]) -> None:
        safe = [lbl for lbl in labels if lbl in sal.ALLOWED_LABELS]
        self.added.append((issue_number, safe))
        self.issue_labels.setdefault(issue_number, set()).update(safe)

    def remove_label(self, repo: str, issue_number: int, label: str) -> None:
        if label not in sal.ALLOWED_LABELS:
            raise ValueError(f"forbidden label: {label}")
        self.removed.append((issue_number, label))
        self.issue_labels.setdefault(issue_number, set()).discard(label)

    def post_comment(self, repo: str, issue_number: int, body: str) -> None:
        self.comments.append((issue_number, body))


class SyncAgentLabelsTests(unittest.TestCase):
    def test_allowlist_excludes_protected_labels(self) -> None:
        for protected in (
            "human:architecture",
            "agent:ready",
            "stage0-break-glass",
            "track:no-seed",
            "lane:agent-1",
            "lane:agent-2",
            "lane:agent-3",
            "lane:agent-4",
        ):
            self.assertNotIn(protected, sal.ALLOWED_LABELS)
        for retired_lane in ("lane:agent-1", "lane:agent-2", "lane:agent-3", "lane:agent-4"):
            self.assertIn(retired_lane, sal.RETIRED_NOISE_LABELS)

    def test_mutual_exclusion_rejects_duplicate_in_progress_claim(self) -> None:
        client = FakeClient({46: {"agent:ready", "status:in-progress"}})
        payload = {
            "action": "opened",
            "pull_request": {
                "number": 99,
                "title": "test(os): work on #46",
                "body": "Refs #46",
                "head": {"ref": "feat/os-46"},
            },
        }
        actions = sal.handle_pull_request_event(client, "fermix-lang/fermix-os", payload)
        self.assertEqual(len(actions), 1)
        self.assertEqual(client.added, [])
        self.assertEqual(client.removed, [])
        self.assertEqual(client.issue_labels[46], {"agent:ready", "status:in-progress"})
        self.assertEqual(len(client.comments), 1)
        self.assertIn("Mutual-exclusion claim conflict", client.comments[0][1])

    def test_claim_succeeds_and_swaps_to_blocked_then_releases_on_close(self) -> None:
        client = FakeClient({15: {"agent:ready"}})
        open_payload = {
            "action": "opened",
            "pull_request": {
                "number": 50,
                "title": "feat(wheels): work on #15",
                "body": "Part of #15\nLane: agent-1",
                "head": {"ref": "feat/wheels-15"},
            },
        }
        sal.handle_pull_request_event(client, "fermix-lang/fermix-wheels", open_payload)
        self.assertEqual(client.issue_labels[15], {"agent:ready", "status:in-progress"})

        blocked_payload = {
            "action": "edited",
            "pull_request": {
                "number": 50,
                "title": "feat(wheels): work on #15",
                "body": "Part of #15\nLane: agent-1\nStatus: blocked",
                "head": {"ref": "feat/wheels-15"},
            },
        }
        sal.handle_pull_request_event(client, "fermix-lang/fermix-wheels", blocked_payload)
        self.assertIn("status:blocked", client.issue_labels[15])
        self.assertNotIn("status:in-progress", client.issue_labels[15])

        close_payload = {
            "action": "closed",
            "pull_request": {
                "number": 50,
                "title": "feat(wheels): work on #15",
                "body": "Part of #15\nLane: agent-1",
                "head": {"ref": "feat/wheels-15"},
            },
        }
        sal.handle_pull_request_event(client, "fermix-lang/fermix-wheels", close_payload)
        self.assertEqual(client.issue_labels[15], {"agent:ready"})

    def test_human_architecture_without_agent_ready_is_blocked(self) -> None:
        client = FakeClient({139: {"human:architecture"}})
        payload = {
            "action": "opened",
            "pull_request": {
                "number": 200,
                "title": "feat(syntax): attempt #139",
                "body": "Refs #139\nLane: agent-1",
                "head": {"ref": "feat/139"},
            },
        }
        sal.handle_pull_request_event(client, "fermix-lang/fermix", payload)
        self.assertEqual(client.issue_labels[139], {"human:architecture"})
        self.assertEqual(len(client.comments), 1)
        self.assertIn("human:architecture", client.comments[0][1])

    def test_issue_comment_slash_commands_respect_association_and_bots(self) -> None:
        client = FakeClient({46: {"agent:ready"}})
        bot_payload = {
            "action": "created",
            "issue": {"number": 46, "labels": [{"name": "agent:ready"}]},
            "comment": {
                "body": "/claim",
                "author_association": "MEMBER",
                "user": {"login": "github-actions[bot]"},
            },
        }
        self.assertEqual(
            sal.handle_issue_comment_event(client, "fermix-lang/fermix-os", bot_payload),
            [],
        )

        member_payload = {
            "action": "created",
            "issue": {"number": 46, "labels": [{"name": "agent:ready"}]},
            "comment": {
                "body": "/claim",
                "author_association": "MEMBER",
                "user": {"login": "3y3y3y-huaiji"},
            },
        }
        sal.handle_issue_comment_event(client, "fermix-lang/fermix-os", member_payload)
        self.assertEqual(
            client.issue_labels[46],
            {"agent:ready", "status:in-progress"},
        )


    def test_blocked_issue_cannot_be_claimed_by_unowned_or_other_lane(self) -> None:
        client = FakeClient({84: {"agent:ready", "status:blocked"}})
        payload = {
            "action": "opened",
            "pull_request": {
                "number": 210,
                "title": "feat(pkg): try blocked #84",
                "body": "Closes #84\nLane: agent-2",
                "head": {"ref": "feat/84"},
            },
        }
        sal.handle_pull_request_event(client, "fermix-lang/fermix", payload)
        self.assertEqual(client.issue_labels[84], {"agent:ready", "status:blocked"})
        self.assertEqual(client.added, [])
        self.assertEqual(client.removed, [])
        self.assertEqual(len(client.comments), 1)
        self.assertIn("status:blocked", client.comments[0][1])

    def test_parent_human_architecture_ref_is_silent_when_child_issue_claimed(self) -> None:
        client = FakeClient({139: {"human:architecture"}, 177: {"agent:ready"}})
        payload = {
            "action": "opened",
            "pull_request": {
                "number": 179,
                "title": "feat(stage1): syntax ergonomics",
                "body": "Closes #177\nRefs #139\nLane: agent-3",
                "head": {"ref": "feat/stage1-syntax-ergonomics"},
            },
        }
        sal.handle_pull_request_event(client, "fermix-lang/fermix", payload)
        self.assertEqual(client.issue_labels[139], {"human:architecture"})
        self.assertEqual(
            client.issue_labels[177],
            {"agent:ready", "status:in-progress"},
        )
        self.assertEqual(client.comments, [])


class SyncCrossRepoPinsTests(unittest.TestCase):
    def test_apply_repo_updates_rewrites_all_pin_surfaces(self) -> None:
        old_fermix = "a" * 40
        old_formal = "b" * 40
        old_org = "c" * 40
        new_refs = scsp.UpstreamRefs(
            fermix_sha="1" * 40,
            fermix_formal_sha="2" * 40,
            org_github_sha="3" * 40,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            fermix_dir = root / "fermix"
            (fermix_dir / ".github" / "workflows").mkdir(parents=True)
            (fermix_dir / "scripts").mkdir(parents=True)
            (fermix_dir / "ssot").mkdir(parents=True)
            (fermix_dir / ".github" / "workflows" / "pr-governance.yml").write_text(
                f"uses: fermix-lang/.github/.github/workflows/pr-governance.yml@{old_org}\n"
                f"      - uses: fermix-lang/.github/.github/actions/ci-route@{old_org}\n"
                f"control_plane_ref: {old_org}\n",
                encoding="utf-8",
            )
            (fermix_dir / "scripts" / "verify-translation-validation.py").write_text(
                f'FERMIX_FORMAL_SHA = "{old_formal}"\n',
                encoding="utf-8",
            )
            (fermix_dir / "ssot" / "manifest.json").write_text(
                json.dumps(
                    {
                        "pins": {
                            "fermix_formal_sha": old_formal,
                            "org_github_workflow_sha": old_org,
                        }
                    }
                ),
                encoding="utf-8",
            )
            changed_fermix = scsp.apply_repo_updates("fermix", fermix_dir, new_refs)
            self.assertEqual(
                set(changed_fermix),
                {
                    ".github/workflows/pr-governance.yml",
                    "scripts/verify-translation-validation.py",
                    "ssot/manifest.json",
                },
            )

            os_dir = root / "fermix-os"
            (os_dir / ".github" / "workflows").mkdir(parents=True)
            (os_dir / "tests").mkdir(parents=True)
            (os_dir / "TOOLCHAIN.toml").write_text(
                f'[compiler]\nrepo = "fermix-lang/fermix"\nref = "{old_fermix}"\n',
                encoding="utf-8",
            )
            (os_dir / "tests" / "test_desktop_d4.py").write_text(
                f'self.assertIn("{old_fermix}", toolchain)\n',
                encoding="utf-8",
            )
            (os_dir / ".github" / "workflows" / "sync-agent-labels.yml").write_text(
                f"uses: fermix-lang/.github/.github/workflows/sync-agent-labels.yml@{old_org}\n"
                f"control_plane_ref: {old_org}\n",
                encoding="utf-8",
            )
            changed_os = scsp.apply_repo_updates("fermix-os", os_dir, new_refs)
            self.assertEqual(
                set(changed_os),
                {
                    ".github/workflows/sync-agent-labels.yml",
                    "TOOLCHAIN.toml",
                    "tests/test_desktop_d4.py",
                },
            )
            self.assertIn("1" * 40, (os_dir / "tests" / "test_desktop_d4.py").read_text())
            rewritten_pr_gov = (
                fermix_dir / ".github" / "workflows" / "pr-governance.yml"
            ).read_text(encoding="utf-8")
            self.assertIn(
                f"fermix-lang/.github/.github/actions/ci-route@{new_refs.org_github_sha}",
                rewritten_pr_gov,
            )
            pr_body = scsp.build_pr_body("fermix", new_refs, changed_fermix)
            self.assertIn("<details>\n<summary>简体中文</summary>", pr_body)
            self.assertLess(
                pr_body.index("<summary>简体中文</summary>"),
                pr_body.index("## Summary"),
            )


if __name__ == "__main__":
    unittest.main()
