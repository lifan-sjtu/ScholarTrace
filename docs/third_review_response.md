# 第三阶段建议回应：消融开关、规则诊断、分类器消融

> 建议日期：2026-12-15；回应日期：2026-12-15。
> 原则：开关必须真正改变执行路径并写入 manifest；实验结论只覆盖实际跑过的配置；
> AI 标注不冒充人工 gold；负结果如实报告。

## 1. 验收清单对照

| 建议 | 状态 | 说明 |
|---|---|---|
| P0 核心修复回归测试保留 | ✅ | 139 个测试通过，ruff 通过 |
| P0 分类/守卫/上下文/规划开关 | ✅ | `classification.mode/use_guards/use_context/expand_context`，`agent.planning_mode` |
| P0 原始 LLM 响应缓存 + manifest | ✅ | `LoggingLLM` 缓存原始响应；`RunManifest` 记录 `planning_mode/classification/model/dataset_version` |
| P0 R0–R6 规则行为诊断 | ✅ 已执行 | `outputs/ablation/rule-diagnosis-1/`，见 §4 |
| P0 46 条独立人工标注 | ⚠️ AI 盲审代替 | `data/evaluation/test_set_v1.csv`，`annotator_id=ai_annotator_1`，不是人工 gold |
| P1 C0–C4 分类器消融 | ✅ 已执行 | `outputs/ablation/classify-1/`，见 §5 |
| P1 S1 系统级消融 | 见 §6 | 规则规划 + 完整分类器 |
| P1 复核 Claim 支持关系、展示真实决策 | ⏳ 未做 | 留待最终运行后从 decision_log 选取 |
| P1 最终运行 + 干净环境复现 | ⏳ 未做 | 先完成消融 |
| P2 报告/PPT | ⏳ 未做 | — |

## 2. 开关实现（默认行为不变）

`configs/*.yaml` 可写：

```yaml
classification:
  mode: hybrid        # rule | llm | hybrid
  use_guards: true    # 关闭后不应用任何语义守卫
  use_context: true   # 是否把已有 context 交给分类器
  expand_context: false  # C4：允许从同一冻结全文补查上下文（需 offsets + document_id）
agent:
  planning_mode: llm  # rule | llm；rule 时 CLI 默认走规则规划器
```

- `mode=rule`：不调用模型（`SimpleNamespace(llm=None)`）。
- `mode=llm`：纯模型，模型失败时返回空类型 + `unknown`，**不回退规则**（此前 `llm` 与 `hybrid` 实际是同一条路径，现已区分）。
- `mode=hybrid`：模型优先、失败回退规则（默认，与历史行为一致）。
- 守卫拆成三组独立开关：`GuardSwitches(positive, subject, other)`，见 `src/scholartrace/research/guards.py`；关闭守卫时 JSON schema、证据来源、`verified` 校验仍保留，不混入消融。
- `expand_context=true` 但 `use_context=false` 时配置校验直接报错。
- `RunManifest` 新增 `planning_mode` / `classification` / `model` / `dataset_version`；`resume` 默认沿用原运行的规划方式，不再默认切回 LLM。
- 规划方式与分类方式独立：`--policy rule` + `classification.mode=hybrid` 即 S1（规则规划 + LLM 分类器），已有单元测试覆盖。

### 2.1 本轮顺带修复

- `agent_role` 原来只认 `R-GAT/SG-Net/Wang et al.` 开头；现在也认“代表作标题开头连续两词位于句首”（如 `Relational Graph Attention Network (R-GAT, ...) uses ...`），否则这类句子会被判成 `generic`。
- OpenAlex 匿名访问自 2026-12 起不能用 cursor 翻到第 2 页（返回 401）。`OpenAlexClient` 现在在没有 `OPENALEX_API_KEY` 时自动改用 `page=N` 翻页，有 key 时仍用 cursor；两种路径都有测试。

## 3. 冻结测试集

- 标注表：`data/evaluation/test_set_v1.csv`（46 条，`label_source=ai_blind_review`）。
  标注字段按建议补齐：`citation_role / sentiment / target_match / context_sufficient / annotation_reason / annotator_id`。
- 样本文件：`data/evaluation/test_set_v1_samples.jsonl`，由 `scripts/freeze_test_set.py` 生成，带 `context / section / verified / document_id / page / offsets / local_path / source_locator` 和 sha256，写入 `test_set_v1_samples.manifest.json`。
- 标签分布：role = adoption 8 / background 16 / comparison 17 / criticism 2 / uncertain 3；
  sentiment = positive 9 / neutral 31 / negative 5 / mixed 1；target_match = yes 36 / uncertain 7 / no 3。
- 覆盖了建议要求的难点：方法采用与比较、扩展与背景、动作主语、多论文共同引用、正负评价、引用对象错误（t037/t046 是 `Wang et al., 2024c`，不是 R-GAT/SG-Net）。

**必须说明的局限**：

1. 标注者是 AI（`ai_annotator_1`），标注时没有查看系统预测，但**不是人工 gold**。与此前 `human_test_set.csv` 里的 AI 复核标签相比：adoption 一致 35/46，sentiment 一致 42/46。
2. 46 条中只有 10 条能回查到 `outputs/runs/*/evidence.json`（其余来自已删除的 `s2-rgat` / `framework-baseline-10` / `formal-10` / `formal-3` / `flow-check-1` 运行目录）。这 36 条没有上下文、章节和全文位置，`traceable=false`。
3. 因为第 2 点，C4 的“上下文补查”在本测试集上**没有真正触发**（`context_expanded_samples=0`）：可回查的 10 条本身已带 context，补查分支只在 context 为空时执行。C4−C3 实际测量的是“把已有上下文交给模型”，不是“补查”。

## 4. 实验一（规则）：R0–R6 行为诊断

脚本：`scripts/rule_diagnosis.py`；输出：`outputs/ablation/rule-diagnosis-1/`（`sample_level.csv`、`transitions.jsonl`、`metrics.json`）。无模型调用。

| 编号 | 正面守卫 | 主语 | 其他 | sentiment acc | 纳入 P / R（预测纳入数） | 与前一行的预测变化数 |
|---|---|---|---|---:|---|---:|
| R0 | 关 | 关 | 关 | 0.652 | 0.333 / 0.250（3） | — |
| R1 | 开 | 关 | 关 | 0.696 | 0.500 / 0.250（2） | 13 |
| R2 | 关 | 开 | 关 | 0.652 | 0 / 0（1） | 0（相对 R0） |
| R3 | 开 | 开 | 开 | 0.696 | 无预测（0） | 13（相对 R2） |
| R4 | 关 | 开 | 开 | 0.696 | 0 / 0（1） | 11（相对 R3） |
| R5 | 开 | 关 | 开 | 0.696 | 0.500 / 0.250（2） | 22（相对 R4） |
| R6 | 开 | 开 | 关 | 0.696 | 无预测（0） | 19（相对 R5） |

读法（46 条、AI 标签，只作行为诊断）：

- 正面守卫（R1−R0）：把 13 条样本的 sentiment/纳入改掉，sentiment +0.043；纳入数 3→2，精确率 0.33→0.50。
- 主语判断（R2−R0）：在本测试集上**没有改变任何预测**——规则词表本身很少把“主语是代表作”的句子判成 adoption，所以主语守卫没有可拦截的对象。
- 其他守卫（R3−R1 / R6−R5）：主要作用是把 `adoption_supported` / `adoption_verb_present` 不过关的句子挡在纳入之外；R3 与 R6 相比差异来自 `ambiguous_attribution` 与采用线索检查。
- R3/R6 预测纳入数为 0：全开守卫在规则路径上非常保守，这与 formal-22 中“规则基线 0 纳入”一致。

## 5. 实验二（分类器）：C0–C4

脚本：`scripts/ablation_classify.py`；输出：`outputs/ablation/classify-1/`（每变体 `config.json / predictions.jsonl / errors.jsonl / metrics.json`，共享 `llm_cache/`）。模型：deepseek-chat，temperature 0。

| 编号 | 配置 | role acc | sentiment acc | sentiment macro-F1 | 纳入 P / R / F1（gold=4） | 实际 LLM 调用 |
|---|---|---:|---:|---:|---|---:|
| C0 | 纯规则 | 0.349 | 0.652 | 0.538 | 0.333 / 0.250 / 0.286 | 0 |
| C1 | 规则 + 守卫 | 0.349 | 0.696 | 0.520 | 无预测 / 0 / — | 0 |
| C2 | 纯 LLM | 0.721 | 0.783 | 0.645 | 1.000 / 0.500 / 0.667 | 46 |
| C3 | LLM + 守卫 | 0.721 | 0.696 | 0.476 | 1.000 / 0.250 / 0.400 | 0（46 次全部命中缓存） |
| C4 | LLM + 守卫 + 上下文 | 0.767 | 0.696 | 0.476 | 1.000 / 0.250 / 0.400 | 9（37 次命中缓存） |

配对 bootstrap（按样本，1000 次，seed 42）的 sentiment 准确率差：

- C1−C0 = +0.043，95% CI [−0.087, +0.174]
- C2−C0 = +0.130，95% CI [−0.043, +0.304]
- C3−C2 = −0.087，95% CI [−0.217, +0.043]
- C4−C3 = 0.000

**结论（仅限本测试集、AI 标签、单次运行）**：

1. 模型分类明显优于规则词表（role 0.35→0.72），但 46 条样本的置信区间都跨 0，不能据此下“显著更好”的结论。
2. **守卫在 LLM 输出上是负贡献**：C3 相对 C2 把 11 条 `positive` 改成 `neutral`，其中按我的标注至少 6 条确实是正面评价（t016/t017/t021/t023/t024/t040），只有约 4 条改对。机制：`positive_evaluation` 要求评价词出现在代表作线索（`Wang et al.` / 年份 / 标题词）附近，而 “RGAT gives consistently higher accuracy …” 这类句子只有简称、没有年份线索，于是被降级。
3. 守卫还有一处明确的误升级：t029 “SG-Net … improve the performance, but it does not show the potential …” 被规则因 `improve` 升级为 `positive`，而模型原本给出的 `mixed` 更接近标注（负面/批评）。`positive_upgrade` 分支不检查转折词，是一个真实缺陷。
4. C4 的 role 提升来自上下文让模型认出 “Dual RGAT module” 里的 RGAT（t032/t042），不是补查；真正的补查贡献在本测试集上无法测量。
5. 纳入决策的 gold 只有 4 条（已核验且目标匹配且采用/正面），P/R/F1 几乎没有统计意义，只能看趋势：守卫提高精确率、降低召回。

**为什么不立刻按这些错误调守卫**：这些样本已经看过结果，再调规则并报告同一测试集就不再是独立结果。守卫的修正（放宽简称线索、`positive_upgrade` 前检查转折/否定）列入下一轮，并需在新建的、带全文的测试集上验证。

## 6. S1 系统级消融

（运行中/结果见下一节。）

## 7. 未完成与下一步

1. 重新冻结一个**可回查全文**的测试集（每条样本保留 `document_id/page/offsets/local_path`），否则 C4 无法测量补查贡献；建议从 formal-11/12/15/22 的 verified 证据中分层抽取 60–100 条。
2. 真人复核 `test_set_v1.csv` 的 46 条（至少复核 adoption 与 positive/negative 两端），记录分歧与裁决；在此之前不输出正式准确率。
3. 修正守卫的两处机制问题，在新测试集上验证后再决定是否默认开启 `positive_upgrade`。
4. 从真实 `decision_log.jsonl` 选取一条由中间证据触发的决策，展示 `observation / alternatives / selected_action / reason / decision_source` 与前后证据 ID。
5. 干净环境复现、课程报告与 PPT。
