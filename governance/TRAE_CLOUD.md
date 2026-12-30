# Trae Cloud Agent Handbook (`fermix-lang/.github`)

> Load this file only when running inside **Trae Cloud** (or an unattended cloud coding agent). Local desktop IDE sessions continue to use `scripts/trae_hook_guard.py` and `scripts/trae_hook_policy.json`.

## 1. Two-Layer Cloud Enforcement Boundary

- **Rule injection**: Trae Cloud does **not** execute local desktop IDE hook configs. It automatically loads root `AGENTS.md`, which routes cloud sessions here (`governance/TRAE_CLOUD.md`).
- **Hard enforcement**: GitHub Actions CI (`PR Governance Gate`, `verify_governance.py`, anti-tamper path checks, and branch protection) is the hard enforcement backstop.
- **Protected paths excluded from unattended cloud queues**: Do not pick up or edit `.github/workflows/**`, `scripts/verify_governance.py`, `scripts/trae_hook_guard.py`, or `scripts/trae_hook_policy.json` in unattended cloud lanes unless the task explicitly authorizes a control-plane change for human review.

## 2. Dual-Layer Split & 4-Lane Claiming Protocol

- **Architecture Layer (`human:architecture`)**: Maintainers and Doc Tavern Roundtables decide architecture, ABI contracts, cross-repo boundaries, and governance policies. Cloud agents never unilaterally alter `human:architecture` decisions.
- **Execution Layer (`2 accounts × 2 agents = 4 lanes`)**:
  - Active lanes: `lane:agent-1`, `lane:agent-2`, `lane:agent-3`, `lane:agent-4`.
  - **Eligible tasks**: Claim only issues labeled `agent:ready` without `human:architecture`, `status:in-progress`, or `status:blocked`. Prefer `track:no-seed` tasks when present.
  - **Step 1 atomic claim**: Before creating a branch or editing files, claim the issue with:
    `gh issue edit <ISSUE_NUMBER> --remove-label agent:ready --add-label lane:agent-N --add-label status:in-progress`
  - **Draft PR only (no auto-merge / no rollbacks)**: Cloud agents **must** open every PR strictly as a Draft PR (`gh pr create --draft ...`). Never call `gh pr ready`, never enable auto-merge (`gh pr merge --auto`), and never merge a PR directly (`gh pr merge`). Promoting a Draft PR to Ready for Review and merging remain strictly maintainer / daytime-review actions.
  - **Continuous multi-issue queueing**: After opening a verified **Draft PR** on an orthogonal branch, proceed to the next eligible `agent:ready` issue in your assigned lane rather than stopping idle after one Draft PR, staying strictly within allowed file boundaries.
  - **Blocked handoff**: If blocked by an unresolved spec question, missing dependency, or protected-file boundary, remove `status:in-progress`, apply `status:blocked`, and post a concise blocker note for maintainer triage.

## 3. Cloud Container Environment Notes

- After updating a cloud environment's Install Command, always start a **new task** instead of clicking retry on a failed session snapshot.
- In shared org-wide Node 24 cloud images, install pnpm directly via `npm install -g pnpm@<ver> --force` rather than `corepack enable`.
