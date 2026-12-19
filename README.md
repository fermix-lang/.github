# fermix-lang / `.github`

> **Looking for the Fermix language, compiler, or quick start? → [fermix-lang/fermix](https://github.com/fermix-lang/fermix)**  
> **想快速上手 Fermix 语言与编译器？→ [fermix-lang/fermix](https://github.com/fermix-lang/fermix)（见其 README 的 Quick Start）**

Organization control plane for **[fermix-lang](https://github.com/fermix-lang)** — bilingual organization landing pages, org-wide community health defaults, reusable governance workflows, and live-signal profile sync automation.

## Contents

| Path | Purpose |
| --- | --- |
| [`profile/README.md`](profile/README.md) · [`profile/README.zh-CN.md`](profile/README.zh-CN.md) | Bilingual organization landing page with synced Discussions & Help-Wanted Issue signals across all 4 core repositories |
| [`AGENTS.md`](AGENTS.md) | Control-plane redlines, Doc Tavern SSOT entry points, 4-lane claiming protocol, and local verification commands |
| [`GOVERNANCE.md`](GOVERNANCE.md) · [`CONTRIBUTING.md`](CONTRIBUTING.md) · [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md) · [`SECURITY.md`](SECURITY.md) · [`SUPPORT.md`](SUPPORT.md) · [`TRADEMARK.md`](TRADEMARK.md) | Organization-wide community health and governance defaults inherited across `fermix-lang` repositories |
| [`governance/doc-tavern/`](governance/doc-tavern/) | Org-wide Doc Tavern SSOT (`README.md`, `SOP.md`, `DOMAIN_PLUGINS.md`, `RUBRIC.md`) for adversarial documentation and test-entropy reviews |
| [`FUNDING.yml`](FUNDING.yml) · [`PULL_REQUEST_TEMPLATE.md`](PULL_REQUEST_TEMPLATE.md) | Org-wide sponsorship links and bilingual PR template defaults (`<details><summary>简体中文</summary>` collapsible block before `## Summary`) |
| [`scripts/sync_org_profile.py`](scripts/sync_org_profile.py) · [`scripts/verify_governance.py`](scripts/verify_governance.py) · [`scripts/verify_docs.py`](scripts/verify_docs.py) | Zero-runtime-dependency Python 3 profile sync engine, repository/PR governance gate, and Markdown/workflow hygiene gate |
| [`scripts/sync_issue_checklist.py`](scripts/sync_issue_checklist.py) · [`scripts/sync_roadmap_drift.py`](scripts/sync_roadmap_drift.py) · [`scripts/pr_refresh_policy.py`](scripts/pr_refresh_policy.py) · [`scripts/sync_pin_drift.py`](scripts/sync_pin_drift.py) | Issue checklist auto-tick & dry-run validator (`Check:`/`Done:`), roadmap/Discussion drift auditor, scoped PR refresh policy, and cross-repo SSOT pin-drift auditor |
| [`scripts/trae_hook_guard.py`](scripts/trae_hook_guard.py) | Guard hook validating `.trae/hooks.json` and protected control-plane redlines |
| [`.github/actions/actionlint/action.yml`](.github/actions/actionlint/action.yml) | Digest-pinned shared `actionlint` composite action |
| [`.github/workflows/`](.github/workflows/) | SHA-pinned CI (`ci.yml`), profile & drift sync (`org-sync.yml`), reusable release workflow (`_reusable-release.yml`), and reusable workflows (`notify-org-sync.yml`, `pr-governance.yml`, `sync-issue-checklist.yml`, `ci-refresh-open-prs.yml`) |

## Reusable Org Workflows & Anti-Drift Gates

Business repositories (`fermix`, `fermix-formal`, `fermix-wheels`, `fermix-os`) can adopt org-wide governance and anti-drift automation by pinning any reusable workflow to a **40-character commit SHA** of `fermix-lang/.github`:

- **PR Governance, Tracking Gate & Actionlint** ([`.github/workflows/pr-governance.yml`](.github/workflows/pr-governance.yml)): Validates Conventional Commit PR titles, tracking references on `feat`/`fix`/`perf` PRs (`Refs: #N` / `Fixes #N` / `Check:` / `Tracking: none`), bilingual PR bodies (`<details><summary>简体中文</summary>` before `## Summary`, `## Verification`), pre-merge `--dry-run --strict` validation of `Check:`/`Done:` Issue directives, and digest-pinned `actionlint`.
- **Auto-Tick Issue Checklists** ([`.github/workflows/sync-issue-checklist.yml`](.github/workflows/sync-issue-checklist.yml)): Parses `Check:` / `Done:` / `Checklist:` directives in pushed commits or merged PR bodies (with `Refs: #N` / `(#N)` fallback) and idempotently ticks matching `- [ ]` checkboxes on the referenced Issue.
- **Roadmap & Discussion Drift Audit** ([`scripts/sync_roadmap_drift.py`](scripts/sync_roadmap_drift.py)): Runs inside `org-sync.yml` to detect unchecked `- [ ]` roadmap items whose referenced Issues are closed or PRs are merged, emitting Actions warnings (or auto-ticking with `--apply`).
- **Auto-Refresh Stale Open PRs** ([`.github/workflows/ci-refresh-open-prs.yml`](.github/workflows/ci-refresh-open-prs.yml)): When CI or governance gates change on `main`, evaluates open same-repo PRs via `scripts/pr_refresh_policy.py` and either updates affected branches (when `ci_bot_token` is supplied) or dispatches CI with a deduplicated HTML-marker reminder comment.
- **Near-Real-Time Org-Sync Dispatch** ([`.github/workflows/notify-org-sync.yml`](.github/workflows/notify-org-sync.yml)): Triggers `org-sync.yml` via `repository_dispatch` on issue/discussion updates.

### Caller Example (Org-Sync Dispatch)

Keep caller permissions minimal and pin every `uses:` reference to a 40-character commit SHA:

```yaml
name: Notify Org Profile Sync

on:
  issues:
    types: [opened, edited, closed, reopened, labeled, unlabeled]
  discussion:
    types: [created, edited, closed, reopened, pinned, unpinned]

permissions:
  contents: read

jobs:
  notify-org-sync:
    uses: fermix-lang/.github/.github/workflows/notify-org-sync.yml@<40-char-commit-sha>
    secrets:
      org_sync_dispatch_token: ${{ secrets.ORG_SYNC_DISPATCH_TOKEN }}
```

### Token & Security Redlines

- **Least-privilege tokens**: Provision `ORG_SYNC_DISPATCH_TOKEN` as a fine-grained PAT (or GitHub App installation token) scoped exclusively to `fermix-lang/.github` with **Contents: Read and write**.
- **Zero third-party unpinned actions**: All workflows pin actions to full 40-char commit SHAs, declare explicit top-level `permissions:`, pass event fields through `env:`, and set `persist-credentials: false` on read-only checkouts.
- **Graceful fallback**: Optional secrets (`org_sync_dispatch_token`, `ci_bot_token`) degrade cleanly when unset.

## Local Verification

```bash
python3 -m unittest discover -s tests -v
python3 scripts/verify_docs.py
python3 scripts/verify_governance.py
python3 scripts/verify_governance.py --check-workflows .
python3 scripts/sync_pin_drift.py --format markdown
ruff check scripts tests
mypy scripts tests
```

If you prefer `uv`-managed tool isolation, run the lint/type checks via `uv run --with ruff ruff check scripts tests` and `uv run --with mypy mypy scripts tests`.

Optional offline sync dry-runs when modifying profile or roadmap scripts:

```bash
python3 scripts/sync_org_profile.py --offline --dry-run
python3 scripts/sync_roadmap_drift.py --offline --dry-run
```

## Repositories

- **[fermix-lang Organization](https://github.com/fermix-lang)** — Organization overview
- **[fermix-lang/fermix](https://github.com/fermix-lang/fermix)** — Fermix language specification, self-hosted Stage-1 compiler, zero-Rust C23 seed, stdlib, and resilient ABI
- **[fermix-lang/fermix-formal](https://github.com/fermix-lang/fermix-formal)** — Formal Lean 4 metatheory & memory-safety proofs for Fermix
- **[fermix-lang/fermix-wheels](https://github.com/fermix-lang/fermix-wheels)** — GNU-style userland & systems software wheels decoupled via `TOOLCHAIN.toml`
- **[fermix-lang/fermix-os](https://github.com/fermix-lang/fermix-os)** — Standalone bare-metal `x86_64` operating system kernel written in Fermix (QEMU CI)

## License

Dual-licensed under either of:

- Apache License, Version 2.0 ([LICENSE](LICENSE))
- Mulan Permissive Software License, Version 2 ([LICENSE-MULAN](LICENSE-MULAN))
