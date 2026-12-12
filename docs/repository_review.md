# P0 参考仓库调研（ScholarTrace）

> 目的：在写数据层与解析层之前，确认 3 个参考项目"哪些思想可复用、哪些不能照搬"，
> 并冻结本项目的最小骨架。
>
> **证据边界（重要）**：截至 2026-12-09，本文件只核对了 GitHub REST API 返回的
> 仓库元数据（许可证、默认分支、最新提交、star 数）与仓库顶层目录结构，
> **没有逐文件阅读源码**。凡涉及"某文件里有什么函数/逻辑"的结论均标注【待核对】，
> 必须在实现对应模块前打开源码确认，不允许凭印象写进设计。

## 元数据快照

| 项目 | 仓库 | 许可证 | 默认分支 | 最新提交 | 提交日期 | 备注 |
| --- | --- | --- | --- | --- | --- | --- |
| PaperQA2 | `Future-House/paper-qa` | Apache-2.0 | main | `c692d0dfeac4a0296599f7fe21a253a58b7ac12a` | 2026-10-26 | star 约 9.7k；提交信息为 "Publish PaperQA packages through PyPI Trusted Publishing (#1370)" |
| Open Deep Research | `langchain-ai/open_deep_research` | MIT | main | `1b7d2e80db9faa586165c60e09096dbbfd483a64` | 2026-08-10 | star 约 12.7k；**仓库已 archived（只读）** |
| GROBID | `grobidOrg/grobid`（`kermitt2/grobid` 重定向） | Apache-2.0 | master | `7e8f24042aad568b604d5c85150e9ebdbe94053d` | 2026-12-08 | star 约 5.3k；官方镜像 `lfoppiano/grobid:*-full-cpu` / `-full-gpu` / `-full-gpu-cu126` |

三个项目都是宽松许可证（Apache-2.0 / MIT），可以借鉴设计；但本项目**不复制其源码**，
只按需重写。若后续确实要移植代码片段，必须保留版权头并在 `docs/` 记录来源。

## 1. PaperQA2 —— 最接近"文献证据链"的参考

**它解决的问题**：在论文全文集合上做检索增强问答，输出带引用的答案。

**可复用（待核对）**：

1. **工具即函数 + schema 注册**：PaperQA2 的 agent 工具是带 JSON schema 的
   可调用对象，模型按名字调用。对应我们的 `src/scholartrace/tools/base.py`
   （`ToolSpec.input_schema` + `ToolRegistry.execute` 校验必填与未声明参数）。
2. **证据对象而非纯文本**：每条引用保留 docname、页码/段落、上下文片段。
   对应我们的 `Evidence`（quote / page / section / offsets / citation_id）。
3. **检索上下文构造**：把"问题 + 已收集证据 + 剩余预算"拼成紧凑上下文，
   而不是把全文塞进 prompt。对应 `ResearchState.summary()`。
4. **模型适配层**：`LLMClient` 协议 + OpenAI 兼容实现，换模型不改业务代码。
5. **预算/步数控制**：agent 循环有最大步数与失败重试上限，避免死循环。
   对应 `core/controller.py` 的 `max_steps` / `max_retries`。

**局限**：

- 它的目标是"回答问题"，不是"审计引用关系"；引用用途（method_adoption /
  comparison / background）与评价倾向需要我们自己定义分类法和判定规则。
- 其检索依赖向量库/嵌入模型；本项目初期按 TASK.md 要求**不引入向量库**，
  先用元数据检索 + 全文关键词定位。
- 依赖较重（多包 monorepo：paper-qa、paper-qa-pymupdf、paper-qa-pypdf、
  paper-qa-docling、paper-qa-nemotron），不适合整包依赖。

**阅读清单（实现前核对）**：`paperqa/agents/` 下的工具定义与 agent 循环、
`paperqa/types.py` 的文档/引用结构、`paperqa/docs.py` 的文本切分与页码映射。

**落地映射**：`tools/base.py`、`llm/base.py`、`schemas/evidence.py`、
`core/controller.py` 的停止条件。

## 2. Open Deep Research —— 状态机与"研究—写作"分离

**它解决的问题**：把开放式研究拆成"澄清 → 研究 → 写作"的有向图，节点间用共享状态传递。

**可复用（待核对）**：

1. **显式状态对象**：研究状态集中存放消息、笔记、待办，节点只读写状态。
   对应 `core/state.py` 的 `ResearchState`（阶段、论文、证据、缺口、决定）。
2. **阶段划分**：clarify / research / write 三段的边界清晰，便于插入人工检查点。
   对应 TASK.md §4 的固定阶段 + 动态证据缺口决策。
3. **终止条件显式化**：达到最大迭代次数或研究充分即结束，并记录原因。
   对应 `stop_reason`（`budget_exhausted` / `no_progress` / `finish`）。
4. **上下文压缩**：长对话历史做摘要后再进入下一步，控制 token。
   注意：我们**不做自动摘要压缩**（会引入不可追溯的改写），
   只把结构化状态传给模型。

**局限**：

- 仓库已 archived，依赖 LangGraph 生态；引入它会把课程项目绑死在第三方编排框架上。
- 它面向"写报告"，不负责"证据核验"；核验逻辑必须我们自己写。

**阅读清单（实现前核对）**：`src/open_deep_research/graph.py`（节点与边）、
`state.py`（状态字段）、`configuration.py`（可调参数）、`prompts.py`（写作提示）。

**落地映射**：`core/state.py`、`core/controller.py` 的阶段语义与停止原因；
**不引入** LangGraph。

## 3. GROBID —— 全文结构化解析（可选外部服务）

**它解决的问题**：把 PDF 解析成 TEI XML，保留章节、参考文献条目、
正文引用标记（`ref` 的 `target` 指向 `biblStruct`）与坐标。

**为什么关键**：本项目"引用用途判定"的前提是**定位正文里哪句话引用了目标论文**。
GROBID 的 TEI `ref target="#b12"` + `biblStruct` 是唯一可靠的双向链接；
自写正则无法稳定处理编号制/作者-年份制混排。

**可复用（待核对）**：

1. `processFulltextDocument` 返回 TEI；`<listBibl>` 中的 `biblStruct`
   带 `id`，正文 `<ref target="#id">` 指回它。
2. `consolidation` 参数控制是否合并元数据（会增加外部调用，默认关闭）。
3. 坐标系（`coords`）可用于把证据映射回 PDF 页码/位置。

**局限**：

- 需要 Java 运行时或 Docker；CPU 版镜像较大，首次启动慢。
- 解析失败率不为零（扫描版、复杂排版），必须把 `parse_failed` 作为正常状态处理，
  对应 `Document.parse_status` 与 `Evidence.verification_status=parse_failed`。
- 服务是外部进程，测试时要能注入 fake 解析器。

**阅读清单（实现前核对）**：官方文档的 TEI 输出示例、
`api/processFulltextDocument` 参数、`ref`/`biblStruct` 的 XPath 写法、
资源限制（并发、超时）。

**落地映射**：`parsing/`（未建，P1 实现）、`schemas/document.py`、
`schemas/citation.py` 的 `reference_marker`。

## 4. 数据源：OpenAlex / Semantic Scholar（非仓库，接口契约待核对）

| 检查项 | 为什么要查 | 状态 |
| --- | --- | --- |
| 作者检索与消歧字段（ORCID、机构、别名） | 同名作者是最大误判来源 | 待核对 |
| 作品列表与年份过滤 | 选代表作需要完整发表记录 | 待核对 |
| 引用列表分页（cursor / offset 上限） | 候选引用可能上千条 | 待核对 |
| 速率限制与 polite pool（mailto） | 避免 429 与被封 | 待核对 |
| 开放全文链接字段（OA locations） | 合法获取全文的入口 | 待核对 |
| 数据许可与再分发限制 | 报告与数据集能否公开 | 待核对 |

原则：**元数据只用于发现候选，不用于判断影响力**；引用次数只作排序线索。

## 5. 对骨架的结论（已落地）

| 决策 | 依据 | 落地位置 |
| --- | --- | --- |
| 单主控循环 + 显式状态，不用 LangGraph | Open Deep Research 的状态思想 + 课程要求轻量实现 | `core/controller.py`、`core/state.py` |
| 工具注册表 + 阶段限制 | PaperQA2 的工具 schema 思想 | `tools/base.py`、`tools/builtin.py` |
| 证据对象带短引/页码/偏移 | PaperQA2 证据结构 + TASK.md §9 | `schemas/evidence.py` |
| 未核验一律 unknown，禁止默认 verified | TASK.md 硬性规则 | `schemas/evidence.py` 校验器 |
| 预算与停止原因显式记录 | 两个 agent 项目的循环控制 | `core/budget.py`、`run_manifest` |
| 全文解析走 GROBID 可选服务 | TEI 的 ref↔biblStruct 链接 | 待 P1 实现 |

## 6. P0 剩余核对清单（下一轮）

- [ ] 打开 PaperQA2 的 agent 工具定义，抄下 2–3 个最有价值的 schema 设计（不抄代码）。
- [ ] 打开 Open Deep Research 的 `graph.py`/`state.py`，确认"研究充分"的判定方式。
- [ ] 用一篇真实论文跑通 GROBID（Docker CPU 版），确认 `ref`/`biblStruct` 输出。
- [ ] 用 OpenAlex 查王瑞老师的作者记录，确认消歧字段是否够用。
- [ ] 把以上结果补进本文件，替换所有【待核对】标记。
