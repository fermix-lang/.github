# Doc Tavern Release Gate & Review Lenses (v2)

## 简体中文

文档酒馆取消主观的「0–5 分自我打分」形式主义，统一采用**二元放行门禁（Pass / Fail）**。改动只有在同时满足以下三项硬门槛时才允许放行：

### 放行门槛（Binary Release Gate · Pass / Fail）

1. **事实核查官零红牌（`07_fact_checker` 一票否决）**：不存在虚构命令、错误符号名、将未合并特性写成已支持、数据缺少实测依据，或误删真实安全不变量。
2. **实证阻塞项清零或建单追踪**：盲审与核查阶段确认的每一项阻塞缺陷均已在当前 PR 中修复，或显式转为公开追踪 Issue（标注 `human:architecture` / `agent:ready`），且仓库确定性 CI / 本地校验全部通过。
3. **双语事实同步（文档类）**：中英文文档保持事实、命令与边界 100% 同步，各自按母语技术写作习惯自然表达，拒绝生硬机翻。

### 评审观察维度（参考镜头，不打分）

以下维度用于提示评审关注点，不要求逐项打分：

- **可读性与去黑话**：入口页能否让新访客快速理解定位与上手路径，避免首屏堆砌内部代号与未解释缩写。
- **硬核公信力与实证诚实**：边界、代价、前提与「已验证能力 vs 未来规划」是否坦诚清晰。
- **Diátaxis 象限纯净度**：文档是否符合自身象限职责（Landing / Tutorial / How-to / Reference / ADR）。
- **CI/CD 与测试熵减**（当 `08` 激活时）：是否避免「只加不减」的重复步骤与碎片化测试。
- **元治理一致性**（治理/控制面文档）：跨文件规则是否保持单一真源，避免矛盾副本或过期例外。

---

## English Release Gate (v2)

Doc Tavern uses a **binary Pass / Fail release gate** rather than subjective 0–5 self-scoring. An audited change passes only when all three hard conditions hold:

1. **Zero Fact-Checker Vetoes (`07_fact_checker`)**: No invented commands, wrong symbol names, unshipped features presented as shipped, ungrounded metrics, or dropped safety invariants.
2. **Verified Blockers Resolved or Tracked**: Every verified blocking defect is either fixed in the diff or explicitly tracked in a follow-up GitHub Issue (`human:architecture` / `agent:ready`), with deterministic repository checks passing.
3. **Bilingual Factual Parity (Docs)**: Chinese and English documentation stays 100% factually aligned on commands, symbols, and boundaries while reading naturally in each language.

Reviewers use Clarity & Jargon Hygiene, Technical Credibility & Empirical Honesty, Diátaxis Structural Purity, CI/Test Entropy Hygiene, and Meta-Governance Consistency as qualitative lenses—without numeric scoring theater.
