# Contributing to fermix-lang

<h3>English | <a href="#简体中文">简体中文</a></h3>

Thanks for contributing to **Fermix** and its real-world systems wheel ecosystem. This repository (`fermix-lang/.github`) holds the organization profile, default community health files, and org-wide automation; language and compiler work lives in `fermix-lang/fermix`.

## Where does my contribution belong?

| Topic | Repository |
| --- | --- |
| Language spec (`SPEC.md`), Stage-1 self-hosted compiler, Stage-0 reference, stdlib, resilient ABI, VS Code syntax extension | [fermix-lang/fermix](https://github.com/fermix-lang/fermix) |
| GNU-style userland software & systems wheels (checksums, crypto, codecs, wire protocols, dogfooding benchmarks) | [fermix-lang/fermix-wheels](https://github.com/fermix-lang/fermix-wheels) |
| Bare-metal `x86_64` operating system kernel, boot trampoline, HAL, and QEMU boot tests | [fermix-lang/fermix-os](https://github.com/fermix-lang/fermix-os) |
| Lean 4 formal metatheory and memory-safety proofs | [fermix-lang/fermix-formal](https://github.com/fermix-lang/fermix-formal) |
| Organization landing page, community health defaults, live-signal profile sync automation | [fermix-lang/.github](https://github.com/fermix-lang/.github) |

## Ground Rules

- **Wheel-Driven Dogfooding**: If building a real Fermix library exposes a compiler, checker, codegen, or FFI bug, do **not** silently work around it—file a minimal `.fmx` reproduction in `fermix-lang/fermix` or fix it alongside your test.
- **Mechanical gates over prose**: Every language or governance rule must be backed by automated checks. Never hand-edit inside `<!-- AUTO:START -->` / `<!-- AUTO:END -->` markers in `profile/README*.md`.
- **Branch & PR conventions**: Work on a focused branch (`feat/*`, `fix/*`, `docs/*`, `chore/*`, `agent/*`), never push directly to `main`. All PRs (human and agent alike) pass the same strict governance gate: an English Conventional Commits PR title and a collapsible `<details><summary>简体中文</summary>...</details>` section before `## Summary` (enforced by `scripts/verify_governance.py`; legacy `## 简体中文` headings are rejected).
- **Human-only Discussions**: GitHub Discussions is reserved for human questions and feedback; Doc Tavern verdicts and machine logs are archived in Git under `docs/governance/doc-tavern/`.
- **Dual licensing**: Contributions are submitted under the repository's dual license (**Apache-2.0 WITH LLVM-exception OR MulanPSL-2.0**).

## Typical Workflow

1. Fork or branch from the latest `main` of the target repository.
2. Keep changes focused and verifiable; run the repository's local gates before opening a PR.
3. Fill out the PR template honestly, checking `[x]` only for verification commands you actually ran.

## Commit & PR Metadata

- **Commit / PR title**: English Conventional Commits, for example:
  - `feat(stage1): add @export resilient generic VWT dispatch`
  - `fix(checker): reject overlapping inout borrows`
  - `docs(org): clarify safe-subset zero-UB boundary`
  - `perf(codegen): eliminate redundant slice bounds checks`
  - `chore(ci): pin reusable workflow SHA`
- **Tracking references (CI-enforced)**: PRs whose type is `feat`, `fix`, or `perf` must include a tracking reference accepted by `scripts/verify_governance.py`, e.g. `Refs: #123`, `Fixes #123`, `Check: #123 keyword`, a full GitHub issue/discussion URL, or an explicit `Tracking: none` declaration.
- **Bilingual PR body skeleton** (collapsible `<details><summary>简体中文</summary>` before `## Summary`, with `## Verification` checkboxes):

```markdown
<details>
<summary>简体中文</summary>

用简体中文说明改了什么、为什么改以及影响范围。

</details>

## Summary

Describe what changed, why it matters, and any user-visible or cross-repo impact.

Refs: #123

## Verification

- [x] `python3 -m unittest discover -s tests -v`
- [x] `python3 scripts/verify_docs.py`
- [x] `python3 scripts/verify_governance.py`
```

---

<h2 id="简体中文">为 fermix-lang 贡献</h2>

感谢参与 **Fermix** 编程语言与真实系统轮子生态建设。本仓库（`fermix-lang/.github`）承载组织主页、默认社区健康规范与组织级同步控制面；编译器与语言规范开发集中在 [fermix-lang/fermix](https://github.com/fermix-lang/fermix)。

## 五仓路由表：我的贡献该去哪里？

| 主题 | 对应仓库 |
| --- | --- |
| 语言规范（`SPEC.md`）、Stage-1 自举编译器、Stage-0 参考实现、标准库、弹性 ABI、VS Code 语法扩展 | [fermix-lang/fermix](https://github.com/fermix-lang/fermix) |
| 类 GNU 用户态软件与系统轮子（校验和、密码学、编解码、网络协议、狗粮压测基准） | [fermix-lang/fermix-wheels](https://github.com/fermix-lang/fermix-wheels) |
| 裸机 `x86_64` 操作系统内核、引导跳板、HAL 与 QEMU 启动测试 | [fermix-lang/fermix-os](https://github.com/fermix-lang/fermix-os) |
| Lean 4 形式化元理论与内存安全证明 | [fermix-lang/fermix-formal](https://github.com/fermix-lang/fermix-formal) |
| 组织主页、默认社区健康规范、组织级同步自动化 | [fermix-lang/.github](https://github.com/fermix-lang/.github) |

## 基本规则

- **以造真实基建检验编译器**：编写纯 Fermix 轮子时若暴露编译器前端、区间证明、代码生成或 FFI 缺陷，**严禁静默绕过**，请提交最小 `.fmx` 复现或在同批 PR 直接修复。
- **机械门禁优先**：禁止手动修改 `profile/README*.md` 中 `<!-- AUTO:START -->` 与 `<!-- AUTO:END -->` 之间的自动生成区块。
- **分支与 PR 规范**：统一从最新 `main` 拉取独立分支提交 PR（禁止直推 `main`），分支前缀统一使用：`feat/*`、`fix/*`、`docs/*`、`chore/*`、`agent/*`。所有 PR 统一执行同一套严格治理门禁：标题采用英文 Conventional Commits，正文顶部（`## Summary` 之前）使用 `<details><summary>简体中文</summary>...</details>` 折叠章节（`scripts/verify_governance.py` 门禁要求，旧的 `## 简体中文` 标题会被拒绝）并如实勾选实跑验证项。
- **Discussions 仅限人类交流**：GitHub Discussions 仅用于人类问答与反馈；文档酒馆裁决与机器日志统一归档于仓库本地 `docs/governance/doc-tavern/`。
- **双协议承诺**：所有贡献默认遵循仓库的 **Apache-2.0 WITH LLVM-exception OR MulanPSL-2.0** 双开源协议。

## 三步工作流

1. 从目标仓库最新 `main` 拉取独立分支（`feat/*`、`fix/*`、`docs/*`、`chore/*` 或 `agent/*`）。
2. 聚焦单一改动并在提交前本地跑通仓库全部门禁。
3. 按模板如实填写双语 PR 说明，只勾选你实际运行并通过的验证命令。

## 提交信息与 PR 元数据

- **Commit / PR 标题**：使用英文 Conventional Commits，例如 `feat(stage1): add @export resilient generic VWT dispatch`、`fix(checker): reject overlapping inout borrows`、`docs(org): clarify safe-subset zero-UB boundary`、`perf(codegen): eliminate redundant slice bounds checks`、`chore(ci): pin reusable workflow SHA`。
- **追踪引用（CI 强制）**：`feat` / `fix` / `perf` 类型 PR 必须在正文包含 `scripts/verify_governance.py` 认可的追踪引用，例如 `Refs: #123`、`Fixes #123`、`Check: #123 keyword`、完整 GitHub Issue/Discussion 链接，或显式声明 `Tracking: none`。
- **双语 PR 正文骨架**：`<details><summary>简体中文</summary>...</details>` 折叠块放在 `## Summary` 之前，并附 `## Verification` 勾选清单与追踪引用。
