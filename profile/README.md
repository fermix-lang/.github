# Fermix (`fermix-lang`)

> **English** | **[简体中文](https://github.com/fermix-lang/.github/blob/main/profile/README.zh-CN.md)**

**A zero-UB systems programming language built for both humans and AI — forged by real-world infrastructure wheels.**

Named after *Fermions* and the Pauli exclusion principle (mirroring its core Mutable Value Semantics rule that no two exclusive `inout` references may overlap), **Fermix** combines `'a`-free local MVS (`let` / `inout` / `sink`), deterministic automatic `Drop` + `defer` + `@must_use`, non-escaping `subscript`/`yield` borrowed projections, definition-site generics, fine-grained `raw(Mem|Asm|FFI)` / `using(Cap)` capability isolation, zero-data-race MVS concurrency, dual-track `frozen` / `resilient` `"FMX1"` ABI, and a zero-Rust self-hosted Stage-1 compiler targeting strict ISO C23.

## Methodology · Wheel-Driven Dogfooding

We do not trust toy unit tests alone to validate a systems language. **Fermix evolves by dogfooding itself on real, high-density systems infrastructure wheels** — cryptographic primitives, compression codecs, wire-protocol state machines, lock-free/ring data structures, and hot-upgradable cross-language gateways — verified end-to-end under **ISO C23 (ASan + UBSan + TSan)** and **`#![forbid(unsafe_code)]` Rust** hosts.

Whenever building a real wheel exposes a frontend, interval-proof, codegen, or FFI gap, **silent workarounds are forbidden**: we capture a minimal reproduction and fix the compiler directly.

```mermaid
flowchart LR
  C["fermix-lang/fermix<br/>Stage-1 Self-Hosted Compiler · Spec · ABI"]
  T["TOOLCHAIN.toml Contract<br/>Pinned 40/64-char SHA · Zero-Rust ISO C23 Seed"]
  W["fermix-lang/fermix-wheels<br/>Userland Software &amp; Systems Libraries"]
  O["fermix-lang/fermix-os<br/>Bare-Metal x86_64 OS Kernel (QEMU)"]
  F["fermix-lang/fermix-formal<br/>Lean 4 Memory-Safety &amp; MVS Proofs"]
  C --> T --> W
  T --> O
  F -- "Mechanized Soundness" --> C
  W -- "Exposes Gaps &amp; Repros" --> C
  O -- "Drives Bare-Metal Features" --> C
```

## Repositories & Architecture

Following a GNU-inspired separation of concerns, we isolate the compiler, formal metatheory, userland software wheels, and standalone OS kernel into four core repositories (`fermix`, `fermix-formal`, `fermix-wheels`, `fermix-os`) coupled exclusively through versioned contracts (`TOOLCHAIN.toml`), coordinated by the `.github` control plane:

| Repository | Role & Focus | Best For |
| --- | --- | --- |
| **[fermix-lang/fermix](https://github.com/fermix-lang/fermix)** | **Compiler & Spec** — Language spec (`SPEC.md`), frozen Rust Stage-0 reference, pure-Fermix Stage-1 self-hosted compiler + auditable C23 seed, RAII stdlib, `"FMX1"` resilient ABI, and VS Code syntax extension | Compiler engineers, language designers, ABI/FFI developers |
| **[fermix-lang/fermix-formal](https://github.com/fermix-lang/fermix-formal)** | **Formal Proofs** — Mechanized Lean 4 metatheory and memory-safety proofs (MVS, `sink` ownership, BitVec64 intervals, capabilities, `subscript`/`yield`) | Formal methods & PL theory researchers |
| **[fermix-lang/fermix-wheels](https://github.com/fermix-lang/fermix-wheels)** | **Userland Wheels** — GNU-style userland & systems software wheels (checksums, crypto, codecs, wire protocols, resilient ABI gateways) verified end-to-end against pinned `fermix1` under C23 ASan/UBSan/TSan | Systems engineers, protocol & crypto developers, dogfooding contributors |
| **[fermix-lang/fermix-os](https://github.com/fermix-lang/fermix-os)** | **OS Kernel** — Standalone bare-metal `x86_64` operating system kernel written from scratch in Fermix and regression-tested under QEMU | OS / kernel developers, bare-metal & systems engineers |
| **[fermix-lang/.github](https://github.com/fermix-lang/.github)** | **Control Plane** — Bilingual org landing pages, org-wide community health defaults, reusable `org-sync` dispatch workflow, and automated Discussions / Issues signal sync | Maintainers, community & governance contributors |

## Roadmap

Full phased roadmap & public TODO: **[fermix-lang/fermix#33 — Roadmap & Public TODO](https://github.com/fermix-lang/fermix/discussions/33)**

- **Now**: Zero-Rust self-hosted Stage-1 compiler (`bootstrap/stage1/` + byte-for-byte ISO C23 seed), multi-profile & multi-standard codegen (`--profile=hosted|freestanding|verify|audit`, `--c-std=c23|c99|c89`, `emit-lean` `fmx-lean-v1`), zero-copy slice views, unified `AbiModule` SSOT, 33 machine-checked Lean 4 theorems in [`fermix-formal`](https://github.com/fermix-lang/fermix-formal) (zero `sorry`, `nanoda` verified), **12 pure-Fermix systems wheels** in [`fermix-wheels`](https://github.com/fermix-lang/fermix-wheels) (`crc32`, `spsc`, `elf64`, `utf8`, `base64`, `sha256`, `hmac_sha256`, `lz4`, `resp`, `http1`, `varint_ring`, `json`), and a freestanding `x86_64` kernel in [`fermix-os`](https://github.com/fermix-lang/fermix-os) (M0–M2: IDT/PMM/W^X VMM/Heap/PIT scheduler/SPSC ring booted in QEMU with `boot/freestanding_shim/` removed).
- **Next**: Embedded & low-level first-class primitives (`fermix#43` Phase 3–4: `checked`/`saturating`/`wrapping` arithmetic, `packed bitfield` + `mmio`, bounded `loop(max = N)`, `fmx_motor_ctrl` industrial vertical slice), Stage-1 native generic containers (`Vec[T]`, `HashMap[K, V]`, `RingBuf[T]`), self-hosted `fmt` & JSON-RPC `lsp`, and remaining bare-metal kernel features (`@section`/`@interrupt`, `raw(Asm)`, VirtIO drivers, Ring-3 ELF64 userland).
- **Later**: `"FMX1"` resilient ABI live kernel driver hot-upgrades in [`fermix-os`](https://github.com/fermix-lang/fermix-os), typed HIR Stage-1 checker, structured async & networking I/O, DWARF/PDB debugging, supply-chain lockfiles, and independent native backends (`x86_64` / `ARM64` / `WebAssembly`).

## Community & Contributing

<!-- AUTO:START -->
<!-- Generated by scripts/sync_org_profile.py — do not edit inside the markers. -->

### Live Signals · Open Community Work

#### Community Discussions

- [fermix#33 — Roadmap & Public TODO · 项目路线图与公开待办](https://github.com/fermix-lang/fermix/discussions/33) · `Announcements`

#### Open Help-Wanted & Wheel-Testing Issues

- [fermix-wheels#2 — roadmap(wheels): build pure-Fermix UTF-8/JSON/crypto/SPSC/ELF64 wheels for compiler stress-testing and fermix…](https://github.com/fermix-lang/fermix-wheels/issues/2) · `help wanted`
- [fermix-formal#1 — roadmap(proofs): extend Lean 4 metatheory for BitVec ops, multi-cap raw/MMIO, generics, resilient VWT, and em…](https://github.com/fermix-lang/fermix-formal/issues/1) · `help wanted`
- [fermix#35 — spec(syntax): SPEC v0.2 grammar consistency fixes and syntax evolution roadmap](https://github.com/fermix-lang/fermix/issues/35) · `help wanted`
- [fermix#34 — roadmap(safety): 严格内存安全编译器加固路线图（基于 fermix-formal Lean 4 形式化审计）](https://github.com/fermix-lang/fermix/issues/34) · `help wanted`
- [fermix-os#2 — roadmap(kernel): language-isolated modular kernel milestones (M1–M3) after M0 QEMU boot](https://github.com/fermix-lang/fermix-os/issues/2) · `help wanted`
- [fermix#32 — feat(bare-metal): add --freestanding, pluggable fermix_trap, MMIO volatile, atomic orderings, @section/@inter…](https://github.com/fermix-lang/fermix/issues/32) · `help wanted`
- [fermix#31 — feat(stage1): migrate fmt and JSON-RPC lsp into fermix1 and enhance VS Code extension](https://github.com/fermix-lang/fermix/issues/31) · `help wanted`
- [fermix#30 — feat(std): implement Stage-1 native generic containers (Vec\[T\], HashMap\[K, V\], RingBuf\[T\])](https://github.com/fermix-lang/fermix/issues/30) · `help wanted`

_Refreshed automatically from GitHub Discussions & Issues across public `fermix-lang` repositories._
<!-- AUTO:END -->

Want to stress-test Fermix with a real systems wheel or contribute to the Stage-1 compiler? Check our [Contributing Guide](https://github.com/fermix-lang/.github/blob/main/CONTRIBUTING.md), [Governance](https://github.com/fermix-lang/.github/blob/main/GOVERNANCE.md), and [Support Guide](https://github.com/fermix-lang/.github/blob/main/SUPPORT.md).

## Sponsorship & Collaboration

Fermix is dual-licensed under **Apache-2.0 OR MulanPSL-2.0** and remains free and open source. Voluntary sponsorships help fund CI compute and long-term maintenance.

- **Sponsor**: [Ko-fi (USD / PayPal)](https://ko-fi.com/androidpeople) · [Afdian / 爱发电 (CNY)](https://ifdian.net/a/androidpeople)
- **Research, Ecosystem Wheels & Technical Collaboration**: [sumingkai1@outlook.com](mailto:sumingkai1@outlook.com)
