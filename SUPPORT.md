# Getting Support in `fermix-lang`

<h3>English | <a href="#简体中文">简体中文</a></h3>

To keep triage fast across the Fermix compiler and real-world wheel repositories, please route questions, proposals, and engineering reports to the right place:

| Topic | Where to Go |
| --- | --- |
| Language design, Q&A, ideas, or wheel proposals | [fermix-lang/fermix Discussions](https://github.com/fermix-lang/fermix/discussions) |
| Compiler bugs, Stage-1 self-hosting issues, or minimal reproductions uncovered while building real wheels | [fermix-lang/fermix Issues](https://github.com/fermix-lang/fermix/issues) |
| Pure-Fermix systems wheels, test vectors, and cross-repo dogfooding harness | [fermix-lang/fermix-wheels Issues](https://github.com/fermix-lang/fermix-wheels/issues) |
| Bare-metal OS kernel, boot chain, and QEMU verification | [fermix-lang/fermix-os Issues](https://github.com/fermix-lang/fermix-os/issues) |
| Lean 4 formal proofs & metatheory | [fermix-lang/fermix-formal Issues](https://github.com/fermix-lang/fermix-formal/issues) |
| Organization profile wording, community health defaults, or profile sync automation | [fermix-lang/.github Issues](https://github.com/fermix-lang/.github/issues) |
| Soundness or security vulnerabilities (private disclosure) | [Security Policy](https://github.com/fermix-lang/.github/blob/main/SECURITY.md) or [sumingkai1@outlook.com](mailto:sumingkai1@outlook.com) |
| Sponsorship, research collaboration, or ecosystem partnerships | [sumingkai1@outlook.com](mailto:sumingkai1@outlook.com) |

### Newcomer question checklist

Before posting, please include these three items so maintainers can reproduce and answer quickly:

1. **Goal**: what are you trying to build or run (for example, a first `.fmx` program, a C/Rust integration, or a wheel)?
2. **Exact reproduction**: the smallest `.fmx` file or command line, plus the full error output.
3. **Environment**: operating system, host C compiler (`gcc`/`clang`/`zig cc`), `fermix version`, and the commit SHA or release tag you used.

---

<h2 id="简体中文">获取 `fermix-lang` 社区支持</h2>

为了让编译器与真实系统轮子仓库的答疑、提案和缺陷报告更快分流，请按场景选择对应入口：

| 你想做什么 | 去哪里 |
| --- | --- |
| 刚接触 Fermix，想装起来跑第一个程序 / 提问 | [fermix-lang/fermix 仓库](https://github.com/fermix-lang/fermix)（先看 README 的 Quick Start）与 [Discussions](https://github.com/fermix-lang/fermix/discussions) |
| 讨论语言设计、提想法、发起真实轮子提案 | [fermix-lang/fermix Discussions](https://github.com/fermix-lang/fermix/discussions) |
| 报告编译器 Bug、Stage-1 自举问题或造轮子时的最小复现 | [fermix-lang/fermix Issues](https://github.com/fermix-lang/fermix/issues) |
| 纯 Fermix 系统轮子、测试向量与跨仓压测工具 | [fermix-lang/fermix-wheels Issues](https://github.com/fermix-lang/fermix-wheels/issues) |
| 裸机内核、引导链与 QEMU 回归测试 | [fermix-lang/fermix-os Issues](https://github.com/fermix-lang/fermix-os/issues) |
| Lean 4 形式化证明与元理论 | [fermix-lang/fermix-formal Issues](https://github.com/fermix-lang/fermix-formal/issues) |
| 组织主页文案、社区健康规范或同步自动化 | [fermix-lang/.github Issues](https://github.com/fermix-lang/.github/issues) |
| 发现健全性/安全漏洞（请私下披露） | [安全策略](https://github.com/fermix-lang/.github/blob/main/SECURITY.md) 或发送邮件至 [sumingkai1@outlook.com](mailto:sumingkai1@outlook.com) |
| 赞助、科研合作或生态共建 | [sumingkai1@outlook.com](mailto:sumingkai1@outlook.com) |

### 新手提问清单（发帖前请附上这 3 项）

1. **你想做什么**：例如想跑通第一个 `.fmx` 程序、接入 C/Rust，还是编写一个真实系统轮子？
2. **最小复现**：尽量精简的 `.fmx` 文件或命令，以及完整报错输出。
3. **运行环境**：操作系统、宿主 C 编译器（`gcc`/`clang`/`zig cc`）、`fermix version` 输出，以及你使用的提交 SHA 或发行标签。
