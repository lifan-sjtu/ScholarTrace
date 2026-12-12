# 数据契约（Pydantic v2）

对应 `src/scholartrace/schemas/`。所有模型继承 `SchemaBase`
（`extra="forbid"`：多一个字段就报错，防止契约漂移）。

## 实体与必填字段

| 模型 | 文件 | 必填字段 | 关键约束 |
| --- | --- | --- | --- |
| `Author` | `author.py` | `author_id`, `name` | ORCID 格式 `0000-0000-0000-000X`；`affiliations`/`sources` 去重 |
| `Paper` | `paper.py` | `paper_id`, `title` | `year` 1800–2100；`doi` 自动去掉 `https://doi.org/` 前缀 |
| `Citation` | `citation.py` | `citation_id`, `cited_paper_id`, `citing_paper_id`, `source` | `reference_status` 默认 `unknown` |
| `Document` | `document.py` | `document_id`, `paper_id` | `sha256` 必须是 64 位小写十六进制 |
| `Evidence` | `evidence.py` | `evidence_id`, `citation_id`, `document_id` | 状态为 `verified` 时必须有 `quote`，且 `page` 或 `offsets` 至少一个 |
| `ScholarVerification` | `verification.py` | `author_id` | 状态为 `verified` 时必须有 `source_excerpt` |
| `EvidenceGap` | `gap.py` | `gap_id`, `target_id`, `type` | `priority`/`attempts` ≥ 0 |
| `Decision` | `decision.py` | `decision_id`, `step`, `stage`, `action` | 每次决策都记录 `budget_before/after` |
| `Claim` | `claim.py` | `claim_id`, `text` | 默认 `not_checked`；空证据的结论不得标 `verified` |
| `RunManifest` | `run.py` | `run_id`, `created_at`, `mode` | `mode` 只能是 `full` / `baseline` |

## 枚举（受控词表）

- `IdentityStatus`：verified / ambiguous / unknown
- `ReferenceStatus`：matched / ambiguous / unmatched / unknown
- `ParseStatus`：pending / parsed / failed
- `CitationType`：background / theory / method_adoption / dataset_reuse / code_reuse / method_extension / comparison / other
- `Sentiment`：positive / negative / neutral / mixed / unknown
- `Evidence.evaluation_kind`：`citer_evaluative`（引用论文明确评价）、
  `comparison_positive`（outperform/improve/superior 等比较优势）、
  `reported_result`（achieved state-of-the-art / best results 等结果转述）、
  `weak_evaluative`（useful/helpful 等弱评价，记 positive 但不纳入结论）
- `VerificationStatus`：verified / insufficient / fulltext_missing / parse_failed / not_checked
- `GapType`：author_ambiguity / coverage_insufficient / fulltext_unavailable / reference_ambiguous / semantic_unclear / scholar_unverified / claim_unsupported / other
- `GapStatus`：open / resolved / exhausted
- `WorkflowStage`：input / author_disambiguation / representative_selection / citation_discovery / fulltext_acquisition / citation_analysis / scholar_verification / synthesis / reporting / done

枚举值就是落盘字符串，新增取值必须同步 TASK.md 与本文件。

## 三条硬性不变量

1. **无正文不 verified**：`Evidence.verification_status == verified` 时
   `quote` 非空且 `page` 或 `offsets` 存在，否则 Pydantic 直接拒绝。
2. **缺失即 null**：未知字段留 `None`，不写 `0`、`"unknown"` 字符串或猜测值。
3. **可复现**：`RunManifest` 记录 `config_digest`（配置文件 sha256）与
   `git_commit`；同一配置应能重放同一运行。

## 示例

```json
{
  "evidence_id": "ev-0042",
  "citation_id": "cit-0007",
  "document_id": "doc-0012",
  "quote": "We adopt the contrastive objective of Wang et al. (2019).",
  "context": "Section 3.1 Method",
  "page": 4,
  "offsets": [1820, 1881],
  "citation_types": ["method_adoption"],
  "sentiment": "positive",
  "evaluation_kind": "citer_evaluative",
  "verification_status": "verified",
  "included": true,
  "reason": "正文明确写出采用其对比学习目标"
}
```

## 工具（ActionName）与数据流

16 个工具对应 `ActionName` 枚举，落在 `WorkflowStage` 白名单内：

| 工具 | 作用 | 主要产出 |
| --- | --- | --- |
| `search_author` / `verify_author` | 同名作者检索与身份核验（ORCID/机构交叉） | `Author`、`author_candidates.json` |
| `search_publications` / `select_papers` | 发表记录与代表作选择（被引降序 + 时间窗） | `Paper` |
| `collect_citations` | 收集每篇代表作的后续引用（OpenAlex/S2） | `Citation`、`citing_works.json` |
| `find_open_version` | 开放全文获取（OpenAlex OA / Unpaywall）与 PDF 解析 | `Document` |
| `match_reference` / `locate_citation` | 数字引用标记匹配与正文引用句定位 | `Evidence`（quote/page/offset） |
| `expand_context` | 扩大引用句上下文 | `Evidence.context` 更新 |
| `classify_citation` | 引用用途与倾向分类（规则基线，接 LLM 后覆盖） | `Evidence` 更新 |
| `verify_scholar` | 知名学者头衔核验（官方主页） | `ScholarVerification` |
| `add_claim` / `revise_claim` | 用已核验证据登记、收紧或拆分结论 | `Claim` |
| `reject_evidence` | 剔除以错误前提/不相关证据（保留审计） | `Evidence` 更新 |
| `mark_unknown` / `finish` | 记录未知缺口、结束运行 | `EvidenceGap` / 停止原因 |

所有工具返回“观察”，由控制器 `_apply` 合并进状态；`data["updates"]` 用于对既有实体做
受控 patch（patch 必须通过原 Pydantic 模型校验），工具不得直接改状态。
