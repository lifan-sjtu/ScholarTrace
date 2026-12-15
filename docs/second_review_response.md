# 第二轮修改建议回应

> 建议日期：2026-12-15；回应日期：2026-12-15。
> 原则：先核对当前代码，已修复的只做回归；能落地的立即改；缺数据/外部依赖的明确标注。

## 1. P0 核心逻辑

| 建议 | 状态 | 说明 |
|---|---|---|
| 最后阶段预算越界 | ✅ 已修复 | 终末阶段记录 `budget_exhausted_in_terminal_stage`，不再 `index+1` |
| 旧 claims 过期 | ✅ 基本修复 | `Claim.source` 区分 auto/model/human，auto 按最新证据重建 |
| 证据 ID 不等于语义支持 | ⚠️ 部分修复 | 已校验 ID、verified、included、verified 无证据；语义蕴含仍需人工 |
| 论文数与证据数混用 | ✅ 已修复 | 按 `(代表作, 引用论文)` 去重计数 |
| 硬编码预算 | ✅ 已修复 | 新增 `fulltext_per_paper_cap` / `min_documents` |
| 恢复阶段仅看集合是否为空 | ✅ 已修复 | 文档不足、待定位组合、未解决缺口都会回到相应阶段 |

### 2.1 结论更新与核验

- 已做：`source` 分离、auto 重建、结构化 grounding 校验。
- 未做：证据版本指纹、Agent 结论自动重验、人工结论过期标记。
- 建议：给 Evidence 增加 `content_hash`，Claim 记录 `evidence_hashes`；本次未改。

### 2.2 状态恢复与异常处理

- 已做：`previous_stop_reason` / `resumed_from`；文档不足时回全文阶段。
- 未做：完整 pending/running/success/retryable_failed/terminal_failed 任务状态模型。
- 建议：后续在 `Document` / `EvidenceGap` 上增加显式状态。

## 2. P0 证据处理

### 3.1 候选引用排序

- 已实现 `candidate_strategy: cited|mixed`；
- `mixed` 支持相关性/高被引/近期/随机配额；
- 未实现建议中的加权公式 `0.35R+0.25A+0.15I+0.10T+0.15F`，因为 A（采用可能性）和 F（全文可得性）在候选阶段没有可靠信号；
- 当前用标题词重叠做 R、被引做 I、年份做 T、随机做探索；A/F 需要额外 API/全文探测，暂不伪造。

### 3.2 全文获取

- 已做：OpenAlex / Unpaywall / arXiv / S2 / 缓存；
- 已做：PDF 大小、`%PDF`、解析状态、失败 gap；
- 未做：按失败原因自动切换工具的完整策略、DOI/标题/作者身份三重核验。

### 3.3 引用定位与可追溯性

- 已有：目标论文 ID、引用论文 ID、引用标记、上下文、章节、页码、偏移、URL、sha256；
- 未做：组合引用逐条归属、跨句边界更严格的验证。

### 3.4 引用分类

- 已有：用途与倾向分开、多标签、理由；
- 未做：置信度校准、采用 vs 赞扬的边界案例扩充。

## 3. P1 Agent 自主研究

- 已有：证据缺口、低产出换选、覆盖不足拒绝 finish、停滞保护；
- 新增：`Decision.decision_source`（llm/rule/system）和 `alternatives`；
- 未做：独立的 `evidence_gap.py` / `task_planner.py` / `evidence_validator.py`；
- 未做：动态预算按“预期信息收益”分配。

## 4. P1 实验与评估

### 5.1 数据集版本

- 已新增 `data/evaluation/dataset_manifest.json`：
  - version 2026-12-15；
  - total 200；
  - adoption 40；
  - positive 22；
  - negative 5；
  - label_source=ai_review；
  - git_commit。
- 120/200 的差异是版本迭代：120 条历史复核 + 80 条 S2 contexts。

### 5.2 人工测试集

- 已生成 `data/evaluation/human_test_set.csv`（46 条，分层抽取）；
- 已生成 `data/evaluation/human_confirm.csv`（30 条抽检）；
- 仍未人工填写，不能称为人工 gold。

### 5.3 对照与消融

- 已做：A 规则基线 `baseline-22` vs E 完整 Agent `formal-22`；
- 未做：B 纯 LLM、C 混合分类、D 增强分类的独立消融；
- 原因：需要可配置的分类/守卫开关，当前未实现。

## 5. 回归测试

新增：

- `test_terminal_stage_budget_does_not_index_error`
- `test_ensure_claims_keeps_model_claims`
- `test_claim_problems_rejects_unverified_and_unsupported`
- `test_fulltext_budget_counts_papers_not_evidence_rows`
- `test_infer_stage_returns_to_fulltext_when_only_one_document`
- `test_load_state_preserves_previous_stop_reason`
- `test_fulltext_budget_bounds`
- `test_select_citation_works_mixed_quota_and_cited_default`
- `test_decision_records_source_and_alternatives`

当前测试全部通过，ruff 全部通过。

## 6. 仍未完成

1. 人工填写 `human_test_set.csv` / `human_confirm.csv`；
2. Evidence 内容哈希与 Claim 证据版本；
3. 完整任务状态模型；
4. 候选排序的 A/F 信号与加权公式；
5. B/C/D 消融实验；
6. `cli.py` / `builtin.py` 拆分与 mypy；
7. 课程设计报告/PPT/干净环境复现。
