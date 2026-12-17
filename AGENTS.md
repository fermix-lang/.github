# AGENTS.md — `fermix-lang/.github` Organization Control Plane

This repository is the **organization control plane** for all 5 `fermix-lang` repositories (`.github`, `fermix`, `fermix-formal`, `fermix-wheels`, `fermix-os`). Every agent working here must follow the redlines, governance SSOT, and verification gates below.

## 1. Control-Plane Redlines

- **Protected Default Branch**: Never push directly to `main` (or `master`), never force-push (`git push --force`, `-f`, `--force-with-lease`), and never run `git reset --hard`. Work strictly on short-lived feature branches (`feat/*`, `fix/*`, `docs/*`, `chore/*`, `agent/*`) and submit a PR.
  - The scheduled `org-sync.yml` workflow (`github-actions[bot]`) refreshes `<!-- AUTO:START -->` .. `<!-- AUTO:END -->` blocks in `profile/README*.md` by opening or updating a pull request from `chore/org-profile-sync` into `main` (compliant with Ruleset `29680569` `Protect main`).
- **No Root `TODO.md`**: Never create a root `TODO.md` file. Track all work in GitHub Issues and Discussions.
- **Protected Governance & Hook Files**: Do not modify `.trae/**`, `.github/workflows/**`, `scripts/verify_governance.py`, or `scripts/trae_hook_guard.py` unless the task explicitly authorizes a control-plane change and a human maintainer reviews the diff.
- **Supply-Chain Hygiene**:
  - Pin every third-party GitHub Action to a 40-char (SHA-1) or 64-char (SHA-256) commit SHA.
  - Declare explicit top-level `permissions:` and per-job `timeout-minutes:`.
  - Set `persist-credentials: false` on every `actions/checkout` step.
  - Never use `pull_request_target`.
- **PR Metadata Contract**:
  - English Conventional Commit PR title (e.g. `feat(governance): ...`, `docs(profile): ...`).
  - Bilingual PR body with `<details><summary>简体中文</summary>` block before `## Summary`, plus `## Verification` containing `- [x]` checkboxes.
  - `feat`/`fix`/`perf` PRs must include a tracking reference (`Refs: #N`, `Refs fermix-lang/<repo>#N`, `Fixes #N`, `Check: #N ...`, or `Tracking: none`).

## 2. Org-Wide Doc Tavern SSOT

Documentation, governance, and CI/test entropy reviews across all 5 `fermix-lang` repositories follow the org-wide **Doc Tavern** protocol hosted in this repository:

- Overview & Personas: [`governance/doc-tavern/README.md`](governance/doc-tavern/README.md)
- Review & Collaboration SOP: [`governance/doc-tavern/SOP.md`](governance/doc-tavern/SOP.md)
- Domain Plugins & Two-Layer Roundtable: [`governance/doc-tavern/DOMAIN_PLUGINS.md`](governance/doc-tavern/DOMAIN_PLUGINS.md)
- Release Gate & Veto Rules: [`governance/doc-tavern/RUBRIC.md`](governance/doc-tavern/RUBRIC.md)

Default review mode is **Dynamic Routing Mode** (`00_dispatch_router` activates however many relevant critics concrete risk warrants + mandatory `07_fact_checker` and `01_tavern_keeper`). **Full-House Mode** is triggered only by explicit owner command.

## 3. Dual-Layer Split & 4-Lane Trae Cloud Claiming Protocol

- **Architecture Layer (`human:architecture`)**: Maintainers and Doc Tavern Roundtables decide architecture, ABI contracts, cross-repo boundaries, and governance policies. Cloud agents never unilaterally alter `human:architecture` decisions.
- **Execution Layer (`2 accounts × 2 agents = 4 lanes`)**:
  - Active lanes: `lane:agent-1`, `lane:agent-2`, `lane:agent-3`, `lane:agent-4`.
  - **Eligible Tasks**: Only claim issues labeled `agent:ready` that do not carry `human:architecture`, `status:in-progress`, or `status:blocked`. Prefer `track:no-seed` tasks decoupled from legacy C23 seed code.
  - **Claim Lock**: Apply your assigned `lane:agent-N` and `status:in-progress` labels before starting work, and comment your branch name on the issue.
  - **Blocked Handoff**: If blocked by an unresolved spec question, missing dependency, or protected-file boundary, remove `status:in-progress`, apply `status:blocked`, and post a concise blocker note for maintainer triage.

## 4. Local Verification Commands

Run all applicable gates before committing or opening a PR:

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
