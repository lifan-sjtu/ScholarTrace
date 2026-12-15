# 引用证据标注集

`citation_evidence_labeled.jsonl` 目前包含 39 条真实证据，来自 `formal-11` 与
`formal-12` 的人工复核（AI 辅助整理，需人工确认）。字段：

- `quote`：引用句原文；
- `section`：所在章节（可能为 null）；
- `machine_types` / `machine_sentiment` / `machine_included`：系统原始判断；
- `human_verdict`：人工复核结论；
- `adoption_label`：引用论文是否真的采用/扩展/复用了代表作；
- `sentiment_label`：positive / neutral / negative。

## 标注口径

1. **adoption_label=true**：引用论文自身在方法/实验中采用、扩展、复用代表作，
   或给出明确指向代表作的正面评价。
2. **adoption_label=false**：只是背景列举、综述介绍、baseline 列表、
   代表作自身方法描述、比较对象。
3. **sentiment_label**：只看引用句对代表作的评价倾向；描述性句子记 neutral。
4. 不确定时标 `uncertain`，不要强行二分类。

## 扩充到 50–100 条

- 从 `outputs/runs/*/evidence.json` 随机抽取，按论文/章节分层；
- 每条至少标注 `adoption_label` 和 `sentiment_label`；
- 保留 `run_id` + `evidence_id`，便于回查原文；
- 用 `scripts/evaluate_labeled.py` 计算 adoption precision/recall 与 sentiment accuracy。

## 已知偏差

当前 39 条主要来自 RGAT/SG-Net 的引用，TACL 2024 样本为 0；
背景类偏多，正例很少。扩充时应优先补：
- 明确正面评价（effective/powerful/outperform/state-of-the-art）；
- 方法采用/扩展；
- 负向/质疑引用；
- TACL 2024 的引用句。


## 人工抽检

`human_confirm.csv` 抽取 30 条（10 条 adoption、5 条 positive、5 条 negative、
10 条 neutral），供人工确认。只需填写 `human_adoption` / `human_sentiment`，
即可计算 AI 标注与人工判断的一致率。

## 第三阶段：冻结测试集与消融

- `test_set_v1.csv`：46 条，`label_source=ai_blind_review`，`annotator_id=ai_annotator_1`。
  由 AI 在不查看系统预测的情况下标注，**不是人工 gold**；字段含
  `citation_role / sentiment / target_match / context_sufficient / annotation_reason`。
- `test_set_v1_samples.jsonl` + `.manifest.json`：由 `scripts/freeze_test_set.py` 生成，
  带上下文、章节、核验状态、全文位置和 sha256。只有 10/46 能回查到历史 evidence.json。
- `human_test_set.csv` / `human_confirm.csv` 仍是空白的人工表单，未填写，不能报告人工一致率。
- 消融结果：`outputs/ablation/classify-1/`（C0–C4）、`outputs/ablation/rule-diagnosis-1/`（R0–R6），
  说明见 `docs/third_review_response.md`。
