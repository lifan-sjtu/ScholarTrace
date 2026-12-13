# 自注意力实验：冻结 DistilBERT + 线性探针

## 目的

验证两件事：

1. 预训练 Transformer 的 `[CLS]` 表示能否区分 positive / non-positive；
2. “目标方法名 token → 评价词 token”的自注意力，是否在正面句中更高。

## 设置

- 数据：120 条 AI 复核标注；
- 正例：sentiment positive 13 条，adoption true 11 条；
- 模型：`distilbert-base-uncased`，冻结 encoder；
- 表示：`[CLS]` 向量，标准化；
- 分类器：numpy 实现的 softmax 逻辑回归，5 折交叉验证；
- 注意力：最后一层平均所有 head，计算目标方法名 token 对评价词 token 的注意力占比。

## 结果

### 1. 分类

| 任务 | Accuracy | Macro F1 | 正例 F1 |
|---|---:|---:|---:|
| positive vs non-positive | 0.6583 | 0.5393 | 0.3051 |
| adoption vs non-adoption | 0.6583 | 0.5588 | 0.3492 |

多数类基线（全部预测 non-positive）的 accuracy 约为 0.89，但正例 F1 为 0。
线性探针用 accuracy 换取了正例召回（positive recall 0.692，adoption recall 1.0），
但精度很低（positive precision 0.196，adoption precision 0.212）。

**结论**：冻结 `[CLS]` + 线性探针不足以替代规则/LLM 分类，尤其在正例只有 11–13 条时。

### 2. 注意力归因

在 10 条同时含“目标方法名”和“评价词”的句子中：

| 组别 | 目标 token → 评价词 token 平均注意力占比 |
|---|---:|
| positive | 0.0312 |
| non-positive | 0.0064 |

正面句的注意力约为非正面句的 **4.9 倍**。

示例：

- “RGAT outperforms the state-of-the-art CDT model ...” → 0.0739
- “RGAT outperforms GAT-Ratt ...” → 0.0846
- “GAT gives a right sentiment ... while RGAT obtains the correct sentiment ...” → 0.0052
- “our DR-BERT still outperforms ... RGAT-BERT” → 0.0159

## 解读

1. **自注意力确实能捕捉“评价对象”**：正面句中，目标方法名对评价词的注意力明显更高；
2. **但它不是分类器**：`[CLS]` 线性探针的精度很低，说明冻结表示不足以做可靠判决；
3. **注意力不是因果证据**：只能作为“模型在看哪里”的辅助线索，必须配合原文和人工复核；
4. **样本太小**：10 条注意力样本、13 条正例，不能据此下统计结论。

## 建议

1. 不要用自注意力替代现有规则/LLM 分类；
2. 可以把它作为**归因可视化**：在报告/看板中高亮“目标方法名 → 评价词”的注意力；
3. 若要提升分类，优先扩充 adoption/positive 正例到 40–50 条，再尝试：
   - SciBERT 而不是 DistilBERT；
   - 微调最后一层；
   - 加入 section 上下文；
4. 注意力分析应报告样本量和置信区间，不能只报均值。

## 运行

```bat
set HF_HOME=D:\hf_cache
python scripts/self_attention_experiment.py
```

输出：`data/evaluation/self_attention_experiment.json`
