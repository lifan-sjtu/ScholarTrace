# 对《代码问题与修复方向》的逐条回应

> 审查建议日期：2026-12-14
> 回应日期：2026-12-14
> 结论：P0 建议大部分成立，已修复并补测试；P1/P2 中部分已实现，部分受外部依赖限制。

## 1. P0 问题

### 2.1 阶段预算耗尽可能越界

**判定：成立，已修复。**

- 原代码在 `REPORTING` 终末阶段仍访问 `index + 1`，可能 `IndexError`；
- 现在显式判断终末阶段：
  - 记录 `budget_exhausted_in_terminal_stage:<stage>`；
  - 写入一条 `budget_exhausted` 决策；
  - 设置 `finished=True`，不再越界；
- 新增测试 `test_terminal_stage_budget_does_not_index_error`。

### 2.2 续跑后结论可能过期

**判定：成立，已修复。**

- `Claim` 增加 `source` 字段：`auto` / `model` / `human`；
- `ensure_claims()` 现在按最新证据重建 `auto` 结论；
- `model` / `human` 结论保留并重新编号；
- `AddClaimTool` 写入 `source="model"`；
- 新增/更新测试 `test_ensure_claims_keeps_model_claims`。

注意：历史 run 中的旧 claim 没有显式 source，会按默认 `auto` 处理；重新生成报告时会被自动结论替换。新 run 不受影响。

### 2.3 结论校验不足

**判定：成立，已做结构化修复；语义校验仍需人工。**

`claim_problems()` 现在检查：

- evidence_id 是否存在；
- 证据是否 `verified`；
- 有证据编号时是否至少一条 `included=True`；
- `verified` 结论是否没有证据编号。

新增测试 `test_claim_problems_rejects_unverified_and_unsupported`。

未自动解决的部分：

- “比较”被误判为“采用”；
- 证据语义是否真的支持结论。

这两类仍需人工复核，报告中应标注。

### 2.4 论文核查数量与证据条数混用

**判定：成立，已修复。**

- 原策略按 evidence 条数消耗 `fulltext_checks_per_paper`；
- 现在按 `(代表作 ID, 引用论文 ID)` 去重计数；
- 同一篇引用论文产生 3 条证据，只消耗 1 次论文核查预算；
- 新增测试 `test_fulltext_budget_counts_papers_not_evidence_rows`。

## 2. P1 问题

### 2.5 规则策略硬编码预算

**判定：成立，已修复。**

- 新增配置 `selection.fulltext_per_paper_cap`（默认 8）和 `selection.min_documents`（默认 12）；
- 策略不再使用 `min(8, ...)` / `max(12, ...)` 硬编码；
- 新增边界测试 `test_fulltext_budget_bounds`（1、50、200 合法；0、51 非法）。

### 2.6 恢复阶段判断过于粗略

**判定：成立，已修复。**

- 原来“只要有文档就进入 citation_analysis”；
- 现在文档数少于 `min(8, 候选数)` 时回到 `fulltext_acquisition`；
- 新增测试 `test_infer_stage_returns_to_fulltext_when_only_one_document`。

### 2.7 历史运行恢复语义不清晰

**判定：成立，已修复关键语义。**

- `RunManifest` 新增 `resumed_from`、`previous_stop_reason`；
- `ResearchState` 新增 `previous_stop_reason`；
- `load_state()` 从旧 manifest 读取上一次停止原因，不再静默丢失；
- `resume` 会记录从哪个 run 恢复以及上次为什么停止；
- 新增测试 `test_load_state_preserves_previous_stop_reason`。

仍建议后续在 `Document`/`EvidenceGap` 上增加 pending/running/success/failed 状态，
但续跑的“上一次停止原因”已经不再丢失。

## 3. 研究方向建议

### 3.1 候选引用排序

**判定：建议合理，已实现分层抽样。**

- 新增 `selection.candidate_strategy: cited|mixed`；
- `mixed` 支持 `candidate_relevance` / `candidate_cited` / `candidate_recent` / `candidate_random` 配额；
- 相关性用标题词重叠，高被引按 `cited_by_count`，近期按年份，随机固定种子；
- 剩余名额按被引补齐；
- `configs/wang_rui.yaml` 已切换为 `mixed`（20/10/10/5，剩余按被引补齐）；
- 新增测试 `test_select_citation_works_mixed_quota_and_cited_default`。

高影响力作者配额尚未实现，因为需要额外作者 h-index 查询；当前用相关性/高被引/近期/随机四层。

### 3.2 证据获取与定位

**判定：方向正确，部分已实现。**

已实现：

- OpenAlex / Unpaywall / arXiv / S2 开放全文；
- S2 citation contexts 兜底；
- DOI 优先的参考文献匹配；
- 章节/动作主语/正面评价守卫。

未实现/受阻：

- GROBID 真实验证（镜像站 EOF）；
- OCR/扫描版；
- 多栏 PDF 的版面恢复。

### 3.3 Agent 自主决策

**判定：已有真实决策，对照实验已补做。**

同配置规则基线 `baseline-22` vs LLM Agent `formal-22`：

| 指标 | baseline-22（规则） | formal-22（Agent） |
|---|---:|---:|
| 全文 | 16 | 24 |
| 正文证据 | 16 | 20 |
| verified | 15 | 19 |
| 纳入正向 | 0 | 1 |
| 有证据的代表作 | 3/3 | 3/3 |
| 身份核验 | 0 | 5 |

Agent 在相同 150 候选预算下多拿到 8 篇全文、4 条证据，并多发现 1 条采用证据。
样本仍只有一次运行，不能据此断言 Agent 一定优于规则基线。

已有：

- locate 失败 → match_reference；
- 低产出代表作换选；
- verify_scholar；
- 覆盖不足拒绝 finish；
- 停滞保护。

未完成：

- 与固定规则基线的同预算对照实验；
- 决策前/后状态的完整对比表。

### 3.4 评价数据不足

**判定：成立，已扩充并准备人工抽检。**

- 标注从 120 条扩到 **200 条**；
- adoption 正例从 11 条扩到 **40 条**；
- positive 22 条、negative 5 条；
- 生成 `data/evaluation/human_confirm.csv`，抽取 30 条供人工确认；
- 仍不是人工 gold，报告需写明“AI 复核 + 人工抽检”。

## 4. P2 工程维护性

| 建议 | 状态 |
|---|---|
| 拆分 `tools/builtin.py` | 未做（约 78KB，风险较高） |
| 拆分 `cli.py` | 未做（约 42KB） |
| 增加 mock provider 集成测试 | 部分：现有测试多为 fake client |
| 增加 ruff/mypy | ruff 已完成并通过；mypy 未加 |
| 密钥/日志/提示词注入检查 | 已检查：`.env` 未跟踪，提示词已加不可信数据规则，PDF 有大小上限 |

## 5. 已完成的回归测试

- `test_terminal_stage_budget_does_not_index_error`
- `test_ensure_claims_keeps_model_claims`
- `test_claim_problems_rejects_unverified_and_unsupported`
- `test_fulltext_budget_counts_papers_not_evidence_rows`
- `test_infer_stage_returns_to_fulltext_when_only_one_document`

当前测试全部通过，`ruff check src tests scripts` 全部通过。

## 6. 仍建议优先处理

1. 人工复核最终 run，至少抽查 20%；
2. 扩充 adoption 正例到 40–50 条；
3. GROBID 真实验证；
4. 与固定规则基线做同预算对照；
5. 拆分 `cli.py` / `builtin.py`，引入 mypy；
6. 完成课程设计报告/PPT/干净环境复现。
