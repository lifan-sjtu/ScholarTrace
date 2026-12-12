# 限制对应的仓库/API/博客调研

> 目的：针对 `docs/agent_capability_gaps.md` 中的限制，查找可直接落地的方法。
> 结论按“收益 / 成本”排序；标注“已落地”的是本轮已经接入代码的部分。

## 执行状态（2026-12-12）

| 步骤 | 状态 | 说明 |
|---|---|---|
| S2 citation contexts | 已实现，匿名可用 | 匿名调用已返回 200；key 通过后限额更稳。真实 run 中 PDF 都成功，未触发兜底 |
| GROBID | 客户端已实现，未部署 | `research/grobid.py` + TEI 解析/匹配已完成；C 盘仅剩约 6GB，镜像拉取卡住 |
| 低产出代表作调度 | 已完成 | 连续 5 篇全文 0 证据即停止分配下载预算 |
| Athar 正面评价分类器 | 部分完成 | SciCite 词表基线已落地；Athar 原始站点已失效，数据集未下载 |
| 50–100 条标注 | 部分完成 | 已有 39 条人工复核标注（`data/evaluation/`），需继续人工扩充 |

## 0. 结论速览

| 限制 | 最值得用的方法 | 来源 | 状态 |
|---|---|---|---|
| 全文覆盖率 16%、TACL 0 证据 | Semantic Scholar `contextsWithIntent`：不下载 PDF 也能拿引用句和意图 | S2 Graph API Swagger | **已接入** `find_open_version` 兜底 |
| 正面评价稀少/漏检 | Athar citation sentiment 数据集 + 少样本分类；SciCite intents 做先验 | eLife citation-sentiment-analysis；SciCite | 词表基线已落地；Athar 数据集待下载 |
| 代表作覆盖不均/不会换代表作 | 产出率调度 + `ResearchComplete` 式收敛 | open_deep_research；paper-qa | 未实现 |
| Wang 2020a/b/c/d 消歧 | GROBID TEI `biblStruct` + `ref target` + 坐标 | GROBID 文档 | 客户端已实现；Docker 镜像未拉完 |
| 知名学者识别弱 | Wikidata P166/P463/P108 按 ORCID 查奖项/学会/雇主 | Wikidata SPARQL | **已落地** |
| 停止理由过度声称 | 用真实覆盖率生成 stop_reason；PaperQA `Reset`/`Complete` | paper-qa；open_deep_research | 部分落地 |
| 没有评测指标 | SciCite/Athar 标注 + `scripts/evaluate_review.py` | SciCite；Athar | 脚本 + 39 条种子集已落地 |

## 1. 全文覆盖率低 / TACL 0 证据

### Semantic Scholar citation contexts（最高收益）

S2 Graph API 的 `/paper/{paper_id}/citations` 支持：

- `contexts`：引用目标论文的正文片段；
- `intents`：`methodology` / `background` / `result`；
- `contextsWithIntent`：`[{context, intents}]`；
- `isInfluential`：是否高影响引用；
- `citingPaper`：引用论文的 paperId/title/externalIds。

这意味着即使拿不到 PDF，也能知道“引用论文在哪句话里、以什么意图引用了目标”。
它不能替代全文核验，但可以作为 `insufficient` 证据，显著提高覆盖统计和召回。

代码里已经有 `SemanticScholarClient.paper_citations()` 请求 `contexts`，但
`ToolContext.semantic_scholar` 之前一直是 `None`，从未真正调用。本轮已补：

- `pipeline.build_context()` 会创建 S2 client；
- `.env.example` 增加 `S2_API_KEY`（匿名限额很容易 429）；
- 新增 `paper_citation_contexts()`，直接请求 `contextsWithIntent`。

已接入：`FindOpenVersionTool` 在 PDF 失败时，按目标论文 DOI 查一次 S2
citation contexts（按 target 缓存），匹配当前 citing paper，生成
`verification_status=insufficient` 的 Evidence，并在报告中标注“S2 语境，非全文核验”。
这些证据只提高覆盖统计，不进入正向结论（`ClassifyCitationTool` 会强制
`included=False`）。

### GROBID

GROBID 把 PDF 转成 TEI，参考文献是 `biblStruct`，正文引用通过 `ref target`
指向参考文献条目，并带坐标。适合：

- 数字引用 `[136]` → 精确参考文献条目；
- 作者-年份 `Wang et al., 2020b` → 区分同作者同年多篇；
- 章节标题 → 补 `Evidence.section`（目前只用 PyMuPDF 文本启发式）。

已实现 `research/grobid.py`：`parse_pdf()` 调 `/api/processFulltextDocument`，
`extract_references()` 解析 `biblStruct` 与 `ref target`，`match_target()` 按
DOI → 标题 → 年份匹配；`MatchReferenceTool` 会在设置 `GROBID_URL` 时优先走 TEI，
失败回退正则。Docker 镜像 `grobid/grobid:0.8.2` 拉取较慢，本次未完成部署。

### 其他来源

- arXiv API：按标题/作者查预印本，补充 OA；
- Unpaywall：DOI → OA PDF（已用）；
- OpenAlex `open_access` / `locations`（已用）。

## 2. 正面评价检测

### Athar citation sentiment dataset

引用情感和普通评论情感不同：学术论文避免强烈情绪词，否定/质疑常用
“rather unexplored”“outerform”等克制表达。eLife 的
`citation-sentiment-analysis` 仓库提供 Athar 数据集的 Naive Bayes 基线、
类别平衡实验和 notebook，适合做小样本微调或少样本提示。

- 仓库：https://github.com/elifesciences/citation-sentiment-analysis
- 数据集：Athar (2011) citation sentiment

### SciCite intents 做先验

SciCite 的标签是 `background / method / result`，S2 的 `intents` 也是
`methodology / background / result`。可以先用 intents 过滤：

- `background` 基本不可能是“采用/正面评价”；
- `methodology` / `result` 才进入细分类；
- 再用正面评价检测器判断“评价对象是否是代表作”。

这比直接对所有句子做情感分类更稳，也解释了为什么当前语料里强正面评价少：
大量引用只是 background。

### 当前实现

`positive_evaluation()` 已用 SciCite 的 `GOOD_ADJ`、`BETTER_SOLUTION`、
`COMPARISON_ADJ`、`AMPLIFIERS`、`DOWNTONERS` 词表，并区分
`citer_evaluative` / `comparison_positive` / `reported_result` / `weak_evaluative`。
下一步可以用 Athar 训练一个小分类器，或用 20–30 条人工标注做 few-shot，
替代纯词表。

## 3. 代表作覆盖 / 调度

### open_deep_research

- `configuration.py:94` `max_researcher_iterations`：supervisor 反思轮数上限；
- `deep_researcher.py:492` late exit：`tool_call_iterations >= max_react_tool_calls`
  或调用了 `ResearchComplete` 就结束；
- `ResearchComplete` 是显式“这个子研究完成”的信号，而不是让模型自己说 finish。

对应到本项目：给每篇代表作维护 `docs_tried` / `evidence_found` / `yield`，
当 `docs_tried >= 5 && evidence_found == 0` 时标记 `low_yield`，把预算转给
另一篇，或允许 `select_papers` 换一篇代表作。当前的平均分配会让 TACL 2024
这样的“高被引但正文难获取”论文占满预算。

### paper-qa

- `GenerateAnswer` 提示“至少 5 条来自多个来源的证据”再回答；
- `Reset` 工具在证据不合适时清空重来；
- `GatherEvidence` 只回填 score 最高的 top-n。

对应到本项目：报告生成前检查“每篇代表作是否有 ≥1 条 verified 证据”，
不足时不要进入 reporting；如果某篇连续失败，允许 `skip_paper` 并记录原因。

## 4. 引用消歧

### GROBID TEI

- `biblStruct` 给出参考文献的 DOI、标题、作者、年份；
- `ref target` 把正文引用标记映射到具体 `biblStruct`；
- 坐标可以回到 PDF 页码/位置。

这是解决 `Wang et al., 2020a/b/c/d` 的正解：不要用“作者+年份”猜，
而是先把正文标记映射到参考文献条目，再用 DOI/标题确认。

### S2

`citingPaper.externalIds` + `contextsWithIntent` 直接给出引用论文的 paperId，
不需要解析 PDF；适合作为 GROBID 之前的快速通道。

### AnyStyle

如果不想部署 GROBID，可用 AnyStyle 解析参考文献；精度低于 GROBID，
但部署简单，适合作为 fallback。

## 5. 知名学者识别

### Wikidata（已落地）

按 ORCID (`P496`) 查询：

- `P166` award received（IEEE Fellow、ACM Fellow、院士、学会奖项）；
- `P463` member of（学会/学术组织）；
- `P108` employer（机构）。

实测 Dacheng Tao 返回：

`IEEE Fellow; Fellow of the American Association for the Advancement of Science;
ACM Fellow; Fellow of the Australian Academy of Science; Australian Laureate Fellowship`

这比 ORCID 的 `role-title: Professor` 更能证明“知名学者”。代码已接入
`verify_scholar(..., use_wikidata=True)`，Wikidata 有奖项时优先用奖项，
否则回退 ORCID 头衔。

### 其他来源

- IEEE / ACM / ACL Fellow 官方名单：权威但需要维护；
- DBLP：确认作者身份与论文归属；
- 机构主页：头衔/职务；
- ORCID：雇佣记录与 role-title。

注意同名作者：ORCID 是最强消歧线索；没有 ORCID 时必须同时匹配姓名+机构。

## 6. 停止与收敛

- paper-qa：`Complete` 前要求证据阈值；`Reset` 在证据不合适时清空；
- open_deep_research：`max_react_tool_calls` + `ResearchComplete` 双保险；
- 本项目已加 `_finish_blocked`：覆盖不足时拒绝 finish，并修复“被拦截的 finish
  仍然退出主循环”的 bug。

仍需改进：`stop_reason` 现在由模型生成，可能过度声称“调查充分”。
应改为程序根据 `papers_with_evidence / pending_pairs / exhausted_pairs`
生成停止理由，模型只能补充说明。

## 7. 评测

- SciCite：引用意图三分类，可作为 intent 分类器的训练/评测集；
- Athar：引用情感数据集，可作为 sentiment 分类器评测集；
- 人工复核：`human_review.json` 作为 gold；
- `scripts/evaluate_review.py`：从复核 JSON 计算 precision/recall。

当前结果：

- `formal-11`（修复前）：machine_included=4，confirmed=0，precision=0，recall=0；
- `formal-12`（修复后）：machine_included=1，confirmed=1，precision=1，recall=1。

样本只有 19–20 条，指标不稳定；建议标注 50–100 条后再报告区间。

## 8. 已落地与下一步

已落地：

- Wikidata 奖项/学会/雇主核验；
- S2 client 装配 + `paper_citation_contexts()` + `S2_API_KEY`；
- 正面评价四分类与 SciCite 词表；
- `scripts/evaluate_review.py`。

建议顺序：

1. **S2 contexts fallback**（1 天）：PDF 失败时补 `insufficient` 证据，先解决 TACL 0 证据和覆盖统计；
2. **GROBID Docker**（1–2 天）：参考文献消歧 + section；
3. **产出率调度**（0.5 天）：5 篇全文 0 证据就换代表作；
4. **Athar few-shot/小分类器**（1 天）：提升正面评价召回；
5. **50–100 条标注**（持续）：稳定 precision/recall。
