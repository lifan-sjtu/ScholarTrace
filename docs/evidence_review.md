# 证据人工复核记录（live-22-sjtu）

目的：满足课程指导“保留系统原始输出，并客观分析误判与局限”。本表逐条复核
`outputs/runs/live-22-sjtu/evidence.json` 中的 11 条证据，判断其是否真的指向
王瑞的代表作，以及分类是否成立。复核时间：2026-12-10。

复核口径：

- **有效-采用/描述**：句子明确提到 RGAT / SG-Net / Wang et al. 2020 的方法本身；
- **有效-背景**：句子把代表作作为研究脉络中的一篇列出，没有具体采用或评价；
- **弱**：句中出现代表作，但被并入多篇文献的并列引用，指向依赖上下文；
- **误判**：句子的评价对象不是代表作（例如在夸 AMR、GNN 整体）。

| 证据 | 引用文献 | 页 | 机器判定 | 人工结论 | 说明 |
|---|---|---|---|---|---|
| ev-0001 | An Attentive Survey of Attention Models | 19 | background / neutral | 有效-背景 | 综述在 ABSA 段落列出 `[Wang et al. 2020c]`，属脉络提及 |
| ev-0002 | RESDSQL (AAAI 2023) | 6 | background / neutral | 弱 | “Graph Encoder … (Wang et al. 2020a; Hui et al. 2022; …)” 把 RGAT 作为图编码器参考之一，未展开 |
| ev-0003 | Dual GCN for ABSA (ACL 2021) | 1 | background / neutral | 弱 | 引言并列 7 篇 GCN/GAT 工作，代表作只是其中之一 |
| ev-0004 | GNNs for NLP: A Survey | 16 | background / **positive** | **误判** | “AMR is a powerful auxiliary representation”评价的是 AMR 资源，不是本代表作；已加“评价词须靠近代表作线索”守卫 |
| ev-0005 | LGESQL (ACL 2021) | 3 | theory / neutral | 有效-描述 | 说明模型含 Dual RGAT 层，属对 RGAT 结构的复用/描述，但句子未直接给引用标记，需扩上下文确认 |
| ev-0006 | ABSA with Type-aware GCN (NAACL 2021) | 5 | background / **positive** | **误判** | “achieved state-of-the-art … (Huang and Carley…; Tian…; Tang…)”是整类方法的成绩，不是对代表作的评价 |
| ev-0007 | Enhanced Multi-Channel GCN (ACL 2022) | 2 | background / neutral | 弱 | ATE 任务的背景引用列表，代表作混在 `(Hu and Liu, 2004; …)` 中 |
| ev-0008 | SSEGCN (NAACL 2022) | 5 | theory / neutral | 有效-描述 | “R-GAT (Wang et al., 2020) proposes a relational graph attention network…” 明确指向 RGAT 的贡献 |
| ev-0009 | Graphix-T5 (AAAI 2023) | 4 | method_adoption / neutral | 有效-采用 | 原文用 RGAT 生成结构表示（reason 记录了依据）；quote 截取偏公式，建议 `expand_context` 后引用 |
| ev-0010 | Does Syntax Matter? (NAACL 2021) | 8 | background / neutral | 弱 | `[136, 68, 137, …]` 数字编号并列 9 篇，需 match_reference 才能确认哪条是 RGAT；已按“并列引用过多”降级 |
| ev-0011 | SSEGCN (NAACL 2022) | 4 | theory / neutral | 有效-描述 | “3.3 RGAT … proposed by Wang et al. (2020)” 是对代表作方法的直接介绍 |

## 复核结论

1. **没有一条“知名学者正面评价”证据成立。** ev-0004、ev-0006 的 positive 是
   评价对象错位（AMR / GNN 整体），不能计入；其余为背景提及、方法描述或采用。
   这与报告结论一致：本 run 的 `positive_evidence = 0`。
2. **“采用”证据存在但偏弱。** ev-0009（Graphix-T5 用 RGAT 做结构表示）是目前
   最接近“方法采用”的一条；ev-0005、ev-0008、ev-0011 说明 RGAT 被后续工作
   当作结构先验使用，但仍需扩上下文或找更明确的句子。
3. **并列引用是主要噪声源。** 7 条背景证据里有 4 条是“多篇文献一起列”，
   单句无法判断评价指向；本次通过 `ambiguous_attribution` 在分类阶段降级为
   neutral，并保留原文供人工判断。
4. **数字引用样式仍有漏检。** 综述类 PDF 用 `[136]` 编号引用，`locate_citation`
   依赖 `match_reference` 的编号映射；live-22 中 ev-0010 只拿到编号组，未确认
   具体条目。这是下一阶段要补的（见 `docs/open_source_notes.md` 的 GROBID 方案）。

## 对系统的修正（已落地）

- `research/classify.py::positive_supported`：正向评价词必须在代表作线索
  （RGAT / SG-Net / Wang et al. 2020 / relational graph attention）120 字符内，
  否则降为 neutral；
- `research/classify.py::ambiguous_attribution`：一句并列 ≥4 篇文献即视为指向
  不明，不纳入正向结论；
- `tools/builtin.py::ClassifyCitationTool` 在 LLM 分类之后也执行上述两条守卫，
  防止模型把“对别的方法的夸奖”算到代表作头上。

## 仍存在的局限

- 守卫是保守策略，会漏掉“用编号引用但确实正面评价”的句子（宁可漏，不可错）；
- ev-0005/ev-0009 的 quote 截取不理想，正式运行时应在 classify 前调用
  `expand_context`，把 ±300 字符上下文一起交给模型；
- 人工复核只覆盖 11 条，正式 run 需要按同样口径抽查 ≥20% 证据并记录。

## 正式运行 formal-3 复核（2026-12-10，SJTU deepseek-chat）

运行条件：作者与 3 篇代表作、150 条候选引用来自 2026-12-09 已核验的 OpenAlex
快照（seed-wangrui）；OpenAlex 的列表/检索接口当日配额耗尽（429），但单实体
`/works/{id}` 可用，因此全文元数据仍为在线获取。预算 150 步，实际以
`budget_exhausted` 停止。

结果：18 篇全文、14 条证据（全部 verified）、4 条结论（2 条挂证据）、
71 个缺口（semantic_unclear 37、reference_ambiguous 31、fulltext_unavailable 3）。
全部 14 条证据的倾向均为 neutral，正面评价 0 条；RGAT 的方法采用/扩展 2 条
（ev-0005 使用 dual relational graph attention 模块；ev-0012 的 schema linking
描述），其余为 background/theory。

复核判断：
- 与 live-22 相比，qualifier 守卫和“并列引用不纳入”规则生效，没有再把别的方法
  的夸奖误记到 RGAT 头上；
- 仍存在“命中方法描述而非评价句”的问题（ev-0002/ev-0010 是章节开头或方法段），
  说明 needle 命中需要更强的“引用语境”判断（下一步：要求同句出现引用标记，
  或先 expand_context 再分类）；
- 未发现可核验的知名学者正面引用；不能据此断言“不存在”，只能报告“本次运行
  未发现”，与 TASK.md 的口径一致。
