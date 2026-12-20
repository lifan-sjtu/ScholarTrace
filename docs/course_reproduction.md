# ScholarTrace 课程实验复现

[完整运行的统计和审计说明](quality_live_1220.md)对应提交 8ac5dfc。该轮使用四篇代表作，每篇最多八份全文。正式结果保留原始输出，完整实验附件由课程提交包分发。当前版本的九篇实验使用更高预算，结果按运行编号独立统计。

## 配置与运行

在项目根目录运行以下 PowerShell 命令。Python 版本为 3.11，依赖见 pyproject.toml。

~~~powershell
conda activate py311
python -m pip install -e ".[dev]"
python -m pytest -q
if (!(Test-Path .env)) { Copy-Item .env.example .env }
python -m scholartrace.cli serve --port 8787
~~~

打开 [本地工作台](http://127.0.0.1:8787/)，填写姓名和机构、主页或 ORCID 等消歧线索，设置时间区间、来源、代表作和候选策略、全文范围及调用预算。可填关注方向，无需预先提供引用者。配置试跑不消耗模型额度。正式运行前请在本机 .env 中填写 LLM_API_KEY、LLM_BASE_URL、LLM_MODEL 并重启服务。实验使用 deepseek-chat。

## 命令行与复现提示词

在另一终端激活相同环境。若需复现实验版本，可在独立目录克隆仓库并切换到 8ac5dfc 后安装。当前配置选九篇，每篇计划核查 15 至 20 篇全文，最低目标为 135 篇不同全文。每次使用新编号。

~~~powershell
$id = "course-" + (Get-Date -Format "yyyyMMdd-HHmmss")
python -m scholartrace.cli research --config configs/autonomous_p0.yaml --policy llm --classification-mode llm --run-id $id
python scripts/audit_llm.py --unseeded "outputs/runs/$id"
~~~

模型使用[主控提示词](../src/scholartrace/prompts/__init__.py)、[分类提示词](../src/scholartrace/research/classify.py)和[反思复查提示词](../src/scholartrace/research/reflection.py)。程序自动填充当前目标、工具、预算和原句。保留空的 target_work_ids 与 check_citing_ids，不使用候选快照或断点。下载失败、限流、来源更新与模型差异可能改变结果。

在对应运行目录中打开 research_report.html，用 evidence.csv 的证据编号和 documents.json 返回原文。coverage.json 记录覆盖，decision_log.jsonl 和 reflection.jsonl 记录步骤，llm_audit.json 用于检查自主运行与归因。审计需要本地原始 PDF。作者无重叠不能证明机构独立，论文共同署名也不能证明个人评价。

## 自主选篇的数量和权重

网页自主或自定义模式可填 1–20 篇，课程示例固定 2 篇。每篇最低全文数乘篇数得到全局最低需求，调高篇数时也应检查模型和检索预算。若达标作品不足，会报告缺口。

网页默认按被引量 25、有效全文数 25、正文定位线索 20、方法线索 30 配比。每项 0–100，不能全为零。被引量先取 log(1+x)，各项再除以入围池对应最大值，全零指标记 0，缺失记中性 0.5。按输入配比加权换算为百分制并排序，连同逐项分数交给模型。模型可以按方向、原创性等调整选择，需解释取舍。身份核验与供给门槛不由分数覆盖。刚好足额时无法改变入选集合。selection_decision.json 中 ranking 保存明细。历史 YAML 未配置 weights 时沿用原流程。

网页可以多选机器翻译、领域适应、大语言模型、多模态学习、语义解析，并可手填其他方向。多个方向按最高匹配度评分，共用方向权重。勾选方向或填写重点问题后可启用第五项，默认原始值 25，对应五项总权重的 20%。模型对候选题名进行一次批量跨语言相关性判断，按 0 至 100 直接换算，未知按中性值。方向留空或权重为零时不调用此评分。调研重点仍会传入主控。网页预设履历见[上海交通大学教师主页](https://www.cs.sjtu.edu.cn/jiaoshiml/wangrui.html)。
