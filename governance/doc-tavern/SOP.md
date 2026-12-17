# Doc Tavern Adversarial Review SOP (v4.1 — Org-Wide SSOT)

## 简体中文

本 SOP 托管于 `fermix-lang/.github/governance/doc-tavern/SOP.md`，作为全部 5 个 `fermix-lang` 组织仓库（`.github`、`fermix`、`fermix-formal`、`fermix-wheels`、`fermix-os`）的统一评审与协作协议单一真源（SSOT）。各业务仓库仅保留指向本目录的引用，不再分叉维护副本。

### 一、GitHub Discussions 公开思维链通道规范

1. 统一在 [`fermix-lang/fermix` Discussions](https://github.com/fermix-lang/fermix/discussions) 使用专用 **Announcement** 格式分类（`Doc Tavern (文档酒馆)`，仅维护者可新建主题）；`fermix-lang/.github` 与 `fermix-lang/fermix-formal` 不单独开设 Discussion，统一借道该频道归档。
2. 开题发布主楼后，**立即锁定（Lock）该 Discussion**。锁定后外部访客完全公开只读，仅具备 `Write` / `Maintain` / `Admin` 权限的维护者与 AI 助理账号可继续追加辩论楼层。
3. 每次聚焦 1 个明确审计目标（1 份/组中英文配对文档，或 1 项专项治理/ABI/密码/能力/形式化/CI 审计主题），正文保持干净克制，仅在页尾附一条指向对应酒馆 Discussion 的审计溯源链接。

### 二、三模式调度、22 角色总池与领域插件协议（v4.1）

- **22 角色总池（v4.1）**：3 位必选底座锚点（`00_dispatch_router`、`01_tavern_keeper`、`07_fact_checker`）+ 19 位可选刺头（6 位通用底座刺头 `02`–`06`/`08`、3 位 Web/站点预留刺头 `09`–`11`、5 位系统/ABI/密码/能力/形式化/嵌入式专项刺头 `12`–`16`、4 位扩展工程/Web/产物管线刺头 `17`–`20`，以及 **`21` 组织控制面与多仓协调官（Org Control-Plane & Multi-Repo Coordinator）**）。
- **组织联席议会模式（Org Joint Council Mode，v4.1 新增）**：当审计跨越多个 `fermix-lang` 仓库（如 `.github` 可复用工作流、跨仓 SHA 同步、权限最小化与 Domino 刷新链）时，激活 `21` 组织控制面与多仓协调官进行跨仓契约核对与联席裁决。
- **动态路由模式（Dynamic Routing，默认）**：
  - 由 **`00_dispatch_router`（前置路由专家）** 在主楼（Floor 0）先扫描目标仓库、改动文件面与真实风险，按 [personas/00_dispatch_router.md](personas/00_dispatch_router.md) 中的**表面路由矩阵**输出《派单清单》（明确写清激活角色、轮休角色、共激活配对与前置探针结果）。
  - 采用 **双层圆桌架构**（详见 [DOMAIN_PLUGINS.md](DOMAIN_PLUGINS.md)）：以 **组织级必选底座（`00_dispatch_router` + 必选 `07_fact_checker` + 必选 `01_tavern_keeper`）** 为核心，按改动风险动态激活通用刺头（`02`–`06`、`08`）、系统专项刺头（`12`–`16`）与目标仓库 Domain Plugin——**不写死人数下限或上限**（单一窄改动可只派 1 位刺头，复杂跨面改动也可按需多派；唯一约束是每位激活角色必须对应一项具体风险，绝不凑数）。`07_fact_checker` 与 `01_tavern_keeper` 永远必选，不可轮休。
  - **强制共激活配对**：ABI/FFI 改动必配 **`12` + `16`**；签名/包信封改动必配 **`13` + `14`**；能力格/形式化证明改动必配 **`14` + `15`**（Web 表面适用 `09`+`10`、`10`+`11`）。
  - **无数据不上麦（No Data, No Mic）**：`08` 与 `12`–`16`（以及 Web 角色 `09`–`11`）必须在 Floor 0 完成对应的前置探针并附带实测输出后方可发言：
    - `12`：ABI golden 快照、LP64/ILP32 静态尺寸/偏移断言、`abi_diff.py` 输出或热升级 sanitizer 日志。
    - `13`：密码注册表/信封测试、线格式字节偏移表及 NIST/GB 测试向量或负向降级/剥离测试日志。
    - `14`：能力格定义、负向提权编译/运行时测试及 `allow_caps` / `raw(...)` 边界扫描日志。
    - `15`：`lake build` / `leanchecker` / `check_axioms.py` 日志及规范-源码常量/不变量逐项对比。
    - `16`：freestanding C89/C99/C23 编译日志（`-ffreestanding -nostdlib` + `nm` 零 `stdio`/ctor/TLS 检查）及 `import-h` 脏头文件回归测试输出。
- **全量模式（Full-House，仅维护者显式触发）**：
  - 仅在 **重大版本发布前** 或 **跨仓架构变更** 时，由仓库维护者明确下令开启。
  - **System Full-House Mode（`fermix-lang` 系统仓默认全量）**：跳过路由裁切，强制并行激活全部 11 位系统相关盲审角色（`02`–`06`、`08`、`12`–`16`）及对应仓库领域插件，轮休 Web 角色 `09`–`11`；仅当维护者显式将部署站点/Web 前端纳入本次全量审计时，才同步开启 `09`–`11`（全 14 位刺头）。

### 三、双层协作与 Trae 云端 4 泳道领单协议

- **决策层（Roundtable / Human · `human:architecture`）**：
  - 所有涉及语言语义、ABI、密码/能力红线、跨仓契约、安全红线或控制面门禁的裁决必须经维护者与酒馆圆桌拍板，对应 Issue 标注 `human:architecture`。
  - 圆桌终审拆解出的可执行子任务必须附带确定性验收命令与文件边界，方能标注 `agent:ready`。
  - **长周期端到端派单倾向（Long-Horizon Batching）**：Trae 云端执行层（实测如 DeepSeek 等模型在纯文档、JSON Schema 与离线测试任务中吞吐极快，单次约 8 分钟即可交付 3,600+ 行改动）**最适合承担长周期、端到端闭环的大颗粒度任务**。派单时优先将同仓关联的文档、实现、编译回归与测试打包为完整垂直切片（尤其是需要反复「编译 → 跑测 → 抓 Bug → 修复」闭环的轮子库交付、独立工具链或对抗性 Fuzz 套件），充分发挥云端沙箱 30–60 分钟级的全自动推进优势；当需要多泳道按互斥文件白名单并行，或需与 `human:architecture` 受保护改动解耦时，再按边界拆分。
- **执行层（Trae Cloud Agents · 4 条并行泳道）**：
  - 选单优先级、认领锁（`lane:agent-N` + `status:in-progress`）、阻塞交接（`status:blocked`）与受保护文件红线统一以 [`AGENTS.md` 第 3 节](../../AGENTS.md#3-dual-layer-split--4-lane-trae-cloud-claiming-protocol) 为单一真源，本文仅保留指向链接。

### 四、标准楼层结构

- **主楼（Floor 0 · 开题、路由派单与前置探针）**：审计目标、基线 commit SHA、执行模式（`Dynamic Routing` 或 `System Full-House` / `Full-House`）、Diátaxis 象限/审计范围、前置路由专家《派单清单》（激活角色/共激活配对/挂载的 Domain Plugin vs 轮休角色及理由）以及完成的「无数据不上麦」前置探针产物。
- **盲审楼层（严格独立上下文盲审：1 角色 = 1 独立子代理/会话，严禁在同一对话或单个子代理内分身变脸兼任多个刺头；各席位提交盲审前互不可见彼此草稿，按本次激活名单依序上楼）**：
  - 底座通用刺头（`02` 大二小白、`03` C/C++ 老炮、`04` Rust 工程师、`05` HN 红队、`06` 元治理刺头、`08` CI/CD 与测试熵减治理官）
  - 系统专项刺头（`12` ABI/调用约定、`13` 密码/PQ/国密、`14` 能力/特权边界、`15` 形式化与三端对齐、`16` 嵌入式/内核/宿主 FFI）
  - 仓库专属领域插件刺头（见 [DOMAIN_PLUGINS.md](DOMAIN_PLUGINS.md)）
  - **零配额实证原则**：有几条真实缺陷报几条，必须附带具体文件/行号或探针实测证据；禁止为了凑条数硬编问题，若职责范围内确实无实质问题，直接给出 `LGTM` 并列出已核查路径与命令即可。
- **事实核查楼（`07_fact_checker · 证据裁定`）**：逐条对照源码、CI 配置、探针日志、CLI 实测与 Open/Closed Issue，对所有争议打标签：`[已验证事实]` / `[未落地承诺]` / `[文档漂移]` / `[过度宣传]` / `[已实证熵增]` / `[ABI/布局隐患]` / `[密码/协议缺陷]` / `[能力越权绕过]` / `[形式化/代码漂移]` / `[宿主/嵌入式摩擦]`。
- **圆桌裁决楼（`01_tavern_keeper · 圆桌裁决与边界账本`）**：输出硬产出——逐段改写指令、**「当前已证明边界 vs 未来规划承诺」账本**、**Delete / Merge / Fold 熵减清单**（当 `08` 激活且发现真实熵增时），以及需要新开的公开追踪 Issue 清单（按 `human:architecture` 与 `agent:ready` 分类）。
- **终审放行楼（`Final Sign-Off`）**：关联公开追踪 Issue 与修复 PR 链接，确认通过 [RUBRIC.md](RUBRIC.md) 二元放行门禁（事实核查官零否决、所有实证阻塞项已修复或建单追踪、双语事实同步），帖子保持锁定永久归档。

---

## English Protocol (v4.1 — Org-Wide SSOT)

Hosted in `fermix-lang/.github/governance/doc-tavern/SOP.md`, this SOP is the single authoritative governance protocol for all 5 `fermix-lang` repositories (`.github`, `fermix`, `fermix-formal`, `fermix-wheels`, and `fermix-os`).

1. **Public Read-Only Debate Channel**: Open one thread per audit target in the `Doc Tavern (文档酒馆)` Announcement category under [`fermix-lang/fermix` Discussions](https://github.com/fermix-lang/fermix/discussions) (`.github` and `fermix-formal` share this host channel) and **lock it immediately** so external readers have transparent read-only access while maintainers and authorized assistant accounts post structured debate floors.
2. **Three Dispatch Modes, 22-Role Pool (v4.1), Co-Activation & Pre-flight Probes (Floor 0)**:
   - **22-Role Pool (v4.1)**: 3 mandatory anchors (`00`, `01`, `07`) + 19 selectable critics (6 base critics `02`–`06`/`08`, 3 web-surface critics `09`–`11`, 5 systems/ABI/crypto/capability/formal/embedded critics `12`–`16`, 4 extended web/architecture/pipeline critics `17`–`20`, and **`21` Org Control-Plane & Multi-Repo Coordinator**).
   - **Org Joint Council Mode (v4.1)**: Invoked for multi-repo control-plane audits, reusable workflow supply-chain hardening, and cross-repo pin/refresh governance, activating Persona `21` (Org Control-Plane & Multi-Repo Coordinator).
   - **Dynamic Routing Mode (Default)**: `00_dispatch_router` inspects the target repo/diff against the Surface Routing Matrix in [personas/00_dispatch_router.md](personas/00_dispatch_router.md) and publishes a Dispatch Manifest using the two-layer architecture in [DOMAIN_PLUGINS.md](DOMAIN_PLUGINS.md): the org-wide anchors (`00_dispatch_router` + mandatory `07_fact_checker` + mandatory `01_tavern_keeper`) plus whichever base critics (`02`–`06`, `08`), systems critics (`12`–`16`), and Repo Domain Plugins concrete risk warrants—**no hardcoded headcount floor or cap** (every activated critic must hunt a concrete risk). `07_fact_checker` and `01_tavern_keeper` are always mandatory.
   - **Mandatory Co-Activation Pairs**: Pair **`12` + `16`** on ABI/FFI changes, **`13` + `14`** on signing/package changes, and **`14` + `15`** on capability/formal changes (`09`+`10` and `10`+`11` apply on web surfaces).
   - **"No Data, No Mic" Pre-flight Probes**: Critics `08` and `12`–`16` (and web roles `09`–`11`) cannot speak without completed Floor-0 probe artifacts:
     - `12`: Golden ABI snapshots, LP64/ILP32 static-assert/size checks, `abi_diff.py` output, or hot-upgrade sanitizer logs.
     - `13`: Crypto registry/envelope tests, wire-format byte offsets, and NIST/GB test-vector or negative-downgrade checks.
     - `14`: Capability lattice definitions, negative privilege-escalation compiler/runtime tests, and `allow_caps` / `raw(...)` boundary scans.
     - `15`: `lake build` / `leanchecker` / `check_axioms.py` logs plus side-by-side spec-vs-source constant/invariant diffs.
     - `16`: Freestanding C89/C99/C23 compile logs (`-ffreestanding -nostdlib` / `nm` symbol check for zero `stdio`/ctor/TLS) and `import-h` fixture tests.
   - **Full-House Mode (Owner-Triggered Only)**: Activated solely on explicit owner command for **major releases** or **cross-repo architecture shifts**. On `fermix-lang` repos, **System Full-House Mode** runs all 11 systems-relevant critics (`02`–`06`, `08`, `12`–`16`) plus relevant repo plugins concurrently while benching web roles `09`–`11` (all 14 critics run only when a deployed web surface is explicitly in scope).
3. **Dual-Layer Split & 4-Lane Trae Cloud Execution**:
   - **Roundtable / Human (`human:architecture`)**: Owns architecture, language/ABI/crypto/capability contracts, cross-repo boundaries, and governance policy decisions.
   - **Long-Horizon End-to-End Batching**: Empirical runs show Trae Cloud agents (e.g., DeepSeek) complete pure doc, JSON Schema, and offline test batches (~3,600 lines) in ~8 minutes, making them **best suited for long-horizon, self-contained, end-to-end tasks**. Prefer bundling cohesive vertical slices—especially tasks requiring iterative "compile → test → catch bugs → fix" loops such as full `fermix-wheels` libraries with C23/ASan/UBSan cross-checks, standalone CLI/toolchain suites, or adversarial fuzzing harnesses—into comprehensive `agent:ready` work packages that utilize a 30–60 minute autonomous sandbox cycle. Split into separate issues when isolating disjoint file allowlists across concurrent lanes or separating protected `human:architecture` changes.
   - **Trae Cloud Agents (4 lanes: `lane:agent-1`..`lane:agent-4`)**: Execution-layer single source is [`AGENTS.md` Section 3](../../AGENTS.md#3-dual-layer-split--4-lane-trae-cloud-claiming-protocol).
4. **Four-Phase Review Flow**:
   - **Phase 1 — Blind Critique (Strict 1-Persona-Per-Context Isolation)**: Every activated critic MUST run in its own isolated context / dedicated subagent (1 persona = 1 subagent, launched in parallel). Never bundle multiple critics into a single subagent or let one model switch hats across personas in the same conversation. Critics review blindly (zero visibility into other critics' drafts) and report every real, path/line- or probe-anchored defect found—with **no defect-count quota** (returning `LGTM` with checked paths/commands is valid when clean).
   - **Phase 2 — Evidence Tagging**: `07_fact_checker` verifies every contested claim against live repo files, probe artifacts, CI configs, CLI output, and Issue state (`[Verified Fact]`, `[Unshipped Promise]`, `[Doc Drift]`, `[Overclaim]`, `[CI/Test/Code Bloat]`, `[ABI/Layout Hazard]`, `[Crypto/Protocol Flaw]`, `[Capability Bypass]`, `[Formal/Code Drift]`, `[Host/Embedded Friction]`).
   - **Phase 3 — Roundtable Verdict & Ledgers**: `01_tavern_keeper` issues rewrite directives, the Proven Boundary vs. Planned Roadmap ledger, a Delete / Merge / Fold ledger (whenever Persona `08` is active and finds real bloat), and follow-up tracking Issues classified into `human:architecture` vs. `agent:ready`.
   - **Phase 4 — Grounded Execution & Binary Release Gate**: Link the tracking Issue and fix PR, satisfy the binary Pass/Fail release gate in `RUBRIC.md` (zero Fact-Checker vetoes, all verified blockers fixed or tracked, bilingual factual parity), and leave the thread locked as a permanent audit record.
