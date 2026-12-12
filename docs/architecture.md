# ScholarTrace 架构与主控循环（v0.2）

> 本文描述 2026-12 骨架之后的 agent 结构，供课程报告“系统设计”一节引用；
> 具体字段定义见 `docs/schemas.md`，接口约束见 `TASK.md` §7–§9。

## 1. 目标与边界

- 目标：输入一位学者的代表作，检索其**后续引用**，逐篇核验引用用途与引用者身份，
  输出可回查原文的中文报告。
- 非目标：不做综合影响力评分、不把参考文献当后续引用、不训练模型。

## 2. 分层

```
CLI (research/resume/dashboard/report ...)
  └─ pipeline: 组装 ToolContext + ToolRegistry + LLM + Store
       └─ core.Controller  ←→  tools/*（16 个工具）
            ├─ providers/*  OpenAlex / Semantic Scholar / ORCID / Unpaywall / HTTP
            ├─ research/*   消歧、代表作、候选引用、全文、规则分类、身份核验
            ├─ schemas/*    Pydantic 数据契约（TASK.md §7）
            └─ storage/*    outputs/runs/<run_id>/ 读写
```

依赖方向：`cli → core → tools → research → providers`；`schemas/storage` 被任意层引用；
`reporting` 只读已核验的 evidence/claims，不回写研究状态。

## 3. 主控循环（Controller）

每轮：

1. 组装精简状态 `context`：阶段、目标学者、代表作、候选引用（全部）、文档、
   证据（含 `reason`）、claims、authors、上一步 observation 摘要、预算。
2. 只给出当前阶段的合法工具 schema（`ToolSpec.stages` 过滤）。
3. 模型返回 `{action, target_id, arguments, reason, expected_result}`；程序校验：
   - action 必须是当前阶段工具；
   - arguments 必须是工具 schema 的合法子集；
   - 非法时有界重试，超过 `max_retries` 停止并写 `invalid_model_output`。
4. 执行工具：工具**只返回数据**（documents/evidence/gaps/updates），
   由 Controller 统一合并进 `ResearchState`；模型不能直接改写已核验事实。
5. 扣预算（步数/LLM 调用/检索调用），把 Decision 与 ToolCall 写入 jsonl；
   每步落 `checkpoint.json`（可 `resume`）。
6. 终止：`finish`、预算耗尽、工具无进展超过阈值。

## 4. 工具与阶段

| 阶段 | 工具 |
| --- | --- |
| 消歧 | `search_author` `verify_author` |
| 代表作 | `search_publications` `select_papers` |
| 候选引用 | `collect_citations` |
| 全文 | `find_open_version`（可在引用阶段提前用） |
| 引用核验 | `match_reference` `locate_citation` `expand_context` `classify_citation` |
| 身份核验 | `verify_scholar`（引用分析/合成阶段也可调用） |
| 结论/收尾 | `add_claim` `revise_claim` `reject_evidence` `mark_unknown` `finish` |

所有工具带幂等/去重保护：已下载文档不再重复下载、同一 `(document, citation)`
已有证据不重复定位、已分类证据不重复分类、失败缺口写入 gap 后跳过重试。

## 5. 证据链

```
citation (citing_paper_id, cited_paper_id)
  → document (local PDF, sha256, parser, parse_status)
    → evidence (quote, page, offsets, reference_marker, types, sentiment, included, reason)
      → claim (text, evidence_ids)
```

- `quote` 之间按页内偏移定位，报告可回查；`included=True` 授予两类证据：
  ①评价词已确认指向本代表作的明确正面评价；②直接采用/扩展/复用数据或代码。
  仅“对比/理论”或泛泛并列提及不计入。
- 规则分类 `research/classify.py` 始终可用（离线回退）；`classify_citation`
  优先让同一模型给出分类，失败自动回退规则，两条路径都写 `reason`。
- 分类之后再过精度守卫：`positive_evaluation` 要求评价词指向代表作、未被否定/降格，
  且代表作不是“被比较/被击败”的对象；`ambiguous_attribution` 处理并列引用过多。
  正面评价细分为 `citer_evaluative` / `comparison_positive` / `reported_result` /
  `weak_evaluative`，弱评价记 positive 但不纳入结论。
- `research/synthesis.py` 在收尾时把证据合成 claim（确定性、编号 claim-NNNN）：
  运行规模、每篇代表作汇总、每条纳入证据、身份核验各一条；无证据的代表作只写
  “本次未定位到”，不写成“没有影响”。`claim_problems` 校验证据编号真实存在。

## 6. 数据源与限流

- OpenAlex：主数据源（作者/作品/引用/开放获取链接）。
- Semantic Scholar：候选引用与 `openAccessPdf` 兜底；匿名限流严格（429）。
- Unpaywall：DOI → OA PDF。
- ORCID：身份核验（机构/职位）。
- 课程 LLM 网关：每 key 每分钟 10 次请求，客户端按 `Retry-After` 等待重试；
  预算中单独记录 `search_calls`/`llm_calls`，报告可据此说明覆盖边界。

## 7. 已知限制

1. 数字引用风格（`[12]`）需先 `match_reference` 解析参考文献列表；
   当前实现按标题/作者年份评分匹配，长尾缩写仍可能失败。
2. 开放全文覆盖率有限：出版商版墙、扫描件、无 OA 链接的论文会进入
   `FULLTEXT_UNAVAILABLE` 缺口，报告中标注为“未知”而非“不存在”。
3. 规则分类对短引用句的用途判断保守；LLM 分类可读上下文但受提示词与采样影响。
4. 报告中的“知名学者”结论仅来自 `verify_scholar` 的官方来源核验；高 h-index
   只是“候选”，头衔必须来自 ORCID 雇佣记录或官方页面，核验不到记 `insufficient`
   并写入 `scholar_verification.json`。
5. 正向评价守卫偏保守：以编号引用（`[138]`）且句中无作者-年份线索的句子，
   即使确实是正面评价也会降为 neutral；这类句子需要在正式运行中人工复核。
6. 单次运行的证据精度复核见 `docs/evidence_review.md`；正式 run 需按同口径
   抽查 ≥20% 证据。
