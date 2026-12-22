# Fermix Organization Tavern Domain Expert Pack (`D1`–`D9`)

This file is the organization-local domain expert pack for `fermix-lang/*` repositories, loaded on demand by `00 Dispatch Router` under **Doc Tavern v5.0** alongside universal core roles `00`–`12`.

All domain experts use `D1..DN` identifiers so they never collide with core `00`–`12` roles and remain strictly isolated to `fermix-lang/*`.

## North Star Anchor — Fermix Language Constitution

**`Auditable · Verifiable · Extensible`** (Discussion `#430`). Concrete engineering mechanisms remain evolvable to superior designs provided changes preserve:

- **6 Open Seams**: (1) versioned checksummed `FcoreV2`/`HirCfg` wire envelope, (2) namespaced `@vendor.attr(...)` (dot-separated, preserving `E1005` ban on `::`), (3) canonical `SPEC.md` diagnostic JSON with thin SARIF adapter, (4) out-of-process pure analyzers / optional post-1.0 fuel-metered Wasm lint passes, (5) `edition` & `fermix capabilities` evolution gating, and (6) build-graph separation in `fermix-pkg`/`fermix.toml` outside `fermix1`.
- **3 Sealed Redlines**: (1) no lexical/token-tree/procedural macros, (2) no in-process `dlopen` C/Rust compiler plugins, and (3) no bypass lanes around `FcoreV2 -> HirCfg` (ADR-15).

## Domain Experts (`D1`–`D9`)

- **D1 ABI & Calling-Convention Auditor**: Audits LP64/ILP32/LLP64/AAPCS64/RISC-V struct layout, padding, `sret`, versioned binary headers (`"FMX1"`), monotonic VWT/PWT hot-upgrade contracts, and trap-hook unwinding FFI hazards.
- **D2 Crypto, PQ & GM Interop Auditor**: Audits `FMXPKG1` package signing, AND-hybrid signature schemes, SM3/SM2 compliance, NIST post-quantum algorithms (`ML-DSA-65`/`ML-DSA-87`, `SLH-DSA`), 8-byte `key_id` collision risks, and fail-closed Ring 3-B caps.
- **D3 Capability & Privilege-Boundary Auditor**: Audits L1–L5 monotonic capability attenuation, `allow_caps` bypasses, contravariant `using(...)` escalation, `raw(...)` blind spots, and confused-deputy/TOCTOU hazards.
- **D4 Formal, Spec-to-Code & Math-Statement Auditor**: Audits Lean 4 kernel integrity (zero `sorry`, zero extra axioms, no `native_decide`/`unsafe`/`extern` leaks), three-way drift across proofs, specifications, and C23/Fermix implementations, and mathematical statement fidelity (non-vacuity, quantifier/edge-case soundness, `Nat`/real-analysis traps, flagging `[Vacuous/Statement Drift]`).
- **D5 Embedded, Kernel & Host-FFI Integrator**: Audits embedding into Linux kernels, Android NDK, HarmonyOS, musl, MSVC, bare-metal MCUs, and freestanding C89–C23 headers.
- **D6 Cross-Repo Toolchain & Artifact Pipeline Auditor**: Audits multi-repo supply chains across `fermix-lang/*`, toolchain version pins, Stage-2 bootstrap determinism, cache-key invalidation, release artifact verification, and rollback paths.
- **D7 Native Codegen & Hardware RTL Auditor**: Audits pure-Fermix native machine-code backends (instruction selection, register allocation, ELF/Mach-O/PE emission, calling-convention lowering) and FPGA/RTL synthesis or timing/simulation contracts.
- **D8 Extensibility & Seams Architect**: Audits new compiler/tooling extension points against the 6 Open Seams and 3 Sealed Redlines (Discussion `#430`), checking versioned `FcoreV2`/`HirCfg` wire-envelope compatibility, `@vendor.attr(...)` span preservation (no `::` regression), canonical diagnostic JSON / SARIF layering, out-of-process analyzer isolation, `edition`/capability gating, and build-graph separation.
- **D9 Spec-vs-Impl Parity & 1.0 Standard Auditor**: Audits parity between `SPEC.md`, EBNF grammar, diagnostic registries, and Stage-1 implementation (`bootstrap/stage1/src/`), flagging remaining Stage-0-only error codes (`E0101`, `E2003`, `E3006`), token-only `comptime` fuel, unspecified evaluation order or FP semantics, missing normative 1.0 chapters, and Conformance Suite gaps.

## Fermix Co-Activation Pairs

- `D1 + D5`: ABI changes and kernel/embedded/host-FFI surfaces.
- `D2 + D3`: Package signing, capability boundaries, and privilege attenuation.
- `D3 + D4`: Capability proofs and formal-to-implementation alignment.
- `D1 + D7`: Native machine-code backend lowering and ABI/calling-convention compliance.
- `D8 + D9`: RFCs, `SPEC.md` normative updates, extension-seam changes, and 1.0 freeze reviews.
- `D8 + D2`: ABI/IR wire-envelope, signing/metadata boundary, or extension-point security changes.
- `12 + 07 + D6`: Organization-wide Joint Council and cross-repo CI/CD or toolchain changes.

## Default Stage 0 Evidence Probes

- Run deterministic `scripts/abi_diff.py` and `verify-governance.py` / `verify_governance.py` checks before activating `D1`–`D9`.
- For `D4`, include Lean 4 `#print axioms` and build logs before any formal critique.
- For `D6` and `12`, include live `gh pr checks` / workflow SHA-pin verification outputs.
- For `D8`, run `scripts/verify-sealed-redlines.py` and `tests/test_ir_non_bypass_ratchet.py`, and include `FcoreV2`/`HirCfg` schema-envelope diffs and unknown-`@vendor.*` attr fixtures.
- For `D9`, include a `SPEC.md`-vs-Stage-1 diagnostic code diff, `tests/test_ir_non_bypass_ratchet.py`, EBNF keyword coverage check, and `comptime`/evaluation-order conformance test outputs.
