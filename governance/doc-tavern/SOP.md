# Doc Tavern Adversarial Review SOP (v2 — Org-Wide SSOT)

## 简体中文

本 SOP 托管于 `fermix-lang/.github/governance/doc-tavern/SOP.md`，作为全部 5 个 `fermix-lang` 组织仓库（`.github`、`fermix`、`fermix-formal`、`fermix-wheels`、`fermix-os`）的统一评审与协作协议单一真源（SSOT）。各业务仓库仅保留指向本目录的引用，不再分叉维护副本。

### 一、GitHub Discussions 公开思维链通道规范

1. 统一在 [`fermix-lang/fermix` Discussions](https://github.com/fermix-lang/fermix/discussions) 使用专用 **Announcement** 格式分类（`Doc Tavern (文档酒馆)`，仅维护者可新建主题）；`fermix-lang/.github` 与 `fermix-lang/fermix-formal` 不单独开设 Discussion，统一借道该频道归档。
2. 开题发布主楼后，**立即锁定（Lock）该 Discussion**。锁定后外部访客完全公开只读，仅具备 `Write` / `Maintain` / `Admin` 权限的维护者与 AI 助理账号可继续追加辩论楼层。
3. 每次聚焦 1 个明确审计目标（1 份/组中英文配对文档，或 1 项专项治理主题如 CI/CD 与测试熵减），正文保持干净克制，仅在页尾附一条指向对应酒馆 Discussion 的审计溯源链接。

### 二、双模式调度与领域插件协议

- **动态路由模式（Dynamic Routing，默认）**：
  - 由 **`00_dispatch_router`（前置路由专家）** 在主楼（Floor 0）先扫描目标仓库、改动文件与真实风险，输出《派单清单》（明确写清激活角色、轮休角色与理由）。
  - 采用 **双层圆桌架构**（详见 [DOMAIN_PLUGINS.md](DOMAIN_PLUGINS.md)）：以 **组织级必选底座（`00_dispatch_router` + 必选 `07_fact_checker` + 必选 `01_tavern_keeper`）** 为核心，由路由专家按改动风险动态激活所需的通用刺头与目标仓库 Domain Plugin——**不写死人数下限或上限**（单一窄改动可只派 1 位刺头，复杂跨面改动也可按需多派；唯一约束是每位激活角色必须对应一项具体风险，绝不凑数）。`07_fact_checker` 与 `01_tavern_keeper` 永远必选，不可轮休。
- **全量模式（Full-House，仅维护者显式触发）**：
  - 仅在 **重大版本发布前** 或 **跨仓架构变更** 时，由仓库维护者明确下令开启。
  - 跳过路由裁切，强制并行激活全部通用盲审角色（`02`–`06` + `08`）及对应仓库领域插件。

### 三、双层协作与 Trae 云端 4 泳道领单协议

- **决策层（Roundtable / Human · `human:architecture`）**：
  - 所有涉及语言语义、ABI、跨仓契约、安全红线或控制面门禁的裁决必须经维护者与酒馆圆桌拍板，对应 Issue 标注 `human:architecture`。
  - 圆桌终审拆解出的可执行子任务必须附带确定性验收命令与文件边界，方能标注 `agent:ready`。
  - **长周期端到端派单倾向（Long-Horizon Batching）**：Trae 云端执行层（实测如 DeepSeek 等模型在纯文档、JSON Schema 与离线测试任务中吞吐极快，单次约 8 分钟即可交付 3,600+ 行改动）**最适合承担长周期、端到端闭环的大颗粒度任务**。派单时优先将同仓关联的文档、实现、编译回归与测试打包为完整垂直切片（尤其是需要反复「编译 → 跑测 → 抓 Bug → 修复」闭环的轮子库交付、独立工具链或对抗性 Fuzz 套件），充分发挥云端沙箱 30–60 分钟级的全自动推进优势；当需要多泳道按互斥文件白名单并行，或需与 `human:architecture` 受保护改动解耦时，再按边界拆分。
- **执行层（Trae Cloud Agents · 4 条并行泳道）**：
  - 选单优先级、认领锁（`lane:agent-N` + `status:in-progress`）、阻塞交接（`status:blocked`）与受保护文件红线统一以 [`AGENTS.md` 第 3 节](../../AGENTS.md#3-dual-layer-split--4-lane-trae-cloud-claiming-protocol) 为单一真源，本文仅保留指向链接。

### 四、标准楼层结构

- **主楼（Floor 0 · 开题与路由派单）**：审计目标、基线 commit SHA、执行模式（`Dynamic Routing` 或 `Full-House`）、Diátaxis 象限/审计范围、前置路由专家《派单清单》（激活角色/挂载的 Domain Plugin vs 轮休角色及理由）。
- **盲审楼层（严格独立上下文盲审：1 角色 = 1 独立子代理/会话，严禁在同一对话或单个子代理内分身变脸兼任多个刺头；各席位提交盲审前互不可见彼此草稿，按本次激活名单依序上楼）**：
  - 底座通用刺头（`02` 大二小白、`03` C/C++ 老炮、`04` Rust 工程师、`05` HN 红队、`06` 元治理刺头、`08` CI/CD 与测试熵减治理官）
  - 仓库专属领域插件刺头（见 [DOMAIN_PLUGINS.md](DOMAIN_PLUGINS.md)）
  - **零配额实证原则**：有几条真实缺陷报几条，必须附带具体文件/行号或命令实测证据；禁止为了凑条数硬编问题，若职责范围内确实无实质问题，直接给出 `LGTM` 并列出已核查路径即可。
- **事实核查楼（`07_fact_checker · 证据裁定`）**：逐条对照源码、CI 配置、CLI 实测与 Open/Closed Issue，对所有争议打标签：`[已验证事实]` / `[未落地承诺]` / `[文档漂移]` / `[过度宣传]` / `[已实证熵增]`。
- **圆桌裁决楼（`01_tavern_keeper · 圆桌裁决与边界账本`）**：输出硬产出——逐段改写指令、**「当前已证明边界 vs 未来规划承诺」账本**、**Delete / Merge / Fold 熵减清单**（当 `08` 激活且发现真实熵增时），以及需要新开的公开追踪 Issue 清单（按 `human:architecture` 与 `agent:ready` 分类）。
- **终审放行楼（`Final Sign-Off`）**：关联公开追踪 Issue 与修复 PR 链接，确认通过 [RUBRIC.md](RUBRIC.md) 二元放行门禁（事实核查官零否决、所有实证阻塞项已修复或建单追踪、双语事实同步），帖子保持锁定永久归档。

---

## English Protocol (v2 — Org-Wide SSOT)

Hosted in `fermix-lang/.github/governance/doc-tavern/SOP.md`, this SOP is the single authoritative governance protocol for all 5 `fermix-lang` repositories (`.github`, `fermix`, `fermix-formal`, `fermix-wheels`, and `fermix-os`).

1. **Public Read-Only Debate Channel**: Open one thread per audit target in the `Doc Tavern (文档酒馆)` Announcement category under [`fermix-lang/fermix` Discussions](https://github.com/fermix-lang/fermix/discussions) (`.github` and `fermix-formal` share this host channel) and **lock it immediately** so external readers have transparent read-only access while maintainers and authorized assistant accounts post structured debate floors.
2. **Dual Dispatch Modes & Domain Plugins (Floor 0)**:
   - **Dynamic Routing Mode (Default)**: `00_dispatch_router` inspects the target repo/diff and publishes a Dispatch Manifest using the two-layer architecture in [DOMAIN_PLUGINS.md](DOMAIN_PLUGINS.md): the org-wide anchors (`00_dispatch_router` + mandatory `07_fact_checker` + mandatory `01_tavern_keeper`) plus whichever base critics and Repo Domain Plugins concrete risk warrants—**no hardcoded headcount floor or cap** (could be 1 critic for a narrow change or more for a cross-cutting change; every activated critic must hunt a concrete risk). `07_fact_checker` and `01_tavern_keeper` are always mandatory.
   - **Full-House Mode (Owner-Triggered Only)**: Activated solely on explicit owner command for **major releases** or **cross-repo architecture shifts**, running all 6 base critics (`02`–`06` + `08`) plus relevant repo plugins concurrently.
3. **Dual-Layer Split & 4-Lane Trae Cloud Execution**:
   - **Roundtable / Human (`human:architecture`)**: Owns architecture, language/ABI contracts, cross-repo boundaries, and governance policy decisions.
   - **Long-Horizon End-to-End Batching**: Empirical runs show Trae Cloud agents (e.g., DeepSeek) complete pure doc, JSON Schema, and offline test batches (~3,600 lines) in ~8 minutes, making them **best suited for long-horizon, self-contained, end-to-end tasks**. Prefer bundling cohesive vertical slices—especially tasks requiring iterative "compile → test → catch bugs → fix" loops such as full `fermix-wheels` libraries with C23/ASan/UBSan cross-checks, standalone CLI/toolchain suites, or adversarial fuzzing harnesses—into comprehensive `agent:ready` work packages that utilize a 30–60 minute autonomous sandbox cycle. Split into separate issues when isolating disjoint file allowlists across concurrent lanes or separating protected `human:architecture` changes.
   - **Trae Cloud Agents (4 lanes: `lane:agent-1`..`lane:agent-4`)**: Execution-layer single source is [`AGENTS.md` Section 3](../../AGENTS.md#3-dual-layer-split--4-lane-trae-cloud-claiming-protocol).
4. **Four-Phase Review Flow**:
   - **Phase 1 — Blind Critique (Strict 1-Persona-Per-Context Isolation)**: Every activated critic MUST run in its own isolated context / dedicated subagent (1 persona = 1 subagent, launched in parallel). Never bundle multiple critics into a single subagent or let one model switch hats across personas in the same conversation. Critics review blindly (zero visibility into other critics' drafts) and report every real, path/line- or probe-anchored defect found—with **no defect-count quota** (returning `LGTM` with checked paths/commands is valid when clean).
   - **Phase 2 — Evidence Tagging**: `07_fact_checker` verifies every contested claim against live repo files, CI configs, CLI output, and Issue state (`[Verified Fact]`, `[Unshipped Promise]`, `[Doc Drift]`, `[Overclaim]`, `[Verified Bloat]`).
   - **Phase 3 — Roundtable Verdict & Ledgers**: `01_tavern_keeper` issues rewrite directives, the Proven Boundary vs. Planned Roadmap ledger, a Delete / Merge / Fold ledger (whenever Persona `08` is active and finds real bloat), and follow-up tracking Issues classified into `human:architecture` vs. `agent:ready`.
   - **Phase 4 — Grounded Execution & Binary Release Gate**: Link the tracking Issue and fix PR, satisfy the binary Pass/Fail release gate in `RUBRIC.md` (zero Fact-Checker vetoes, all verified blockers fixed or tracked, bilingual factual parity), and leave the thread locked as a permanent audit record.
