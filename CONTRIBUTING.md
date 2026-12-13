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
- **Branch & PR conventions**: Work on a focused branch (`feat/*`, `fix/*`, `docs/*`, `agent/*`), never push directly to `main`. Use an English Conventional Commits PR title and place a plain `## 简体中文` section before `## Summary` (no `<details>` wrapper so GitHub Mobile renders it immediately).
- **Dual licensing**: Contributions are submitted under the repository's dual license (**Apache-2.0 OR MulanPSL-2.0**).

## Typical Workflow

1. Fork or branch from the latest `main` of the target repository.
2. Keep changes focused and verifiable; run the repository's local gates before opening a PR.
3. Fill out the PR template honestly, checking `[x]` only for verification commands you actually ran.

---

<h2 id="简体中文">为 fermix-lang 贡献</h2>

感谢参与 **Fermix** 编程语言与真实系统轮子生态建设。本仓库（`fermix-lang/.github`）承载组织主页、默认社区健康规范与组织级同步控制面；编译器与语言规范开发集中在 [fermix-lang/fermix](https://github.com/fermix-lang/fermix)。

- **以造真实基建检验编译器**：编写纯 Fermix 轮子时若暴露编译器前端、区间证明、代码生成或 FFI 缺陷，**严禁静默绕过**，请提交最小 `.fmx` 复现或在同批 PR 直接修复。
- **机械门禁优先**：禁止手动修改 `profile/README*.md` 中 `<!-- AUTO:START -->` 与 `<!-- AUTO:END -->` 之间的自动生成区块。
- **分支与 PR 规范**：统一从最新 `main` 拉取独立分支提交 PR（禁止直推 `main`）；PR 标题采用英文 Conventional Commits，正文顶部（`## Summary` 之前）直接使用原生 `## 简体中文` 章节（不套 `<details>`）并如实勾选实跑验证项。
- **双协议承诺**：所有贡献默认遵循仓库的 **Apache-2.0 OR MulanPSL-2.0** 双开源协议。
