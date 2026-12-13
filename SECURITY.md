# Security Policy

Fermix is a systems programming language whose core promise is zero-UB defaults, memory safety, and zero-data-race concurrency across C23 and zero-`unsafe` Rust boundaries. Security and soundness vulnerabilities are taken seriously and handled privately.

## Reporting a Vulnerability

- **Preferred:** use GitHub Private Vulnerability Reporting on the affected repository (for example, [`fermix-lang/fermix`](https://github.com/fermix-lang/fermix/security)) under the **Security** tab.
- **Alternative:** email [sumingkai1@outlook.com](mailto:sumingkai1@outlook.com) with a subject starting with `[SECURITY]`.
- **Do not** open public issues, discussions, or pull requests that disclose an unpatched vulnerability.

Please include the affected repository and commit SHA, a minimal `.fmx` or host-code reproduction, and a brief impact assessment.

## In Scope

- Soundness bugs in the MVS borrow/aliasing checker, `Drop` schedule, `Send` / `Spawn` concurrency checks, `raw(Mem|Asm|FFI)` capability enforcement, or interval/bounds proofs that enable memory corruption or data races in safe Fermix code.
- Codegen or resilient `"FMX1"` ABI bugs causing out-of-bounds access, use-after-free, or ABI mismatch across C23 / Rust FFI boundaries.
- Supply-chain, seed integrity (`bootstrap/seed/fermix1.c`), installer (`install.sh`), or GitHub Actions CI/CD vulnerabilities across any `fermix-lang` repository.

## Out of Scope

- Intentional memory unsafety inside explicit `raw(Mem)` / `raw(Asm)` / `raw(FFI)` blocks where caller invariants are violated.
- Denial of service via pathological compile-time inputs without arbitrary code execution or memory corruption.

## Response & Supported Versions

We aim to acknowledge reports within 3 business days and coordinate a disclosure timeline once a fix is verified. Security fixes target the current `main` branch and latest Stage-1 self-hosting seed.
