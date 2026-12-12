# ScholarTrace — 项目开发任务书

> An Evidence-Driven Agent for Academic Impact Analysis

版本：v1.0（设计基线）｜调研对象：上海交通大学王瑞老师｜团队：3 人

## 1. 项目目标与依据

依据课程指导书《著名学者引用智能体设计》及课程作业通知，开发一个可真实运行、可追溯、可复现的学术引用调研智能体。以目标学者的发表记录为起点，筛选代表作，检索后续引用论文，进入正文核验引用用途及引用者身份，输出中文调研报告和结构化证据。

核心问题：哪些后续研究实际采用、复用或扩展了代表作的具体贡献？是否存在明确正面评价或知名学者参与的实质性正向引用？证据不足时系统如何自主调整调查策略？

不以引用次数代替影响力，不调查目标论文的参考文献来冒充后续引用，不计算综合影响力分数，不要求训练模型或复现实验。王瑞老师的主页、作者 ID、代表作及实际影响力均须真实核验，不预设结论。

### 1.1 课程硬性验收

- [ ] 以授课老师信息为输入，端到端运行并产生至少一次真实结果。
- [ ] 逐篇分析代表作，重点核实知名学者正向引用、明确正面评价、采用与扩展。
- [ ] 主要结论通过证据编号回查原文片段及位置，与证据表一致。
- [ ] 至少展示一次由真实中间证据触发的自主补查、身份核验、过滤修正或停止决策。
- [ ] 保留原始系统输出，客观分析误判及局限；人工修正单独记录。
- [ ] 中文报告 PDF 或 HTML；证据表及过程记录 CSV 或 JSON（日志可用 JSONL）。

课程通知截止：12 月 20 日 23:59；指导书表述为第 14 周周日 24 点，以课程平台最终显示为准。课程设计报告正文建议 6–8 页。CLI 足以满足基本要求；界面、对照实验及开源生态分析属于加分项。

## 2. 范围与输入输出

### 输入

姓名、英文姓名、机构、主页/ORCID/学术数据库 ID 等消歧线索；调查时间区间、来源、代表作筛选规则、候选引用筛选规则、预算；可选研究方向及关注引用者名单。不得依赖人工预先提供固定知名引用者名单。

建议初始配置（工程默认值，非课程规定）：先用 1 篇代表作、5 篇候选引用跑通；正式运行扩展至 3–5 篇代表作，每篇最多检索 50 篇候选、核查 15 篇全文，按实际可获得性调整并公开规则。时间范围暂定 2015–2026，须根据真实发表记录复核。优先考虑贡献代表性、研究方向覆盖、发表时间、引用记录和可核查性；保留落选原因，不能只选有赞扬的论文。

### 输出

每次运行独立目录 `outputs/runs/<run_id>/`，包含：

| 文件 | 内容 |
|---|---|
| input.yaml / run_manifest.json | 输入、版本、模型、预算、运行时间、配置快照（脱敏） |
| authors.json / representative_papers.json | 身份核验、代表作及筛选依据 |
| candidate_citations.json | 候选后续论文、去重、选择和未核查原因 |
| evidence.json / evidence.csv | 全部证据及核查状态，包括过滤记录 |
| scholar_verification.json | 引用者身份、头衔、官方来源 |
| decision_log.jsonl / tool_calls.jsonl | 决策、工具参数、结果引用、错误、预算 |
| llm_responses.jsonl | 脱敏原始模型输出 |
| coverage.json / claims.json | 覆盖统计、结论及证据映射 |
| research_report.html | 原始中文调研报告，可另导出 PDF |
| checkpoint.json | 恢复运行所需状态 |
| human_review.json | 独立人工复核及修正理由，不覆盖原始结果 |

## 3. 参考仓库与源码调研任务

以下是待深入阅读的参考项目，不代表已完整审计源码或验证部署。阅读时记录 commit、许可证、具体文件/函数、可复用思想、局限及本项目适配方案，写入 `docs/repository_review.md`。优先阅读 P0，避免为阅读而阅读。

| 优先级 | 项目 | 阅读重点 | 本项目产出 |
|---|---|---|---|
| P0 | [PaperQA2](https://github.com/Future-House/paper-qa) | 工具注册、证据对象、检索与上下文收集、模型适配 | 工具协议、证据状态 |
| P0 | [Open Deep Research](https://github.com/langchain-ai/open_deep_research) | 状态、决策节点、工具执行、终止与预算 | 主控状态机设计 |
| P0 | [GROBID](https://github.com/grobidOrg/grobid) / [文档](https://grobid.readthedocs.io/) | 全文 TEI、biblStruct、ref target、坐标 | 引用定位解析器 |
| P1 | [OpenScholar](https://github.com/AkariAsai/OpenScholar) | 检索重排、反馈循环、引用归因 | 结论核验流程 |
| P1 | [smolagents](https://github.com/huggingface/smolagents) | 工具 schema、模型接口、执行循环 | LLMClient 与工具注册 |
| P1 | [SciCite](https://github.com/allenai/scicite) | 数据标签、分类及评测 | 分类规范、测试样例 |
| P2 | [STORM](https://github.com/stanford-oval/storm) | 知识收集、报告大纲与引用 | 报告模板 |
| P0 | [OpenAlex](https://docs.openalex.org/) / [Semantic Scholar](https://api.semanticscholar.org/) | 作者、作品、后续引用、分页及限流 | 数据提供器 |
| P1 | [arXiv API](https://info.arxiv.org/help/api/) | 预印本、版本和全文 | 开放版本获取 |

不得未经许可证检查复制源码。先核实 API 权限、速率限制和可访问性。记录参考版本，避免依赖不稳定的内部接口。

## 4. 总体架构

采用单主控 Agent + 固定阶段 + 动态证据缺口决策。第一版使用轻量 Python 状态机，不强制 LangGraph；若后续需要复杂检查点或图编排再引入。模型通过统一接口调用，无需本地 GPU 或训练。

```mermaid
flowchart TD
    A[配置输入] --> B[作者身份消歧]
    B --> C[代表作筛选]
    C --> D[后续引用检索与去重]
    D --> E[全文获取与解析]
    E --> F[引用定位与语义分析]
    F --> G[引用者身份核验与证据校验]
    G --> H{证据缺口与预算}
    H -->|补查| I[Agent 选择合法工具]
    I --> G
    H -->|完成或预算耗尽| J[结论生成与核验]
    J --> K[报告、证据表、日志]
```

实际动态工具可回到作者、全文、检索等阶段；图中 I→G 表示补查后重新评估，不限制具体工具。固定代码负责 HTTP、分页、缓存、去重、解析、重试；LLM 负责复杂语义判断和证据驱动的行动选择。所有工具调用由程序执行，模型不得执行任意代码。

## 5. 目标目录结构

```text
ScholarTrace/
├── README.md
├── TASK.md
├── pyproject.toml
├── .env.example
├── .gitignore
├── configs/{default,wang_rui,evaluation}.yaml
├── src/scholartrace/
│   ├── cli.py
│   ├── config.py
│   ├── core/           # agent, planner, controller, state, workflow, budget
│   ├── llm/            # base, client, structured_output, tool_calling
│   ├── schemas/        # author, paper, citation, evidence, decision, research
│   ├── providers/      # openalex, semantic_scholar, crossref, arxiv, web_search
│   ├── tools/          # registry, author_tools, paper_tools, citation_tools,
│   │                   # fulltext_tools, identity_tools, evidence_tools
│   ├── parsing/        # grobid_parser, pymupdf_parser, reference_matcher,
│   │                   # citation_locator, context_extractor
│   ├── research/       # author_resolver, paper_selector, citation_ranker,
│   │                   # fulltext_resolver, scholar_verifier, citation_analyzer
│   ├── evidence/       # collector, classifier, verifier, deduplicator, coverage
│   ├── storage/        # database, repository, cache, checkpoint, event_logger
│   ├── reporting/      # generator, claim_checker, exporter, templates
│   └── prompts/        # versioned prompts
├── tests/{unit,integration,fixtures}/
├── evaluation/        # baseline, metrics, ablation, datasets
├── dashboard/         # optional Streamlit
├── scripts/           # environment/API checks, evaluation
├── data/{metadata,pdfs,parsed,cache}/
├── outputs/runs/
└── docs/              # repository_review, architecture, schemas, evaluation
```

目录是目标结构，MVP 只建立实际使用的模块，不创建大量空文件。依赖方向：CLI → core → tools → research → providers/parsing；schemas 与 storage 提供公共能力；reporting 读取已核验证据，不反向调用主控。禁止循环依赖。

## 6. 模块开发任务与验收

| 模块 | 实现任务 | 验收 |
|---|---|---|
| config/schemas | Pydantic 类型、枚举、配置校验 | 非法预算、缺少消歧线索等输入被拒绝 |
| providers | 作者、论文、后续引用、分页、限流、统一错误 | 真实查询及缓存回放；明确引用方向 |
| research/author | 机构、主页、研究方向、外部 ID 交叉核验 | 同名不误合并，歧义可保留 |
| research/paper | 代表作选择、理由、候选排序 | 可回查发表记录及筛选依据 |
| fulltext | 开放全文、替代版本、下载与哈希 | 验证 PDF 内容类型、论文身份和版本 |
| parsing | TEI、参考文献匹配、正文定位、上下文扩展 | 数字及作者年份引用样例均可验证；失败不伪造 |
| identity | 主动发现知名引用者、官方来源核验 | 头衔与人物身份均有依据，区分个人与团队 |
| evidence | 分类、原文校验、过滤、去重 | 背景/负向/未知不误计正向；数据复用不冒充方法采用 |
| core/llm | 结构化决策、工具白名单、预算、状态恢复 | 真实证据触发动态决策并有完整日志 |
| reporting | 结论映射、覆盖统计、HTML 输出 | 每条实质结论引用存在且有效的证据 |
| evaluation | 人工标注、固定流程基线、指标 | 同候选集合与预算，公开误判和样本规模 |

## 7. 数据契约

统一使用 Pydantic；内部 ID 稳定且唯一，外部 ID 按来源保存；时间统一 ISO 8601；缺失值使用 null，不用猜测填充。

| 实体 | 必要字段 |
|---|---|
| Author | author_id, name, affiliations, homepage, orcid, external_ids, identity_status, sources |
| Paper | paper_id, title, authors, year, doi, external_ids, source_urls, citation_count, metadata_source |
| Citation | citation_id, cited_paper_id, citing_paper_id, source, reference_marker, reference_status |
| Document | document_id, paper_id, version, url, sha256, local_path, parser, parse_status |
| Evidence | evidence_id, citation_id, document_id, quote, context, page, section, offsets, citation_types, sentiment, verification_status, notable_author_ids, included, reason |
| ScholarVerification | author_id, title_or_award, organization, official_url, source_excerpt, checked_at, status |
| EvidenceGap | gap_id, target_id, type, observation_ids, priority, status, attempts |
| Decision | decision_id, step, stage, gap_id, observation_ids, action, arguments, reason, result_id, budget_before, budget_after |
| Claim | claim_id, text, evidence_ids, verification_status |

引用用途允许多标签：background、theory、method_adoption、dataset_reuse、code_reuse、method_extension、comparison、other。评价倾向：positive、negative、neutral、mixed、unknown。核查状态：verified、insufficient、fulltext_missing、parse_failed、not_checked。三者独立；included 表示是否纳入正向结论，不代表是否取得全文。无正文记录的 quote/page 允许为空，但不得标记为 verified。证据保留版本、来源、位置及原文短引。

## 8. Agent 决策机制

状态 S = (当前阶段、论文集合、证据集合、未解决缺口、历史、剩余预算)。每轮将精简状态及合法工具 schema 交给模型，模型返回 action、target_id、arguments、reason（简短可审计依据）和 expected_result；程序校验并执行工具，更新状态、扣除预算、保存日志。模型不直接修改已核验事实。

| 缺口 | 可选行动 |
|---|---|
| 同名作者 | verify_author / search_author |
| 代表作覆盖不足 | select_papers / search_publications |
| 全文不可用 | find_open_version / mark_unknown |
| 引用关系模糊 | match_reference / locate_citation |
| 引用语义不清 | expand_context / classify_citation |
| 引用者头衔待核验 | verify_scholar / mark_unknown |
| 结论过强 | revise_claim / reject_evidence |
| 调查充分或预算耗尽 | finish |

控制器限制每阶段工具、参数、超时、重复动作、每缺口重试次数及总调用预算；非法工具不执行。无进展达到上限时保存未知记录并停止或切换候选。所有停止原因必须记录。动态决策案例必须来自真实运行，不允许预写虚构日志充当结果。

```python
while not state.finished and budget.available():
    actions = controller.allowed_actions(state)
    decision = llm.decide(state.summary(), actions)
    validated = controller.validate(decision, state)
    observation = registry.execute(validated)
    state = controller.update(state, observation)
    logger.record(validated, observation, state)
    checkpoint.save(state)
return reporter.generate_verified_report(state)
```

以上为设计伪代码。工具失败、模型输出不合法、预算耗尽均需在正式实现中显式处理。

## 9. 论文解析与证据质量

1. 从后续引用接口获取候选，按 DOI、外部 ID、标题作者等去重，保留版本关系。
2. 获取合法开放全文，保存来源、版本、哈希；无法取得全文标记未知。
3. 优先 GROBID 解析 TEI；用 DOI/标题及作者年份匹配目标参考文献，再通过 ref target 定位正文引用。PyMuPDF 用于页码及原文核验，必要时降级为规则解析。
4. 保存引用句、段落、章节、页码或可定位偏移；语义不足时扩展到方法/实验章节。多个目标混合引用时不得自动将评价归于目标论文。
5. LLM 仅基于提供的原文判断具体用途及评价；程序检查短引确实来自所读版本。允许规范化空白、连字符，但保留原文与规范化方式。
6. 知名学者身份优先使用学术组织、奖项官网、机构主页；同名、头衔或团队归属不确定时保留未知。共同署名不等于个人显性评价。
7. 同一后续论文多处引用可保存多条证据，但独立支持论文数按去重论文计数。背景及负向证据保留过滤原因；全文缺失与已核查无正向证据分别统计。
8. 报告仅依据已通过校验的证据生成，检查每个结论编号和支持范围；语义复核不能仅依靠模型自评，抽样人工检查。

## 10. 技术栈与配置

Python 3.11、Pydantic、HTTPX、OpenAI-compatible SDK（若学校接口不兼容则增加适配器）、SQLite、PyMuPDF、lxml、Jinja2、Pytest。GROBID 推荐作为独立服务，Docker Compose 可选；Streamlit/Plotly 后置。初期不引入向量数据库、多 Agent 或训练框架。

`.env.example` 仅包含占位符：LLM_API_KEY、LLM_BASE_URL、LLM_MODEL；各学术接口及网页检索服务的凭据按需配置。优先测试学校致远一号 API，具体接口能力尚未确认；支持替换模型及 JSON 结构化输出降级。密钥不得提交或写入日志。

建议配置：max_steps=200、max_llm_calls=150、max_search_calls=300、max_retries=3，均为可调整的初始上限而非实测值。先用小预算验证真实链路。记录模型调用次数、耗时、可获得时的 token 与费用；无费用数据则标记未知。

## 11. 运行接口（目标命令，尚未实现）

```bash
python -m pip install -e .
python -m scholartrace.cli research --config configs/wang_rui.yaml
python -m scholartrace.cli research --config configs/wang_rui.yaml --mode baseline
python -m scholartrace.cli resume --run-id RUN001
python -m pytest
streamlit run dashboard/app.py
```

支持 Windows/Linux，README 写明依赖安装、环境变量、GROBID 启动（若使用）、真实运行、缓存回放及故障处理。缓存回放须明确标识，不冒充新实时检索。运行目录不可覆盖，断点恢复保留原 run_id 并追加日志。

## 12. 测试与评测

单元测试：作者同名、DOI 去重、数字/作者年份引用、混合引用、全文缺失、原文匹配、数据复用、负向过滤、预算耗尽、非法工具、重复动作、结论无证据。集成测试：真实 API 小规模查询、PDF 解析、模型结构化输出、日志与恢复。端到端测试：王瑞老师至少一篇代表作的真实链路，再扩展正式调查。测试夹具可用合成数据，但必须与真实结果分离。

| 指标 | 定义 |
|---|---|
| 全文获取率 | 成功获取全文的去重论文数 / 尝试获取的去重论文数 |
| 正文核查覆盖率 | 完成正文核查的去重论文数 / 候选去重论文数 |
| 引用定位率 | 成功定位目标引用的论文数 / 尝试定位的论文数 |
| 原文回查忠实度 | 人工确认短引与位置正确的记录数 / 抽查记录数 |
| 引用分类准确率 | 人工标注与系统标签一致数 / 标注样本数（多标签另报 F1） |
| 结论支持率 | 人工确认被证据支持的结论数 / 抽查结论数 |
| 有效证据产出 | 通过人工复核的独立正向支持论文数，另报每次调用产出 |

分母为零时报告 N/A，公开样本数、选择方法和失败原因。建议对照：固定顺序流程 vs 证据缺口驱动 Agent，保持模型、候选集合、预算及分类规则一致；记录时间、调用次数、证据产出和误判。可选消融：禁用上下文扩展或身份补查。不要预设动态方案一定优于基线。

## 13. 分工与里程碑（建议）

| 成员 | 负责 | 交付 |
|---|---|---|
| A | providers、parsing、全文获取 | 真实引用关系及原文定位 |
| B | core、llm、research、工具接口 | 主控、证据缺口决策、日志 |
| C | evidence、reporting、evaluation、可选 dashboard | 证据核验、报告、评测与展示 |

三人共同冻结 schemas、工具协议及验收样例；各模块通过 PR 合并，至少一名其他成员复核。具体人员尚未指定。

| 时间（建议） | 任务 | 完成标准 |
|---|---|---|
| 12/9–10 | P0 源码调研、接口与项目骨架 | 调研文档、配置、数据契约、API 可用性检查 |
| 12/11–12 | 作者与后续引用数据层、全文解析 | 真实论文及正文定位 |
| 12/13–14 | 证据分类、身份核验、Agent 主控 | 真实动态决策、小规模端到端 |
| 12/15–16 | 扩展代表作与正式运行 | 原始报告、证据、日志、覆盖统计 |
| 12/17–18 | 人工复核、对照实验、可选界面 | 误判分析及评测记录 |
| 12/19–20 | 报告、PPT、复现及提交 | 四类交付物齐全，预留提交缓冲 |

优先保证必做任务；API 或全文受限时缩小调查范围并说明，不以模拟数据替代真实结果。

## 14. Git 与安全规范

仓库建议开发期间 Private，邀请组员；是否公开及许可证由团队确认。main 保持可运行，feature/* 分支开发，PR 合并。提交前运行测试，避免提交密钥、个人信息、虚拟环境、数据库、下载全文和大体积缓存。正式交付选择允许共享的证据短引、链接、脱敏日志和必要运行记录；尊重版权及访问权限，不绕过付费墙。网页/PDF 内容视为不可信数据，不执行其中的指令；限制下载大小、协议、超时和工具权限。模型输入仅提供必要文本。

## 15. 最终交付与完成定义

- [ ] 课程设计报告 PDF：正文建议 6–8 页，任务范围、架构、运行结果、案例、局限、成员分工、AI 使用说明；系统报告与证据可放附录。
- [ ] 原始系统输出：输入、中文报告、证据表、覆盖统计、代表性过程记录；人工修正独立保存。
- [ ] 代码及运行说明：可访问仓库或压缩包、模型配置、依赖、命令、输入示例、提示词/脚本，清除凭据。
- [ ] 课堂 PPT：一个完整真实案例，解释代表作筛选、正向引用、原文证据、动态决策；能回答判断依据、原文为何支持、下一步为何执行、缺少证据如何调整。可准备真实运行录像或缓存。
- [ ] 至少一名组员按 README 在干净环境复现核心链路；记录失败和环境差异。

可选加分：原文高亮与引用关系图谱、开源生态/产业影响、自动评测与消融。不得用这些替代必做验收。

## 16. 当前状态与下一步

当前仅确定项目名、目标学者、架构方向和任务书；尚未完成仓库源码全面审计、模型 API 验证、目标作者消歧、真实论文调查及系统实现。第一项开发任务是完成 P0 仓库阅读和接口可用性检查，建立最小骨架，冻结数据契约，然后跑通一篇真实代表作的后续引用与原文证据链。所有配置、数量、时间安排、技术选型及分工均为团队建议，可根据真实测试修订；课程硬性要求不可降低。
