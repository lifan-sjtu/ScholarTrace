"""分阶段预算：超限时强制推进，而不是让单一阶段吃光全局步数。"""

from __future__ import annotations

from scholartrace.config import Config
from scholartrace.core.controller import Controller
from scholartrace.core.state import ResearchState
from scholartrace.llm.client import RuleBasedLLM
from scholartrace.schemas import WorkflowStage
from scholartrace.tools.builtin import default_registry


def _config(limits: dict[str, int] | None = None) -> Config:
    payload: dict[str, object] = {
        "run": {"stage_limits": limits or {}},
        "target": {"name": "王瑞", "english_name": "Rui Wang"},
    }
    return Config.model_validate(payload)


def _controller(config: Config) -> Controller:
    return Controller(config=config, registry=default_registry(), llm=RuleBasedLLM([]))


def test_stage_budget_forces_next_stage() -> None:
    controller = _controller(_config({"citation_analysis": 2}))
    state = ResearchState.model_validate({"run_id": "t", "stage": WorkflowStage.CITATION_ANALYSIS.value})
    controller._stage_used["citation_analysis"] = 2

    assert controller._enforce_stage_budget(state, 7) is True
    assert state.stage == WorkflowStage.SCHOLAR_VERIFICATION
    decision = state.decisions[-1]
    assert decision.action == "advance_stage"
    assert decision.arguments["to"] == WorkflowStage.SCHOLAR_VERIFICATION.value
    assert "上限 2" in decision.reason


def test_stage_budget_noop_below_limit() -> None:
    controller = _controller(_config({"citation_analysis": 5}))
    state = ResearchState.model_validate({"run_id": "t", "stage": WorkflowStage.CITATION_ANALYSIS.value})
    controller._stage_used["citation_analysis"] = 1

    assert controller._enforce_stage_budget(state, 0) is False
    assert state.stage == WorkflowStage.CITATION_ANALYSIS
    assert state.decisions == []


def test_terminal_stage_budget_does_not_index_error() -> None:
    controller = _controller(_config({"reporting": 2}))
    state = ResearchState.model_validate({"run_id": "t-terminal", "stage": WorkflowStage.REPORTING.value})
    controller._stage_used["reporting"] = 2
    assert controller._enforce_stage_budget(state, 9) is False
    assert state.finished is True
    assert state.stop_reason is not None and "terminal_stage" in state.stop_reason
