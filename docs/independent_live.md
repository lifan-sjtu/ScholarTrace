# 独立团队引用核查记录

2026 年 12 月 19 日至 20 日，py311，deepseek-chat，正式运行编号 independent-1219b。未提供代表作、复查论文、排除名单或知名学者名单。使用实时数据和独立 PDF 目录，全程禁用快照、续跑和模型响应缓存。

**原始 Agent 自主确认 1 组。运行后对全部正文证据应用修复后的校验，共确认 3 组，其中 2 组方法采用、1 组方法扩展。** 这里的独立指双方有可比的完整作者 ID 列表且未发现共同署名或姓名冲突，并按作者交集归并团队。无法据此证明机构独立或没有过往合作。采用本身也不代表个人赞扬。

## 证据

| 引用论文 | 正文页 | 参考文献页 | 判断 |
| --- | ---: | ---: | --- |
| [Hu 等，键值对抽取](https://arxiv.org/pdf/2304.07957#page=5) | 5 | 9 | ev-0021。作者沿用 Zhang 等的处理顺序，先定位值实体再预测对应键实体。主运行自动确认。同文第 7 页的基线不另计。 |
| [Zhai 等，Fast-StrucTexT](https://arxiv.org/pdf/2305.11392#page=5) | 5 | 9 | ev-0023。作者明确将双仿射注意力用于关系链接预测。修复 PDF 连字与方括号作者年份标记后，原模型复判的支持片段可精确定位。仅计该组件的使用。 |
| [Punjabi 等，语音识别语言模型](https://arxiv.org/pdf/1912.00958#page=2) | 2 | 7 | ev-0037。作者先说明开发了训练数据选择策略，随后指出把第 13 号文献方法扩展到完全无监督情形。第 3 页另有距离计算步骤。修复跨句归因后通过。 |

[审计摘要](independent_summary.json)包含模型选篇、召回、覆盖、主运行结论与复核结果。原始记录和 PDF 仅保存在本地。没有将修复后补认的两组回写到主报告。

## 运行和缺陷

首次尝试中，两篇 ACL 论文的引用接口返回 404，一篇仅剩一条候选，无法达到每篇七份全文的配置。停止该尝试，修正旧式 ACL 编号大小写，给选篇增加实时可获取性检查，并要求逐篇说明理由。随后从空目录重启，未复用前次数据。

OpenAlex 匿名列表返回 429。客户端在同次调查内停用受限列表，保留成功分页，使用 ORCID、Crossref 和 OpenAlex 单篇记录核对作者。对 Semantic Scholar 引用意图及上下文进行筛选，给模型提供检索线索。意图不进入正文分类器。原始关系 497 条，源内去重 1 条、跨源去重 59 条，得到 437 条。arXiv 提供 45 份全文，不计入引文图召回。

| 自主选篇 | 候选 | 全文 | 核验短引 |
| --- | ---: | ---: | ---: |
| Exploring Human-Like Translation Strategy with Large Language Models | 136 | 14 | 10 |
| Igniting Language Intelligence | 144 | 14 | 8 |
| Sentence Embedding for Neural Machine Translation Domain Adaptation | 115 | 14 | 20 |
| Entity Relation Extraction as Dependency Parsing in Visually Rich Documents | 42 | 14 | 28 |

56 篇全文中 41 篇定位到 66 条正文证据，另有 9 条非全文片段。模型调用 297 次，含 119 次规划。15 次跨段补查、8 次查表、43 次维持判断。6 次下载参数被拒，模型随后完成调研。26 个作者身份候选中有 8 条职称或荣誉记录通过核验，不能据此断言有知名学者个人正面评价。

修复后对两篇代表作按相同 DOI、规范化标题、完整署名顺序、唯一对应和完整姓名锚点补全 Semantic Scholar ID。候选中未发现共同署名的关系从 182 增至 376，33 条仍未知，另有 28 条存在作者重合。原判和复核使用同一次运行，不能当作两次独立实验。短引归因修复与署名补全经全量复核和单元测试验证，未再次从头调用模型。新增加的分组额度提示尚待下一次在线运行验证。

## 复现

在已配置模型的 py311 环境下从仓库根目录执行。复核脚本会实时查询缺失的代表作署名，遇到服务限流时保留未知。

~~~powershell
$id = "independent-" + (Get-Date -Format "yyyyMMdd-HHmmss")
python -m scholartrace.cli research --config configs/independent.yaml --policy llm --classification-mode llm --run-id $id
if ($LASTEXITCODE -eq 0) { python scripts/audit_llm.py "outputs/runs/$id" --unseeded }
if ($LASTEXITCODE -eq 0) { python scripts/audit_independent.py "outputs/runs/$id" }
~~~
