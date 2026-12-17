# Fermix Doc Tavern — Org-Wide Multi-Persona Governance & Review Kit (v4.1)

## 简体中文

**文档酒馆（Doc Tavern v4.1）**是 `fermix-lang` 组织级单一真源（SSOT）提示词工程治理与对抗评审体系，统一覆盖全部 5 个组织仓库：

- [`fermix-lang/.github`](https://github.com/fermix-lang/.github)（组织控制面、可复用工作流与 Doc Tavern SSOT）
- [`fermix-lang/fermix`](https://github.com/fermix-lang/fermix)（Fermix 语言规范、Stage-1 自举编译器、C23 种子与标准库）
- [`fermix-lang/fermix-formal`](https://github.com/fermix-lang/fermix-formal)（Lean 4 形式化元理论与内存安全证明）
- [`fermix-lang/fermix-wheels`](https://github.com/fermix-lang/fermix-wheels)（纯 Fermix 系统基建轮子）
- [`fermix-lang/fermix-os`](https://github.com/fermix-lang/fermix-os)（纯 Fermix 裸机 `x86_64` 操作系统内核）

公开辩论统一归档于 [`fermix-lang/fermix` Discussions](https://github.com/fermix-lang/fermix/discussions) 的 `Doc Tavern (文档酒馆)` Announcement 分类；`fermix-lang/.github` 与 `fermix-lang/fermix-formal` 不单独开设 Discussion，统一借道 `fermix-lang/fermix` 归档。

文档酒馆与确定性工程 CI 门禁实行**双轨分治**：

- **确定性 CI 门禁**：守住代码正确性、ABI 契约、编译与示例可运行性（零 LLM 介入，零随机抖动）。
- **文档酒馆对抗评审（v4.1 · 22 角色）**：守住文档可读性（小白能看懂）、硬核公信力（老炮信服）、文档工程学结构（Diátaxis 四象限）、`Issue ↔ Discussion ↔ Docs` 三端治理联动、**CI/CD 减负与测试用例熵减**，以及 **二进制 ABI / 密码学与国密后量子信封 / 能力与特权格 / Lean 4 形式化三端对齐 / 裸机与宿主 FFI 嵌入式审计**。

### 双层协作架构（架构决策 vs 云端执行）

`fermix-lang` 在全组织范围内实行严格的**双层分治**：

1. **决策与架构层（Roundtable / Human · `human:architecture`）**：
   - 语言语义、ABI 契约、跨仓边界、治理红线、工作流门禁与路线图取舍由维护者与文档酒馆圆桌共同裁决，对应 Issue/Discussion 标记 `human:architecture`。
   - 任何云端执行 Agent 不得擅自越权修改 `human:architecture` 结论或放松治理红线。
2. **规格锁定执行层（Trae Cloud Agents · 4 并发泳道）**：
   - 架构定稿后拆解为验收标准清晰、范围闭合的任务 Issue，标记 `agent:ready`（优先安排无历史 C23 种子耦合的 `track:no-seed` 任务）。
   - 4 条并行执行泳道（`lane:agent-1` .. `lane:agent-4`）的选单优先级、认领锁与阻塞交接规则统一以 [`AGENTS.md` 第 3 节](../../AGENTS.md#3-dual-layer-split--4-lane-trae-cloud-claiming-protocol) 为单一真源，本文不再复制。

### 三模式、22 角色总池与领域插件架构

- **22 角色总池（v4.1）**：由 **3 位必选底座锚点**（`00`、`01`、`07`）+ **19 位可选刺头**构成，涵盖 **6 位通用底座刺头**（`02`–`06`、`08`）、**3 位 Web/站点预留刺头**（`09`–`11`，仅在审计 Web 前端或部署站点时启用，核心系统仓默认轮休）、**5 位系统/ABI/密码/能力/形式化/嵌入式专项刺头**（`12`–`16`）、**4 位前端运行时/工程债/国际化/产物管线刺头**（`17`–`20`）以及 **v4.1 新增的 `21` 组织控制面与多仓协调官（Org Control-Plane & Multi-Repo Coordinator）**。
- **组织联席议会模式（Org Joint Council Mode，v4.1 新增）**：面向横跨多个 `fermix-lang` 仓库的联合治理、跨仓 SHA 同步、Domino 刷新策略与控制面安全审计，激活 `21` 组织控制面与多仓协调官统筹各仓依赖边界。
- **动态路由模式（Dynamic Routing，默认）**：由前置路由专家（`00_dispatch_router`）先评估改动面与真实风险，在 0 楼输出《派单清单》并执行**「无数据不上麦（No Data, No Mic）」**前置探针与强制共激活配对（`12`+`16`、`13`+`14`、`14`+`15`），采用 **组织级必选底座 + 按风险动态挂载的刺头与仓库专属领域插件**（详见 [DOMAIN_PLUGINS.md](DOMAIN_PLUGINS.md)）。不设死板的人数下限或上限——小改动可只派 1 位对应刺头，复杂跨面改动也可按需多派，唯一准则是每位激活角色必须对应一项具体风险。
- **全量模式（Full-House，仅维护者显式触发）**：仅在重大版本发布前或跨仓架构变更时由仓库维护者显式拉响。`fermix-lang` 核心系统仓默认执行 **System Full-House Mode**（并行激活全部 11 位系统相关刺头 `02`–`06`、`08`、`12`–`16` 及对应仓库领域插件，轮休 Web 角色 `09`–`11`；若显式纳入 Web 站点审计则全 14 位刺头并行上场）。

### 核心资产清单

- [SOP.md](SOP.md)：Doc Tavern v4 双模式调度、表面路由矩阵、共激活配对、前置探针、双层协作协议、四阶段对抗评审协议与 GitHub Discussions 锁定楼层模板。
- [DOMAIN_PLUGINS.md](DOMAIN_PLUGINS.md)：双层圆桌架构（组织底座 + v4 系统刺头 `12`–`16` 映射 + 5 仓库专属领域插件与触发规则）。
- [RUBRIC.md](RUBRIC.md)：二元放行门禁（Pass / Fail）、事实核查一票否决红线与评审观察维度。
- **必选底座锚点（3）**：
  - [personas/00_dispatch_router.md](personas/00_dispatch_router.md)：前置路由专家（动态派单、表面路由矩阵、共激活配对与双模式开关）。
  - [personas/01_tavern_keeper.md](personas/01_tavern_keeper.md)：酒馆老板（首席文档架构师 & 主持人）。
  - [personas/07_fact_checker.md](personas/07_fact_checker.md)：事实核查官（零幻觉证据防线，全模式必选）。
- **通用底座刺头（6）**：
  - [personas/02_novice_reader.md](personas/02_novice_reader.md)：大二小白（人话压力测试员）。
  - [personas/03_systems_veteran.md](personas/03_systems_veteran.md)：15 年 C/C++ 与内核老炮（硬核怀疑论者）。
  - [personas/04_rust_integrator.md](personas/04_rust_integrator.md)：现代 Rust / Cargo 工程师（生态集成挑刺员）。
  - [personas/05_hn_red_team.md](personas/05_hn_red_team.md)：毒舌 Hacker News 评论员（对抗性红队）。
  - [personas/06_meta_governance_critic.md](personas/06_meta_governance_critic.md)：元治理刺头（Issue / Discussion / Docs 联动审计员）。
  - [personas/08_cicd_test_entropy_critic.md](personas/08_cicd_test_entropy_critic.md)：CI/CD 减负与测试熵减治理官（专治「只加不减」，输出删/并/收口清单）。
- **系统、ABI、密码、能力、形式化与嵌入式专项刺头（5 · v4 新增）**：
  - [personas/12_abi_binary_layout_auditor.md](personas/12_abi_binary_layout_auditor.md)：ABI 与调用约定审计官（LP64/ILP32/LLP64/ARM64/RISC-V/大端布局、`sret`、`"FMX1"`、VWT/PWT 热升级、`FmxGenericBufHandle`、`Simd`、`fermix_trap_code`）。
  - [personas/13_crypto_pq_gm_interop_auditor.md](personas/13_crypto_pq_gm_interop_auditor.md)：密码学、后量子与国密互操作审计官（`FMXPKG1` 16B 信封、AND-hybrid 抗剥离/降级、SM3/SM2 `Z_A` 预处理与 `r||s` 规范化、8B `key_id`、`0x0100–0x01FF` 封顶 Ring 3-B）。
  - [personas/14_capability_privilege_boundary_auditor.md](personas/14_capability_privilege_boundary_auditor.md)：能力与特权边界审计官（L1–L5 `Perm × Scope`、`Guest(a) ∩ Guest(b) = None`、`allow_caps`、`dyn Interface`/`sink fn` 逆变 `using(...)`、`raw(...)`、Ring 0/Bridge/Ring 3-B 混淆代理人与 TOCTOU）。
  - [personas/15_formal_spec_code_alignment_auditor.md](personas/15_formal_spec_code_alignment_auditor.md)：形式化与规范-代码三端对齐审计官（Lean 4 空洞前提与 pure-kernel 审计、`fermix-formal` ↔ 规范文档 ↔ 编译器/包工具三端漂移）。
  - [personas/16_embedded_kernel_host_integrator.md](personas/16_embedded_kernel_host_integrator.md)：嵌入式、内核与宿主 FFI 集成官（`--profile=library` 零 `stdio`/ctor/TLS、`--trap=hook` IRQ/多线程重入、freestanding C89–C23 头文件、Android NDK/musl/MSVC、`import-h` 脏头文件降级）。
- **组织控制面与扩展专项角色（v4.1）**：`21` 组织控制面与多仓协调官（Org Control-Plane & Multi-Repo Coordinator，负责跨 5 仓可复用工作流、pin 漂移、权限边界与 Org Joint Council 统筹）；Web 与工程专项预留角色（`09`–`11`、`17`–`20`，非对应表面默认轮休）。

### Diátaxis 文档四象限映射

- **入口门面（Landing）**：`README.md`、`README.zh-CN.md`、`profile/README*.md` — 30 秒看懂定位、选型边界与 3 行命令上手，禁止首屏堆砌内部工程代号（如 `Wave XX`、`Track A`）或未解释缩写墙。
- **新手教程（Tutorials）**：`docs/getting-started/` — 面向初学者，5 分钟从零跑通首个程序。
- **实战指南（How-to Guides）**：`docs/guides/` — 面向工程集成者，提供 Cargo `build.rs`、C23/C89 静态库、弹性 ABI 热升级与 freestanding 裸机接入配方。
- **权威参考（Reference）**：`SPEC.md`、`docs/abi.md`、`docs/CORE_IR.md`、`FMXLIB_AND_MANIFEST_RFC.md` — 允许高精度术语与规范定义，需保持与代码实测及形式化证明同步。
- **内部治理与工程基建（Internal ADRs & CI/Tests）**：`GOVERNANCE.md`、`governance/doc-tavern/`、`docs/DECISIONS*.md`、`AGENTS.md`、`.trae/hooks.json`、`.github/workflows/`、`scripts/`、`tests/` — 服务贡献者与审计者，由元治理刺头与 CI/CD 熵减治理官重点看护。

---

## English Overview

**Doc Tavern (v4.1)** is the organization-wide Single Source of Truth (SSOT) for prompt-engineered documentation, systems/ABI/crypto/capability/formal, and repository-governance reviews across all 5 `fermix-lang` repositories (`fermix-lang/.github`, `fermix-lang/fermix`, `fermix-lang/fermix-formal`, `fermix-lang/fermix-wheels`, and `fermix-lang/fermix-os`). It complements deterministic engineering CI without polluting it:

- **Deterministic CI** guarantees code correctness, ABI contracts, and runnable examples.
- **Doc Tavern v4.1 (22 Roles: 3 Mandatory Anchors + 19 Selectable Critics, including `21` Org Control-Plane & Multi-Repo Coordinator)** guarantees newcomer clarity, systems-veteran credibility, Diátaxis structural purity, `Issue ↔ Discussion ↔ Docs` alignment, **CI/CD lean & test-suite entropy reduction**, and deep systems verification across **binary ABI (`12`), PQ/GM cryptographic envelopes (`13`), L1–L5 capability boundaries (`14`), Lean 4 formal-to-code alignment (`15`), and freestanding/kernel/host FFI embedding (`16`)**. Web roles `09`–`11` remain part of the 17-role v4 pool for deployed web surfaces and stay benched on core systems repositories.
- **Three Dispatch Modes, Co-Activation & Pre-flight Probes**:
  - **Dynamic Routing Mode (Default)** uses Persona `00_dispatch_router` to pair the org-wide anchors (`00_dispatch_router` + mandatory `07_fact_checker` + mandatory `01_tavern_keeper`) with whichever base critics (`02`–`06`, `08`), systems critics (`12`–`16`), and repo-specific critics from [DOMAIN_PLUGINS.md](DOMAIN_PLUGINS.md) concrete risk warrants—enforcing mandatory co-activation pairs (`12`+`16`, `13`+`14`, `14`+`15`) and **"No Data, No Mic"** pre-flight probes, with no hardcoded headcount floor or cap.
  - **Org Joint Council Mode (v4.1)** coordinates cross-repo control-plane audits, reusable workflow hardening, and multi-repo pin/refresh governance via Persona `21` (Org Control-Plane & Multi-Repo Coordinator).
  - **Full-House Mode (Owner-Triggered Only)** defaults to **System Full-House Mode** on `fermix-lang` repos (all 11 systems-relevant critics `02`–`06`, `08`, `12`–`16` + repo Domain Plugins, benching web roles `09`–`11` unless a deployed web site is explicitly audited).
- **Dual-Layer Split (Architecture vs. Execution)**:
  - **Roundtable / Human (`human:architecture`)**: Decides language semantics, ABI contracts, cross-repo boundaries, governance redlines, and roadmap trade-offs.
  - **Trae Cloud Agents (4 lanes: `lane:agent-1`..`lane:agent-4`)**: Execute spec-locked `agent:ready` tasks; the single source for lane selection priority, claim locks, and blocked handoff lives in [`AGENTS.md` Section 3](../../AGENTS.md#3-dual-layer-split--4-lane-trae-cloud-claiming-protocol).

Debates for all 5 repositories (with `.github` and `fermix-formal` sharing the host channel) are archived in the **Announcement-format** `Doc Tavern (文档酒馆)` category under [`fermix-lang/fermix` Discussions](https://github.com/fermix-lang/fermix/discussions). Threads are **locked immediately after creation**, making the full adversarial chain-of-thought publicly read-only while restricting posting strictly to maintainers and authorized assistant accounts.
