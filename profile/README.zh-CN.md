# Fermix（`fermix-lang`）

> **[English](https://github.com/fermix-lang/.github/blob/main/profile/README.md)** | **简体中文**

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25446058.svg)](https://doi.org/10.5281/zenodo.25446058) [![ORCID](https://img.shields.io/badge/ORCID-0009--0008--2312--6913-A6CE39?style=flat-square&logo=orcid&logoColor=white)](https://orcid.org/0009-0008-2312-6913)

**默认安全子集零 UB（Safe-subset zero-UB by default）、面向人类与 AI 协同设计的系统编程语言——以真实系统基建轮子反向锤炼编译器。**

**Fermix** 让你无需垃圾回收、也无需 `'a` 生命周期标注，就能编写操作系统内核、嵌入式固件、CLI 工具以及可供 C/Rust 调用的库；它通过零 Rust 自举编译器输出可读的 ISO C23/C99/C89 代码。第一次接触 Fermix？**[新手从这里开始 / Start Here → fermix-lang/fermix](https://github.com/fermix-lang/fermix)**。

```fermix
module hello;

fn main() -> i32 {
    @print_kv("hello_fermix", 42);
    return 0;
}
```

运行 `fermix run hello.fmx` → `hello_fermix = 42`。

**Fermix** 源自费米子（*Fermion*）与泡利不相容原理，精准呼应其核心局部可变值语义（MVS）定律：任何时刻都不允许两个独占 `inout` 引用重叠。语言融合无 `'a` 生命周期标注的 `let` / `inout` / `sink` 值语义、确定性自动 `Drop` + `defer` + `@must_use`、非逃逸 `subscript`/`yield` 借用投影、定义点泛型检查、细粒度 `raw(Mem|Asm|FFI)` / `using(Cap)` 能力隔离、零数据竞争并发模型、双轨 `frozen` / `resilient` `"FMX1"` 稳定 ABI，以及零 Rust 自举 Stage-1 编译器（`fermix`，目标严格 ISO C23）。

## 工程方法论 · 以造真实基建检验编译器（Wheel-Driven Dogfooding）

我们不满足于玩具级单元测试。**Fermix 的核心演进方法论，是用真实业务级高密度系统轮子喂自己吃狗粮**——用纯 Fermix 编写密码学散列、压缩编解码器、二进制/文本协议状态机、环形数据结构与弹性 ABI 跨语言网关，并经由 **ISO C23（ASan + UBSan）** 端到端压测。C/Rust 互操作示例则在 `fermix` 主仓单独使用 **`#![forbid(unsafe_code)]` 零 `unsafe` Rust** 宿主验证。

`fermix-formal` 验证的是核心演算元理论与部分 IR/ABI 桥接，**并非**端到端已验证编译器；开放缺口见 [`fermix-formal/README.md`](https://github.com/fermix-lang/fermix-formal/blob/main/README.md)。

造轮子过程中暴露出的任何前端语法、区间证明、代码生成或 FFI 缺陷，**严禁静默绕过或降级语义掩盖**，必须提炼最小复现并直接反向修复编译器。

```mermaid
flowchart LR
  C["fermix-lang/fermix<br/>Stage-1 自举编译器 · 语言规范 · 稳定 ABI"]
  T["TOOLCHAIN.toml 版本化契约<br/>40/64 位 Commit SHA · 零 Rust ISO C23 种子"]
  W["fermix-lang/fermix-wheels<br/>用户态系统软件与基础库 (ISO C23 ASan + UBSan)"]
  O["fermix-lang/fermix-os<br/>裸机 x86_64 操作系统内核 (QEMU)"]
  F["fermix-lang/fermix-formal<br/>Lean 4 内存安全与 MVS 证明"]
  C --> T --> W
  T --> O
  F -- "核心元理论与 ABI 桥接证明" --> C
  W -- "暴露编译器缺口与复现" --> C
  O -- "反向驱动裸机能力演进" --> C
```

## 实战战果 · 移植中捕获的上游缺陷

将久经考验的经典 C 基础设施 1:1 移植到 Fermix 时，隐式哨兵字节与指针算术假设会被强制显式化为边界检查：

| 上游项目 | 已合入修复 | 缺陷摘要 | 触发暴露的机制 |
| --- | --- | --- | --- |
| [`ibireme/yyjson`](https://github.com/ibireme/yyjson) | [PR #339](https://github.com/ibireme/yyjson/pull/339) | 开启 `YYJSON_DISABLE_UTF8_VALIDATION` 时，`read_str_opt()` 的 `skip_utf8` 在 `yyjson_incr_read()` 跨块截断多字节 UTF-8 场景下会一步跨过块尾 `'\0'` 哨兵并越界读取 `len` 之后内存。 | 强制显式切片边界检查，不依赖隐式末尾 NUL 哨兵假设。 |

## 核心仓库与架构

借鉴 GNU 将编译器、形式化证明、用户态软件与操作系统内核严格解耦的架构哲学，我们按职责拆分为四个独立核心业务仓库（`fermix` / `fermix-formal` / `fermix-wheels` / `fermix-os`），通过版本化的 `TOOLCHAIN.toml` 契约解耦集成、零跨仓胶水脚本，并由 `.github` 控制面统一承载组织治理与信号聚合：

| 仓库 | 定位与核心职责 | 适合哪类协作者 |
| --- | --- | --- |
| **[fermix-lang/fermix](https://github.com/fermix-lang/fermix)** | **编译器与语言规范** — 语言规范（`SPEC.md`）、已冻结的 Rust Stage-0 参考实现、纯 Fermix Stage-1 自举编译器（`fermix`）与可审计 C23 种子、RAII 标准库、`"FMX1"` 弹性 ABI 及 VS Code 语法扩展 | 编译器/语言设计者、ABI 与 FFI 工程师、**想试用语言 / 入门学习者** |
| **[fermix-lang/fermix-formal](https://github.com/fermix-lang/fermix-formal)** | **形式化证明** — Fermix 的 Lean 4 形式化元理论与内存安全证明，覆盖 MVS、`sink` 所有权、BitVec64 区间域、能力隔离、`subscript`/`yield` 与翻译验证 | 形式化方法与编程语言理论研究者 |
| **[fermix-lang/fermix-wheels](https://github.com/fermix-lang/fermix-wheels)** | **用户态系统轮子** — 类 GNU 用户态软件与系统基础库（校验和、密码学、压缩编解码、网络协议状态机、跨语言网关），按 `TOOLCHAIN.toml` 零 Rust 引导 `fermix` 并经 ISO C23 ASan/UBSan 端到端压测 | 系统工程师、协议/密码学开发者、狗粮压测共建者 |
| **[fermix-lang/fermix-os](https://github.com/fermix-lang/fermix-os)** | **操作系统内核** — 独立裸机 `x86_64` 操作系统内核仓库，使用纯 Fermix 从零手搓内核逻辑并在 QEMU 自动化引导回归测试 | 操作系统/内核开发者、裸机与底层系统工程师 |
| **[fermix-lang/.github](https://github.com/fermix-lang/.github)** | **组织控制面** — 中英文组织主页门面、组织级默认社区健康与治理规范、跨仓 SSOT SHA 漂移巡检、可复用 `org-sync` 跨仓派发工作流及 Discussions / Issues 实时动态自动同步 | 维护者、社区治理与文档协作者 |

## 路线图

完整分阶段路线图与公开待办见 **[fermix-lang/fermix#33 — 项目路线图与公开待办](https://github.com/fermix-lang/fermix/discussions/33)**

- **Now — 已发布标签 `v1.0.0-beta.1`**：
  - 零 Rust 自举 Stage-1 `fermix` 编译器（`bootstrap/stage1/` 与逐字节 ISO C23 种子）及 `ABI 1.0.0-beta.1`（`"FMX1"` 不透明 VWT、`! E` 降级与 LP64/ILP32 验证）。
  - Stage-1 原生泛型标准库容器（`stdlib_generic.fmx` 中的 `Vec[T]` / `HashMap[K, V]` / `RingBuf[T]`）、多轨编译与标准输出（`--profile=hosted|freestanding|verify|audit`、`--c-std=c23|c99|c89`、`emit-lean` `fmx-lean-v1` 证明义务与 `fmx-lean-v2` 桥接元数据、`emit-tv` `fmx-tv-v3`），以及嵌入式原语（`@checked_*`/`@saturating_*`/`@wrapping_*`、`@bitfield` + `@mmio`、有界循环 `loop(max = N)`）。
  - 已验证的生态证明、用户态轮子与裸机内核模块实时数量统一见下方 SSOT 快照：[`fermix-formal`](https://github.com/fermix-lang/fermix-formal)（零 `sorry`、`nanoda` 复验）、[`fermix-wheels`](https://github.com/fermix-lang/fermix-wheels)，以及 [`fermix-os`](https://github.com/fermix-lang/fermix-os) M0–M4（`ACPI/APIC SMP`、`VirtIO-blk`、`CapTable`、`Ring-3 ELF64`、`IsolationDomain` `"FMX1"` 驱动热升级、能力隔离 `VFS/FMXFS001` 与 Shell，支持 Ventoy 启动的 UEFI Live ISO、GOP 帧缓冲、xHCI HID 与 4P+4LPE 混合调度器；其中 `4P+4LPE` 路径另有 QEMU OVMF 对称回退验证覆盖）。
- **Now — `v1.0.0-beta.1` 之后已合入 `main` 的进展**：
  - `fermix#160` 单调前缀协议见证表（PWT），推进 ABI `v1.0.0-beta.2` 加固。
  - `fermix#162` Stage-1 发布二进制 strip 后体积降至 `690.36 KiB`（仍处于 `768 KiB` 预算内）。
  - `fermix#163` `@export` 弹性泛型 VWT 字典（resilient generics）。
  - `fermix-formal` 已扩展至 38 个 `.lean` 模块。
- **Next（近期推进）**：自举 `fmt` 与 JSON-RPC `lsp` 及 VS Code 扩展增强，以及 UEFI 桌面与中文终端打磨。
- **Later（远期演进）**：结构化异步与网络 I/O、DWARF/PDB 原生调试、包分发 lockfile 供应链以及独立原生后端（`x86_64` / `ARM64` / `WebAssembly`）。

## 社区协作与参与

<!-- AUTO:START -->
<!-- 由 scripts/sync_org_profile.py 自动生成，请勿修改标记内部内容。 -->

### 实时动态 · 开放中的社区协作

#### 生态实时快照（跨仓 SSOT）

- **发行版与编译器 ABI**：`v1.0.0-beta.1` · `ABI v1.0.0-beta.1 (1.0.0-beta.1)`（`"FMX1"`）· `2` 个 Stage-1 标准库模块（`bootstrap/stage1/stdlib_*.fmx`）
- **形式化证明（Lean 4）**：`38` 个已验证 `.lean` 模块（[`fermix-formal/FermixFormal/`](https://github.com/fermix-lang/fermix-formal/tree/main/FermixFormal)）
- **纯 Fermix 系统轮子**：`59` 个已验证轮子（[`fermix-wheels/wheels/`](https://github.com/fermix-lang/fermix-wheels/tree/main/wheels)）
- **裸机内核模块**：`27` 个纯 Fermix 模块（[`fermix-os/kernel/src/`](https://github.com/fermix-lang/fermix-os/tree/main/kernel/src)）

#### 开放中的社区讨论（Discussions）

- [fermix#63 — Performance Optimization Hub · 性能优化追踪总览](https://github.com/fermix-lang/fermix/discussions/63) · `General`
- [fermix#33 — Roadmap & Public TODO · 项目路线图与公开待办](https://github.com/fermix-lang/fermix/discussions/33) · `Announcements`


_本区块由 `fermix-lang` 组织下所有公开仓库的 Discussions 与 Issues 自动刷新。_
<!-- AUTO:END -->

欢迎用真实系统轮子压测 Fermix，或直接参与 Stage-1 编译器与标准库建设。详见[贡献指南](https://github.com/fermix-lang/.github/blob/main/CONTRIBUTING.md)、[项目治理规范](https://github.com/fermix-lang/.github/blob/main/GOVERNANCE.md)与[社区支持](https://github.com/fermix-lang/.github/blob/main/SUPPORT.md)。

## 赞助与合作

Fermix 全仓采用 **Apache-2.0 WITH LLVM-exception OR MulanPSL-2.0** 双协议开源，核心永久免费；自愿赞助将用于持续维护 CI 算力与开源基础设施。

- **开源赞助**：[Ko-fi（USD / PayPal）](https://ko-fi.com/androidpeople) · [爱发电（Afdian / CNY）](https://ifdian.net/a/androidpeople)
- **科研合作、系统轮子共建与技术交流**：[sumingkai1@outlook.com](mailto:sumingkai1@outlook.com)
- **研究归档与维护者 ORCID**：[aiXiv 形式化验证研究归档仓](https://github.com/androidpoeple-research-bot/aixiv-research) · [ORCID 0009-0008-2312-6913](https://orcid.org/0009-0008-2312-6913)

**组织政策与审计溯源**：[商标与品牌规范](https://github.com/fermix-lang/.github/blob/main/TRADEMARK.md) · [安全策略](https://github.com/fermix-lang/.github/blob/main/SECURITY.md) · [行为准则](https://github.com/fermix-lang/.github/blob/main/CODE_OF_CONDUCT.md) · [文档酒馆治理 SSOT](https://github.com/fermix-lang/.github/blob/main/governance/doc-tavern/README.md)

<details>
<summary>术语表（VWT、BCE、SSOT、MVS、LP64/ILP32、nanoda、sorry）</summary>

- **VWT（Value Witness Table，值见证表）** — `"FMX1"` 弹性 struct 使用的 ABI 函数表，描述值的移动、复制、析构与尺寸布局。
- **BCE（Bounds-Check Elimination，边界检查消除）** — 在不破坏内存安全的前提下，移除可静态证明冗余的数组/切片边界检查。
- **SSOT（Single Source of Truth，单一真源）** — 某项事实唯一经机械同步维护的来源；生态计数即由上方 AUTO 区块从各仓库自动刷新。
- **MVS（Mutable Value Semantics，可变值语义）** — Fermix 的所有权/借用模型：值只有一个所有者，独占 `inout` 引用不可重叠，无需 `'a` 生命周期标注。
- **LP64 / ILP32** — 64 位与 32 位数据模型 ABI 目标，用于验证 ABI 兼容性。
- **nanoda** — 独立第三方 Lean 4 证明检查器，用于从零复验导出的形式化证明。
- **sorry** — Lean 4 中标记未完成证明的占位符；Fermix 核心证明不含任何 `sorry`。

</details>
