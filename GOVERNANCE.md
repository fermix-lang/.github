# fermix-lang Organization Governance

<h3>English | <a href="#简体中文">简体中文</a></h3>

## Overview

**fermix-lang** is an independent, non-commercial open-source organization stewarding the Fermix programming language, its self-hosted compiler (`fermix-lang/fermix`), the four active core repositories (`fermix`, `fermix-formal`, `fermix-wheels`, `fermix-os`), and the organization control plane (`fermix-lang/.github`). At the current stage, `fermix-lang` is **not** a legal entity or commercial organization; it operates under a **single-maintainer (BDFL) model** backed by deterministic mechanical CI gates and structured AI coding agent collaboration.

## Roles & Decision-Making

- **Lead Maintainer (BDFL)**: Holds organization administration, repository lifecycle management, release publishing, and final merge authority across all `fermix-lang` repositories.
- **Contributors**: Anyone opening issues, reporting minimal compiler reproductions discovered while building real wheels, improving docs/specs, or submitting pull requests.
- **Automation & AI Agents**: Agents operate strictly on short-lived branches (`feat/*`, `fix/*`, `docs/*`, `chore/*`, `agent/*`), must pass all deterministic CI gates, and **never** push directly to protected default branches (`main`) or self-merge pull requests.
  - **Automated profile sync (`fermix-lang/.github` only)**: The scheduled `github-actions[bot]` workflow `org-sync.yml` refreshes only the `<!-- AUTO:START -->` .. `<!-- AUTO:END -->` blocks in `profile/README*.md` by opening or updating a pull request from `chore/org-profile-sync` into `main` (compliant with Ruleset `29680569` `Protect main`). All script, workflow, and governance changes also require pull requests.

### Evolving Toward Multi-Maintainer Governance

As external contributors become regular maintainers of the compiler, standard library, or standalone wheel repositories, review and triage responsibilities can be delegated via per-repository permissions while keeping organization ownership and release secrets strictly scoped.

## Engineering & Dogfooding Principles

1. **Wheel-Driven Stress Testing**: Real-world systems wheels (crypto, codecs, protocols, ABI gateways) serve as first-class compiler verification workloads under C23 (ASan + UBSan); the `fermix` core repository separately validates its C/Rust interoperability examples against zero-`unsafe` Rust hosts. Compiler gaps uncovered by wheels must be recorded as minimal reproductions and fixed directly rather than silently bypassed.
2. **ADR-First Architecture**: Significant language, ABI, compiler pipeline, or multi-repo boundary changes require a concise ADR in `docs/DECISIONS.md` (and `docs/DECISIONS.en.md`) before implementation.
3. **Single Strict Gate & Supply-Chain Hygiene**: All third-party GitHub Actions must be pinned to 40-character commit SHAs with minimal `permissions:`. Every pull request (human and AI agent alike) passes the exact same strict governance gate (`verify_governance.py` / `verify-governance.py` and `Org PR Governance & Actionlint`) with no lenient bypass lane or separate bot-app track: English Conventional Commits title and a `<details><summary>简体中文</summary>` block before `## Summary`.
4. **CalVer Releases & Human-Only Discussions**: Repository release tags follow CalVer with a compatibility suffix (`vYYYY.MM.DD-<compat>`, e.g. `v2026.12.29-abi1`, `v2026.12.29-lean4.36`) alongside stable ABI `1.0.0`. GitHub Discussions is reserved strictly for human conversation and feedback; Doc Tavern verdicts and machine relay logs must be archived in Git under `docs/governance/doc-tavern/` and never posted to Discussions.
4. **Two-Tier SSOT & Drift Governance**:
   - **CI/CD Hard Gates**: Every repository mechanically enforces its own local SSOT invariants in CI (`SPEC.md` diagnostics & ABI version ↔ `README*.md`, `bootstrap/stage1/` CLI & stdlib inventory, `wheels/` & `kernel/src/` inventories, relative link hygiene, and commit-SHA Action pinning).
   - **Cross-Repo SSOT Soft Governance**: Cross-repository live counts and milestones are refreshed automatically into `<!-- AUTO:START -->` .. `<!-- AUTO:END -->` blocks via `sync_org_profile.py` (`org-sync.yml`), paired with `sync_roadmap_drift.py` and PR checklist sync to surface drift early without blocking sibling-repo merges.
5. **Dual Licensing**: Repositories under `fermix-lang` are dual-licensed under **Apache-2.0 WITH LLVM-exception OR MulanPSL-2.0** unless explicitly stated otherwise.

## Sponsorship & Non-SLA Disclaimer

- **Voluntary support**: Ko-fi and Afdian sponsorships support CI compute, testing infrastructure, and long-term open-source maintenance.
- **No SLA / no warranty**: All software and specifications are provided "as is" under their open-source licenses without commercial uptime or warranty guarantees.

---

<h2 id="简体中文">fermix-lang 组织治理规范</h2>

## 现阶段定位

**fermix-lang** 是一个独立、非商业化的开源组织，负责维护 Fermix 编程语言、自举编译器（`fermix-lang/fermix`）、四个现役核心仓库（`fermix`、`fermix-formal`、`fermix-wheels`、`fermix-os`）以及组织控制面（`fermix-lang/.github`）。**现阶段 `fermix-lang` 尚未设立法律实体或全职团队**，采用 **单人核心维护（BDFL）+ 确定性机械门禁 + AI Agent 规范协作** 的轻量治理模式。

## 角色与决策机制

- **核心维护者（BDFL）**：掌握组织管理、仓库治理、版本发布及所有 PR 的最终合入决策权。
- **社区贡献者**：通过提交 Issue、反馈造轮子时发现的编译器最小复现、完善语言规范或提交 PR 参与共建。
- **自动化与 AI Agent**：仅可在独立分支（`feat/*`、`fix/*`、`docs/*`、`chore/*`、`agent/*`）工作，必须通过全部确定性 CI 门禁，**严禁直推受保护默认分支（`main`）或擅自合入 PR**。
  - **门面自动同步工作流（仅限 `fermix-lang/.github`）**：定时工作流 `org-sync.yml`（`github-actions[bot]`）仅刷新 `profile/README*.md` 的 `<!-- AUTO:START -->` .. `<!-- AUTO:END -->` 托管区块，并通过 `chore/org-profile-sync` 分支自动创建或更新合入 `main` 的 PR（遵循 `Protect main` Ruleset `29680569`，不再直推 `main`）；任何脚本、工作流或治理文档修改同样必须走 PR。

随着稳定贡献者成长，未来可通过仓库级细粒度权限逐步授权子系统或独立轮子仓库维护者，同时保持组织管理与发布级 Secrets 的最小化隔离。

## 工程与狗粮验证原则

1. **以造真实基建检验编译器**：用纯 Fermix 编写的真实系统轮子（密码学、编解码、协议状态机、跨语言网关）在 C23（ASan + UBSan）下作为一等压测载荷，C/Rust 互操作示例则在 `fermix` 主仓单独使用零 `unsafe` Rust 宿主验证；造轮子暴露出的任何编译器缺陷严禁静默绕过，必须保留最小复现并彻底修复。
2. **先 ADR 后大改**：涉及语言语义、ABI、编译管线或跨仓契约的重大调整，须先在 `docs/DECISIONS.md`（及 `.en.md`）记录三句式 ADR。
3. **统一严格门禁与供应链底线**：全部第三方 GitHub Actions 必须锁定 40 位完整 Commit SHA 并声明最小权限 `permissions:`。所有 PR（无论人类或 AI Agent）统一执行同一套严格治理门禁（`verify_governance.py` / `verify-governance.py` 与 `Org PR Governance & Actionlint`），不设宽松放行轨或独立 Bot App 通道：英文 Conventional Commits 标题 + 正文顶部 `<details><summary>简体中文</summary>` 折叠块置于 `## Summary` 之前。
4. **CalVer 发版与 Discussions 纯人类边界**：仓库发布标签统一采用 CalVer 加兼容后缀（`vYYYY.MM.DD-<compat>`，例如 `v2026.12.29-abi1`、`v2026.12.29-lean4.36`）与稳定 ABI `1.0.0`。GitHub Discussions 仅限人类交流与反馈；文档酒馆裁决与机器日志统一归档于仓库本地 `docs/governance/doc-tavern/`，禁止发往 Discussions。
4. **双层 SSOT 与防漂移治理（硬约束 + 软约束联动）**：
   - **CI/CD 硬约束**：各仓库在 CI 中机械锁死本地单一真源（`SPEC.md` 错误码与 ABI 版本 ↔ `README*.md`、`bootstrap/stage1/` CLI 与标准库清单、`wheels/` 与 `kernel/src/` 清单、本地链接有效性及 Actions SHA 锁定）。
   - **跨仓 SSOT 软约束**：跨仓库实时指标与路线图状态通过 `sync_org_profile.py`（`org-sync.yml`）自动刷新至 `<!-- AUTO:START -->` .. `<!-- AUTO:END -->` 托管区块，并配合 `sync_roadmap_drift.py` 与 PR checklist 同步及时暴露文档漂移，避免阻塞兄弟仓库合入。
5. **双协议发布**：除非另有说明，`fermix-lang` 下仓库统一采用 **Apache-2.0 WITH LLVM-exception OR MulanPSL-2.0** 双协议开源。
6. **赞助与免责声明**：Ko-fi / 爱发电赞助仅用于开源基础设施与长期维护；软件与规范按“现状”提供，不附带商业 SLA 承诺。
