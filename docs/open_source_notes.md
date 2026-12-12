# 相关开源项目源码研读笔记

> 目的：为 ScholarTrace（证据驱动的学术影响力分析智能体）挑选可借鉴的工程模式，
> 而不是复制代码。所有结论都基于下表的固定快照逐文件阅读得出；
> 快照用 `scripts/fetch_repo_meta.py` / `scripts/fetch_repo_files.py` 下载到 `data/repos/`。
> 引用位置形如 `路径:行号`，行号对应下列 commit。

| 项目 | commit | 许可证 | 文件数（py） | 用途 |
|---|---|---|---|---|
| Future-House/paper-qa | `c692d0df` | Apache-2.0 | 184（59） | 论文证据检索与 agent 工具循环 |
| langchain-ai/open_deep_research | `1b7d2e80` | MIT | 45（22） | 深度研究的主控/子研究/收敛 |
| AkariAsai/OpenScholar | `0e9b8fb9` | Apache-2.0 | 493（336） | 检索→重排→生成→引用归因 |
| stanford-oval/storm | `fb951af7` | MIT | 74（52） | 信息表、分段检索、提纲写作 |
| grobidOrg/grobid | `38c8d39f` | Apache-2.0 | 15370 | PDF→TEI、参考文献与引用上下文 |
| allenai/scicite | `b33a8cd0` | Apache-2.0 | 46（32） | 引用意图分类的特征与词表 |

---

## 1. paper-qa：工具即状态迁移，证据计数驱动行动

### 结构
- `src/paperqa/agents/tools.py:47` `EnvironmentState`：docs + session + 状态函数；
  `status`（`tools.py:73`）把「论文数 / 相关论文数 / 证据数」拼成一行状态串，
  工具返回体 = 结果 + 状态（见 `GatherEvidence.gather_evidence` 的返回值，`tools.py:308`）。
- `tools.py:95` `NamedTool` 基类：每个工具固定 `TOOL_FN_NAME`，用 Pydantic 校验参数。
- `tools.py:217` `GatherEvidence`：对**前一步新加入的论文**提问式检索证据；
  只把 score 最高的 `agent_evidence_n` 条证据回填给模型（`tools.py:288-299`），
  其余证据留在 session 里。
- `tools.py:314` `GenerateAnswer`：证据够（文档建议 ≥5 条）才回答，
  回答与状态串用 `" | "` 分隔，便于程序解析（`tools.py:377`）。
- `src/paperqa/agents/main.py:91` `run_agent`：rollout 循环 + 超时 + 回调，
  工具抛错不会终止 agent，而是作为 observation 返回。

### 可借鉴
1. **状态串计数**：模型每一步都看到 `docs/evidence` 的确切数字，比只给列表更容易收敛。
2. **观察裁剪**：证据池可以很大，但每步只回填 top-n，控制上下文。
3. **工具契约**：返回结构化 `status`，程序据此判断是否还有进展（我们已用 `pending_pairs` 做了类似的事）。
4. **错误作为观察**（`main.py:186` 的 fake agent 也演示了这一点）。

### 不适配
- 它假设文档已在本地索引（Tantivy/BM25 + embedding）；我们的候选引用是**在线按需发现**的。
- `Docs.aquery` 内部用 LLM 做 evidence 打分；我们当前没有稳定的打分模型，不能照搬。

---

## 2. open_deep_research：显式迭代预算与“笔记压缩”

### 结构
- `src/open_deep_research/state.py:65` `AgentState`：`research_brief / raw_notes / notes / final_report`；
  `SupervisorState`（`state.py:74`）带 `research_iterations`，`ResearcherState`（`state.py:83`）带 `tool_call_iterations`。
- `deep_researcher.py:178` `supervisor`：每轮只做「计划/委派/结束」三选一，工具是
  `ConductResearch / ResearchComplete / think_tool`；轮数写回 state，供 `supervisor_tools` 判断是否超限。
- `deep_researcher.py:511` `compress_research`：子研究结束后把原始笔记压成结构化摘要，
  避免主控上下文被原始检索结果淹没。
- `deep_researcher.py:607` `final_report_generation`：生成失败若是 token 超限，
  按 4×token 估算字符数并每次 ×0.9 截断重试（最多 3 次），失败也写出错误报告而非崩溃。

### 可借鉴
1. **预算与轮数放进 state**：我们已有 `max_steps`，但缺「按阶段计数」；可加 `stage_steps`。
2. **notes 压缩层**：在 `claims.json` 之前增加「中间笔记」（每条证据一行），报告只读笔记。
3. **降级而非崩溃**：报告生成失败也要产出可读的错误说明（我们已有 `stop_reason`，可再进报告）。

### 不适配
- 依赖 LangGraph 的 `Command/Reducer`，我们刻意保持轻量状态机；
  只借“状态字段 + 计数”思想，不引依赖。

---

## 3. OpenScholar：生成与引用归因分离

### 结构
- `src/open_scholar.py:606` `run`：可选 cross-encoder 重排 → 每篇论文限 `max_per_paper` 段 →
  生成答案 → （可选）反馈与补检索 → （可选）事后引用归因 `posthoc_at`。
- `open_scholar.py:173` `generate_response`：把 passages 编号成 `[0] Title: ... Text: ...`，
  要求答案里用编号引用（`ctxs` 前缀 `[doc_idx]`）。
- `open_scholar.py:450` `insert_attributions_posthoc`：先找出**没有引用标记的句子**，
  逐句让模型从 passages 里挑引用插入；返回仍无引用的句子就保留原文。
- `open_scholar.py:294` `edit_with_feedback`：按反馈改稿，但若改后长度 < 原文 90% 就丢弃
  （`open_scholar.py:641`），防止“越改越短”的退化。

### 可借鉴
1. **归因后置**：我们的 `Evidence.quote` 已经是“先定位再判定”，但报告里的结论句还没有
   “逐句挂证据”。可在 `reporting` 阶段加一个 `claim -> evidence_ids` 的校验器：
   没有 evidence 的句子标 `unsupported`，而不是让模型自由发挥。
2. **长度守卫**：LLM 改写/压缩后的文本若显著变短则回退，避免证据被删。
3. **每篇论文配额**：我们已有 `fulltext_checks_per_paper`，与 `max_per_paper` 同构。

### 不适配
- 它面向“给定问题 + 检索好的段落”生成综述；我们是“给定论文 + 发现引用它的论文”，
  数据流方向相反，不能直接复用 pipeline。

---

## 4. STORM：信息表去重 + 按节检索

### 结构
- `knowledge_storm/storm_wiki/modules/storm_dataclass.py:48` `StormInformationTable`：
  `url_to_info` 以 URL 为键聚合 snippet，`snippets = list(set(...))` 去重（`:79`）。
- `storm_dataclass.py:110` `prepare_table_for_retrieval`：把所有 snippet 编码成向量；
  `retrieve_information`（`:124`）按 query 取 top-k，再**按 URL 归并**回 `Information`。
- `storm_wiki/modules/knowledge_curation.py:247` 策展循环：
  多 persona 对话 → 每轮 `QuestionToQuery` → 检索 → `AnswerQuestion` 生成带引用的回答 → 入表。

### 可借鉴
1. **以“来源 URL/DOI”为主键聚合证据**：同一篇引用论文的多个片段应合并，
   报告里按来源计数，而不是按片段计数（我们的 `documents.json` 已按论文聚合，可再显式化）。
2. **按节检索**：写报告某一节时只取与该节相关的证据（我们目前是全量给模型）。

### 不适配
- persona 多轮对话成本高，且与“忠实引用”目标无关；不采用。

---

## 5. GROBID：把“引用上下文”变成结构化对象

- `Readme.md`：TEI 输出覆盖 header / body / back；参考文献解析在 PMC 集上约 0.87 F1，
  引用上下文识别与消解 0.76–0.91 F1；支持 `biblio-glutton`/Crossref 做 DOI 消解。
- 对我们的直接价值：`<ref type="bibr" target="#b12">` 给出**正文 callout → 参考文献条目**的显式链接，
  正好补上我们 `match_reference` 目前用正则硬猜的短板（数字引用、作者-年份引用都能覆盖）。
- 代价：需要跑 Docker 服务（`docker run lfoppiano/grobid`），单篇 CPU 约数秒；
  离线批量处理 150 篇全文可接受，但要在 `documents.json` 里记录 `parser="grobid-tei"` 与版本。

**结论**：列为 P1；当前 PyMuPDF 方案保留为回退，不阻塞主线。

---

## 6. SciCite：引用意图的标签体系与词表

- `scicite/constants.py:26`：S2 多分类标签 `background / method / result`；
  另有 `methodology / comparison` 二分类及 `not--` 负类前缀。
- `scicite/resources/lexicons.py:9` `ALL_LEXICONS`：Jurgens 2018 的引用框架词表，
  含 `CONTINUE`（adopt/follow/build on）、`CHANGE`（extend/modify/improve）、
  `COMPARISON`、`PROBLEM`、`SOLUTION`、`USE`、`NEGATION` 等 20+ 类。
- `scicite/compute_features.py:49` `is_in_lexicon`：把词表命中变成布尔特征，
  再交给 BiLSTM+attention 分类器；**词表本身是人工可审计的**。

### 可借鉴（本轮已落地）
- 用 `CONTINUE/USE` → `method_adoption`，`CHANGE` → `method_extension`，
  `COMPARISON` → `comparison`，`NEGATION/PROBLEM` → 负向倾向，
  替换我们原来 7 条手写关键词；每条命中都写进 `reason`，保持可回查。
- 不引入 `textacy/spacy` 依赖，用纯字符串规则实现同样的“词表命中”语义。

---

## 7. 横向对比：四种 agent 循环的差异

| 维度 | paper-qa | open_deep_research | OpenScholar | ScholarTrace（现状） |
|---|---|---|---|---|
| 控制流 | 单 agent + 工具 | supervisor + 子 researcher 图 | 固定 pipeline + 可选反馈 | 单主控 + 固定阶段 + 缺口决策 |
| 状态 | `EnvironmentState`（docs/session） | LangGraph state + 计数 | item dict（ctxs/output） | `ResearchState` + checkpoint |
| 收敛依据 | 证据条数 + 答案 | `ResearchComplete` + 轮数上限 | 反馈轮数 | 缺口清空/预算/覆盖率 |
| 引用核验 | 证据必须来自 `Context` | 报告引用 notes | 生成时编号 + 事后归因 | 正文定位 + 规则/LLM 分类 + 身份核验 |
| 失败处理 | 错误作为 observation | 截断重试/错误报告 | 长度守卫丢弃改稿 | gap 记录 + `stop_reason` |

**结论**：我们的“固定阶段 + 缺口驱动 + 证据落盘”在**可审计性**上强于三者，
但在**收敛效率**（状态计数提示）和**归因校验**（逐句挂证据）上弱于 paper-qa / OpenScholar，
这两点优先补。

---

## 8. 落地清单（按优先级）

| 优先级 | 改动 | 依据 | 验收 |
|---|---|---|---|
| P0 | `research/classify.py` 换成 SciCite/Jurgens 词表规则 | §6 | 单测覆盖 adoption/extension/comparison/negation；reason 含命中词 |
| P0 | 报告结论逐句校验 evidence_ids，缺证据标 `unsupported` | §3 | 报告中不出现“无证据的断言” |
| P1 | `Controller` 上下文加 `stage_steps / docs / evidence` 计数串 | §1 §2 | 决策 JSON 能看到计数；no_op 检测不变 |
| P1 | `documents.json` 增加 `snippet_count`，证据按来源聚合 | §4 | 同一论文多片段只计一次覆盖率 |
| P2 | `match_reference` 接 GROBID TEI（可选 docker） | §5 | 数字引用样例（ABSC survey）能解析出 marker→条目 |
| P2 | 报告生成失败降级为“部分报告 + 错误说明” | §2 | 异常时仍有 HTML 产出 |

> 许可证：以上均为 Apache-2.0 / MIT，借鉴思路与词表（Jurgens 2018 词表随 SciCite 以 Apache-2.0 发布）
> 需在 README/报告中注明来源；不直接拷贝大段代码。


## 7. 正面评价检测：SciCite 词表 + OpenScholar 式逐句归因

- SciCite `resources/lexicons.py` 的 `GOOD_ADJ`、`BETTER_SOLUTION`、
  `COMPARISON_ADJ`、`AMPLIFIERS`、`DOWNTONERS` 是人工可审计的评价词表；
  我们只借词表，不复制其 BiLSTM 分类器。
- OpenScholar `insert_attributions_posthoc` 的核心不是“生成后补引用”，
  而是**逐句判断这句话到底由哪段 passage 支撑**；对应到本任务是
  “这句夸奖到底指向代表作，还是指向 AMR/RATSQL/整组方法”。
- PaperQA `GatherEvidence` 的 score/top-n 思路对应我们的候选句排序：
  先按规则挑出“真正讨论目标论文”的句子，再交给分类器。

落地为 `research/classify.py::positive_evaluation`：

1. 评价词必须靠近代表作线索（方法名/作者年份/标题实词）；
2. 评价词前 60 字符不能有否定/降格词；
3. 代表作不能是比较对象或被击败对象（compared with / X outperforms RGAT）；
4. `such as ... and so on` 的方法列表不能把整组成绩归给代表作；
5. 区分 `citer_evaluative` / `comparison_positive` / `reported_result` /
   `weak_evaluative`，弱评价记 positive 但不纳入结论。

不采用 SciCite 的模型部分：其标签是 background/method/result，不含“评价对象”，
直接套用会把“R-GAT proposes...”误判为 method；也不采用 OpenScholar 的
“生成后补引用”，因为我们的结论是模板生成，不需要事后补引用。
