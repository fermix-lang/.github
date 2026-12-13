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
  T["TOOLCHAIN.toml 版本化契约<br/>40 位 Commit SHA · 零 Rust ISO C23 种子"]
  W["fermix-lang/fermix-wheels<br/>纯 Fermix 真实系统基建轮子 (ASan / UBSan / TSan)"]
  C --> T --> W
  W -- "暴露编译器缺口与最小复现" --> C
```

## 核心仓库与架构

我们通过版本化的 `TOOLCHAIN.toml` 工具链契约将编译器本体与真实系统基建轮子拆分为独立仓库，彻底消除跨仓胶水脚本，让每个轮子以真实外部用户视角持续压测编译器：

| 仓库 | 核心职责 | 适合哪类协作者 |
| --- | --- | --- |
| **[fermix-lang/fermix](https://github.com/fermix-lang/fermix)** | 语言规范（`SPEC.md`）、已冻结的 Rust Stage-0 参考实现、纯 Fermix Stage-1 自举编译器与可审计 C23 种子、零 `raw(FFI)` RAII 标准库、`"FMX1"` 弹性 ABI 及 VS Code 语法扩展 | 编译器/语言设计者、ABI 与 FFI 工程师 |
| **[fermix-lang/fermix-wheels](https://github.com/fermix-lang/fermix-wheels)** | 纯 Fermix 真实系统基建轮子库（校验和、密码学、压缩编解码、网络协议状态机、跨语言网关），按 `TOOLCHAIN.toml` 零 Rust 引导 `fermix1` 并经 C23 ASan/UBSan/TSan 端到端压测 | 系统工程师、协议/密码学开发者、狗粮压测共建者 |
| **[fermix-lang/.github](https://github.com/fermix-lang/.github)** | 组织中英文主页门面、组织级默认社区健康与治理规范、Discussions / Issues 实时动态自动同步控制面 | 维护者、社区治理与文档协作者 |

## 路线图

完整分阶段路线图与公开待办见 **[fermix-lang/fermix#33 — 项目路线图与公开待办](https://github.com/fermix-lang/fermix/discussions/33)**

- **Now（已落地）**：零 Rust 自举 Stage-1 编译器与逐字节 ISO C23 引导种子、零 UB 单线程地基（`-fwrapv` + 默认越界 `fermix_trap` + 位掩码区间收窄）、无 `'static` 零数据竞争并发（ASan + UBSan + TSan 三合一门禁）、`"FMX1"` 弹性 ABI 热升级与零 `unsafe` Rust 绑定，以及 7+ 个实战系统轮子（`SHA-256`、`LZ4`、`RESP2`、`HTTP/1.1`、`Varint Ring`、`Packet Kernel`、`ABI Hot-Upgrade` 与 `fermix-wheels` 下的 `fmx_crc32`）。
- **Next（近期推进）**：契约级测试纪律与 5 个实战轮子入 CI、Stage-1 原生泛型标准库容器（`Vec[T]` / `HashMap[K, V]` / `RingBuf[T]`）、将 `fmt` 与 JSON-RPC `lsp` 迁入 `fermix1` 并增强 VS Code 扩展，以及裸机与内核基础能力（`--freestanding`、可插拔 `fermix_trap`、MMIO `volatile`、显式原子内存序、`@section`/`@interrupt`、`raw(Asm)`、ILP32/LP64 交叉编译）。
- **Later（远期演进）**：**终极狗粮里程碑**——待裸机基础能力就绪后，在 `fermix-lang/` 下启动独立仓库**用纯 Fermix 从零手搓可引导操作系统内核**；并推进结构化异步与网络 I/O、DWARF/PDB 原生调试、包分发 lockfile 供应链以及独立原生后端（`x86_64` / `ARM64` / `WebAssembly`）。

## 社区协作与参与

<!-- AUTO:START -->
<!-- 由 scripts/sync_org_profile.py 自动生成，请勿修改标记内部内容。 -->

### 实时动态 · 开放中的社区协作

#### 开放中的社区讨论（Discussions）

- [fermix#33 — Roadmap & Public TODO · 项目路线图与公开待办](https://github.com/fermix-lang/fermix/discussions/33) · `Announcements`

#### 开放中的工程与轮子压测悬赏（Issues）

- [fermix#29 — chore(test): enforce contract test discipline, slim redundant Stage-1 tests, and wire 5 wheels into CI](https://github.com/fermix-lang/fermix/issues/29) · `wheel-testing`
- [fermix#32 — feat(bare-metal): add --freestanding, pluggable fermix_trap, MMIO volatile, atomic orderings, @section/@interr](https://github.com/fermix-lang/fermix/issues/32) · `help wanted`
- [fermix#31 — feat(stage1): migrate fmt and JSON-RPC lsp into fermix1 and enhance VS Code extension](https://github.com/fermix-lang/fermix/issues/31) · `help wanted`
- [fermix#30 — feat(std): implement Stage-1 native generic containers (Vec\[T\], HashMap\[K, V\], RingBuf\[T\])](https://github.com/fermix-lang/fermix/issues/30) · `help wanted`

_本区块由 `fermix-lang` 组织下所有公开仓库的 Discussions 与 Issues 自动刷新。_
<!-- AUTO:END -->

欢迎用真实系统轮子压测 Fermix，或直接参与 Stage-1 编译器与标准库建设。详见[贡献指南](https://github.com/fermix-lang/.github/blob/main/CONTRIBUTING.md)、[项目治理规范](https://github.com/fermix-lang/.github/blob/main/GOVERNANCE.md)与[社区支持](https://github.com/fermix-lang/.github/blob/main/SUPPORT.md)。

## 赞助与合作

Fermix 全仓采用 **Apache-2.0 OR MulanPSL-2.0** 双协议开源，核心永久免费；自愿赞助将用于持续维护 CI 算力与开源基础设施。

- **开源赞助**：[Ko-fi（USD / PayPal）](https://ko-fi.com/androidpeople) · [爱发电（Afdian / CNY）](https://ifdian.net/a/androidpeople)
- **科研合作、系统轮子共建与技术交流**：[sumingkai1@outlook.com](mailto:sumingkai1@outlook.com)
