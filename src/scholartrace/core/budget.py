"""预算记账：步骤、模型调用、检索调用、重试都在这里统一扣减。"""

from __future__ import annotations

from ..config import BudgetConfig
from ..schemas import BudgetSnapshot


class BudgetExhausted(RuntimeError):
    """预算耗尽；调用方必须记录停止原因，而不是静默退出。"""


class Budget:
    def __init__(self, limits: BudgetConfig) -> None:
        self.limits = limits
        self.used = BudgetSnapshot()

    def remaining(self) -> dict[str, int]:
        return {
            "steps": max(0, self.limits.max_steps - self.used.steps),
            "llm_calls": max(0, self.limits.max_llm_calls - self.used.llm_calls),
            "search_calls": max(0, self.limits.max_search_calls - self.used.search_calls),
            "retries": max(0, self.limits.max_retries - self.used.retries),
        }

    def available(self) -> bool:
        remaining = self.remaining()
        return remaining["steps"] > 0 and remaining["llm_calls"] > 0

    def snapshot(self) -> BudgetSnapshot:
        return self.used.model_copy()

    def restore(self, snapshot: BudgetSnapshot) -> None:
        """从 checkpoint 恢复计数，用于 resume。"""

        self.used = snapshot.model_copy()

    def start_step(self) -> None:
        if self.used.steps >= self.limits.max_steps:
            raise BudgetExhausted("max_steps 已用完")
        self.used.steps += 1

    def consume_llm(self) -> None:
        if self.used.llm_calls >= self.limits.max_llm_calls:
            raise BudgetExhausted("max_llm_calls 已用完")
        self.used.llm_calls += 1

    def consume_search(self) -> None:
        if self.used.search_calls >= self.limits.max_search_calls:
            raise BudgetExhausted("max_search_calls 已用完")
        self.used.search_calls += 1

    def record_retry(self) -> None:
        self.used.retries += 1
