# Fermix (`fermix-lang`)

> **English** | **[简体中文](https://github.com/fermix-lang/.github/blob/main/profile/README.zh-CN.md)**

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25446058.svg)](https://doi.org/10.5281/zenodo.25446058) [![ORCID](https://img.shields.io/badge/ORCID-0009--0008--2312--6913-A6CE39?style=flat-square&logo=orcid&logoColor=white)](https://orcid.org/0009-0008-2312-6913)

**A systems programming language with safe-subset zero-UB by default, built for both humans and AI — forged by real-world infrastructure wheels.**

**Fermix** lets you build kernels, embedded firmware, CLI tools, and C/Rust-callable libraries without a garbage collector and without `'a` lifetime annotations. It compiles to readable ISO C23/C99/C89 through a zero-Rust self-hosted compiler. New to Fermix? **[Start Here / 新手从这里开始 → fermix-lang/fermix](https://github.com/fermix-lang/fermix)**.

```fermix
module hello;

fn main() -> i32 {
    @print_kv("hello_fermix", 42);
    return 0;
}
```

Run it with `fermix run hello.fmx` → `hello_fermix = 42`.

Named after *Fermions* and the Pauli exclusion principle (mirroring its core Mutable Value Semantics rule that no two exclusive `inout` references may overlap), **Fermix** combines `'a`-free local MVS (`let` / `inout` / `sink`), deterministic automatic `Drop` + `defer` + `@must_use`, non-escaping `subscript`/`yield` borrowed projections, definition-site generics, fine-grained `raw(Mem|Asm|FFI)` / `using(Cap)` capability isolation, zero-data-race MVS concurrency, dual-track `frozen` / `resilient` `"FMX1"` ABI, and a zero-Rust self-hosted Stage-1 compiler (`fermix`) targeting strict ISO C23.

## Methodology · Wheel-Driven Dogfooding

We do not trust toy unit tests alone to validate a systems language. **Fermix evolves by dogfooding itself on real, high-density systems infrastructure wheels** — cryptographic primitives, compression codecs, wire-protocol state machines, lock-free/ring data structures, and hot-upgradable cross-language gateways — verified end-to-end under **ISO C23 (ASan + UBSan)**. The `fermix` core repository separately validates its C/Rust interoperability examples against a **`#![forbid(unsafe_code)]` Rust** host.

`fermix-formal` verifies the core metatheory and selected IR/ABI bridges, **not** an end-to-end verified compiler; open gaps are tracked in [`fermix-formal/README.md`](https://github.com/fermix-lang/fermix-formal/blob/main/README.md).

Whenever building a real wheel exposes a frontend, interval-proof, codegen, or FFI gap, **silent workarounds are forbidden**: we capture a minimal reproduction and fix the compiler directly.

```mermaid
flowchart LR
  C["fermix-lang/fermix<br/>Stage-1 Self-Hosted Compiler · Spec · ABI"]
  T["TOOLCHAIN.toml Contract<br/>Pinned 40/64-char SHA · Zero-Rust ISO C23 Seed"]
  W["fermix-lang/fermix-wheels<br/>Userland Software &amp; Systems Libraries (ISO C23 ASan + UBSan)"]
  O["fermix-lang/fermix-os<br/>Bare-Metal x86_64 OS Kernel (QEMU)"]
  F["fermix-lang/fermix-formal<br/>Lean 4 Memory-Safety &amp; MVS Proofs"]
  C --> T --> W
  T --> O
  F -- "Core Metatheory &amp; ABI Proofs" --> C
  W -- "Exposes Gaps &amp; Repros" --> C
  O -- "Drives Bare-Metal Features" --> C
```

## Trophy Case · Upstream Bugs Caught

Porting battle-tested C infrastructure 1:1 into Fermix turns implicit C sentinel and pointer-arithmetic assumptions into explicit bounds checks:

| Upstream Project | Merged Fix | Bug Summary | Mechanism That Exposed It |
| --- | --- | --- | --- |
| [`ibireme/yyjson`](https://github.com/ibireme/yyjson) | [PR #339](https://github.com/ibireme/yyjson/pull/339) | Under `YYJSON_DISABLE_UTF8_VALIDATION`, `skip_utf8` in `read_str_opt()` skipped past the chunk-end `'\0'` sentinel on split multi-byte UTF-8 in `yyjson_incr_read()` and read past `len`. | Explicit slice bounds check instead of an implicit trailing NUL sentinel. |

## Repositories & Architecture

Following a GNU-inspired separation of concerns, we isolate the compiler, formal metatheory, userland software wheels, and standalone OS kernel into four core repositories (`fermix`, `fermix-formal`, `fermix-wheels`, `fermix-os`) coupled exclusively through versioned contracts (`TOOLCHAIN.toml`), coordinated by the `.github` control plane:

| Repository | Role & Focus | Best For |
| --- | --- | --- |
| **[fermix-lang/fermix](https://github.com/fermix-lang/fermix)** | **Compiler & Spec** — Language spec (`SPEC.md`), frozen Rust Stage-0 reference, pure-Fermix Stage-1 self-hosted `fermix` compiler + auditable C23 seed, RAII stdlib, `"FMX1"` resilient ABI, and VS Code syntax extension | Compiler engineers, language designers, ABI/FFI developers, **anyone who wants to try Fermix / beginners** |
| **[fermix-lang/fermix-formal](https://github.com/fermix-lang/fermix-formal)** | **Formal Proofs** — Mechanized Lean 4 metatheory and memory-safety proofs covering MVS, `sink` ownership, BitVec64 intervals, capabilities, `subscript`/`yield`, and translation validation | Formal methods & PL theory researchers |
| **[fermix-lang/fermix-wheels](https://github.com/fermix-lang/fermix-wheels)** | **Userland Wheels** — GNU-style userland & systems software wheels (checksums, crypto, codecs, wire protocols, resilient ABI gateways) verified end-to-end against pinned `fermix` under ISO C23 ASan/UBSan | Systems engineers, protocol & crypto developers, dogfooding contributors |
| **[fermix-lang/fermix-os](https://github.com/fermix-lang/fermix-os)** | **OS Kernel** — Standalone bare-metal `x86_64` operating system kernel written from scratch in Fermix and regression-tested under QEMU | OS / kernel developers, bare-metal & systems engineers |
| **[fermix-lang/.github](https://github.com/fermix-lang/.github)** | **Control Plane** — Bilingual org landing pages, org-wide community health defaults, cross-repo SSOT pin-drift audit, reusable `org-sync` dispatch workflow, and automated Discussions / Issues signal sync | Maintainers, community & governance contributors |

## Roadmap

Full phased roadmap & public TODO: **[fermix-lang/fermix#33 — Roadmap & Public TODO](https://github.com/fermix-lang/fermix/discussions/33)**

- **Now — tagged release `v1.0.0-beta.1`**:
  - Zero-Rust self-hosted Stage-1 `fermix` compiler (`bootstrap/stage1/` + byte-for-byte ISO C23 seed) and `ABI 1.0.0-beta.1` (`"FMX1"` opaque VWT, `! E` lowering, LP64/ILP32 verified).
  - Stage-1 native generic containers (`Vec[T]`, `HashMap[K, V]`, `RingBuf[T]` in `stdlib_generic.fmx`), multi-profile & multi-standard codegen (`--profile=hosted|freestanding|verify|audit`, `--c-std=c23|c99|c89`, `emit-lean` `fmx-lean-v1` proof obligations & `fmx-lean-v2` bridge metadata, `emit-tv` `fmx-tv-v3`), and embedded primitives (`@checked_*`/`@saturating_*`/`@wrapping_*`, `@bitfield` + `@mmio`, bounded `loop(max = N)`).
  - Verified ecosystem proofs, userland wheels, and bare-metal kernel modules are counted live in the SSOT snapshot below: [`fermix-formal`](https://github.com/fermix-lang/fermix-formal) (zero `sorry`, `nanoda` verified), [`fermix-wheels`](https://github.com/fermix-lang/fermix-wheels), and [`fermix-os`](https://github.com/fermix-lang/fermix-os) M0–M4 (`ACPI/APIC SMP`, `VirtIO-blk`, `CapTable`, `Ring-3 ELF64`, `IsolationDomain` `"FMX1"` live driver hot-upgrade, capability `VFS/FMXFS001` & Shell, Ventoy-bootable UEFI Live ISO with GOP framebuffer + xHCI HID + 4P+4LPE hybrid scheduler; the `4P+4LPE` path is additionally covered by symmetric fallback validation under QEMU OVMF).
- **Now — merged on `main` since `v1.0.0-beta.1`**:
  - `fermix#160` monotonic-prefix protocol witness tables (PWT) for ABI `v1.0.0-beta.2` hardening.
  - `fermix#162` stripped Stage-1 release binary at `690.36 KiB` (within the `768 KiB` budget).
  - `fermix#163` `@export` elastic generic VWT dictionary (resilient generics).
  - `fermix-formal` has grown to 38 `.lean` modules.
- **Next**: Self-hosted `fmt` & JSON-RPC `lsp` + enhanced VS Code extension, and UEFI desktop/CJK terminal polish.
- **Later**: Structured async & networking I/O, DWARF/PDB debugging, package supply-chain lockfiles, and independent native backends (`x86_64` / `ARM64` / `WebAssembly`).

## Community & Contributing

<!-- AUTO:START -->
<!-- Generated by scripts/sync_org_profile.py — do not edit inside the markers. -->

### Live Signals · Open Community Work

#### Ecosystem Live Snapshot (SSOT)

- **Release & Compiler ABI**: `v1.0.0-beta.1` · `ABI v1.0.0-beta.1 (1.0.0-beta.1)` (`"FMX1"`) · `2` Stage-1 stdlib modules (`bootstrap/stage1/stdlib_*.fmx`)
- **Formal Proofs (Lean 4)**: `38` verified `.lean` modules ([`fermix-formal/FermixFormal/`](https://github.com/fermix-lang/fermix-formal/tree/main/FermixFormal))
- **Pure-Fermix Systems Wheels**: `59` verified wheels ([`fermix-wheels/wheels/`](https://github.com/fermix-lang/fermix-wheels/tree/main/wheels))
- **Bare-Metal Kernel Modules**: `27` pure-Fermix modules ([`fermix-os/kernel/src/`](https://github.com/fermix-lang/fermix-os/tree/main/kernel/src))

#### Community Discussions

- [fermix#63 — Performance Optimization Hub · 性能优化追踪总览](https://github.com/fermix-lang/fermix/discussions/63) · `General`
- [fermix#33 — Roadmap & Public TODO · 项目路线图与公开待办](https://github.com/fermix-lang/fermix/discussions/33) · `Announcements`


_Refreshed automatically from GitHub Discussions & Issues across public `fermix-lang` repositories._
<!-- AUTO:END -->

Want to stress-test Fermix with a real systems wheel or contribute to the Stage-1 compiler? Check our [Contributing Guide](https://github.com/fermix-lang/.github/blob/main/CONTRIBUTING.md), [Governance](https://github.com/fermix-lang/.github/blob/main/GOVERNANCE.md), and [Support Guide](https://github.com/fermix-lang/.github/blob/main/SUPPORT.md).

## Sponsorship & Collaboration

Fermix is dual-licensed under **Apache-2.0 WITH LLVM-exception OR MulanPSL-2.0** and remains free and open source. Voluntary sponsorships help fund CI compute and long-term maintenance.

- **Sponsor**: [Ko-fi (USD / PayPal)](https://ko-fi.com/androidpeople) · [Afdian / 爱发电 (CNY)](https://ifdian.net/a/androidpeople)
- **Research, Ecosystem Wheels & Technical Collaboration**: [sumingkai1@outlook.com](mailto:sumingkai1@outlook.com)
- **Research Archive & Maintainer ORCID**: [aiXiv Formal Verification Lab](https://github.com/androidpoeple-research-bot/aixiv-research) · [ORCID 0009-0008-2312-6913](https://orcid.org/0009-0008-2312-6913)

**Organization policies & audit trail**: [Trademark Policy](https://github.com/fermix-lang/.github/blob/main/TRADEMARK.md) · [Security Policy](https://github.com/fermix-lang/.github/blob/main/SECURITY.md) · [Code of Conduct](https://github.com/fermix-lang/.github/blob/main/CODE_OF_CONDUCT.md) · [Doc Tavern Governance SSOT](https://github.com/fermix-lang/.github/blob/main/governance/doc-tavern/README.md)

<details>
<summary>Glossary of abbreviations (VWT, BCE, SSOT, MVS, LP64/ILP32, nanoda, sorry)</summary>

- **VWT (Value Witness Table)** — ABI function table describing how to move, copy, drop, and size a value (used by `"FMX1"` resilient structs).
- **BCE (Bounds-Check Elimination)** — Compiler optimization that removes provably redundant bounds checks while keeping memory safety.
- **SSOT (Single Source of Truth)** — The one mechanically synced source for a fact; ecosystem counts are refreshed from repositories into the AUTO block above.
- **MVS (Mutable Value Semantics)** — Fermix's ownership/borrowing model: values have one owner and exclusive `inout` references cannot overlap, without `'a` lifetimes.
- **LP64 / ILP32** — 64-bit (`long`/pointer 64-bit) and 32-bit (`int`/`long`/pointer 32-bit) data-model ABI targets verified for ABI compatibility.
- **nanoda** — Independent third-party Lean 4 proof checker used to re-verify exported proofs from scratch.
- **sorry** — Lean 4 placeholder marking an unfinished proof; core Fermix proofs contain zero `sorry`.

</details>
