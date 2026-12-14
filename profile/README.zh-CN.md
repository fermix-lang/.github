# Fermix（`fermix-lang`）

> **[English](https://github.com/fermix-lang)** | **简体中文**

**面向人类与 AI 协同设计的零 UB 系统编程语言——以真实系统基建轮子反向锤炼编译器。**

**Fermix** 源自费米子（*Fermion*）与泡利不相容原理，精准呼应其核心局部可变值语义（MVS）定律：任何时刻都不允许两个独占 `inout` 引用重叠。语言融合无 `'a` 生命周期标注的 `let` / `inout` / `sink` 值语义、确定性自动 `Drop` + `defer` + `@must_use`、非逃逸 `subscript`/`yield` 借用投影、定义点泛型检查、细粒度 `raw(Mem|Asm|FFI)` / `using(Cap)` 能力隔离、零数据竞争并发模型、双轨 `frozen` / `resilient` `"FMX1"` 稳定 ABI，以及零 Rust 依赖的纯 Fermix Stage-1 自举编译器（目标严格 ISO C23）。

## 工程方法论 · 以造真实基建检验编译器（Wheel-Driven Dogfooding）

我们不满足于玩具级单元测试。**Fermix 的核心演进方法论，是用真实业务级高密度系统轮子喂自己吃狗粮**——用纯 Fermix 编写密码学散列、压缩编解码器、二进制/文本协议状态机、环形数据结构与弹性 ABI 跨语言网关，并经由 **ISO C23（ASan + UBSan + TSan 三合一消毒器）** 与 **`#![forbid(unsafe_code)]` 零 `unsafe` Rust** 双宿主端到端压测。

造轮子过程中暴露出的任何前端语法、区间证明、代码生成或 FFI 缺陷，**严禁静默绕过或降级语义掩盖**，必须提炼最小复现并直接反向修复编译器。

```mermaid
flowchart LR
  C["fermix-lang/fermix<br/>Stage-1 自举编译器 · 语言规范 · 稳定 ABI"]
  T["TOOLCHAIN.toml 版本化契约<br/>40/64 位 Commit SHA · 零 Rust ISO C23 种子"]
  W["fermix-lang/fermix-wheels<br/>用户态系统软件与基础库 (ASan / UBSan / TSan)"]
  O["fermix-lang/fermix-os<br/>裸机 x86_64 操作系统内核 (QEMU)"]
  F["fermix-lang/fermix-formal<br/>Lean 4 形式化内存安全与 MVS 证明"]
  C --> T --> W
  T --> O
  F -- "机械化健全性证明" --> C
  W -- "暴露编译器缺口与复现" --> C
  O -- "反向驱动裸机能力演进" --> C
```

## 核心仓库与架构

借鉴 GNU 将编译器、形式化证明、用户态软件与操作系统内核严格解耦的架构哲学，我们按职责拆分为四个独立核心业务仓库（`fermix` / `fermix-formal` / `fermix-wheels` / `fermix-os`），通过版本化的 `TOOLCHAIN.toml` 契约解耦集成、零跨仓胶水脚本，并由 `.github` 控制面统一承载组织治理与信号聚合：

| 仓库 | 定位与核心职责 | 适合哪类协作者 |
| --- | --- | --- |
| **[fermix-lang/fermix](https://github.com/fermix-lang/fermix)** | **编译器与语言规范** — 语言规范（`SPEC.md`）、已冻结的 Rust Stage-0 参考实现、纯 Fermix Stage-1 自举编译器与可审计 C23 种子、零 `raw(FFI)` RAII 标准库、`"FMX1"` 弹性 ABI 及 VS Code 语法扩展 | 编译器/语言设计者、ABI 与 FFI 工程师 |
| **[fermix-lang/fermix-formal](https://github.com/fermix-lang/fermix-formal)** | **形式化证明** — Fermix 的 Lean 4 形式化元理论与内存安全证明（MVS、`sink` 所有权、BitVec64 区间域、能力与 `subscript`/`yield`） | 形式化方法与编程语言理论研究者 |
| **[fermix-lang/fermix-wheels](https://github.com/fermix-lang/fermix-wheels)** | **用户态系统轮子** — 类 GNU 用户态软件与系统基础库（校验和、密码学、压缩编解码、网络协议状态机、跨语言网关），按 `TOOLCHAIN.toml` 零 Rust 引导 `fermix1` 并经 C23 ASan/UBSan/TSan 端到端压测 | 系统工程师、协议/密码学开发者、狗粮压测共建者 |
| **[fermix-lang/fermix-os](https://github.com/fermix-lang/fermix-os)** | **操作系统内核** — 独立裸机 `x86_64` 操作系统内核仓库，使用纯 Fermix 从零手搓内核逻辑并在 QEMU 自动化引导回归测试 | 操作系统/内核开发者、裸机与底层系统工程师 |
| **[fermix-lang/.github](https://github.com/fermix-lang/.github)** | **组织控制面** — 中英文组织主页门面、组织级默认社区健康与治理规范、可复用 `org-sync` 跨仓派发工作流及 Discussions / Issues 实时动态自动同步 | 维护者、社区治理与文档协作者 |

## 路线图

完整分阶段路线图与公开待办见 **[fermix-lang/fermix#33 — 项目路线图与公开待办](https://github.com/fermix-lang/fermix/discussions/33)**

- **Now（已落地）**：零 Rust 自举 Stage-1 编译器与逐字节 ISO C23 引导种子、多轨编译与标准输出（`--profile=hosted|freestanding|verify|audit`、`--c-std=c23|c99|c89`、`emit-lean` `fmx-lean-v1`）、零拷贝切片视图、统一 `AbiModule` SSOT、[`fermix-formal`](https://github.com/fermix-lang/fermix-formal) 33 条 Lean 4 机械化定理（零 `sorry`、`nanoda` 独立内核复验）、[`fermix-wheels`](https://github.com/fermix-lang/fermix-wheels) **12 个纯 Fermix 实战系统轮子**（`crc32`/`spsc`/`elf64`/`utf8`/`base64`/`sha256`/`hmac_sha256`/`lz4`/`resp`/`http1`/`varint_ring`/`json`），以及 [`fermix-os`](https://github.com/fermix-lang/fermix-os) 裸机 `x86_64` 内核（M0–M2：IDT/PMM/W^X VMM/Heap/PIT 调度器/SPSC 环，已采用原生 `--profile=freestanding` 并删除 `boot/freestanding_shim/`，QEMU 全绿实测）。
- **Next（近期推进）**：嵌入式与底层算子一等原语（`fermix#43` Phase 3–4：`checked`/`saturating`/`wrapping` 显式算术、`packed bitfield` + `mmio`、有界循环 `loop(max = N)` 与 `fmx_motor_ctrl` 工业垂直切片）、Stage-1 原生泛型标准库容器（`Vec[T]` / `HashMap[K, V]` / `RingBuf[T]`）、自举 `fmt` 与 JSON-RPC `lsp`，以及剩余裸机内核原语（`@section`/`@interrupt`、`raw(Asm)`、VirtIO 驱动与 Ring-3 ELF64 用户态）。
- **Later（远期演进）**：在 [`fermix-os`](https://github.com/fermix-lang/fermix-os) 中实现 `"FMX1"` 弹性 ABI 内核驱动在线热升级、Stage-1 类型化 HIR 语义检查器、结构化异步与网络 I/O、DWARF/PDB 原生调试、包分发 lockfile 供应链以及独立原生后端（`x86_64` / `ARM64` / `WebAssembly`）。

## 社区协作与参与

<!-- AUTO:START -->
<!-- 由 scripts/sync_org_profile.py 自动生成，请勿修改标记内部内容。 -->

### 实时动态 · 开放中的社区协作

#### 开放中的社区讨论（Discussions）

- [fermix#33 — Roadmap & Public TODO · 项目路线图与公开待办](https://github.com/fermix-lang/fermix/discussions/33) · `Announcements`

#### 开放中的工程与轮子压测悬赏（Issues）

- [fermix-wheels#2 — roadmap(wheels): build pure-Fermix UTF-8/JSON/crypto/SPSC/ELF64 wheels for compiler stress-testing and fermix…](https://github.com/fermix-lang/fermix-wheels/issues/2) · `help wanted`
- [fermix-formal#1 — roadmap(proofs): extend Lean 4 metatheory for BitVec ops, multi-cap raw/MMIO, generics, resilient VWT, and em…](https://github.com/fermix-lang/fermix-formal/issues/1) · `help wanted`
- [fermix#35 — spec(syntax): SPEC v0.2 grammar consistency fixes and syntax evolution roadmap](https://github.com/fermix-lang/fermix/issues/35) · `help wanted`
- [fermix#34 — roadmap(safety): 严格内存安全编译器加固路线图（基于 fermix-formal Lean 4 形式化审计）](https://github.com/fermix-lang/fermix/issues/34) · `help wanted`
- [fermix-os#2 — roadmap(kernel): language-isolated modular kernel milestones (M1–M3) after M0 QEMU boot](https://github.com/fermix-lang/fermix-os/issues/2) · `help wanted`
- [fermix#32 — feat(bare-metal): add --freestanding, pluggable fermix_trap, MMIO volatile, atomic orderings, @section/@inter…](https://github.com/fermix-lang/fermix/issues/32) · `help wanted`
- [fermix#31 — feat(stage1): migrate fmt and JSON-RPC lsp into fermix1 and enhance VS Code extension](https://github.com/fermix-lang/fermix/issues/31) · `help wanted`
- [fermix#30 — feat(std): implement Stage-1 native generic containers (Vec\[T\], HashMap\[K, V\], RingBuf\[T\])](https://github.com/fermix-lang/fermix/issues/30) · `help wanted`

_本区块由 `fermix-lang` 组织下所有公开仓库的 Discussions 与 Issues 自动刷新。_
<!-- AUTO:END -->

欢迎用真实系统轮子压测 Fermix，或直接参与 Stage-1 编译器与标准库建设。详见[贡献指南](https://github.com/fermix-lang/.github/blob/main/CONTRIBUTING.md)、[项目治理规范](https://github.com/fermix-lang/.github/blob/main/GOVERNANCE.md)与[社区支持](https://github.com/fermix-lang/.github/blob/main/SUPPORT.md)。

## 赞助与合作

Fermix 全仓采用 **Apache-2.0 OR MulanPSL-2.0** 双协议开源，核心永久免费；自愿赞助将用于持续维护 CI 算力与开源基础设施。

- **开源赞助**：[Ko-fi（USD / PayPal）](https://ko-fi.com/androidpeople) · [爱发电（Afdian / CNY）](https://ifdian.net/a/androidpeople)
- **科研合作、系统轮子共建与技术交流**：[sumingkai1@outlook.com](mailto:sumingkai1@outlook.com)
