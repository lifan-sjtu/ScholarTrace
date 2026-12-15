# ScholarTrace 当前进度与问题

> 快照日期：2026-12-15（第三阶段消融已执行，见 §10）
> 对应代码：`main` / 见 `git log -1`
> 最终运行：`outputs/runs/formal-22/`

## 1. 一句话进度

系统已经可以**真实端到端运行、逐篇分析 3 篇代表作、保留可回查证据、输出中文报告和交互看板**；
课程交付还差**课程设计报告 PDF、课堂 PPT、最终 run 的人工复核、干净环境复现**。
研究上的主要短板是**强正面评价为 0**、**adoption 正例只有 11 条**。

## 2. 当前最终运行：formal-22

| 指标 | 数值 |
|---|---:|
| 代表作 | 3 篇（RGAT / SG-Net / A Survey of Domain Adaptation for Machine Translation） |
| 候选引用 | 150 |
| 全文 | 24 |
| 正文证据 | 20（19 verified、1 insufficient） |
| 纳入实质性正向影响 | 1（LGESQL Dual RGAT） |
| 弱正面评价 | 1（不纳入） |
| 有证据的代表作 | 3/3 |
| 身份核验 | 5 |
| 全文覆盖率 | 16% |
| 停止理由 | 程序化覆盖率摘要 + stagnation |

说明：

- TACL 2024 因开放全文获取率过低，已通过 `selection.exclude_paper_ids` 替换为
  《A Survey of Domain Adaptation for Machine Translation》；
- `formal-22` 的 manifest commit 是 `b1966e5`，当前 HEAD 是 `3874b0d`；
  运行时的配置已写入 `input.yaml`，但严格复现建议以当前 HEAD 再跑一次。

## 3. 已完成的能力

### 3.1 Agent 与证据链

- 16 个工具：作者、代表作、候选引用、全文、参考文献、定位、分类、身份核验、结论、缺口、结束；
- 状态机 + 阶段预算 + 工具白名单 + 幂等/去重 + checkpoint；
- 结论只使用 verified 证据，每条 claim 带 `evidence_id`；
- 覆盖不足时拒绝提前 `finish`；
- 低产出代表作自动换选（连续 5 篇全文 0 证据）；
- S2 citation contexts 兜底（PDF 不可得时生成 `insufficient` 证据）；
- 程序化停止理由：`papers_with_evidence=3/3; evidence=20; ...`。

### 3.2 NLP 分类

- 引用意图：background / theory / method_adoption / dataset_reuse / code_reuse / method_extension / comparison；
- 引用情感：positive / negative / neutral / mixed / unknown；
- 评价类型：citer_evaluative / comparison_positive / reported_result / weak_evaluative；
- 动作主语：citer / target / generic；
- 章节检测：related_work / introduction / background / method / experiments / conclusion；
- 精度守卫：否定/降格、比较对象、并列方法列表、代表作自身描述、baseline 列表。

### 3.3 数据与身份

- OpenAlex / Semantic Scholar / Unpaywall / arXiv / ORCID / Wikidata；
- ORCID 雇佣记录 + Wikidata 奖项/学会/雇主核验；
- DOI 优先的参考文献匹配；
- GROBID TEI 客户端（未连真实服务验证）。

### 3.4 报告与界面

- 中文 HTML 报告；
- 静态交互看板；
- 浏览器本地服务；
- 原生桌面窗口（pywebview）；
- 证据筛选：代表作、用途、倾向、评价类型、是否纳入；
- 分页（每页 50 条）。

### 3.5 工程质量

- 122 个测试全部通过；
- `ruff check src tests scripts` 全部通过；
- `pymupdf` 已进入基础依赖；
- PDF 下载 50MB 上限；
- 提示词注入防护；
- `run_id` 路径穿越校验；
- `.env` 不入库。

## 4. 实验与评测

### 4.1 标注集

- 200 条 AI 复核标注；
- adoption 正例 40 条；
- positive 13 条、negative 3 条；
- 类别：background、target_description、baseline、survey、adoption、comparison、
  reported_result、weak_evaluation、limitation、unrelated_citation。

### 4.2 评测指标（按 run）

| run | 说明 | adoption precision | adoption recall |
|---|---|---:|---:|
| formal-11 | 修复前 | 0.0 | 0.0 |
| formal-12 | 修复后 | 1.0 | 1.0 |
| formal-15 | 修复后 | 1.0 | 1.0 |

总体（混合修复前后）：precision 0.2647、recall 0.8182，不能作为最终能力结论。

### 4.3 EM 半监督

- 默认 EM 降低精度和 F1；
- 最佳变体（固定先验、1 次迭代）F1 0.510 → 0.545；
- 正例只有 11 条，不能视为显著；
- 不建议放进主流程。

### 4.4 自注意力

- 冻结 DistilBERT `[CLS]` + 线性探针；
- positive vs rest：accuracy 0.658、macro F1 0.539、positive F1 0.305；
- adoption：accuracy 0.658、macro F1 0.559、positive F1 0.349；
- 目标方法名→评价词注意力：positive 0.0312、non-positive 0.0064（n=10）；
- 结论：自注意力适合做**归因可视化**，不足以替代分类器。

## 5. 未解决问题

### P0（提交前必须）

1. **课程设计报告 PDF 未写**（6–8 页）；
2. **课堂 PPT 未做**；
3. **最终 run 没有人工复核**：`formal-22` 只有 AI 复核，`human_confirmed=false`；
4. **干净环境复现未做**；
5. **强正面评价为 0**：只有 1 条弱评价，课程要求的“明确正面评价”没有实证；
6. **标注仍以 AI 复核为主**：200 条中 adoption 正例 40 条，但需要人工抽检确认。

### P1（重要，但可延后）

1. **GROBID 未真实验证**：镜像站 blob EOF，Wang 2020a/b/c/d 消歧未验证；
2. **S2 key 未批准**：匿名可用但 429 频繁，无法大规模扩标注；
3. **Athar 数据集不可用**：原始站点失效，无法训练情感分类器；
4. **`cli.py` / `tools/builtin.py` 未拆分**：分别约 42KB / 78KB；
5. **未加 mypy**：ruff 已通过，类型检查尚未引入；
6. **看板未做原文高亮/引用关系图谱**；
7. **桌面窗口未打包 exe**。

### P2（加分/长期）

1. 引用关系图谱；
2. 原文高亮；
3. OCR/扫描版 PDF；
4. 多领域/多学者扩展；
5. 自动评测与消融实验。

## 6. 交付物状态

| 交付物 | 状态 |
|---|---|
| 代码仓库 | ✅ 已推送到 `github.com/lifan-sjtu/ScholarTrace` |
| README / 运行说明 | ✅ |
| 系统原始输出 | ✅ `outputs/runs/formal-22/` |
| 证据表 | ✅ `evidence.json` |
| 覆盖统计 | ✅ `coverage.json` |
| 决策/工具日志 | ✅ |
| 标注集 | ✅ 120 条 AI 复核 |
| 课程设计报告 PDF | ❌ |
| 课堂 PPT | ❌ |
| 干净环境复现记录 | ❌ |
| 人工复核记录 | ⚠️ 仅 AI 复核 |

## 7. 关键文件

- `README.md`：运行说明；
- `docs/code_map.md`：逐文件作用；
- `docs/project_audit.md`：多视角严格审计；
- `docs/remaining_issues_plan.md`：剩余问题与状态；
- `docs/nlp_knowledge_map.md`：NLP 知识地图；
- `docs/self_attention_experiment.md`：自注意力实验；
- `docs/em_experiment.md`：EM 实验；
- `data/evaluation/citation_evidence_labeled.jsonl`：120 条标注；
- `outputs/runs/formal-22/`：最终运行产物。

## 8. 建议下一步

1. 冻结代码，用当前 HEAD 重跑一次最终 run（消除 manifest commit 不一致）；
2. 对最终 run 做人工复核，至少抽查 20%；
3. 写课程设计报告 PDF（6–8 页）；
4. 做课堂 PPT（10–12 页，一个完整案例）；
5. 干净环境复现；
6. 有时间再补 GROBID / S2 key / 扩充正例。

## 9. 快速复现

```bat
:: 冒烟（不花模型）
scripts\run_agent.bat rule smoke-1

:: 正式运行
scripts\run_agent.bat llm formal-23

:: 浏览器看板
scripts\serve_ui.bat 8787

:: 原生桌面窗口
scripts\desktop_ui.bat

:: 静态看板
scripts\run_dashboard.bat formal-22

:: 测试与静态检查
python -m pytest
python -m ruff check src tests scripts
```

## 10. 第三阶段（2026-12-15）：消融开关与实验

- 新增可切换的分类器配置（`mode/use_guards/use_context/expand_context`）与规划配置
  （`agent.planning_mode`），默认行为不变；`RunManifest` 记录实际开关。
- 新增 `scripts/freeze_test_set.py`、`scripts/ablation_classify.py`、`scripts/rule_diagnosis.py`。
- 冻结测试集 `test_set_v1`（46 条，AI 盲审标注，非人工 gold；仅 10/46 可回查历史证据）。
- 结果：模型分类 role acc 0.35→0.72，但守卫在 LLM 输出上是负贡献（C3−C2 sentiment −0.087）；
  `positive_upgrade` 会把批评句误升级为正面；C4 的上下文补查在当前测试集上无法测量。
  详见 `docs/third_review_response.md`。
- 顺带修复：OpenAlex 匿名 cursor 翻页 401 → 无 key 时自动改用 `page=N`。
- 系统级消融（同日）：S0 `baseline-23`（13 全文/11 证据/2 纳入，含 1 条 Stanford Parser 误纳入）、
  S1 `s1-25`（13/11/1）、S2 `formal-23`（10/6/1，3 次身份核验）。LLM 规划单次运行波动大，不下优劣结论。
  详见 `docs/third_review_response.md` §6。
