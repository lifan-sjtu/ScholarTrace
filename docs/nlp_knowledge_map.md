# 自然语言处理知识地图（面向 ScholarTrace）

> 目的：把项目里遇到的问题映射到 NLP 子任务、经典论文和可落地技术，
> 避免只会写规则、不知道该借什么方法。阅读顺序按“先任务、后模型”排列。

## 1. 先把任务拆成 NLP 问题

ScholarTrace 表面是“引用分析”，实际包含 7 个 NLP 子任务：

| 子任务 | 项目里的位置 | 对应 NLP 技术 |
|---|---|---|
| 文档结构解析 | `research/fulltext.py`、GROBID | document layout analysis、PDF parsing、section segmentation |
| 参考文献解析 | `MatchReferenceTool` | reference parsing、entity linking、DOI matching |
| 引用句定位 | `LocateCitationTool` | text retrieval、sentence boundary、reference resolution |
| 引用意图分类 | `classify_citation` | citation intent classification（background/method/result） |
| 引用情感分类 | `positive_evaluation` | citation sentiment analysis、aspect-based sentiment |
| 评价对象归属 | `agent_role`、`positive_evaluation` | semantic role labeling、coreference、attribution |
| 作者消歧 | `research/author_resolution.py` | entity resolution、author name disambiguation |

**关键认知**：引用意图和引用情感是两个独立维度。
- 意图回答“这句话在做什么”（背景/方法/结果）；
- 情感回答“这句话对被引论文是什么态度”（正/负/中）。
一句话可以是 `background + neutral`，也可以是 `method + positive`。SciCite 只标意图，不标情感；Athar 只标情感，不标意图。

## 2. 引用意图：SciCite / Jurgens

### 经典工作

- Jurgens et al. (2018), *Measuring the Evolution of a Scientific Field through Citation Frames*, TACL。
  提出 citation frames，把引用意图分为 background / method / result 等，并发布人工词表。
- Cohan et al. (2019), *Structural Scaffolds for Citation Intent Classification*, NAACL。
  SciCite 数据集，标签为 `background / method / result`，并给出词表 + BiLSTM 基线。
- Semantic Scholar API 的 `intents` 字段：`methodology / background / result`，
  和 SciCite 的三分类基本对应。

### 可借鉴

1. **用 intents 做先验过滤**：`background` 基本不可能是“采用/正面评价”，
   只有 `methodology` / `result` 才进入细分类。项目现在还没用这个过滤。
2. **词表是特征，不是分类器**：SciCite 的 `GOOD_ADJ`、`BETTER_SOLUTION`、
   `COMPARISON`、`NEGATION` 可以作为可审计的 baseline，但不要只靠词表。
3. **上下文窗口**：引用句前后各 1–2 句往往决定“采用”还是“背景”，
   所以 `expand_context` 很重要。

### 项目现状

- `classify_quote()` 已用 SciCite/Jurgens 词表；
- `positive_evaluation()` 已用 `GOOD_ADJ` / `BETTER_SOLUTION` / `AMPLIFIERS` / `DOWNTONERS`；
- 还没用 S2 `intents` 做前置过滤，也没训练分类器。

## 3. 引用情感：Athar 与“克制表达”

### 经典工作

- Athar (2011), *Sentiment Analysis of Scientific Citations*。
- eLife 的 `citation-sentiment-analysis` 仓库：Athar 数据集 + Naive Bayes 基线 + 类别平衡实验。
- SemEval ABSA 系列（Pontiki et al., 2014–2016）：aspect-based sentiment，
  要求同时判断“评价对象”和“情感倾向”。

### 关键难点

学术论文避免强烈情绪词，负面评价常用：

- `rather unexplored`
- `fall short`
- `neglect`
- `overlook`
- `limited to`
- `outerform`（原文拼写，实际多为 outperform 的否定/对比）

正面评价也常用克制表达：

- `effective`
- `promising`
- `well-designed`
- `state-of-the-art`
- `achieves competitive results`

### 可借鉴

1. **先判断评价对象，再判断情感**：这是 ABSA 的核心。我们的 `agent_role`
   和 `positive_evaluation` 就是在做这件事。
2. **否定/对比/降格必须建模**：`not effective`、`hardly effective`、`only slightly better`
   不能算正面。
3. **数据不平衡**：Athar 数据集正面/负面样本都很少，随机准确率会骗人；
   应报告 per-class precision/recall/F1，而不只是 accuracy。

### 项目现状

- 已有词表 baseline 和四分类；
- 没有训练 Athar 分类器（数据集站点失效）；
- 58 条 AI 复核标注可做 few-shot/小样本评测，但正例只有 3 条，不能训练稳定模型。

## 4. 评价对象归属：SRL / coreference / attribution

这是项目目前最难、也最值得补的部分。

### 问题本质

句子：

> “R-GAT (Wang et al., 2020) proposes a novel dependency tree structure ...”

- 语法主语：R-GAT
- 动作：proposes
- 语义角色：R-GAT 是“提出者”，不是“采用者”
- 引用论文没有采用 R-GAT，只是在描述它

而：

> “In each layer, two RGATs (Wang et al., 2020b) capture the structure ...”

- 语法主语：two RGATs
- 动作：capture
- 语义角色：引用论文的模型使用 RGAT 作为组件
- 这是“采用”

### 相关技术

- **Semantic Role Labeling (SRL)**：识别谓词及其论元（Agent/Patient/Theme）。
  可用 spaCy dependency parsing 做轻量版：找动词的主语/nsubj 和宾语/obj。
- **Coreference Resolution**：`it`、`their method`、`this approach` 指代谁。
  引用句里的代词经常决定评价对象。
- **Attribution / Information Extraction**：OpenScholar 的 `insert_attributions_posthoc`
  本质是“这句话由哪段 passage 支撑”，和“这个评价由谁发出”是同一类问题。

### 可落地方案

1. 用 spaCy dependency parse 找出引用句的动词及其主语；
2. 主语包含 `we/our/this paper/our model` → citer；
3. 主语包含目标方法/作者 → target；
4. 其他 → generic；
5. 对 `it/their/this` 做 coreference，找不到就标 `uncertain`，不强行归属。

项目当前的 `agent_role()` 是正则近似版；下一步可以升级为 dependency-based，
但需要 spaCy 模型（`en_core_web_sm`）和少量人工校验。

## 5. 文档结构与 GROBID

### 相关工作

- GROBID（Lopez, 2009）：PDF → TEI，输出 `biblStruct`、`ref target`、章节结构。
- LayoutLM（Xu et al., 2020）：文本 + 版面预训练，适合扫描版/复杂版式。
- S2ORC（Lo et al., 2020）：大规模全文结构化语料，含段落、章节、引用标记。

### 对项目的意义

- **章节检测**：现在用 PyMuPDF 文本启发式，GROBID 的 TEI 更准；
- **参考文献消歧**：`biblStruct` + `ref target` 是解决 Wang 2020a/b/c/d 的正解；
- **全文覆盖**：GROBID 不能解决“拿不到 PDF”，只解决“拿到 PDF 后读不准”。

### 项目现状

- `research/grobid.py` 已实现 TEI 解析和 DOI/标题匹配；
- Docker 镜像未拉成（镜像站网络 EOF），未连真实服务验证。

## 5.5 自注意力：为什么它对引用分析很重要

### 机制

自注意力的核心是让每个 token 根据与其它 token 的相关性加权聚合信息：

```text
Attention(Q, K, V) = softmax(QK^T / sqrt(d_k)) V
```

在 Transformer encoder 中，Q/K/V 来自同一句话的不同线性投影，因此称为
self-attention。多头注意力让模型同时学习多种关系（句法、指代、语义相似等）。

### 对本项目的意义

引用句的判断经常依赖**长距离依赖**：

> “R-GAT (Wang et al., 2020), which reshapes the dependency tree, is **effective** for ABSA.”

- “R-GAT” 和 “effective” 相距较远；
- 词表规则只能看 120 字符窗口；
- 自注意力可以让 “effective” 直接关注 “R-GAT”，同时忽略括号里的作者年份；
- 这正是 `positive_evaluation` 和 `agent_role` 想用规则模拟的能力。

### 三种可落地用法

1. **引用语境编码**：用 SciBERT/DistilBERT 编码 `quote + context`，
   取 [CLS] 或 attention pooling，接线性分类器，判断 adoption/sentiment。
2. **评价对象归属**：提取目标方法名 token 对评价词 token 的注意力权重，
   作为“这句话在夸谁”的可视化证据；注意力高不代表因果，但能辅助人工复核。
3. **长上下文**：把 section 级别的上下文（方法段/实验段）一起编码，
   而不是只看单句，缓解“we”指代和章节意图缺失。

### 当前项目的限制

- 本机没有 torch/transformers，暂时不能跑真实模型；
- 标注只有 120 条，adoption 正例 11 条，直接 fine-tune 很容易过拟合；
- 更稳妥的顺序是：冻结预训练 encoder + 线性探针 → 少量标注 → 再考虑微调；
- 注意力权重只能作为辅助证据，不能替代人工判断。

### 建议实验

| 步骤 | 做法 | 目的 |
|---|---|---|
| 1 | 安装 `torch` CPU + `transformers`，加载 `distilbert-base-uncased` 或 SciBERT | 建立编码器 |
| 2 | 冻结 encoder，取 [CLS] 向量，接 logistic regression | 与 NB/EM 基线比较 |
| 3 | 5 折交叉验证，报告 adoption/sentiment 的 per-class F1 | 看是否真的优于词表 |
| 4 | 提取目标方法名→评价词的注意力，人工抽查 20 条 | 验证“注意力是否指向正确对象” |
| 5 | 若正例扩到 40–50 条，再尝试微调最后一层 | 控制过拟合风险 |

## 6. 检索与重排

### 相关工作

- BM25 / dense retrieval（DPR, Karpukhin et al., 2020）；
- Cross-encoder reranking；
- OpenScholar（Asai et al., 2024）：检索 → 重排 → 生成 → 引用归因；
- PaperQA2（Skarlinski et al., 2024）：把论文检索、证据收集、回答串成 agent 工具。

### 对项目的意义

- 候选引用 150 条，不可能全部精读；需要“先检索相关段落，再重排”；
- 当前是按引用次数排序 + 规则定位，没有 semantic reranking；
- 可以用 S2 `contextsWithIntent` 先做便宜筛选，再对 top 段落做 LLM 分类。

## 7. 作者消歧

### 相关工作

- Author Name Disambiguation（AND）是实体消歧的一个子任务；
- 常用线索：ORCID、机构、合作者、研究主题、邮箱/主页；
- OpenAlex 的 author ID 是弱标注，不能直接当 gold。

### 项目现状

- `author_resolution.py` 已用姓名 + 机构 + ORCID；
- 但引用论文作者的身份核验仍依赖 h-index + ORCID/Wikidata；
- 同名作者（如 Wang et al.）仍是风险。

## 8. 评测方法

### 必须报告的指标

- 分类：precision / recall / F1（per-class），不能只报 accuracy；
- 检索：Recall@K、MRR；
- 归属：人工确认的“评价对象正确率”；
- 覆盖：全文获取率、正文核查覆盖率、引用定位率；
- 稳定性：同一输入重复运行的方差。

### 标注质量

- 至少两人独立标注，报告 Cohen's kappa；
- 分歧保留 `uncertain`，不要强行二分类；
- 抽样 20% 做回查，报告原文回查忠实度。

### 项目现状

- 58 条 AI 复核标注，不是严格人工 gold；
- 有 `evaluate_review.py` / `evaluate_labeled.py`；
- 还没有双人标注和 kappa。

## 9. 与当前缺陷的对应关系

| 当前缺陷 | 对应 NLP 技术 | 可落地改进 |
|---|---|---|
| 代表作/引用意图混淆 | citation intent + SRL | 用 S2 intents 过滤 background；用 dependency parse 找主语 |
| 正面评价漏检 | citation sentiment + ABSA | 用 Athar 少样本/分类器；先判评价对象再判情感 |
| Wang 2020a/b/c/d 误配 | reference parsing + entity linking | GROBID TEI `biblStruct` / `ref target` |
| 章节缺失 | document layout | GROBID / LayoutLM |
| 全文覆盖低 | retrieval + OA discovery | arXiv API、Unpaywall、S2 contexts |
| 作者身份弱 | entity resolution | ORCID + Wikidata + 官方 Fellow 名单 |
| 停止理由不可信 | agent evaluation | 程序化覆盖率 + 人工复核 |

## 10. 建议阅读顺序

1. Jurgens et al. (2018) — citation frames；
2. Cohan et al. (2019) — SciCite；
3. Athar (2011) + eLife notebook — citation sentiment；
4. GROBID 文档 — TEI 结构；
5. OpenScholar — 检索/重排/归因；
6. PaperQA2 — agent 工具循环；
7. S2ORC — 大规模全文结构；
8. LayoutLM — 版面理解（可选）。

## 11. 一句话总结

ScholarTrace 的下一步不是“更大的模型”，而是把 NLP 子任务拆清楚：
**引用意图 ≠ 引用情感 ≠ 评价对象归属**。
先把这三件事分别做对，再谈 agent 的自主决策和报告生成。
