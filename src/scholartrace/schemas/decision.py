"""Decision：一次可审计的行动决策（模型提议 + 程序校验结果）。"""

from typing import Any

from pydantic import Field

from .base import NonEmptyStr, SchemaBase
from .enums import WorkflowStage


class BudgetSnapshot(SchemaBase):
    """预算使用快照；同时用于 checkpoint 与人工复核。"""

    steps: int = Field(default=0, ge=0)
    llm_calls: int = Field(default=0, ge=0)
    search_calls: int = Field(default=0, ge=0)
    retries: int = Field(default=0, ge=0)


class Decision(SchemaBase):
    decision_id: NonEmptyStr
    step: int = Field(ge=0)
    stage: WorkflowStage | None = None
    gap_id: str | None = None
    observation_ids: list[str] = Field(default_factory=list)
    action: NonEmptyStr
    arguments: dict[str, Any] = Field(default_factory=dict)
    # 模型给出的简短可审计依据。
    reason: str = ""
    # TASK.md §8：模型还需给出 expected_result，供校验与复盘。
    expected_result: str | None = None
    # 工具执行后的观察 ID；非法或未执行的决策为 None。
    result_id: str | None = None
    budget_before: BudgetSnapshot = Field(default_factory=BudgetSnapshot)
    budget_after: BudgetSnapshot = Field(default_factory=BudgetSnapshot)
    # llm / rule / system，区分模型决策、规则策略与程序守卫。
    decision_source: str = "llm"
    # 模型考虑过的候选动作（可为空），便于复盘“为什么选这个”。
    alternatives: list[str] = Field(default_factory=list)
