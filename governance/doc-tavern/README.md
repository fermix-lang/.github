# Fermix Doc Tavern — Org-Wide Multi-Persona Governance & Review Kit (v2)

## 简体中文

**文档酒馆（Doc Tavern）**是 `fermix-lang` 组织级单一真源（SSOT）提示词工程治理与对抗评审体系，统一覆盖全部 5 个组织仓库：

- [`fermix-lang/.github`](https://github.com/fermix-lang/.github)（组织控制面、可复用工作流与 Doc Tavern SSOT）
- [`fermix-lang/fermix`](https://github.com/fermix-lang/fermix)（Fermix 语言规范、Stage-1 自举编译器、C23 种子与标准库）
- [`fermix-lang/fermix-formal`](https://github.com/fermix-lang/fermix-formal)（Lean 4 形式化元理论与内存安全证明）
- [`fermix-lang/fermix-wheels`](https://github.com/fermix-lang/fermix-wheels)（纯 Fermix 系统基建轮子）
- [`fermix-lang/fermix-os`](https://github.com/fermix-lang/fermix-os)（纯 Fermix 裸机 `x86_64` 操作系统内核）

公开辩论统一归档于 [`fermix-lang/fermix` Discussions](https://github.com/fermix-lang/fermix/discussions) 的 `Doc Tavern (文档酒馆)` Announcement 分类；`fermix-lang/.github` 与 `fermix-lang/fermix-formal` 不单独开设 Discussion，统一借道 `fermix-lang/fermix` 归档。

文档酒馆与确定性工程 CI 门禁实行**双轨分治**：

- **确定性 CI 门禁**：守住代码正确性、ABI 契约、编译与示例可运行性（零 LLM 介入，零随机抖动）。
- **文档酒馆对抗评审**：守住文档的可读性（小白能看懂）、硬核公信力（老炮信服）、文档工程学结构（Diátaxis 四象限）、`Issue ↔ Discussion ↔ Docs` 三端治理联动，以及 **CI/CD 减负与测试用例熵减**（对抗 AI 协作中「只加不减」的熵增病）。

### 双层协作架构（架构决策 vs 云端执行）

`fermix-lang` 在全组织范围内实行严格的**双层分治**：

1. **决策与架构层（Roundtable / Human · `human:architecture`）**：
   - 语言语义、ABI 契约、跨仓边界、治理红线、工作流门禁与路线图取舍由维护者与文档酒馆圆桌共同裁决，对应 Issue/Discussion 标记 `human:architecture`。
   - 任何云端执行 Agent 不得擅自越权修改 `human:architecture` 结论或放松治理红线。
2. **规格锁定执行层（Trae Cloud Agents · 4 并发泳道）**：
   - 架构定稿后拆解为验收标准清晰、范围闭合的任务 Issue，标记 `agent:ready`（优先安排无历史 C23 种子耦合的 `track:no-seed` 任务）。
   - 4 条并行执行泳道（`lane:agent-1` .. `lane:agent-4`）的选单优先级、认领锁与阻塞交接规则统一以 [`AGENTS.md` 第 3 节](../../AGENTS.md#3-dual-layer-split--4-lane-trae-cloud-claiming-protocol) 为单一真源，本文不再复制。

### 双模式与领域插件架构

- **动态路由模式（Dynamic Routing，默认）**：由前置路由专家（`00_dispatch_router`）先评估改动范围与真实风险，在 0 楼输出《派单清单》，采用 **组织级底座（`00_dispatch_router` + 必选 `07_fact_checker` + 必选 `01_tavern_keeper`）+ 按风险动态挂载的通用刺头与仓库专属领域插件**（详见 [DOMAIN_PLUGINS.md](DOMAIN_PLUGINS.md)）。不设死板的人数下限或上限——小改动可只派 1 位对应刺头，复杂跨面改动也可按需多派，唯一准则是每位激活角色必须对应一项具体风险。
- **全量模式（Full-House，仅维护者显式触发）**：仅在重大版本发布前或跨仓架构变更时由仓库维护者显式拉响，跳过筛选，全员盲审刺头并行上场。

### 核心资产清单

- [SOP.md](SOP.md)：双模式调度、双层协作协议、四阶段对抗评审协议与 GitHub Discussions 锁定楼层（公开思维链）模板。
- [DOMAIN_PLUGINS.md](DOMAIN_PLUGINS.md)：双层圆桌架构（组织底座 + 5 仓库专属领域插件刺头与触发规则）。
- [RUBRIC.md](RUBRIC.md)：二元放行门禁（Pass / Fail）、事实核查一票否决红线与评审观察维度。
- [personas/00_dispatch_router.md](personas/00_dispatch_router.md)：前置路由专家（动态派单与双模式开关）。
- [personas/01_tavern_keeper.md](personas/01_tavern_keeper.md)：酒馆老板（首席文档架构师 & 主持人）。
- [personas/02_novice_reader.md](personas/02_novice_reader.md)：大二小白（人话压力测试员）。
- [personas/03_systems_veteran.md](personas/03_systems_veteran.md)：15 年 C/C++ 与内核老炮（硬核怀疑论者）。
- [personas/04_rust_integrator.md](personas/04_rust_integrator.md)：现代 Rust / Cargo 工程师（生态集成挑刺员）。
- [personas/05_hn_red_team.md](personas/05_hn_red_team.md)：毒舌 Hacker News 评论员（对抗性红队）。
- [personas/06_meta_governance_critic.md](personas/06_meta_governance_critic.md)：元治理刺头（Issue / Discussion / Docs 联动审计员）。
- [personas/07_fact_checker.md](personas/07_fact_checker.md)：事实核查官（零幻觉证据防线，全模式必选）。
- [personas/08_cicd_test_entropy_critic.md](personas/08_cicd_test_entropy_critic.md)：CI/CD 减负与测试熵减治理官（专治「只加不减」，输出删/并/收口清单）。

### Diátaxis 文档四象限映射

- **入口门面（Landing）**：`README.md`、`README.zh-CN.md`、`profile/README*.md` — 30 秒看懂定位、选型边界与 3 行命令上手，禁止首屏堆砌内部工程代号（如 `Wave XX`、`Track A`）或未解释缩写墙。
- **新手教程（Tutorials）**：`docs/getting-started/` — 面向初学者，5 分钟从零跑通首个程序。
- **实战指南（How-to Guides）**：`docs/guides/` — 面向工程集成者，提供 Cargo `build.rs`、C23/C89 静态库、弹性 ABI 热升级与 freestanding 裸机接入配方。
- **权威参考（Reference）**：`SPEC.md`、`docs/abi.md`、`docs/CORE_IR.md` — 允许高精度术语与规范定义，需保持与代码实测同步。
- **内部治理与工程基建（Internal ADRs & CI/Tests）**：`GOVERNANCE.md`、`governance/doc-tavern/`、`docs/DECISIONS*.md`、`AGENTS.md`、`.trae/hooks.json`、`.github/workflows/`、`scripts/`、`tests/` — 服务贡献者与审计者，由元治理刺头与 CI/CD 熵减治理官重点看护。

---

## English Overview

**Doc Tavern (v2)** is the organization-wide Single Source of Truth (SSOT) for prompt-engineered documentation and repository-governance reviews across all 5 `fermix-lang` repositories (`fermix-lang/.github`, `fermix-lang/fermix`, `fermix-lang/fermix-formal`, `fermix-lang/fermix-wheels`, and `fermix-lang/fermix-os`). It complements deterministic engineering CI without polluting it:

- **Deterministic CI** guarantees code correctness, ABI contracts, and runnable examples.
- **Doc Tavern** guarantees newcomer clarity, systems-veteran credibility, Diátaxis structural purity, `Issue ↔ Discussion ↔ Docs` alignment, and **CI/CD lean & test-suite entropy reduction** (countering AI's append-only bloat bias).
- **Dual Modes & Lean Domain Plugins**: **Dynamic Routing Mode (default)** uses Persona `00_dispatch_router` to pair the org-wide anchors (`00_dispatch_router` + mandatory `07_fact_checker` + mandatory `01_tavern_keeper`) with whichever base critics and repo-specific critics from [DOMAIN_PLUGINS.md](DOMAIN_PLUGINS.md) concrete risk warrants—no hardcoded headcount floor or cap, and no filler roles; **Full-House Mode** is explicitly reserved for the repository owner to trigger full org-wide parallel audits for major releases or cross-repo architecture shifts.
- **Dual-Layer Split (Architecture vs. Execution)**:
  - **Roundtable / Human (`human:architecture`)**: Decides language semantics, ABI contracts, cross-repo boundaries, governance redlines, and roadmap trade-offs.
  - **Trae Cloud Agents (4 lanes: `lane:agent-1`..`lane:agent-4`)**: Execute spec-locked `agent:ready` tasks; the single source for lane selection priority, claim locks, and blocked handoff lives in [`AGENTS.md` Section 3](../../AGENTS.md#3-dual-layer-split--4-lane-trae-cloud-claiming-protocol).

Debates for all 5 repositories (with `.github` and `fermix-formal` sharing the host channel) are archived in the **Announcement-format** `Doc Tavern (文档酒馆)` category under [`fermix-lang/fermix` Discussions](https://github.com/fermix-lang/fermix/discussions). Threads are **locked immediately after creation**, making the full adversarial chain-of-thought publicly read-only while restricting posting strictly to maintainers and authorized assistant accounts.
