# Security Policy

<h3>English | <a href="#简体中文">简体中文</a></h3>

Fermix is a systems programming language whose core promise is safe-subset zero-UB defaults, memory safety, and zero-data-race concurrency across C23 and safe Rust boundaries. Security and soundness vulnerabilities are taken seriously and handled privately.

## Reporting a Vulnerability

- **Preferred:** use GitHub Private Vulnerability Reporting on the affected repository (for example, [`fermix-lang/fermix`](https://github.com/fermix-lang/fermix/security)) under the **Security** tab.
- **Alternative:** email [sumingkai1@outlook.com](mailto:sumingkai1@outlook.com) with a subject starting with `[SECURITY]`.
- **Do not** open public issues, discussions, or pull requests that disclose an unpatched vulnerability.

Please include the affected repository and commit SHA, a minimal `.fmx` or host-code reproduction, and a brief impact assessment.

## In Scope

- Soundness bugs in the MVS borrow/aliasing checker, `Drop` schedule, `Send` / `Spawn` concurrency checks, `raw(Mem|Asm|FFI)` capability enforcement, or interval/bounds proofs that enable memory corruption or data races in safe Fermix code.
- Codegen or resilient `"FMX1"` ABI bugs causing out-of-bounds access, use-after-free, or ABI mismatch across C23 / Rust FFI boundaries.
- Unsafe-boundary regressions in `bindgen-rust` output: generated Rust bindings wrap `extern "C"` calls in explicit `unsafe` blocks, and missing or incorrect `unsafe` boundaries are in scope.
- Supply-chain, seed integrity (`bootstrap/seed/fermix1.c`), installer (`install.sh`), or GitHub Actions CI/CD vulnerabilities across any `fermix-lang` repository.

## Out of Scope

- Intentional memory unsafety inside explicit `raw(Mem)` / `raw(Asm)` / `raw(FFI)` blocks where caller invariants are violated.
- Denial of service via pathological compile-time inputs without arbitrary code execution or memory corruption.

## Response & Supported Versions

Security reports are handled by a single maintainer on a best-effort basis with **no SLA or guaranteed response window**. We aim to acknowledge reports as capacity allows and coordinate a disclosure timeline once a fix is verified. Security fixes target the current `main` branch and latest Stage-1 self-hosting seed.

---

<h2 id="简体中文">安全策略</h2>

Fermix 是一门系统编程语言，其核心承诺是默认安全子集零 UB、内存安全以及跨 C23 与安全 Rust 边界的零数据竞争并发。健全性与安全漏洞会被认真处理并私下沟通。

## 报告漏洞

- **首选**：在受影响仓库的 **Security** 标签页使用 GitHub 私下漏洞报告（例如 [`fermix-lang/fermix`](https://github.com/fermix-lang/fermix/security)）。
- **备选**：发送邮件至 [sumingkai1@outlook.com](mailto:sumingkai1@outlook.com)，标题以 `[SECURITY]` 开头。
- **请勿**通过公开 Issue、Discussion 或 PR 披露尚未修复的漏洞。

报告请包含受影响的仓库与提交 SHA、最小 `.fmx` 或宿主代码复现，以及简要影响评估。

## 覆盖范围

- MVS 借用/别名检查器、`Drop` 调度、`Send` / `Spawn` 并发检查、`raw(Mem|Asm|FFI)` 能力隔离或区间/边界证明中的健全性缺陷，且可导致安全 Fermix 代码出现内存破坏或数据竞争。
- 代码生成或弹性 `"FMX1"` ABI 缺陷，导致越界访问、释放后使用或跨 C23 / Rust FFI 边界 ABI 不匹配。
- `bindgen-rust` 生成物的 `unsafe` 边界回归：生成的 Rust 绑定必须以显式 `unsafe` 块封装 `extern "C"` 调用，缺失或错误的 `unsafe` 边界属于受理范围。
- 任意 `fermix-lang` 仓库中的供应链、种子完整性（`bootstrap/seed/fermix1.c`）、安装脚本（`install.sh`）或 GitHub Actions CI/CD 漏洞。

## 不在受理范围

- 显式 `raw(Mem)` / `raw(Asm)` / `raw(FFI)` 块内因调用方违反约束而导致的故意内存不安全。
- 不含任意代码执行或内存破坏的病态编译期输入拒绝服务。

## 响应与支持版本

安全报告由单一维护者以 **best-effort 方式**处理，**不提供 SLA 或固定响应时限**。我们会在余力允许时尽快确认报告，并在修复验证后协调披露时间线。安全修复以当前 `main` 分支与最新 Stage-1 自举种子为准。
