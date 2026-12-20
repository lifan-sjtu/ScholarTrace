"""配置模型与加载器（YAML + 环境变量）。

约定（TASK.md §10）：
- 配置只放可审计参数，密钥只来自环境变量；
- 缺失值一律留空/None，禁止猜测填充。
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

DEFAULT_CONFIG_PATH = Path("configs/default.yaml")

KNOWN_SOURCES = frozenset({"openalex", "opencitations", "semantic_scholar", "arxiv", "dblp", "local_pdf"})


class ConfigError(RuntimeError):
    """配置文件缺失、语法错误或字段不合法。"""


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class TimeRange(_Model):
    start_year: int = Field(default=2015, ge=1800, le=2100)
    end_year: int = Field(default=2026, ge=1800, le=2100)

    @model_validator(mode="after")
    def _ordered(self) -> TimeRange:
        if self.start_year > self.end_year:
            raise ValueError(f"start_year({self.start_year}) 不能大于 end_year({self.end_year})")
        return self


class FeasibilitySettings(_Model):
    """选篇前对候选论文做低成本全文可行性预探测。"""

    enabled: bool = True
    candidate_pool_size: int = Field(default=25, ge=1, le=100)
    probe_per_paper: int = Field(default=5, ge=1, le=50)
    min_success_probability: float = Field(default=0.8, ge=0.0, le=1.0)
    allow_pool_expansion: bool = True


class ReplanningSettings(_Model):
    """覆盖不足时允许 LLM 受控修订选篇。"""

    enabled: bool = True
    max_revisions: int = Field(default=2, ge=0, le=10)
    preserve_rejected_papers: bool = True
    allow_partial_completion: bool = True


class SelectionWeights(_Model):
    @model_validator(mode="before")
    @classmethod
    def ignore_legacy_direction(cls, data):
        # Earlier workbench runs saved a fifth slider in input.yaml.
        if isinstance(data, dict) and "direction" in data:
            return {k: v for k, v in data.items() if k != "direction"}
        return data

    citations: int = Field(ge=0, le=100)
    supply: int = Field(ge=0, le=100)
    linked: int = Field(ge=0, le=100)
    method: int = Field(ge=0, le=100)

    @model_validator(mode="after")
    def nonzero(self):
        if not sum(self.model_dump().values()):
            raise ValueError("代表作权重不能全部为零")
        return self


class SelectionRules(_Model):
    weights: SelectionWeights | None = None
    independent_search: bool = False
    representative_rule: Literal["balanced", "method", "breadth"] = "balanced"
    representative_papers: int = Field(default=3, ge=1, le=20)
    candidates_per_paper: int = Field(default=100, ge=1, le=500)
    fulltext_checks_per_paper: int = Field(default=20, ge=1, le=200)
    # 引用论文作者 h-index 达到该值即视为“知名学者候选”，随后必须用
    # 官方页面/ORCID 雇佣记录核验头衔；阈值公开可调，不作为结论依据。
    notable_h_index: int = Field(default=40, ge=1, le=500)
    # 明确不纳入代表作的论文 ID（例如全文不可得的高被引论文），选择时跳过。
    target_work_ids: list[str] = Field(default_factory=list)
    check_citing_ids: list[str] = Field(default_factory=list)
    exclude_paper_ids: list[str] = Field(default_factory=list)
    # 全文调度上限：每篇代表作最多下载多少篇全文；全局至少保留多少文档。
    fulltext_per_paper_cap: int = Field(default=20, ge=1, le=50)
    min_documents: int = Field(default=12, ge=1, le=600)
    # 每篇代表作至少要有多少篇引用论文全文，才允许在引用分析阶段提前 finish。
    min_documents_per_paper: int = Field(default=3, ge=0, le=50)
    # 候选引用抽样：cited=纯被引降序；mixed=相关性/高被引/近期/随机分层。
    candidate_strategy: Literal["cited", "mixed"] = "cited"
    candidate_relevance: int = Field(default=20, ge=0, le=100)
    candidate_cited: int = Field(default=10, ge=0, le=100)
    candidate_recent: int = Field(default=10, ge=0, le=100)
    candidate_random: int = Field(default=5, ge=0, le=100)
    feasibility: FeasibilitySettings = Field(default_factory=FeasibilitySettings)
    replanning: ReplanningSettings = Field(default_factory=ReplanningSettings)


class BudgetConfig(_Model):
    max_steps: int = Field(default=200, ge=1)
    max_llm_calls: int = Field(default=150, ge=1)
    max_search_calls: int = Field(default=300, ge=1)
    max_retries: int = Field(default=3, ge=1)


class RunSettings(_Model):
    mode: Literal["full", "baseline"] = "full"
    output_root: str = "outputs/runs"
    time_range: TimeRange = Field(default_factory=TimeRange)
    sources: list[str] = Field(default_factory=lambda: ["openalex", "semantic_scholar", "arxiv"])
    selection: SelectionRules = Field(default_factory=SelectionRules)
    budget: BudgetConfig = Field(default_factory=BudgetConfig)
    # 分阶段步数上限（键为 WorkflowStage 的值，如 citation_analysis）。
    # 超出后控制器强制推进到下一阶段，避免某一阶段耗尽全局预算。
    stage_limits: dict[str, int] = Field(default_factory=dict)

    @field_validator("sources")
    @classmethod
    def _known_sources(cls, values: list[str]) -> list[str]:
        unknown = [item for item in values if item not in KNOWN_SOURCES]
        if unknown:
            raise ValueError(f"未知来源 {unknown}；可选：{sorted(KNOWN_SOURCES)}")
        return list(dict.fromkeys(values))


class CareerPeriod(_Model):
    start: int
    end: int
    aliases: list[str] = Field(min_length=1)
    source: str


class TargetProfile(_Model):
    """调研对象；字段缺失表示“未知”，不是“无”。"""

    name: str | None = None
    english_name: str | None = None
    affiliations: list[str] = Field(default_factory=list)
    career: list[CareerPeriod] = Field(default_factory=list)
    homepage: str | None = None
    orcid: str | None = None
    external_ids: dict[str, list[str]] = Field(default_factory=dict)
    # 已知的 OpenAlex 作者 ID（如 A5100431149），用于跳过同名检索。
    openalex_id: str | None = None
    research_direction: str | None = None
    notable_citers: list[str] = Field(default_factory=list)


class LLMSettings(_Model):
    model: str | None = None
    base_url: str | None = None
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    max_output_tokens: int | None = Field(default=None, ge=1)


class ClassificationSettings(_Model):
    """分类器消融开关；默认行为与当前版本一致。"""

    mode: Literal["rule", "llm", "hybrid"] = "hybrid"
    use_guards: bool = True
    # 只控制“是否把已有 context 交给分类器”，不是补查。
    use_context: bool = True
    # C4 消融：允许从同一冻结全文补查上下文（需要 offsets + document_id）。
    expand_context: bool = False
    reflect: bool = False

    @model_validator(mode="after")
    def _expand_needs_context(self) -> ClassificationSettings:
        if self.reflect and (self.mode != "llm" or not self.use_context or not self.use_guards):
            raise ValueError("reflect 需要 LLM 分类、上下文和归因校验")
        if self.expand_context and not self.use_context:
            raise ValueError("expand_context=true 需要 use_context=true")
        return self


class AgentSettings(_Model):
    """规划器模式；rule 不得偷偷调用 LLM 规划。"""

    strict_llm: bool = False
    candidate_snapshot: str | None = None
    planning_mode: Literal["rule", "llm"] = "llm"


class EvaluationSettings(_Model):
    dataset_version: str | None = None
    seed: int = Field(default=42, ge=0)
    cache_llm_responses: bool = True
    save_raw_predictions: bool = True


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run: RunSettings = Field(default_factory=RunSettings)
    target: TargetProfile = Field(default_factory=TargetProfile)
    llm: LLMSettings = Field(default_factory=LLMSettings)
    classification: ClassificationSettings = Field(default_factory=ClassificationSettings)
    agent: AgentSettings = Field(default_factory=AgentSettings)
    evaluation: EvaluationSettings = Field(default_factory=EvaluationSettings)
    # 加载时注入；不参与序列化。
    source_path: Path | None = Field(default=None, exclude=True)


def load_config(path: str | Path) -> Config:
    """读取并校验 YAML 配置。任何不合法字段都直接报错，不静默降级。"""

    config_path = Path(path)
    if not config_path.exists():
        raise ConfigError(f"配置文件不存在：{config_path}")
    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:  # pragma: no cover - 取决于输入文件
        raise ConfigError(f"YAML 解析失败：{config_path}：{exc}") from exc
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConfigError(f"配置根节点必须是映射：{config_path}")
    try:
        config = Config.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(f"配置校验失败：{config_path}\n{exc}") from exc
    config.source_path = config_path
    return config


def config_digest(path: str | Path) -> str:
    """配置文件的 sha256，写入 run_manifest.json 用于复现。"""

    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
