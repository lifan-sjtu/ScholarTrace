# 检索型 Agent 源码研读与优化清单

> 目的：把 paper-qa / OpenScholar / open_deep_research / STORM / GROBID / SciCite
> 的做法映射成 ScholarTrace 可落地的改动。仓库快照在 `data/repos/`，commit 见表；
> 引用位置为 `路径:行号`（对应下表快照），结论均基于逐文件阅读。

| 项目 | 快照 commit | 许可证 |
|---|---|---|
| Future-House/paper-qa | `c692d0df` | Apache-2.0 |
| AkariAsai/OpenScholar | `0e9b8fb9` | Apache-2.0 |
| langchain-ai/open_deep_research | `1b7d2e80` | MIT |
| stanford-oval/storm | `fb951af7` | MIT |
| allenai/scicite | `b33a8cd0` | Apache-2.0 |

## 1. 本轮已采纳并实现

### 1.1 每步状态计数（paper-qa）

`data/repos/paper-qa/src/paperqa/agents/tools.py:65` 的 `STATUS_SEARCH_REGEX_PATTERN`
把 `Paper Count / Relevant Papers / Current Evidence` 压成一行状态串，模型每步都
能看到“还差多少”。对应改动：`src/scholartrace/core/controller.py::_context` 现在附带
`context["status"] = "Status: papers=… | candidates=… | documents=… | evidence=… |
classified=… | claims=… | open_gaps=…"`，与原有 `counts`/`pending_pairs` 互补。

### 1.2 引用句必须带“引用语境”（GROBID/SciCite 的启发）

GROBID 的价值在于把“正文句子”与 `<ref target>` 绑定；我们此前只按标题/作者针
命中，容易把章节标题、方法段当成证据。对应改动：

- `research/fulltext.py` 新增 `_CITATION_CUE`（作者-年份、`et al.`、`[n]` 三类），
  没有引用标记的句子直接丢弃；
- 新增 `_sentence_slice()`，把命中缩到 needle 所在的那一句，保留完整句子边界；
- `find_mentions()` 过滤章节编号开头的残句，并在 `locate_citation` 里用
  `_mention_rank()` 排序：评价/采用线索 +3、含标题词 +2、章节标题 −4、过短 −2。

### 1.3 分类时看上下文（OpenScholar 的归因思想）

`data/repos/OpenScholar/src/open_scholar.py:450` 的 `insert_attributions_posthoc`
逐句为生成文本补引用，强调“句子—证据”的显式绑定。对应改动：
`ClassifyCitationTool` 现在把 `quote + [上下文] context` 一起交给模型判断用途，
但**精度守卫仍只看本句**（`positive_supported(quote)` / `ambiguous_attribution(quote)`），
避免上下文里的夸奖被错误归到目标论文。

### 1.5 证据重排（paper-qa `GatherEvidence`）

`data/repos/paper-qa/src/paperqa/agents/tools.py:217-299` 的 `GatherEvidence` 只把
score 最高的若干条回填给模型。对应改动：`LocateCitationTool` 在规则排序后，若同一
引用有 ≥2 个候选句，候选句召回从 `per_needle=1` 提到 `per_needle=3`；调用一次 `complete_json` 让模型从前 3 句里挑“真正讨论/采用/
评价目标论文”的那一句（返回 `{"index", "reason"}`）；模型不可用、返回 -1 或非法
编号时（模型常返回 -1 表示“都只是列举相关工作”）回退规则第一条。选择结果写入工具结果 `selection` 字段（如
`llm_rerank:1 讨论的是目标论文`），随 `tool_calls.jsonl` 留档。

### 1.6 批量/并发获取全文

`FindOpenVersionTool` 现在接受 `paper_ids`（最多 5 篇），先顺序解析开放来源，
再用 `ThreadPoolExecutor(max_workers=3)` 并发下载 PDF，最后顺序解析入库；单篇
调用保持兼容。离线策略也改为每次批量取 3 篇（`llm/policy.py`），减少决策轮次。

### 1.7 分阶段预算（open_deep_research 的 state 迭代上限）

`core/controller.py` 增加 `DEFAULT_STAGE_LIMITS`（author 8 / selection 10 /
discovery 45 / fulltext 50 / analysis 75 / synthesis 15 / reporting 10），可用
`run.stage_limits` 覆盖。某阶段步数超限时写入一条 `advance_stage` 决策并强制
推进到下一阶段，避免 formal-3 那种“locate 吃光 150 步、classify 饥饿”。

### 1.4 交互式看板（替代静态 dashboard）

`reporting/dashboard.py` 重写为单文件交互页：按代表作/用途/倾向/关键词/是否纳入
筛选证据；点开行看完整原文、上下文、页码、来源链接；结论表可直接看到 evidence_id。
不引入前端构建链，离线可用。

## 2. 下一步值得做的优化（A/B/C 已完成，见 1.5–1.7；以下按收益/成本排序）

### B. 并行/批量获取全文（已完成，见 1.6）

当前 `find_open_version` 顺序下载，SJTU 网关与 Unpaywall 都能承受小并发。
可把候选 PDF 下载改为 3 路并发（每路仍带 429 重试），预计缩短正式 run 时长 40%+。
注意 OpenAlex/S2 的配额要单独限流。

### C. 阶段预算，而不是全局步数（已完成，见 1.7）

open_deep_research 把 `research_iterations` / `tool_call_iterations` 写进 state
（`src/open_deep_research/state.py:74,83`）。我们只有全局 `max_steps`，导致
formal-3 在 locate 上耗尽预算、classify 饥饿。可增加：

- `stage_steps[stage]`，每个阶段设上限（如 locate ≤ 40、classify ≤ 60）；
- 超限时策略强制切阶段（类似 `ResearchComplete`）。

### D. notes 压缩层（open_deep_research 的 `compress_research`）

`deep_researcher.py:511` 在子研究结束后把原始笔记压成结构化摘要。我们可加
`notes.jsonl`：每条证据一行（id/page/quote/用途/倾向），报告与 LLM 只读 notes，
原文留在 evidence.json，降低长上下文成本。

### E. 生成后引用归因校验（OpenScholar）

`insert_attributions_posthoc` 会找出没有引用标记的句子逐句补引用。我们的
`claims.json` 已有 evidence_ids，但报告段落仍是模板拼接。建议在 `reporting` 增加
“无证据句子”扫描：任何结论句若无 evidence_id 则标 `unsupported` 并在报告中高亮，
而不是静默输出。

### F. 参考文献解析交给 GROBID（长期）

数字引用样式（`[136]`）目前靠 `match_reference` 的正则 + 标题打分；GROBID 的
`biblStruct` 能直接给出编号、作者、年份、标题。接 GROBID Docker 后，
`match_reference` 可改为“先解析 TEI，再按编号精确匹配”，预计显著提高
ABSC 综述这类论文的定位率。

## 3. 与课程验收的对应

- 端到端真实运行：`outputs/runs/formal-3`（150 步、18 全文、14 证据、4 结论）；
- 结论可回查：`claims.json` 每条带 evidence_id，看板可点开原文；
- 中间证据触发决策：`decision_log.jsonl` 记录 verify/locate/classify 的理由；
- 误判与局限：`docs/evidence_review.md` 逐条复核并标注守卫策略。
