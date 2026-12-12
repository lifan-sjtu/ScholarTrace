# formal-11 复核与 Agent 能力缺陷

> 复核对象：`outputs/runs/formal-11`（150 候选、24 全文、19 证据、6 次身份核验）。
> 复核口径：只有“引用论文自身采用/扩展/复用代表作”或“明确指向代表作的正面评价”才纳入；
> 综述介绍、baseline 列表、代表作自身方法描述不计。逐条记录见
> `outputs/runs/formal-11/human_review.json`（AI 辅助复核，需人工确认）。

## 1. 复核结论

| 项目 | 数量 |
|---|---|
| 证据总数 | 19 |
| 机器纳入正向结论 | 4 |
| 严格确认应纳入 | 0 |
| 应剔除 | 3（ev-0010、ev-0011、ev-0014） |
| 存疑 | 1（ev-0007） |
| 漏掉的真正采用 | 1（ev-0016，LGESQL 的 Dual RGAT） |
| 类型标错但不影响结论 | 2（ev-0004、ev-0008） |

一句话：**agent 能找到引用句，但还不能可靠判断“这句话是谁在采用谁”。**
这是当前最核心的能力缺陷，不是定位或下载问题。

## 2. P0 缺陷

### 2.1 引用意图归属错误（最严重）

机器把以下句子判成“方法采用/扩展”并纳入：

- ev-0007：`... RGCN ... and RGAT ... are applied to encode each node.`
  主语是泛指的图编码器，未出现引用论文自身的选择；可能是 related work。
- ev-0010：`14) R-GAT+BERT ... is the RGAT model that uses a pre-trained BERT ...`
  这是实验部分的 baseline 列表，描述一个变体，不是引用论文扩展了 RGAT。
- ev-0011：`R-GAT Wang et al. (2020c,h) propose to extend the classic GAT ...`
  主语是 Wang et al.，描述的是代表作自身如何扩展 GAT，不是引用论文扩展了 RGAT。
- ev-0014：`The authors of SG-Net [45] used syntax information ...`
  主语是 SG-Net 的作者，是综述对代表作的介绍，不是引用论文采用了 SG-Net。

同时漏掉：

- ev-0016：`In each layer l, two RGATs (Wang et al., 2020b) capture the structure ...`
  LGESQL 的 Dual RGAT 层确实使用了两个 RGAT，是真正的采用/扩展；因为句中没有
  `use/adopt/apply` 类动词，被 `adoption_verb_present` 守卫误杀。

**根因**：分类只看单句词面，没有判断

1. 句子所在 section（related work / method / experiments）；
2. 动作的主语是谁（we/our model vs Wang et al./the authors of SG-Net）；
3. “采用”是引用论文的行为，还是对代表作自身方法的描述。

`Evidence.section` 目前全部为 null，等于放弃了最重要的上下文信号。

### 2.2 正向评价检测几乎失效

19 条证据的 `sentiment` 全部是 neutral，`positive_evidence` 的 4 条全部来自
“方法采用/扩展”，没有一条来自明确正面评价。原因：

- `positive_supported` 要求评价词出现在代表作线索 120 字符内；
- 综述里“achieved state-of-the-art”描述的是代表作自身结果，不是引用论文的评价；
- 规则词表偏保守，LLM 分类又常把描述性句子判为 neutral。

结果是报告里“明确正面评价 0 条”，但这不一定是事实，可能是检测能力不足。

### 2.3 全文覆盖率低，且不会换代表作

- 150 条候选只拿到 24 篇全文（16%）；
- 三篇代表作各分配约 6–8 篇全文，TACL 2024 一篇正文证据都没有；
- 系统没有“这篇代表作连续 N 篇全文都定位失败 → 换一篇代表作/扩大候选”的策略，
  只能如实写“未发现”，但课程要求逐篇分析，这会显得覆盖不足。

### 2.4 引用消歧仍不可靠

- 同一作者同年多篇论文（Wang et al., 2020a/b/c/d）经常无法区分；
- ev-0017 的理由把 `RATSQL (Wang et al., 2020a)` 当成目标论文，实际 RATSQL 不是 RGAT；
- 数字引用 `[29, 138, 71]` 只能确认“组里包含目标编号”，不能确认评价指向；
- `match_reference` 对长尾格式/扫描版 PDF 仍会失败。

### 2.5 知名学者识别是弱代理

- 用 h-index ≥ 40 找候选，只能说明“高影响力作者”，不等于“知名学者”；
- ORCID 雇佣记录经常没有 `role-title`，6 次核验里多条是 `insufficient`；
- 没有接入 Fellow/院士/奖项名单，也没有处理同名作者与多段雇佣关系的机构冲突；
- 报告把所有核验记录（含 insufficient）都列在 3.1，噪声较大。

### 2.6 停止与重规划能力不足

- formal-11 以 `stagnation` 结束：模型在剩余组合上连续 8 步 no-op；
- 没有“跳过这篇代表作，把预算转给另一篇”的显式动作；
- 阶段预算是静态的，不按“某篇代表作的产出率”动态分配；
- 停止原因虽然真实，但不是“证据充分”的理想停止。

### 2.7 没有评测闭环

- 没有人工标注集，无法报告引用意图分类的 precision/recall；
- `claims` 是模板拼接，`claim_problems` 只检查 evidence_id 是否存在，不检查语义是否被证据支持；
- 报告没有逐条置信度/人工复核状态，读者无法区分“强证据”和“弱证据”。

## 3. P1 缺陷

1. **证据召回偏保守**：`adoption_verb_present`、`adoption_supported`、`ambiguous_attribution`
   三道守卫叠加后，ev-0016 这类真实采用被误杀；需要用 section/主语判断替代部分词面守卫。
2. **全文获取**：OA 率 16%，没有 GROBID/OCR 兜底；扫描版、出版商墙、无 OA 链接的论文直接丢失。
3. **报告可读性**：证据表 19 行里 15 行是 background/theory，真正有信息量的只有 4 行；
   报告应默认突出“纳入/高价值”证据，而不是平铺全部。
4. **身份核验记录**：`organization` 可能取 ORCID 第一段雇佣，与 `source_excerpt` 里的机构不一致；
   需要同时保留“当前机构”和“核验时引用的机构”。
5. **可复现性**：LLM 网关输出有波动；旧 run 的 `git_commit` 与当前 HEAD 不一致；
   正式提交前应固定模型、温度、提示词版本，并保存完整配置快照。

## 4. 建议修复顺序

| 优先级 | 改动 | 预期效果 |
|---|---|---|
| P0 | 接入 section 检测（GROBID 或 PyMuPDF 标题规则），写入 `Evidence.section` | 能区分 related work / method / experiments |
| P0 | 分类改为三问：①句子在讲代表作吗？②主语是谁？③引用论文是否采用/扩展？ | 解决 4/4 假阳性与 ev-0016 假阴性 |
| P0 | 产出率调度：某代表作连续 5 篇全文 0 证据 → 换代表作或扩大候选 | 避免TACL 0 证据仍占满预算 |
| P0 | 用参考文献条目（含 2020b 后缀）做消歧，禁止“编号组里含目标”就算命中 | 降低错误归因 |
| P0 | 标注 30–50 条句子，报告分类 precision/recall | 有可量化的能力边界 |
| P1 | 身份核验接入 Fellow/院士/奖项名单，ORCID 保留全部雇佣记录 | 减少 insufficient 与机构错配 |
| P1 | 报告默认只展开纳入证据，background 折叠 | 提升可读性 |
| P2 | GROBID + OCR + 跨 run 缓存 | 提高全文覆盖率与定位率 |

## 5. 当前能可靠做到的事

- 真实检索作者、代表作、150 条后续引用；
- 下载并解析 24 篇开放全文，定位 19 条正文引用句，保留页码/偏移/原文；
- 对引用论文作者做 h-index 候选筛选，调用 ORCID 核验 6 位作者；
- 全程记录决策、工具参数、模型原始输出、缺口与预算；
- 生成可回查的中文 HTML 报告、claims、coverage 和交互看板；
- 在证据不足时如实写“未发现≠不存在”，没有编造正面评价。

这些是系统的真实能力边界；在修复 2.1 之前，不建议把“方法采用/扩展”的计数当作
可靠的影响力结论，报告中应标注为“待人工复核的候选”。


## 6. 修复后复测（2026-12-12）

已实现并提交 `adf2b00`：

- 从 PDF 原始分页文本检测章节，写入 `Evidence.section`；
- 分类时区分动作主语：引用论文自身（we/our）、代表作作者/方法（R-GAT proposes / The authors of SG-Net）、泛指描述；
- related work / introduction / background / experiments 中的泛指描述不计采用；
- 方法章节允许没有 use/adopt 动词的真实采用；
- 报告证据表新增“章节”列。

在 `formal-11` 的 19 条复核集上重跑分类：

| 指标 | 修复前 | 修复后 |
|---|---|---|
| 机器纳入 | 4 | 1 |
| 严格确认 | 0 | 1（LGESQL Dual RGAT） |
| 假阳性 | 3 | 0 |
| 假阴性 | 1 | 0 |

`formal-12` 重新运行结果：150 候选、24 全文、20 证据、1 条纳入、6 次身份核验、
2/3 篇代表作有正文证据。P0-1 已基本解决；P0-2（明确正面评价）仍然为 0，
TACL 2024 仍然 0 证据，P0-3/P0-4/P0-5 尚未处理。


## 7. 正面评价检测（已实现，2026-12-12）

参考 SciCite 的 `GOOD_ADJ`、`BETTER_SOLUTION`、`COMPARISON_ADJ`、
`AMPLIFIERS`/`DOWNTONERS` 词表，新增 `positive_evaluation()`：

1. **评价对象归属**：评价词必须靠近代表作线索（RGAT/SG-Net/Wang et al. 年份/标题实词）；
   括号里的并列引用、`such as ... and so on` 的方法列表不算。
2. **否定/降格**：评价词前 60 字符出现 not/no/hardly/barely/only/slightly 等不算。
3. **比较对象**：`Compared with RGAT, ... better`、`X outperforms RGAT`、
   `RGAT is outperformed by X` 都不算正面。
4. **强度分级**：
   - `citer_evaluative`：effective/powerful/excellent/robust 等明确评价；
   - `comparison_positive`：outperform/improve/superior 等比较优势；
   - `reported_result`：achieved state-of-the-art / best results 等结果转述；
   - `weak_evaluative`：useful/helpful/good 等弱评价，记 positive 但不纳入结论。
5. **纳入规则**：只有强正面评价或“直接采用/扩展/复用”才进入实质性正向影响。

在 `formal-11` 的 19 条复核集上重跑：

- 强正面评价：0 条；
- 弱正面评价：1 条（ev-0004 “intuitively useful”，不纳入）；
- 方法采用：1 条（LGESQL Dual RGAT，纳入）；
- 假阳性：0 条。

这说明该样本里确实没有“引用论文明确称赞代表作”的强证据；系统现在能区分
“弱评价/转述结果/真正评价”，不会再把 “To better model” 或整组方法的成绩
算成代表作的正面评价。P0-2 的检测能力已补上，但真实语料中的强正面评价仍然稀少，
需要在更多代表作/候选上验证召回率。


`formal-15` 重新运行结果：150 候选、24 全文、19 证据、1 条纳入（LGESQL Dual RGAT）、
1 条弱正面评价（“intuitively useful”，不纳入）、8 次身份核验、2/3 篇代表作有正文证据。
强正面评价仍为 0，说明该语料中“引用论文明确称赞代表作”的句子确实稀少；检测器现在
能区分弱评价、结果转述与真正评价，不会再把 “To better model” 或整组方法的成绩算成
代表作的正面评价。
