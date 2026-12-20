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
