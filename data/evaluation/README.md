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


## 待标注文件

`to_label.csv` 目前有 19 条来自 `formal-15` / `formal-16` 的去重证据。
我已按同一复核口径填了 **AI 预标注**（`label_source=ai_prelabel`），
但它们不是人工 gold label，需要你们逐条确认或修改。

确认后把 `label_source` 改成 `human`，或直接在 CSV 里改
`adoption_label` / `sentiment_label`，再追加到 `citation_evidence_labeled.jsonl`。
评测脚本默认只统计人工标注；加 `--include-prelabel` 会同时报告预标注指标。


## 当前规模（2026-12-12）

`citation_evidence_labeled.jsonl` 共 **120 条**，全部为 AI 复核标注
（`label_source=ai_review`），不是严格人工 gold label。

分布：

- adoption=true：11 条；
- sentiment=positive：11 条；
- sentiment=negative：3 条；
- 其余为 neutral/background；
- 类别覆盖：background、target_description、baseline、survey、adoption、
  comparison、reported_result、weak_evaluation、limitation、unrelated_citation。

正例仍然很少，precision/recall 只能作为 pilot 参考；要训练稳定分类器，
还需要继续补充 adoption/positive 样本（建议各 40–50 条）。
