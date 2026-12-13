# fermix-lang / `.github`

Organization control plane for **[fermix-lang](https://github.com/fermix-lang)** — bilingual organization landing pages, org-wide community health defaults, and live-signal profile sync automation.

## Contents

| Path | Purpose |
| --- | --- |
| [`profile/README.md`](profile/README.md) · [`profile/README.zh-CN.md`](profile/README.zh-CN.md) | Bilingual organization landing page with daily synced Discussions & Help-Wanted Issue signals |
| [`GOVERNANCE.md`](GOVERNANCE.md) · [`CONTRIBUTING.md`](CONTRIBUTING.md) · [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md) · [`SECURITY.md`](SECURITY.md) · [`SUPPORT.md`](SUPPORT.md) | Organization-wide community health and governance defaults inherited across `fermix-lang` repositories |
| [`FUNDING.yml`](FUNDING.yml) · [`PULL_REQUEST_TEMPLATE.md`](PULL_REQUEST_TEMPLATE.md) | Org-wide sponsorship links and bilingual PR template defaults (plain `## 简体中文` heading before `## Summary`) |
| [`scripts/sync_org_profile.py`](scripts/sync_org_profile.py) · [`scripts/verify_governance.py`](scripts/verify_governance.py) | Zero-runtime-dependency Python 3 profile sync engine and repository governance gate |
| [`.github/workflows/`](.github/workflows/) | SHA-pinned CI verification (`ci.yml`) and daily profile signal refresh (`org-sync.yml`) |

## Local Verification

```bash
uv run --with ruff --with mypy ruff check scripts tests
uv run --with ruff --with mypy mypy scripts tests
python3 scripts/verify_governance.py
python3 -m unittest discover -s tests -v
python3 scripts/sync_org_profile.py --offline --dry-run
```

## Repositories

- **[fermix-lang Organization](https://github.com/fermix-lang)** — Organization overview
- **[fermix-lang/fermix](https://github.com/fermix-lang/fermix)** — Fermix language specification, self-hosted Stage-1 compiler, zero-Rust C23 seed, stdlib, and resilient ABI
- **[fermix-lang/fermix-wheels](https://github.com/fermix-lang/fermix-wheels)** — GNU-style userland & systems software wheels decoupled via `TOOLCHAIN.toml`
- **[fermix-lang/fermix-os](https://github.com/fermix-lang/fermix-os)** — Standalone bare-metal `x86_64` operating system kernel written in Fermix (QEMU CI)
- **[fermix-lang/fermix-formal](https://github.com/fermix-lang/fermix-formal)** — Formal Lean 4 metatheory & memory-safety proofs for Fermix

## License

Dual-licensed under either of:

- Apache License, Version 2.0 ([LICENSE](LICENSE))
- Mulan Permissive Software License, Version 2 ([LICENSE-MULAN](LICENSE-MULAN))
