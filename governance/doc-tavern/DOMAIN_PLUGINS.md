# Doc Tavern Domain Plugins — Two-Layer Roundtable Architecture (v4)

## 简体中文

为避免全组织 5 个仓库各自维护一套臃肿的提示词角色库，`fermix-lang` 采用 **Doc Tavern v4 双层圆桌架构（17 角色总池：3 必选底座 + 14 可选刺头，其中 `12`–`16` 为系统/ABI/密码/能力/形式化核心刺头，`09`–`11` 为 Web 站点预留槽位）**：

> **组织级 Doc Tavern 必选底座（`00_dispatch_router` + 必选 `07_fact_checker` + 必选 `01_tavern_keeper`） + 按风险动态挂载的通用刺头（`02`–`06`、`08`）、系统专项刺头（`12`–`16`）与仓库专属领域插件（Domain Plugin）**
> 由前置路由专家按目标仓库、改动面与真实风险动态决定激活名单——**不设死板人数封顶或下限**，只要每位激活角色都在追查一项具体风险并满足「无数据不上麦（No Data, No Mic）」与共激活配对约束即可。

### 一、各仓库领域插件与 v4 系统刺头映射矩阵（5 仓库）

| 仓库 | 默认优先关联的 v4 系统刺头（`12`–`16`） | 可按需挂载的仓库领域插件 | 聚焦审计红线与硬指标 |
| --- | --- | --- | --- |
| `fermix-lang/fermix` | `12`（ABI/调用约定）+ `16`（嵌入式/宿主 FFI）、`13`（密码/包信封）+ `14`（能力边界）、`15`（规范-代码对齐） | **C23/Rust ABI Boundary Veteran** + **LL(2)/MVS Semantics Gatekeeper** | 语法人体工学与 LL(2) 歧义排查、MVS 语义一致性、`"FMX1"`/`FMXPKG1` 与弹性 ABI 热升级、`--profile=library` 零 `stdio`/ctor/TLS、768 KiB 静态二进制体积预算 |
| `fermix-lang/fermix-formal` | `15`（形式化与三端对齐）+ `14`（能力格） | **Lean 4 Pure-Kernel Auditor** + **Spec-to-Implementation Alignment Critic** | 零 `sorry` / 零自定义公理（pure-kernel）、杜绝空洞前提（vacuous hypotheses）、`fermix-formal` ↔ 规范文档 ↔ 编译器/包工具三端逐条对齐 |
| `fermix-lang/fermix-wheels` | `12` + `16`（FFI/跨架构）、`13`（SM2/SM3/PQ 测试向量） | **RFC/Adversarial Vector Red-Teamer** + **Pure-Fermix Dogfooding Critic** | 零 `raw(FFI)` 绕过（纯 Fermix 狗粮底线）、ASan/UBSan/TSan 零告警、RFC / GB / NIST 边界与对抗性测试向量覆盖 |
| `fermix-lang/fermix-os` | `14`（Ring 0/Bridge/Ring 3-B 能力隔离）+ `16`（裸机/IRQ 重入）+ `12`（ABI/trap unwinding） | **Ring-0 & Hardware Isolation Veteran** | 零 C 语言可信计算基（zero-C TCB）、L1–L5 能力与 CR3 页表硬件隔离、Ring 3-B 降级封顶、真实 QEMU 启动与串口断言验证 |
| `fermix-lang/.github` | `08`（CI/测试熵减）+ `06`（元治理） | **Supply-Chain & GitHub Actions Security Auditor** | 第三方 Action 40/64 位 Commit SHA 锁定、最小权限 `permissions:`、禁止 `pull_request_target`、反篡改控制面与 Hook 门禁治理 |

> **关于 Web 角色 `09`–`11`**：Doc Tavern v4 总池包含 3 个面向 Web/浏览器/部署站点的专项刺头（`09` 浏览器 UX 与韧性、`10` 零成本性能与托管基准、`11` Web 安全与供应链）。`fermix-lang` 5 个核心仓库均为系统/编译器/内核/控制面仓库，默认轮休 `09`–`11`；仅在显式审计对外文档站点或 Web 前端表面时才按需激活（并遵守 `09`+`10`、`10`+`11` 配对规则）。

### 二、强制共激活配对与「无数据不上麦」前置探针

1. **强制共激活配对（Co-Activation Pairs）**：
   - **`12` + `16`**（ABI / FFI 改动）：防止理论上合法的内存布局在真实 freestanding / Linux 内核 / Android NDK / musl / MSVC 宿主接入中翻车。
   - **`13` + `14`**（签名 / 包信封改动）：防止密码原语本身正确，却在能力天花板或 Ring 0 / Ring 3-B 降级边界留下旁路。
   - **`14` + `15`**（能力格 / 形式化证明改动）：防止 Lean 4 证明的模型比编译器或运行时实际执行的模型更弱或已漂移。
2. **「无数据不上麦（No Data, No Mic）」探针要求**：
   - `12` 必须附带 ABI golden 快照、LP64/ILP32 `sizeof`/`offsetof` 静态断言、`abi_diff.py` 输出或热升级 sanitizer 日志。
   - `13` 必须附带密码注册表/信封测试、字节偏移表及 NIST/GB 测试向量或负向降级/剥离测试结果。
   - `14` 必须附带能力格定义、负向提权编译/运行时测试及 `allow_caps` / `raw(...)` 边界扫描结果。
   - `15` 必须附带 `lake build` / `leanchecker` / `check_axioms.py` 日志及规范-源码常量/不变量逐项对比。
   - `16` 必须附带 freestanding C89/C99/C23 编译日志（`-ffreestanding -nostdlib` + `nm` 零 `stdio`/ctor/TLS 检查）及 `import-h` 脏头文件回归测试输出。

### 三、触发与升级规则

1. **动态路由模式（默认，按风险决定人数）**：
   - 必选底座：**`00_dispatch_router` + 必选 `07_fact_checker` + 必选 `01_tavern_keeper`**。
   - 路由专家按改动涉及的仓库与文件面，动态挂载通用底座刺头（`02`–`06`、`08`）、系统专项刺头（`12`–`16`）与仓库 Domain Plugin；既可只派 1 位刺头处理窄改动，也可在跨面改动时按共激活规则并行挂载多位角色。
2. **全量组织圆桌（Full-House Org Roundtable，仅维护者显式触发）**：
   - 仅在 **大版本发布前（Major Release）** 或 **跨仓架构迁移/契约变更（Cross-Repo Architecture Shift）** 时，由维护者显式拉响。
   - **System Full-House Mode（`fermix-lang` 默认全量）**：并行激活全部 11 位系统相关刺头（`02`–`06`、`08`、`12`–`16`）及相关仓库领域插件，轮休 Web 专属角色 `09`–`11`（除非本次显式纳入部署站点审计，届时全 14 位刺头全开）。

---

## English Specification (v4)

To keep prompt governance lean across all 5 `fermix-lang` repositories without duplicating personas per repo, **Doc Tavern v4** uses a **two-layer roundtable architecture** drawn from a **17-role pool** (3 mandatory anchors + 14 selectable critics: 6 base critics `02`–`06`/`08`, 3 web-surface critics `09`–`11`, and 5 systems/ABI/crypto/capability/formal/embedded critics `12`–`16`):

> **Org-Wide Doc Tavern Anchors (`00_dispatch_router` + mandatory `07_fact_checker` + mandatory `01_tavern_keeper`) + Risk-Driven Base Critics (`02`–`06`, `08`), Systems Critics (`12`–`16`), and Repo Domain Plugins**
> Dynamically mounted by the router according to the target repo and actual diff risk—**with no artificial headcount floor or cap**; every activated critic simply needs a concrete risk to hunt, completed pre-flight probe data, and intact co-activation pairs.

### 1. Repository Domain Plugin & Systems Critic Matrix

| Repository | Primary v4 Systems Critics (`12`–`16`) | Available Repo Domain Plugin Critics | Core Audit Focus & Invariants |
| --- | --- | --- | --- |
| `fermix-lang/fermix` | `12` + `16` (ABI/FFI/Host), `13` + `14` (Crypto/Pkg/Caps), `15` (Spec-Code) | **C23/Rust ABI Boundary Veteran** + **LL(2)/MVS Semantics Gatekeeper** | Syntax ergonomics & LL(2) determinism, MVS semantics, `"FMX1"`/`FMXPKG1` & resilient ABI hot-upgrade, `--profile=library` zero `stdio`/ctor/TLS, 768 KiB binary size budget |
| `fermix-lang/fermix-formal` | `15` + `14` (Formal/Lattice) | **Lean 4 Pure-Kernel Auditor** + **Spec-to-Implementation Alignment Critic** | Zero `sorry` / zero custom axioms, no vacuous hypotheses, strict three-way alignment across `fermix-formal`, specs, and compiler/pkg code |
| `fermix-lang/fermix-wheels` | `12` + `16` (FFI/Cross-Arch), `13` (SM2/SM3/PQ KATs) | **RFC/Adversarial Vector Red-Teamer** + **Pure-Fermix Dogfooding Critic** | Zero `raw(FFI)` bypasses, sanitizer-clean (ASan/UBSan/TSan) RFC / GB / NIST & adversarial test vectors |
| `fermix-lang/fermix-os` | `14` (Ring 0/Bridge/Ring 3-B) + `16` (Bare-metal/IRQ) + `12` (ABI/trap) | **Ring-0 & Hardware Isolation Veteran** | Zero-C TCB, L1–L5 capability & CR3 page-table isolation, Ring 3-B ceiling enforcement, real QEMU boot and serial assertion verification |
| `fermix-lang/.github` | `08` (CI/Test Entropy) + `06` (Meta-Governance) | **Supply-Chain & GitHub Actions Security Auditor** | 40/64-char SHA pinning, least-privilege `permissions:`, zero `pull_request_target`, anti-tamper governance & hook guards |

> **Web Roles `09`–`11`**: The full 17-role Doc Tavern v4 specification reserves `09` (Browser UX & Resilience), `10` (Zero-Cost Performance & Hosting Benchmark), and `11` (Web/Edge Security & Supply-Chain) for deployed web/browser surfaces. On non-web `fermix-lang` repositories, `09`–`11` remain benched unless a deployed web/docs site is explicitly under audit (where `09`+`10` and `10`+`11` co-activation applies).

### 2. Mandatory Co-Activation Pairs & "No Data, No Mic" Pre-flight Probes

1. **Co-Activation Pairs**:
   - **`12` + `16`** on ABI/FFI changes (prevents theoretically valid layouts from breaking real-world freestanding/kernel/NDK/MSVC host embedding).
   - **`13` + `14`** on signing/package changes (prevents valid crypto primitives from leaving privilege-ceiling or Ring 0 / Ring 3-B downgrade loopholes).
   - **`14` + `15`** on capability/formal changes (prevents formal theorems from proving a weaker or drifted model than the compiler/runtime enforces).
2. **"No Data, No Mic" Pre-flight Probes**:
   - `12`: Golden ABI snapshots, LP64/ILP32 static-assert/size checks, `abi_diff.py` output, or hot-upgrade sanitizer logs.
   - `13`: Crypto registry/envelope tests, wire-format byte offsets, and NIST/GB test-vector or negative-downgrade checks.
   - `14`: Capability lattice definitions, negative privilege-escalation compiler/runtime tests, and `allow_caps` / `raw(...)` boundary scans.
   - `15`: `lake build` / `leanchecker` / `check_axioms.py` logs plus side-by-side spec-vs-source constant/invariant diffs.
   - `16`: Freestanding C89/C99/C23 compile logs (`-ffreestanding -nostdlib` / `nm` symbol check for zero `stdio`/ctor/TLS) and `import-h` fixture tests.

### 3. Trigger & Escalation Rules

1. **Dynamic Routing Mode (Default — Risk-Driven Headcount)**:
   - Always runs the org-wide anchors (**`00_dispatch_router` + mandatory `07_fact_checker` + mandatory `01_tavern_keeper`**).
   - The router mounts whichever base critics (`02`–`06`, `08`), systems critics (`12`–`16`), and Repo Domain Plugin(s) match the concrete risks in the target diff—whether 1 critic for a focused change or several for a cross-cutting change, with no artificial headcount cap.
2. **Full-House Org Roundtable (Owner-Triggered Only)**:
   - Reserved exclusively for **major releases** or **cross-repo architecture shifts**, where the maintainer explicitly authorizes full org-wide multi-critic review.
   - **System Full-House Mode (default for `fermix-lang` repos)** activates all 11 systems-relevant critics (`02`–`06`, `08`, `12`–`16`) plus relevant Repo Domain Plugins while keeping web roles `09`–`11` benched unless a deployed web surface is explicitly in scope.
