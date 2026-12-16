# Doc Tavern Adversarial Review SOP (v2 — Org-Wide SSOT)

## 简体中文

本 SOP 托管于 `fermix-lang/.github/governance/doc-tavern/SOP.md`，作为全部 5 个 `fermix-lang` 组织仓库（`.github`、`fermix`、`fermix-formal`、`fermix-wheels`、`fermix-os`）的统一评审与协作协议单一真源（SSOT）。各业务仓库仅保留指向本目录的引用，不再分叉维护副本。

### 一、GitHub Discussions 公开思维链通道规范

1. 在对应仓库 Discussions 中使用专用 **Announcement** 格式分类（`Doc Tavern (文档酒馆)`，仅维护者可新建主题）。
2. 开题发布主楼后，**立即锁定（Lock）该 Discussion**。锁定后外部访客完全公开只读，仅具备 `Write` / `Maintain` / `Admin` 权限的维护者与 AI 助理账号可继续追加辩论楼层。
3. 每次聚焦 1 个明确审计目标（1 份/组中英文配对文档，或 1 项专项治理主题如 CI/CD 与测试熵减），正文保持干净克制，仅在页尾附一条指向对应酒馆 Discussion 的审计溯源链接。

### 二、双模式调度与领域插件协议

- **动态路由模式（Dynamic Routing，默认）**：
  - 由 **`00_dispatch_router`（前置路由专家）** 在主楼（Floor 0）先扫描目标仓库、改动文件与 Diátaxis 象限，输出《派单清单》（明确写清激活角色、轮休角色与理由）。
  - 采用 **精简双层圆桌架构**（详见 [DOMAIN_PLUGINS.md](DOMAIN_PLUGINS.md)）：对单仓 `human:architecture` 议题自动挂载 **Base（Router + `07_fact_checker`）+ 1–2 位目标仓库 Domain Plugin 刺头**，将单次聚焦评审总声部控制在 **3–4 位**；`07_fact_checker` 与 `01_tavern_keeper` 永远必选，不可轮休。
- **全量模式（Full-House，仅维护者显式触发）**：
  - 仅在 **重大版本发布前** 或 **跨仓架构变更** 时，由仓库维护者明确下令开启。
  - 跳过路由裁切，强制并行激活全部通用盲审角色（`02`–`06` + `08`）及对应仓库领域插件。

### 三、双层协作与 Trae 云端 4 泳道领单协议

- **决策层（Roundtable / Human · `human:architecture`）**：
  - 所有涉及语言语义、ABI、跨仓契约、安全红线或控制面门禁的裁决必须经维护者与酒馆圆桌拍板，对应 Issue 标注 `human:architecture`。
  - 圆桌终审拆解出的可执行子任务必须附带确定性验收命令与文件边界，方能标注 `agent:ready`。
  - **大颗粒度一次性闭环派单原则（Coarse-Grained Batching）**：Trae 云端执行层的核心价值是长时间全自动推进，严禁将同仓同主题的整改拆成十来分钟就能干完的零碎小单。凡属于同一仓库、不触碰受保护边界且无需跨泳道隔离的关联文档、脚本与单测整改，应一次性合并打包为一个**足够大、端到端自洽的 `agent:ready` 工单**，让云端代理在沙箱内大展身手、一次性彻底干完并跑通全部门禁后再统一提 PR；仅当多泳道需要按互斥文件白名单并行开发，或需与 `human:architecture` 受保护改动解耦时，才拆分为多个 Issue。
- **执行层（Trae Cloud Agents · `2 accounts × 2 agents = 4 lanes`）**：
  - 组织在 2 个账号 × 2 个并发 Agent 上运行 4 条并行执行泳道：`lane:agent-1`、`lane:agent-2`、`lane:agent-3`、`lane:agent-4`。
  - **选单优先级**：仅认领带 `agent:ready` 且未挂 `status:in-progress` / `status:blocked` / `human:architecture` 的任务，优先选择 `track:no-seed`（不耦合历史 C23 种子代码的纯自举/文档/轮子/形式化/控制面任务）。
  - **认领与阻塞锁**：
    1. 开始前在同一操作中加贴 `lane:agent-N` + `status:in-progress` 并留言声明分支名，避免多泳道撞车。
    2. 执行中若遇到未定义架构决策、上游依赖缺失或门禁冲突，立即移除 `status:in-progress`、加贴 `status:blocked` 并在 Issue 留言给出复现与阻塞点，交回 `human:architecture` 裁决。
    3. 严禁修改 `.trae/**`、`.github/workflows/**`、`scripts/verify_governance.py` 或 `scripts/trae_hook_guard.py` 绕过本地或 CI 门禁。

### 四、标准楼层结构

- **主楼（Floor 0 · 开题与路由派单）**：审计目标、基线 commit SHA、执行模式（`Dynamic Routing` 或 `Full-House`）、Diátaxis 象限/审计范围、前置路由专家《派单清单》（激活角色/挂载的 Domain Plugin vs 轮休角色及理由）。
- **盲审楼层（严格独立上下文盲审：1 角色 = 1 独立子代理/会话，严禁在同一对话或单个子代理内分身变脸兼任多个刺头；各席位提交盲审前互不可见彼此草稿，按本次激活名单依序上楼）**：
  - 底座通用刺头（`02` 大二小白、`03` C/C++ 老炮、`04` Rust 工程师、`05` HN 红队、`06` 元治理刺头、`08` CI/CD 与测试熵减治理官）
  - 仓库专属领域插件刺头（见 [DOMAIN_PLUGINS.md](DOMAIN_PLUGINS.md)）
- **事实核查楼（`07_fact_checker · 证据裁定`）**：逐条对照源码、CI 配置、CLI 实测与 Open/Closed Issue，对所有争议打标签：`[已验证事实]` / `[未落地承诺]` / `[文档漂移]` / `[过度宣传]` / `[已实证熵增]`。
- **圆桌裁决楼（`01_tavern_keeper · 圆桌裁决与边界账本`）**：输出硬产出——逐段改写指令、**「当前已证明边界 vs 未来规划承诺」账本**、**Delete / Merge / Fold 熵减清单**（当 `08` 激活时），以及需要新开的公开追踪 Issue 清单（按 `human:architecture` 与 `agent:ready` 分类）。
- **终审放行楼（`Final Sign-Off`）**：关联公开追踪 Issue 与修复 PR 链接、量化复审打分（全项 `>= 4` 分）及事实核查官零否决签字确认，帖子保持锁定永久归档。

---

## English Protocol (v2 — Org-Wide SSOT)

Hosted in `fermix-lang/.github/governance/doc-tavern/SOP.md`, this SOP is the single authoritative governance protocol for all 5 `fermix-lang` repositories (`.github`, `fermix`, `fermix-formal`, `fermix-wheels`, and `fermix-os`).

1. **Public Read-Only Debate Channel**: Open one thread per audit target in the `Doc Tavern (文档酒馆)` Announcement category and **lock it immediately** so external readers have transparent read-only access while maintainers and authorized assistant accounts post structured debate floors.
2. **Dual Dispatch Modes & Domain Plugins (Floor 0)**:
   - **Dynamic Routing Mode (Default)**: `00_dispatch_router` inspects the target repo/diff and publishes a Dispatch Manifest using the lean two-layer architecture in [DOMAIN_PLUGINS.md](DOMAIN_PLUGINS.md): single-repo `human:architecture` issues mount **Base (Router + `07_fact_checker`) + 1–2 Repo Domain Plugin critics**, capping each focused session at **3–4 voices total**; `07_fact_checker` and `01_tavern_keeper` are always mandatory.
   - **Full-House Mode (Owner-Triggered Only)**: Activated solely on explicit owner command for **major releases** or **cross-repo architecture shifts**, running all 6 base critics (`02`–`06` + `08`) plus relevant repo plugins concurrently.
3. **Dual-Layer Split & 4-Lane Trae Cloud Execution**:
   - **Roundtable / Human (`human:architecture`)**: Owns architecture, language/ABI contracts, cross-repo boundaries, and governance policy decisions.
   - **Coarse-Grained End-to-End Batching**: Trae Cloud lanes exist for autonomous, long-horizon execution—do **not** fragment cohesive work into 10-minute micro-tickets. Bundle related non-conflicting documentation, script, and test deliverables within the same repository into a single **large, self-contained `agent:ready` work package** so a cloud agent can execute the full vertical slice end-to-end inside its sandbox and deliver one fully verified PR. Split only when isolating disjoint file allowlists across concurrent lanes or separating protected `human:architecture` changes.
   - **Trae Cloud Agents (`2 accounts × 2 agents = 4 lanes`: `lane:agent-1`..`lane:agent-4`)**: Claim only spec-locked `agent:ready` tasks (preferring `track:no-seed`), acquire a claim lock by applying `lane:agent-N` + `status:in-progress` before coding, and swap to `status:blocked` with a concrete blocker note whenever blocked—never weakening `.trae/**`, workflows, or governance scripts.
4. **Four-Phase Review Flow**:
   - **Phase 1 — Blind Critique (Strict 1-Persona-Per-Context Isolation)**: Every activated critic MUST run in its own isolated context / dedicated subagent (1 persona = 1 subagent, launched in parallel). Never bundle multiple critics into a single subagent or let one model switch hats across personas in the same conversation. Critics review blindly (zero visibility into other critics' drafts) with zero generic praise and at least 3 concrete, path/line-anchored defects each.
   - **Phase 2 — Evidence Tagging**: `07_fact_checker` verifies every contested claim against live repo files, CI configs, CLI output, and Issue state (`[Verified Fact]`, `[Unshipped Promise]`, `[Doc Drift]`, `[Overclaim]`, `[Verified Bloat]`).
   - **Phase 3 — Roundtable Verdict & Ledgers**: `01_tavern_keeper` issues rewrite directives, the Proven Boundary vs. Planned Roadmap ledger, a Delete / Merge / Fold ledger (whenever Persona `08` is active), and follow-up tracking Issues classified into `human:architecture` vs. `agent:ready`.
   - **Phase 4 — Grounded Execution & Rubric Gate**: Link the tracking Issue and fix PR, pass `RUBRIC.md` (`>= 4/5` on all applicable dimensions, zero Fact-Checker vetoes), and leave the thread locked as a permanent audit record.
