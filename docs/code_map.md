# ScholarTrace 代码地图

> 目的：说明每个源码文件、脚本、配置和数据目录的作用，方便交接、复现和报告写作。
> 最后更新：2026-12-13。

## 1. 入口与配置

| 文件 | 作用 |
|---|---|
| `pyproject.toml` | 包元数据、依赖、可选依赖（`parse` / `dev` / `desktop`）、pytest 配置 |
| `configs/default.yaml` | 通用默认配置；目标学者字段留空 |
| `configs/wang_rui.yaml` | 正式运行配置：王瑞、OpenAlex A5100431149、3 篇代表作、50 候选/篇、220 步 |
| `configs/smoke.yaml` | 1 篇代表作、5 候选、3 篇全文的小规模冒烟配置 |
| `.env.example` | 环境变量模板：`LLM_*`、可选 `S2_API_KEY`、`GROBID_URL` |
| `src/scholartrace/cli.py` | 命令行入口：`research` / `resume` / `authors` / `citations` / `evidence` / `classify` / `verify` / `report` / `dashboard` / `serve` / `schemas` |
| `src/scholartrace/config.py` | Pydantic 配置模型、YAML 加载、校验、配置摘要 |
| `src/scholartrace/pipeline.py` | 装配 `ToolContext`、加载既有 run 状态、创建 S2 客户端 |

## 2. core：状态与主控

| 文件 | 作用 |
|---|---|
| `core/state.py` | `ResearchState`：阶段、作者、代表作、候选引用、文档、证据、核验、缺口、结论、决策；`pending_pairs()` 工作队列 |
| `core/controller.py` | 主控循环：组装上下文、校验动作、执行工具、合并观察、扣预算、写日志/checkpoint；阶段预算与 `advance_stage`；覆盖不足时拦截 `finish` |
| `core/budget.py` | 步数、LLM 调用、检索调用、重试预算 |

## 3. llm：模型与决策策略

| 文件 | 作用 |
|---|---|
| `llm/base.py` | `LLMClient` 协议、`LLMError`、结构化输出接口 |
| `llm/client.py` | OpenAI 兼容客户端、`RuleBasedLLM`、结构化 JSON 输出 |
| `llm/logged.py` | `LoggingLLM`：把模型原始输出写入 `llm_responses.jsonl` |
| `llm/policy.py` | 离线规则策略 `HeuristicPolicy`：阶段推进、候选均衡、低产出代表作换选、身份核验、定位回退 |
| `prompts/__init__.py` | 决策系统提示词与用户提示词构造（JSON action 协议） |

## 4. providers：外部数据源

| 文件 | 作用 |
|---|---|
| `providers/http.py` | HTTP 客户端、重试、限流、JSON 请求 |
| `providers/errors.py` | `ProviderError` 等统一异常 |
| `providers/openalex.py` | 作者检索、作品列表、后续引用、单篇作品、作者 h-index |
| `providers/semantic_scholar.py` | S2 论文/引用检索、`openAccessPdf`、`contextsWithIntent` |
| `providers/unpaywall.py` | DOI → 开放 PDF |
| `providers/arxiv.py` | 按标题查 arXiv 预印本 PDF |
| `providers/orcid.py` | ORCID 公共 API：姓名、雇佣记录、机构 |

## 5. research：研究逻辑

| 文件 | 作用 |
|---|---|
| `research/author_resolution.py` | 作者消歧：姓名、机构、ORCID、OpenAlex 候选评分 |
| `research/representatives.py` | 代表作选择：按被引降序、去重、时间窗、排除低产出论文 |
| `research/citations.py` | 收集后续引用：每篇代表作按被引降序抽样，保留作者/DOI/机构 |
| `research/discovery.py` | 作者发现与目标学者确认（CLI `authors` 使用） |
| `research/fulltext.py` | PDF 下载/解析、句子切分、引用句定位、章节检测、参考文献条目解析 |
| `research/classify.py` | 引用用途/倾向规则分类、LLM 分类（`classify_text`，纯 LLM 不回退）、正面评价检测、动作主语判断 |
| `research/guards.py` | 可切换的三组守卫（正面评价 / 动作主语 / 其他），`apply_guards` 供工具与消融共用 |
| `research/identity.py` | 学者身份核验：ORCID 雇佣记录、Wikidata 奖项/学会/雇主、官方页面摘录 |
| `research/grobid.py` | GROBID TEI 客户端：`biblStruct`、`ref target`、DOI/标题匹配 |
| `research/synthesis.py` | 结论合成：运行规模、每篇代表作汇总、纳入证据逐条成句、身份核验结论、claim 校验 |

## 6. tools：Agent 工具

| 文件 | 作用 |
|---|---|
| `tools/base.py` | `ToolSpec` / `ToolRegistry` / `ToolResult` / `ToolContext` 协议 |
| `tools/context.py` | 工具共享上下文：OpenAlex/S2/Unpaywall/arXiv 客户端、PDF 缓存、作者缓存、S2 contexts 缓存、GROBID TEI 缓存 |
| `tools/builtin.py` | 16 个真实工具：作者、代表作、候选引用、全文、参考文献、定位、分类、身份核验、结论、缺口、结束 |

## 7. schemas：数据契约

| 文件 | 作用 |
|---|---|
| `schemas/base.py` | `SchemaBase`、`NonEmptyStr`、通用配置 |
| `schemas/enums.py` | 受控枚举：身份状态、引用状态、解析状态、引用用途、倾向、核验状态、缺口类型/状态、阶段、动作 |
| `schemas/author.py` | `Author` |
| `schemas/paper.py` | `Paper`、`AuthorRef` |
| `schemas/citation.py` | `Citation` |
| `schemas/document.py` | `Document`（版本、URL、sha256、解析状态） |
| `schemas/evidence.py` | `Evidence`（短引、上下文、页码、章节、偏移、用途、倾向、评价类型、纳入状态） |
| `schemas/verification.py` | `ScholarVerification` |
| `schemas/gap.py` | `EvidenceGap` |
| `schemas/decision.py` | `Decision` |
| `schemas/claim.py` | `Claim` |
| `schemas/run.py` | `RunManifest`、`CoverageSummary`、`BudgetSnapshot` |

## 8. storage

| 文件 | 作用 |
|---|---|
| `storage/artifacts.py` | `RunStore`：`outputs/runs/<run_id>/` 读写 JSON/JSONL、manifest、checkpoint |

## 9. reporting：报告与界面

| 文件 | 作用 |
|---|---|
| `reporting/report.py` | 中文 HTML 报告渲染、coverage 计算、程序化停止理由 |
| `reporting/templates/report.html.j2` | 报告模板：范围、结论、身份核验、证据表、决策、缺口、局限 |
| `reporting/dashboard.py` | 单文件交互看板：顶部选运行 + 选“方面”（概览/代表作/候选引用/全文/正文证据/分类统计/身份核验/缺口与失败/决策过程/模型调用/结论），每个方面有自己的下拉筛选，行可展开回查原文、位置、理由与来源 |
| `reporting/server.py` | 本地 HTTP 服务：运行列表 `/`（可先选运行和方面再打开）、单 run 看板 `/run/<run_id>#方面`、`/api/runs` 运行列表、`make_server()` 供桌面窗口复用 |

## 10. scripts

| 文件 | 作用 |
|---|---|
| `scripts/run_agent.bat` | 一键运行 agent（默认 LLM，可 `rule` 离线） |
| `scripts/run_dashboard.bat` | 生成单 run 静态看板 |
| `scripts/serve_ui.bat` | 启动浏览器版本地看板 |
| `scripts/desktop_ui.py` / `.bat` | 原生桌面窗口（pywebview），关闭自动停服务 |
| `scripts/doctor.py` | 环境自检：Python、依赖、API key、目录 |
| `scripts/evaluate_review.py` | 从 `human_review.json` 计算纳入证据 precision/recall |
| `scripts/evaluate_labeled.py` | 从标注 JSONL 计算 adoption precision/recall、sentiment accuracy，按 run 分解 |
| `scripts/freeze_test_set.py` | 把标注 CSV 冻结成带上下文/位置/哈希的消融样本文件 + manifest |
| `scripts/ablation_classify.py` | C0–C4 分类器消融：同一工具路径、共享 LLM 缓存、样本级预测/指标/配对 bootstrap |
| `scripts/rule_diagnosis.py` | R0–R6 规则守卫行为诊断（无模型调用），输出样本级变化与触发守卫 |
| `scripts/reclassify_run.py` | 用当前分类器重新判定历史 run 的证据标签（相同请求命中缓存） |
| `scripts/em_experiment.py` | 半监督 EM 实验：标注 + 未标注引用句 |
| `scripts/harvest_run.py` | 从旧 run 收集/整理产物（历史辅助脚本） |
| `scripts/compare_runs.py` | 对比两个 run 的覆盖/证据指标（历史辅助脚本） |
| `scripts/fetch_repo_meta.py` / `fetch_repo_files.py` | 下载参考仓库快照到 `data/repos/`（研究用） |

## 11. tests

| 文件 | 覆盖内容 |
|---|---|
| `test_config.py` | 配置校验、非法字段 |
| `test_guards.py` | 守卫分组开关、未核验不纳入、纯 LLM 不回退规则、expand_context 配置校验 |
| `test_llm_cache.py` | 原始响应缓存命中与隔离 |
| `test_schemas.py` | 数据契约、枚举、verified 约束 |
| `test_author_resolution.py` | 同名作者、机构/ORCID 消歧 |
| `test_representatives.py` | 代表作排序、去重、时间窗 |
| `test_citations.py` | 后续引用方向、去重 |
| `test_providers.py` | OpenAlex/S2/Unpaywall/arXiv 客户端 |
| `test_fulltext.py` | 句子切分、引用句定位、章节检测、短方法名 |
| `test_classify.py` | 引用用途、倾向、正面评价、否定/比较对象 |
| `test_identity.py` | ORCID 与 Wikidata 身份核验 |
| `test_grobid.py` | TEI 解析、DOI/标题匹配 |
| `test_arxiv.py` | arXiv 标题检索与 PDF 提取 |
| `test_controller.py` | 主控循环、阶段限制、停止原因、覆盖守卫 |
| `test_report.py` | 报告渲染、coverage、停止理由 |
| `test_dashboard.py` | 看板渲染 |
| `tests/unit/test_policy.py` | 离线策略：阶段推进、定位回退、代表作换选 |
| `tests/unit/test_tools_builtin.py` | 内置工具：分类纳入、证据撤回、S2 兜底、DOI 匹配 |
| `tests/unit/test_server.py` | 本地服务路由 |
| `tests/unit/test_stage_budget.py` | 分阶段预算 |
| `tests/unit/test_synthesis.py` | 结论合成与证据映射 |

## 12. data/evaluation

| 文件 | 作用 |
|---|---|
| `citation_evidence_labeled.jsonl` | 200 条 AI 复核标注：引用句、章节、机器判断、adoption/sentiment 标签、类别 |
| `mined_body.json` | 从历史 PDF 挖出的 246 条候选引用句，供继续标注 |
| `em_experiment.json` | EM 半监督实验结果 |
| `README.md` | 标注口径、类别说明、当前规模 |

## 13. docs

| 文件 | 作用 |
|---|---|
| `docs/architecture.md` | 分层架构、主控循环、证据链、数据源、已知限制 |
| `docs/schemas.md` | 数据契约字段与约束 |
| `docs/repository_review.md` | P0 参考仓库调研 |
| `docs/open_source_notes.md` | paper-qa / open_deep_research / OpenScholar / STORM / GROBID / SciCite 源码笔记 |
| `docs/evidence_review.md` | 早期 run 的人工复核记录与误判分析 |
| `docs/agent_capability_gaps.md` | 能力缺陷与修复优先级 |
| `docs/remaining_issues_plan.md` | 剩余问题的解决思路与执行状态 |
| `docs/limitation_solutions.md` | 限制对应的仓库/API/论文调研 |
| `docs/nlp_knowledge_map.md` | 引用意图、情感、归属、文档结构、检索、消歧的 NLP 知识地图 |
| `docs/em_experiment.md` | EM 实验记录与结论 |
| `docs/report_outline.md` | 课程设计报告骨架 |
| `docs/optimization_plan.md` | 早期优化清单（部分已完成） |
| `docs/project_guidance.txt` | 课程指导书文本 |

## 14. outputs：保留的 run

| run_id | 用途 |
|---|---|
| `formal-3` | 早期正式运行，`docs/evidence_review.md` 的复核对象 |
| `formal-11` | 修复前运行，`human_review.json` 展示 4 条假阳性 |
| `formal-12` | 修复后运行，`human_review.json` 展示 1 条正确纳入 |
| `formal-15` | 含 LGESQL Dual RGAT 采用案例，可作为报告案例 |
| `formal-18` | 上一版代码运行，程序化停止理由 |
| `formal-21` | 上一版最终运行：21 篇全文、19 条证据、1 条 LGESQL 采用 |
| `formal-22` | 当前最终运行：24 篇全文、20 条证据、3/3 代表作覆盖、1 条 LGESQL 采用、1 条 S2 兜底 |
| `live-22-sjtu` | 早期 live run，`docs/evidence_review.md` 的复核对象 |

其余 71 个实验 run、旧日志、`outputs/schemas.json`、`.pytest_cache`、`__pycache__` 已删除。

## 15. 体积与保留策略

- `data/pdfs/` 约 227MB：已有 run 的 PDF，保留；重新运行会按需复用/下载。
- `data/repos/` 约 3MB：参考仓库快照，保留用于 `docs/open_source_notes.md` 的行号引用。
- `outputs/` 清理后约 13MB。
- `.env`、下载 PDF、运行产物均被 `.gitignore` 忽略，不提交。

## 16. 快速入口

```bat
:: 冒烟测试（不花模型）
scripts
un_agent.bat rule smoke-1

:: 正式运行
scripts
un_agent.bat llm formal-19

:: 浏览器看板
scripts\serve_ui.bat 8787

:: 原生桌面窗口
scripts\desktop_ui.bat

:: 静态看板
scripts
un_dashboard.bat formal-18

:: 测试
python -m pytest
```
