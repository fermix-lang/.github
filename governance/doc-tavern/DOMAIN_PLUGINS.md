# Doc Tavern Domain Plugins — Lean Two-Layer Roundtable Architecture

## 简体中文

为避免全组织 5 个仓库各自维护一套臃肿的提示词角色库，`fermix-lang` 采用**精简双层圆桌架构**：

> **1 套组织级 Doc Tavern 底座（`00_dispatch_router` + 必选 `07_fact_checker`） + 1–2 位仓库专属领域插件刺头（Domain Plugin）**
> 由前置路由专家按目标仓库自动挂载，**单次聚焦评审发声批评角色严格封顶 3–4 位（含必选事实核查官）**，由 `01_tavern_keeper` 统一裁决收口，兼顾领域深度与低噪音、低成本。

### 一、各仓库领域插件矩阵（5 仓库）

| 仓库 | 自动挂载领域插件（1–2 位） | 聚焦审计红线与硬指标 |
| --- | --- | --- |
| `fermix-lang/fermix` | **C23/Rust ABI Boundary Veteran** + **LL(2)/MVS Semantics Gatekeeper** | 语法人体工学与 LL(2) 歧义排查、MVS 语义一致性、弹性 ABI 兼容性、768 KiB 静态二进制体积预算 |
| `fermix-lang/fermix-formal` | **Lean 4 Pure-Kernel Auditor** + **Spec-to-Implementation Alignment Critic** | 零 `sorry` / 零自定义公理（pure-kernel）、杜绝空洞前提（vacuous hypotheses）、形式化定理与编译器实现逐条对齐 |
| `fermix-lang/fermix-wheels` | **RFC/Adversarial Vector Red-Teamer** + **Pure-Fermix Dogfooding Critic** | 零 `raw(FFI)` 绕过（纯 Fermix 狗粮底线）、ASan/UBSan/TSan 零告警、RFC 边界与对抗性测试向量覆盖 |
| `fermix-lang/fermix-os` | **Ring-0 & Hardware Isolation Veteran** | 零 C 语言可信计算基（zero-C TCB）、能力（Capability）/ CR3 页表硬件隔离、真实 QEMU 启动与串口断言验证 |
| `fermix-lang/.github` | **Supply-Chain & GitHub Actions Security Auditor** | 第三方 Action 40/64 位 Commit SHA 锁定、最小权限 `permissions:`、禁止 `pull_request_target`、反篡改控制面与 Hook 门禁治理 |

### 二、触发与升级规则

1. **单仓 `human:architecture` 议题（默认精简模式，3–4 位发声批评角色封顶）**：
   - 组合：**1 套组织底座（`00_dispatch_router` + 必选 `07_fact_checker`）+ 目标仓库 Domain Plugin（1–2 位）+ `01_tavern_keeper` 裁决收口**。
   - 若涉及入门文档或 CI/测试熵减，路由专家可按需临时替换 1 位通用底座刺头，但单轮盲审发声批评角色（含必选事实核查官）仍不得超过 4 位。
2. **全量组织圆桌（Full-House Org Roundtable，仅维护者显式触发）**：
   - 仅在 **大版本发布前（Major Release）** 或 **跨仓架构迁移/契约变更（Cross-Repo Architecture Shift）** 时，由维护者显式拉响，启动全量通用刺头与相关仓库领域插件协同评审。

---

## English Specification

To keep prompt governance lean across all 5 `fermix-lang` repositories without duplicating personas per repo, Doc Tavern uses a **two-layer roundtable architecture**:

> **1 Org-Wide Doc Tavern Base (`00_dispatch_router` + mandatory `07_fact_checker`) + 1–2 Repo-Specific Domain Plugin Critics**
> Auto-mounted by the router, **capping every focused review session at 3–4 speaking critic voices (including the mandatory Fact-Checker)** and synthesized by `01_tavern_keeper` for high signal-to-noise ratio and bounded cost.

### 1. Repository Domain Plugin Matrix

| Repository | Auto-Mounted Domain Plugin Critics (1–2) | Core Audit Focus & Invariants |
| --- | --- | --- |
| `fermix-lang/fermix` | **C23/Rust ABI Boundary Veteran** + **LL(2)/MVS Semantics Gatekeeper** | Syntax ergonomics & LL(2) grammar determinism, MVS semantics, resilient ABI boundaries, 768 KiB binary size budget |
| `fermix-lang/fermix-formal` | **Lean 4 Pure-Kernel Auditor** + **Spec-to-Implementation Alignment Critic** | Zero `sorry` / zero custom axioms, no vacuous hypotheses, strict theorem-to-implementation alignment |
| `fermix-lang/fermix-wheels` | **RFC/Adversarial Vector Red-Teamer** + **Pure-Fermix Dogfooding Critic** | Zero `raw(FFI)` bypasses, sanitizer-clean (ASan/UBSan/TSan) RFC & adversarial test vectors |
| `fermix-lang/fermix-os` | **Ring-0 & Hardware Isolation Veteran** | Zero-C TCB, capability & CR3 page-table isolation, real QEMU boot and serial assertion verification |
| `fermix-lang/.github` | **Supply-Chain & GitHub Actions Security Auditor** | 40/64-char SHA pinning, least-privilege `permissions:`, zero `pull_request_target`, anti-tamper governance & hook guards |

### 2. Trigger & Escalation Rules

1. **Single-Repo `human:architecture` Issues (Default Lean Session — 3–4 Speaking Critic Voices Total)**:
   - Runs **1 org-wide base (`00_dispatch_router` + mandatory `07_fact_checker`) + Repo Domain Plugin (1–2 critics)**, synthesized by `01_tavern_keeper`, keeping every focused review capped at 3–4 speaking critic voices including the mandatory Fact-Checker.
2. **Full-House Org Roundtable (Owner-Triggered Only)**:
   - Reserved exclusively for **major releases** or **cross-repo architecture shifts**, where the maintainer explicitly authorizes full org-wide multi-critic review.
