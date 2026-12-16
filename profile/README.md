# Fermix (`fermix-lang`)

> **English** | **[简体中文](https://github.com/fermix-lang/.github/blob/main/profile/README.zh-CN.md)**

**A zero-UB systems programming language built for both humans and AI — forged by real-world infrastructure wheels.**

Named after *Fermions* and the Pauli exclusion principle (mirroring its core Mutable Value Semantics rule that no two exclusive `inout` references may overlap), **Fermix** combines `'a`-free local MVS (`let` / `inout` / `sink`), deterministic automatic `Drop` + `defer` + `@must_use`, non-escaping `subscript`/`yield` borrowed projections, definition-site generics, fine-grained `raw(Mem|Asm|FFI)` / `using(Cap)` capability isolation, zero-data-race MVS concurrency, dual-track `frozen` / `resilient` `"FMX1"` ABI, and a zero-Rust self-hosted Stage-1 compiler (`fermix`) targeting strict ISO C23.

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
| **[fermix-lang/fermix](https://github.com/fermix-lang/fermix)** | **Compiler & Spec** — Language spec (`SPEC.md`), frozen Rust Stage-0 reference, pure-Fermix Stage-1 self-hosted `fermix` compiler + auditable C23 seed, RAII stdlib, `"FMX1"` resilient ABI, and VS Code syntax extension | Compiler engineers, language designers, ABI/FFI developers |
| **[fermix-lang/fermix-formal](https://github.com/fermix-lang/fermix-formal)** | **Formal Proofs** — Mechanized Lean 4 metatheory and memory-safety proofs (25 `.lean` modules / 371 declarations covering MVS, `sink` ownership, BitVec64 intervals, capabilities, `subscript`/`yield`, and translation validation) | Formal methods & PL theory researchers |
| **[fermix-lang/fermix-wheels](https://github.com/fermix-lang/fermix-wheels)** | **Userland Wheels** — GNU-style userland & systems software wheels (checksums, crypto, codecs, wire protocols, resilient ABI gateways) verified end-to-end against pinned `fermix` under C23 ASan/UBSan/TSan | Systems engineers, protocol & crypto developers, dogfooding contributors |
| **[fermix-lang/fermix-os](https://github.com/fermix-lang/fermix-os)** | **OS Kernel** — Standalone bare-metal `x86_64` operating system kernel written from scratch in Fermix and regression-tested under QEMU | OS / kernel developers, bare-metal & systems engineers |
| **[fermix-lang/.github](https://github.com/fermix-lang/.github)** | **Control Plane** — Bilingual org landing pages, org-wide community health defaults, cross-repo SSOT pin-drift audit, reusable `org-sync` dispatch workflow, and automated Discussions / Issues signal sync | Maintainers, community & governance contributors |

## Roadmap

Full phased roadmap & public TODO: **[fermix-lang/fermix#33 — Roadmap & Public TODO](https://github.com/fermix-lang/fermix/discussions/33)**

- **Now (`v1.0.0-beta.1`)**: Zero-Rust self-hosted Stage-1 `fermix` compiler (`bootstrap/stage1/` + byte-for-byte ISO C23 seed), `ABI 1.0.0-beta.1` (`"FMX1"` opaque VWT, `! E` lowering, LP64/ILP32 verified), Stage-1 native generic containers (`Vec[T]`, `HashMap[K, V]`, `RingBuf[T]` in `stdlib_generic.fmx`), multi-profile & multi-standard codegen (`--profile=hosted|freestanding|verify|audit`, `--c-std=c23|c99|c89`, `emit-lean` `fmx-lean-v2`, `emit-tv` `fmx-tv-v3`), embedded primitives (`@checked_*`/`@saturating_*`/`@wrapping_*`, `@bitfield` + `@mmio`, bounded `loop(max = N)`), **25 verified `.lean` modules / 371 declarations** (including 33 Comparator theorems + supply-chain capability confinement proofs) in [`fermix-formal`](https://github.com/fermix-lang/fermix-formal) (zero `sorry`, `nanoda` verified), **42 pure-Fermix systems wheels** in [`fermix-wheels`](https://github.com/fermix-lang/fermix-wheels) (checksums, crypto, compression, wire protocols, CLI tools, and resilient ABI gateways), and **27 pure-Fermix kernel modules** in [`fermix-os`](https://github.com/fermix-lang/fermix-os) M0–M4 (`ACPI/APIC SMP`, `VirtIO-blk`, `CapTable`, `Ring-3 ELF64`, `IsolationDomain` `"FMX1"` live driver hot-upgrade, capability `VFS/FMXFS001` & Shell, plus Ventoy-bootable UEFI Live ISO with GOP framebuffer + xHCI HID + 4P+4LPE hybrid scheduler).
- **Next**: Self-hosted `fmt` & JSON-RPC `lsp` + enhanced VS Code extension, remaining bare-metal kernel primitives (`@section`/`@interrupt`, `raw(Asm)` instruction templates), UEFI desktop/CJK terminal polish, and `fermix#62` slice-length equality BCE auto-vectorization.
- **Later**: Typed HIR Stage-1 checker, structured async & networking I/O, DWARF/PDB debugging, package supply-chain lockfiles, and independent native backends (`x86_64` / `ARM64` / `WebAssembly`).

## Community & Contributing

<!-- AUTO:START -->
<!-- Generated by scripts/sync_org_profile.py — do not edit inside the markers. -->

### Live Signals · Open Community Work

#### Ecosystem Live Snapshot (SSOT)

- **Release & Compiler ABI**: `v1.0.0-beta.1` · `ABI v1.0.0-beta.1 (1.0.0-beta.1)` (`"FMX1"`) · `2` Stage-1 stdlib modules (`bootstrap/stage1/stdlib_*.fmx`)
- **Formal Proofs (Lean 4)**: `25` verified `.lean` modules ([`fermix-formal/FermixFormal/`](https://github.com/fermix-lang/fermix-formal/tree/main/FermixFormal))
- **Pure-Fermix Systems Wheels**: `42` verified wheels ([`fermix-wheels/wheels/`](https://github.com/fermix-lang/fermix-wheels/tree/main/wheels))
- **Bare-Metal Kernel Modules**: `27` pure-Fermix modules ([`fermix-os/kernel/src/`](https://github.com/fermix-lang/fermix-os/tree/main/kernel/src))

#### Community Discussions

- [fermix#63 — Performance Optimization Hub · 性能优化追踪总览](https://github.com/fermix-lang/fermix/discussions/63) · `General`
- [fermix#33 — Roadmap & Public TODO · 项目路线图与公开待办](https://github.com/fermix-lang/fermix/discussions/33) · `Announcements`

#### Open Help-Wanted & Wheel-Testing Issues

- [fermix#31 — feat(stage1): migrate fmt and JSON-RPC lsp into fermix1 and enhance VS Code extension](https://github.com/fermix-lang/fermix/issues/31) · `help wanted`

_Refreshed automatically from GitHub Discussions & Issues across public `fermix-lang` repositories._
<!-- AUTO:END -->

Want to stress-test Fermix with a real systems wheel or contribute to the Stage-1 compiler? Check our [Contributing Guide](https://github.com/fermix-lang/.github/blob/main/CONTRIBUTING.md), [Governance](https://github.com/fermix-lang/.github/blob/main/GOVERNANCE.md), and [Support Guide](https://github.com/fermix-lang/.github/blob/main/SUPPORT.md).

## Sponsorship & Collaboration

Fermix is dual-licensed under **Apache-2.0 OR MulanPSL-2.0** and remains free and open source. Voluntary sponsorships help fund CI compute and long-term maintenance.

- **Sponsor**: [Ko-fi (USD / PayPal)](https://ko-fi.com/androidpeople) · [Afdian / 爱发电 (CNY)](https://ifdian.net/a/androidpeople)
- **Research, Ecosystem Wheels & Technical Collaboration**: [sumingkai1@outlook.com](mailto:sumingkai1@outlook.com)
