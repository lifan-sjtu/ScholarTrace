# ScholarTrace

证据驱动的学术影响力分析智能体：从一位著名学者的发表记录出发，选出代表作，
检索后续引用，**逐篇回到正文核验"谁、在哪句话里、以什么方式使用了这篇工作"**，
最后输出中文调研报告与可回查的结构化证据表。

不数引用次数、不做影响力打分、不训练模型、不用参考文献列表冒充后续引用。

任务书见 [TASK.md](TASK.md)。

## 引用调研工作台

[三页操作手册](docs/ScholarTrace-操作手册.pdf) · [自主运行与审计记录](docs/strict_llm_run.md)

在项目根目录激活 py311，安装依赖后执行以下命令。

~~~powershell
python -m pip install -e ".[dev]"
python -m scholartrace.cli serve --port 8787
~~~

打开 [本机工作台](http://127.0.0.1:8787/)，默认使用自主选篇，也可切换到固定两篇的课程样例或自定义学者。配置试跑不消耗模型额度。正式调研需要在项目根目录配置 .env，每次新建独立运行，完成后自动执行自主审计。运行与审计期间保持终端开启。

## 完全自主调研

[独立团队专项运行与复核](docs/independent_live.md)使用 [independent.yaml](configs/independent.yaml)，每篇代表作最多核查 14 篇全文。

使用 [P0 配置](configs/autonomous_p0.yaml) 只指定目标学者，模型根据实时作品选出四篇代表作。每次运行使用新的编号。下列命令适用于已激活 py311 的 PowerShell。

~~~powershell
$id = "live-" + (Get-Date -Format "yyyyMMdd-HHmmss")
python -m scholartrace.cli research --config configs/autonomous_p0.yaml --policy llm --classification-mode llm --run-id $id
if ($LASTEXITCODE -eq 0) { python scripts/audit_llm.py "outputs/runs/$id" --unseeded }
~~~

[运行记录与证据边界](docs/p0_live.md)说明作品来源、身份核验、模型复判与全文证据的统计方式。仅有数据库引用片段时不计为全文验证。复核时优先查看每条引文的页码、原文及参考文献编号。

## 当前状态

最新进度、最终运行数字、未解决问题和交付物清单见
[docs/progress_and_issues.md](docs/progress_and_issues.md)。


项目主要模块包括

- 数据契约冻结：Pydantic v2 模型 + 受控枚举（[docs/schemas.md](docs/schemas.md)）
- 主控循环：显式状态机 + 阶段化工具白名单 + 预算/重试/停止原因
- 工具注册表：16 个工具（含 add_claim）已冻结 schema 并接到真实数据源
- 中文 HTML 报告模板：只依据 `verified` 证据渲染
- P0 参考仓库调研：[docs/repository_review.md](docs/repository_review.md)
- 开源项目源码研读（paper-qa / open_deep_research / OpenScholar / STORM / GROBID / SciCite）：
  [docs/open_source_notes.md](docs/open_source_notes.md)

**已实现（WP1–WP6 + agent 框架）**：OpenAlex 作者检索与消歧（ORCID 交叉核验）、
代表作选择、候选引用收集、开放全文获取与解析、引用句定位（含数字引用标记匹配）、
引用用途/倾向分类、知名学者身份核验、中文报告与 claims/coverage。

身份核验链路已打通：定位到的证据会按引用论文作者的 h-index（默认 ≥40，可在
`run.selection.notable_h_index` 调整）标出高影响力作者候选；Agent 在结束前必须
逐个调用 `verify_scholar`，从 ORCID 公开雇佣记录或官方页面读取头衔/机构原文，
核验不到就记 `insufficient`，不把“h-index 高”直接写成“知名学者”。

覆盖调度按代表作轮询：全文下载与引用定位都优先处理“已有证据最少”的代表作，
避免第一篇吃光预算；同一文档最多保留 3 处不同引用句。正向证据口径为
“明确正面评价”或“直接采用/扩展/复用”，并且短引必须出现代表作专有线索
（RGAT/SG-Net 等）或至少 4 个标题实词，单纯 “Wang et al., 2020” 的并列列举不计入。
结论合成（`research/synthesis.py`）为每条 claim 绑定 evidence_id，报告中可回查；
分类前有两条精度守卫：正向评价词须靠近代表作线索、并列引用 ≥4 篇时降为 neutral
（见 [docs/evidence_review.md](docs/evidence_review.md) 的人工复核记录）。

**正式运行示例**：`outputs/runs/formal-22/`（SJTU deepseek-chat）——
150 条候选、24 篇全文、20 条正文证据（1 条 LGESQL Dual RGAT 采用、1 条弱正面评价不纳入、
1 条 S2 contexts 兜底 `insufficient`）、5 次身份核验、**3/3 篇代表作有正文证据**。
TACL 2024 因开放全文获取率过低被替换为《A Survey of Domain Adaptation for Machine Translation》，
配置里通过 `selection.exclude_paper_ids` 说明。早期运行 `formal-3` 的复核见
[docs/evidence_review.md](docs/evidence_review.md)。

16 个工具已全部接到真实数据源；`research` 子命令运行完整 agent 循环：
- `--policy llm`（默认）：需要 `.env` 中的 OpenAI 兼容端点；
- `--policy rule`：离线规则基线，等价 `--mode baseline`，无需模型也能端到端跑通，
  产物结构与 LLM 模式一致，可用于对照评测；
- `--from-run <run_id>`：从既有运行目录的产物继续（复制为新 run），便于长流程分段执行。

## 快速开始

### 一键脚本（Windows）

```bat
scripts\run_agent.bat                        :: 默认 llm，自动 run_id
scripts\run_agent.bat rule                   :: 离线规则基线（不花 API）
scripts\run_agent.bat llm formal-4           :: 指定 run_id
scripts\run_agent.bat llm formal-4 formal-3  :: 复用 formal-3 的已有产物续跑
scripts\run_dashboard.bat formal-4           :: 生成并打开证据看板

set DRY=1 && scripts\run_agent.bat           :: 只打印各阶段工具（dry-run）
```

脚本默认用 `D:\software\anaconda3\envs\py311\python.exe`，可用环境变量 `PYTHON` 覆盖；
输出同时写到控制台和 `outputs/logs/<run_id>.log`，退出码原样返回。

### 交互式 UI（本地 Web）

```bat
scripts\serve_ui.bat          :: 启动服务并自动打开浏览器（默认 8787 端口）
scripts\serve_ui.bat 9000     :: 指定端口
```

或直接：

```bash
python -m scholartrace.cli serve --port 8787
```

打开 <http://127.0.0.1:8787/>：在左侧配置新调研，右侧切换运行记录、查看逐篇覆盖和决策。
打开原始证据看板后可按代表作、用途、倾向、是否纳入筛选，
点开证据看原文短引与上下文，另附结论表、覆盖率与决策记录。服务只监听 127.0.0.1，
run_id 经过白名单校验。

### 桌面窗口（原生弹窗，不是浏览器）

```bat
pip install -e ".[desktop]"
scripts\desktop_ui.bat
```

会打开一个独立的 ScholarTrace 窗口，内部仍然是本地看板；关闭窗口后自动停止
本地服务。适合课堂演示，不需要浏览器标签页。

### 命令行方式

要求 Python 3.11+（推荐 3.11 或 3.12；本项目在 3.11.14 上测试）。

本机已配好 Python 3.11 conda 环境 `py311`（`D:\software\anaconda3\envs\py311\python.exe`），依赖已装齐，
下述命令中的 `python` 直接指向它即可。

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
pip install -e ".[dev]"

# 若 pip 卡在 "Installing build dependencies"（受限网络下无法拉取 setuptools），
# 用已装好的 setuptools 跳过隔离构建：
python -m pip install -e . --no-deps --no-build-isolation

# 1) 只看各阶段可用的工具，不调用模型
python -m scholartrace.cli research --config configs/wang_rui.yaml --dry-run

# 2) 导出数据契约与工具 schema
python -m scholartrace.cli schemas --out outputs/schemas.json

# 3) WP1：作者消歧 + 选取代表作（产物写入 outputs/runs/<run_id>/）
python -m scholartrace.cli authors --config configs/wang_rui.yaml --run-id demo-wangrui
# 若同名作者歧义无法消除，会打印候选并退出码 2；可用 --author-id A5100431149 指定

# 4) WP2：为代表作收集候选引用（依赖上一步的 representative_papers.json）
python -m scholartrace.cli citations --config configs/wang_rui.yaml --run-id demo-wangrui --limit 50

# 5) WP3：下载候选引用论文全文并抽取正文证据（可 --paper openalex:W... 指定代表作）
python -m scholartrace.cli evidence --config configs/wang_rui.yaml --run-id demo-wangrui

# 6) WP4：规则分类引用用途与倾向（无 LLM Key 时的回退，接模型后作对照）
python -m scholartrace.cli classify --config configs/wang_rui.yaml --run-id demo-wangrui

# 7) WP5：核验引用者身份（传入官方主页 URL）
python -m scholartrace.cli verify --config configs/wang_rui.yaml --run-id demo-wangrui \
  --author-id openalex:A5036050911 --name "Hai Zhao" --org "Shanghai Jiao Tong University" \
  --url "https://bcmi.sjtu.edu.cn/~zhaohai/"

# 8) WP6：生成中文 HTML 报告 + claims/coverage
python -m scholartrace.cli report --config configs/wang_rui.yaml --run-id demo-wangrui

# 9) Agent 模式（需要一个 OpenAI 兼容端点）
copy .env.example .env    # 填入 LLM_API_KEY / LLM_BASE_URL / LLM_MODEL
python -m scholartrace.cli research --config configs/wang_rui.yaml --policy llm

# 9.1) 本项目联调用的 SJTU 网关（每 key 每分钟 10 次请求，客户端自动按 Retry-After 等待重试）
#   LLM_BASE_URL=https://models.sjtu.edu.cn/api/v1
#   LLM_MODEL=deepseek-chat        # 另有 deepseek-reasoner / minimax / qwen
#   文档：https://claw.sjtu.edu.cn/guide/sjtu-api/
# 长跑时可在后台执行并把控制台输出重定向到日志，decisions 会持续写入 outputs/runs/<run_id>/。

# 9.5) 无模型时跑离线规则基线（同一套工具与产物格式）
python -m scholartrace.cli research --config configs/wang_rui.yaml --from-run wp1-wangrui --policy rule

# 9.2) 交互式证据看板（单文件 HTML，离线；按代表作/用途/倾向筛选，点开看原文与来源）
python -m scholartrace.cli dashboard --config configs/wang_rui.yaml --run-id formal-3

# 9.3) classify_citation 默认优先用 LLM 判定用途/倾向（同一模型，失败自动回退规则），
#      每类判定都写入 evidence.reason 与 tool_calls.jsonl，可逐条审计。

# 9.4) locate_citation 有多个候选句时，先用规则排序，再由模型从前 3 句里挑真正讨论目标论文的一句
#      （paper-qa evidence 重排思路）；选择结果写入 tool_calls.jsonl 的 selection 字段，可审计。

# 9.5) 全文批量获取：find_open_version 支持 paper_ids（≤5 篇，3 路并发下载）；
#      离线策略每次批量取 3 篇，减少决策轮次。
# 9.6) 分阶段预算：run.stage_limits 限制单阶段步数，超限自动推进（decision 里记 advance_stage）。

# 10) 从 checkpoint 恢复
python -m scholartrace.cli resume --run-id 20261209-120000 --config configs/wang_rui.yaml
```

测试：

```bash
pytest
```

> Windows 下若在 Git Bash 中看到中文乱码，是控制台编码问题，
> 设 `PYTHONUTF8=1` 或在 PowerShell 中运行即可；文件本身一律 UTF-8。

### GROBID（可选，提升数字引用消歧）

启动 GROBID 服务后设置 `GROBID_URL`，`match_reference` 会优先解析 TEI 的
`biblStruct` / `ref target`，按 DOI/标题精确匹配，失败再回退正则：

```bat
docker run --rm -p 8070:8070 grobid/grobid:0.8.2
set GROBID_URL=http://localhost:8070
```

不设置时不影响主流程，只是数字引用消歧精度较低。

> 如果 C 盘空间不足，可在 Docker Desktop 的 Resources → Advanced 里把
> Disk image location 改到 D 盘；或者停止 Docker 后把
> `%LOCALAPPDATA%\Docker\wsl\disk` 迁到 D 盘，并在原路径建目录联接。
> 本项目已把 Docker 数据迁到 `D:\DockerData\wsl\disk`。

## 目录结构

每个源码/脚本/配置文件的逐项说明见 [docs/code_map.md](docs/code_map.md)。


```
src/scholartrace/
  cli.py            # research / resume / authors / citations / evidence / classify / verify / report / schemas
  config.py         # YAML 配置 + 校验 + 摘要
  pipeline.py       # 既有产物加载 + 上下文/注册表装配（agent 与 resume 共用）
  schemas/          # Pydantic 数据契约（TASK.md §7）
  core/             # 状态、预算、主控循环
  providers/        # OpenAlex / Semantic Scholar / ORCID / Unpaywall 客户端（重试与计数）
  research/         # 作者消歧、代表作、候选引用、全文、分类、身份核验
  tools/            # 工具协议、注册表、上下文、16 个真实工具
  llm/              # LLMClient 协议 + OpenAI 兼容实现 + 离线规则策略 + 响应日志
  prompts/          # 决策提示词
  storage/          # outputs/runs/<run_id>/ 读写
  reporting/        # 中文 HTML 报告、claims/coverage
configs/            # default.yaml / wang_rui.yaml
tests/              # 单元测试
docs/               # 契约说明、P0 调研
outputs/runs/       # 每次运行的完整产物（git 忽略内容）
```

## 一次运行会留下什么

`outputs/runs/<run_id>/` 下（逐步补齐）：

- `input.yaml` / `run_manifest.json`：输入与可复现信息（配置摘要、git commit）
- `authors.json` / `representative_papers.json` / `candidate_citations.json`：
  目标学者、代表作、候选引用（WP1/WP2 产物，含 `citing_works.json` 元数据）
- `decision_log.jsonl` / `tool_calls.jsonl`：每一步决策、参数、结果与预算
- `checkpoint.json`：可恢复状态
- `claims.json` / `coverage.json` / `research_report.html`：结论、指标、报告
- `documents.json`：全文来源与解析状态；`evidence.json`：正文证据（quote/page/offset）
- `scholar_verification.json`：知名学者身份核验依据；`gaps.json`：证据缺口与处理结果

## 设计要点

- **模型只提议，程序执行**：模型返回 `{action, arguments, reason, expected_result}`，
  程序校验工具名、阶段、参数后执行并记账；模型不能改已核验事实。
- **证据不足就记缺口**：`mark_unknown` 把分支置为 `exhausted` 并写入报告，
  不允许用常识补全。
- **预算显式**：步数、模型调用、检索调用、重试都有上限，超限即停并记录原因。
- **同配置可复现**：配置文件哈希与 git commit 进 manifest。

## 常见问题

先跑环境自检（失败项会以退出码 1 结束）：

```powershell
D:\software\anaconda3\envs\py311\python.exe scripts\doctor.py
```

| 现象 | 原因 | 处理 |
|---|---|---|
| `ModuleNotFoundError: pydantic` / `No module named scholartrace` | 终端的 `python` 是 C:\Python314（3.14，未装依赖） | 用上面的绝对路径，或 `conda activate py311` 后再跑 |
| `pytest` 不是内部或外部命令 | 环境 Scripts 未在 PATH | `python -m pytest` |
| `pip install -e .` 报 setuptools 下载失败 | 构建隔离要联网拉 setuptools | `pip install -e . --no-deps --no-build-isolation` |
| PyCharm 里 `import scholartrace` 标红但测试能过 | src 布局未被索引 | 右键 `src` → Mark Directory as → Sources Root；或删缓存重启 |
| `research` 退出码 2，`stop_reason` 说缺 LLM_* | 没有 `.env` 或 key 未填 | 复制 `.env.example` 为 `.env`；或加 `--policy rule` 走离线基线 |
| 429 Too Many Requests | SJTU 网关 10 次/分钟 | 客户端已按 `Retry-After` 退避；不要同时开两个 run |

## 严格 LLM Agent

参见[运行命令、真实测试与归因复核结果](docs/strict_llm_run.md)。
