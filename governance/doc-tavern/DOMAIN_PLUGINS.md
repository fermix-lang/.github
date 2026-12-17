# Doc Tavern Domain Plugins — Two-Layer Roundtable Architecture

## 简体中文

为避免全组织 5 个仓库各自维护一套臃肿的提示词角色库，`fermix-lang` 采用**双层圆桌架构**：

> **组织级 Doc Tavern 必选底座（`00_dispatch_router` + 必选 `07_fact_checker` + 必选 `01_tavern_keeper`） + 按风险动态挂载的仓库专属领域插件（Domain Plugin）与通用刺头**
> 由前置路由专家按目标仓库与改动风险动态决定激活名单——**不设死板人数封顶或下限**，只要每位激活角色都在追查一项具体风险即可，兼顾领域深度与低噪音。

### 一、各仓库领域插件矩阵（5 仓库）

| 仓库 | 可按需挂载的领域插件 | 聚焦审计红线与硬指标 |
| --- | --- | --- |
| `fermix-lang/fermix` | **C23/Rust ABI Boundary Veteran** + **LL(2)/MVS Semantics Gatekeeper** | 语法人体工学与 LL(2) 歧义排查、MVS 语义一致性、弹性 ABI 兼容性、768 KiB 静态二进制体积预算 |
| `fermix-lang/fermix-formal` | **Lean 4 Pure-Kernel Auditor** + **Spec-to-Implementation Alignment Critic** | 零 `sorry` / 零自定义公理（pure-kernel）、杜绝空洞前提（vacuous hypotheses）、形式化定理与编译器实现逐条对齐 |
| `fermix-lang/fermix-wheels` | **RFC/Adversarial Vector Red-Teamer** + **Pure-Fermix Dogfooding Critic** | 零 `raw(FFI)` 绕过（纯 Fermix 狗粮底线）、ASan/UBSan/TSan 零告警、RFC 边界与对抗性测试向量覆盖 |
| `fermix-lang/fermix-os` | **Ring-0 & Hardware Isolation Veteran** | 零 C 语言可信计算基（zero-C TCB）、能力（Capability）/ CR3 页表硬件隔离、真实 QEMU 启动与串口断言验证 |
| `fermix-lang/.github` | **Supply-Chain & GitHub Actions Security Auditor** | 第三方 Action 40/64 位 Commit SHA 锁定、最小权限 `permissions:`、禁止 `pull_request_target`、反篡改控制面与 Hook 门禁治理 |

### 二、触发与升级规则

1. **动态路由模式（默认，按风险决定人数）**：
   - 必选底座：**`00_dispatch_router` + 必选 `07_fact_checker` + 必选 `01_tavern_keeper`**。
   - 路由专家根据改动涉及的仓库与文件面，按需挂载上表中的仓库 Domain Plugin 以及通用底座刺头（`02`–`06`、`08`）；既可以只派 1 位刺头处理单一窄改动，也可以在跨面改动时同时挂载多位相关角色，不设人为封顶。
2. **全量组织圆桌（Full-House Org Roundtable，仅维护者显式触发）**：
   - 仅在 **大版本发布前（Major Release）** 或 **跨仓架构迁移/契约变更（Cross-Repo Architecture Shift）** 时，由维护者显式拉响，启动全量通用刺头与相关仓库领域插件协同评审。

---

## English Specification

To keep prompt governance lean across all 5 `fermix-lang` repositories without duplicating personas per repo, Doc Tavern uses a **two-layer roundtable architecture**:

> **Org-Wide Doc Tavern Anchors (`00_dispatch_router` + mandatory `07_fact_checker` + mandatory `01_tavern_keeper`) + Risk-Driven Repo Domain Plugins & Base Critics**
> Dynamically mounted by the router according to the target repo and actual diff risk—**with no artificial headcount floor or cap**; every activated critic simply needs a concrete risk to hunt.

### 1. Repository Domain Plugin Matrix

| Repository | Available Domain Plugin Critics | Core Audit Focus & Invariants |
| --- | --- | --- |
| `fermix-lang/fermix` | **C23/Rust ABI Boundary Veteran** + **LL(2)/MVS Semantics Gatekeeper** | Syntax ergonomics & LL(2) grammar determinism, MVS semantics, resilient ABI boundaries, 768 KiB binary size budget |
| `fermix-lang/fermix-formal` | **Lean 4 Pure-Kernel Auditor** + **Spec-to-Implementation Alignment Critic** | Zero `sorry` / zero custom axioms, no vacuous hypotheses, strict theorem-to-implementation alignment |
| `fermix-lang/fermix-wheels` | **RFC/Adversarial Vector Red-Teamer** + **Pure-Fermix Dogfooding Critic** | Zero `raw(FFI)` bypasses, sanitizer-clean (ASan/UBSan/TSan) RFC & adversarial test vectors |
| `fermix-lang/fermix-os` | **Ring-0 & Hardware Isolation Veteran** | Zero-C TCB, capability & CR3 page-table isolation, real QEMU boot and serial assertion verification |
| `fermix-lang/.github` | **Supply-Chain & GitHub Actions Security Auditor** | 40/64-char SHA pinning, least-privilege `permissions:`, zero `pull_request_target`, anti-tamper governance & hook guards |

### 2. Trigger & Escalation Rules

1. **Dynamic Routing Mode (Default — Risk-Driven Headcount)**:
   - Always runs the org-wide anchors (**`00_dispatch_router` + mandatory `07_fact_checker` + mandatory `01_tavern_keeper`**).
   - The router mounts whichever Repo Domain Plugin(s) and base critics (`02`–`06`, `08`) match the concrete risks in the target diff—whether 1 critic for a focused change or several for a cross-cutting change, with no artificial headcount cap.
2. **Full-House Org Roundtable (Owner-Triggered Only)**:
   - Reserved exclusively for **major releases** or **cross-repo architecture shifts**, where the maintainer explicitly authorizes full org-wide multi-critic review.
