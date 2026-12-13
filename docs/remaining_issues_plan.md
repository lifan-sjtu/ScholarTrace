# 剩余问题的解决思路（按优先级）

> 原则：先做不依赖外部网络的改进；GROBID/S2/Athar 受网络或数据集限制，单独标注。
> 每项都给出依据（代码/论文/API）、落地改动、验收方式。

## 执行状态（2026-12-12）

| 项目 | 状态 |
|---|---|
| 停止理由程序化 | 已完成 |
| 低产出代表作自动换选 | 已完成 |
| arXiv provider | 已完成 |
| Dashboard 评价类型筛选/分页 | 已完成 |
| 按 run 分解评测 | 已完成 |
| GROBID 真实部署 | 阻塞：镜像站 blob EOF |
| S2 contexts 真实验证 | 已完成：`formal-22` 产生 1 条 `insufficient` 兜底证据 |
| TACL 2024 覆盖 | 已完成：替换为《A Survey of Domain Adaptation for Machine Translation》，`formal-22` 3/3 代表作有证据 |
| adoption 正例 40–50 条 | 未完成：当前 11 条，受数据可得性限制 |
| Athar 分类器 | 阻塞：数据集站点失效 |
| 身份核验增强 | 部分完成：Wikidata 已接入，官方 Fellow 名单未接入 |
| 引用消歧真实验证 | 阻塞：GROBID 未部署 |
| 报告/PPT/复现 | 未开始 |

## 1. 停止理由由程序生成（P0，可立即做）

**问题**：`stop_reason` 由模型自由生成，可能把“只有 1 篇代表作有证据”说成“调查充分”。

**依据**：
- open_deep_research `deep_researcher.py:492`：用 `tool_call_iterations >= max_react_tool_calls`
  和 `ResearchComplete` 两个程序条件判断结束，而不是让模型自述。
- paper-qa `GenerateAnswer`：证据不足时工具会失败，提示继续找证据。

**改动**：
- 在 `_write_outputs` 前用 `state` 计算覆盖率，生成
  `coverage=2/3 papers, evidence=19, verified=19, verifications=6`；
- 模型原始 reason 追加在后面作为 `model_reason`；
- 报告/manifest 使用程序生成的 reason。

**验收**：单测断言 `stop_reason` 包含 `papers_with_evidence` 数字，且不包含模型的“调查充分”原文作为唯一依据。

## 2. 低产出代表作自动换选（P0，可立即做）

**问题**：当前只停止给低产出代表作分配预算，没有真正换一篇代表作。

**依据**：
- open_deep_research `max_researcher_iterations`：supervisor 可以在反思后追加研究单元；
- paper-qa `Reset`：证据不合适时清空重来；
- 多臂老虎机的 successive rejects / best-arm identification（Audibert et al., 2010）：
  预算应优先给产出率高的臂，而不是平均分配。

**改动**：
- `select_representatives()` 增加 `exclude_paper_ids`；
- `SelectPapersTool` 支持 `exclude_paper_ids` 和 `limit`，并允许在 `citation_analysis` 阶段调用；
- 当某篇代表作 `document_count >= 5 && evidence_count == 0` 时，策略调用
  `select_papers(exclude=当前3篇, limit=1)`，追加第 4 篇代表作；
- 新代表作自动进入 `collect_citations`，旧代表作保留在报告中并标注“低产出”。

**验收**：构造 3 篇代表作、其中 1 篇 5 篇全文 0 证据的状态，策略应追加第 4 篇而不是继续下载旧论文。

## 3. arXiv provider（P1，可立即做）

**问题**：配置里写了 `arxiv`，但 `providers/` 没有 arXiv 客户端，实际没接入。

**依据**：arXiv API `http://export.arxiv.org/api/query?search_query=ti:"..."`，
返回 Atom XML，含 `id`/`title`/`pdf` 链接。

**改动**：
- 新增 `providers/arxiv.py`：按标题搜索，返回最匹配论文的 PDF URL；
- `FindOpenVersionTool` 在 OpenAlex/Unpaywall/S2 都失败后调用；
- 只接受 `arxiv.org/pdf/...` 或 `export.arxiv.org/pdf/...` 链接，限制超时和大小。

**验收**：单测用 fake XML 验证标题匹配和 PDF 提取；真实查询一篇 RGAT 预印本。

## 4. Dashboard 显示评价类型（P1，可立即做）

**问题**：看板能显示 section，但没有 `evaluation_kind`。

**改动**：证据表增加“评价类型”列；筛选器增加 `citer_evaluative / comparison_positive / reported_result / weak_evaluative`。

**验收**：打开 formal-15 看板，能看到 LGESQL 的 `method_adoption` 和弱评价的 `weak_evaluative`。

## 5. 按 run 分解评测指标（P1，可立即做）

**问题**：`evaluate_labeled.py` 只汇总 58 条，混合了修复前后的 run。

**改动**：按 `run_id` 分组输出 precision/recall，并给出 overall。

**验收**：能看到 formal-11（修复前）和 formal-12/15（修复后）的指标差异。

## 6. GROBID 真实部署（P0，受网络阻塞）

**问题**：Docker 数据已迁到 D 盘，但镜像站 blob 下载 EOF。

**依据**：GROBID TEI `biblStruct` / `ref target` / `teiCoordinates`。

**改动**：
- 镜像恢复后 `docker run --rm -p 8070:8070 grobid/grobid:0.8.2`；
- 设置 `GROBID_URL`，用真实 PDF 跑 `MatchReferenceTool`；
- 对比正则匹配与 TEI 匹配的 marker 一致率。

**验收**：至少 3 篇真实 PDF 的数字引用 marker 与人工核对一致。

## 7. S2 contexts 真实验证（P1，受 key/PDF 成功率限制）

**问题**：匿名可用，但真实 run 中 PDF 都成功，兜底没触发。

**改动**：
- 用 `sources: [openalex]` 限制 PDF 来源，强制触发 S2 fallback；
- 或等 `S2_API_KEY` 通过后跑一次；
- 检查 `insufficient` 证据数量、引用论文匹配率、是否被误纳入结论。

**验收**：至少 1 条 S2 `insufficient` 证据，且 `included=False`。

## 8. Athar 正面评价分类器（P1，数据集不可用）

**问题**：Athar 原始站点失效。

**依据**：Athar (2011) citation sentiment；eLife `citation-sentiment-analysis` notebook。

**改动**：
- 寻找数据集镜像；若找不到，用 58 条 AI 复核标注做 few-shot；
- 用 SciCite intents 先过滤 background，再对 methodology/result 做情感分类。

**验收**：在 58 条标注上报告 sentiment accuracy / F1，而不是只报 accuracy。

## 9. 身份核验增强（P1）

**已完成**：Wikidata P166/P463/P108 按 ORCID 查奖项/学会/雇主。

**待做**：
- 接入 IEEE/ACM/ACL Fellow 官方名单作为补充；
- ORCID 多段雇佣时保留全部机构，不只取第一段；
- 同名作者必须 ORCID 或姓名+机构双匹配。

## 10. 引用消歧真实验证（P1）

**已完成**：DOI 优先匹配、GROBID TEI 客户端。

**待做**：在真实 GROBID TEI 上验证 `Wang et al., 2020a/b/c/d` 的 marker 映射；
对无法映射的条目保留 `reference_ambiguous`，不猜测。

## 11. 报告/PPT/复现（最后做）

- 课程设计报告 6–8 页；
- 课堂 PPT 10–12 页；
- 干净环境按 README 复现一次；
- 对照实验：固定流程 vs Agent，同候选集/预算。

## 建议执行顺序

1. 停止理由程序化；
2. 代表作自动换选；
3. arXiv provider；
4. Dashboard 评价类型；
5. 按 run 评测；
6. 等网络恢复后做 GROBID/S2 真实验证；
7. 报告/PPT/复现。
