"""主控循环测试：规则模型驱动，验证校验、合并、预算与停止原因。"""

from __future__ import annotations

import pytest

from scholartrace.config import BudgetConfig, Config, RunSettings
from scholartrace.core.controller import Controller, InvalidDecision
from scholartrace.core.state import ResearchState
from scholartrace.llm.client import RuleBasedLLM
from scholartrace.schemas import WorkflowStage
from scholartrace.tools.builtin import default_registry


def _config(max_retries: int = 3) -> Config:
    return Config(
        run=RunSettings(
            budget=BudgetConfig(max_steps=20, max_llm_calls=20, max_search_calls=20, max_retries=max_retries)
        )
    )


def test_mark_unknown_then_finish() -> None:
    llm = RuleBasedLLM(
        script=[
            {
                "action": "mark_unknown",
                "arguments": {"target_id": "ev-1", "reason": "全文不可得", "gap_type": "fulltext_unavailable"},
                "reason": "缺少全文，只能记录未知",
            },
            {"action": "finish", "arguments": {"reason": "调查充分"}, "reason": "证据足够"},
        ],
        fallback={"action": "finish", "arguments": {"reason": "脚本耗尽"}, "reason": "脚本耗尽"},
    )
    controller = Controller(config=_config(), registry=default_registry(), llm=llm)
    state = controller.run(ResearchState(run_id="t-mark"))

    assert state.finished is True
    assert state.stop_reason == "调查充分"
    assert len(state.gaps) == 1
    assert state.gaps[0].status.value == "exhausted"
    assert len(state.decisions) == 2
    assert [item.action for item in state.decisions] == ["mark_unknown", "finish"]


def test_invalid_tool_stops_after_retries() -> None:
    llm = RuleBasedLLM(
        script=[{"action": "no_such_tool"}, {"action": "no_such_tool"}],
        fallback={"action": "finish", "reason": "fallback"},
    )
    controller = Controller(config=_config(max_retries=2), registry=default_registry(), llm=llm)
    state = controller.run(ResearchState(run_id="t-invalid"))

    assert state.finished is True
    assert state.stop_reason is not None and state.stop_reason.startswith("invalid_model_output")
    assert state.decisions == []


def test_stage_restriction_enforced() -> None:
    # INPUT 阶段不允许 verify_author。
    llm = RuleBasedLLM(
        script=[{"action": "verify_author", "arguments": {"author_id": "a1"}, "reason": "核验身份"}],
        fallback={"action": "finish", "arguments": {"reason": "fallback"}, "reason": "fallback"},
    )
    controller = Controller(config=_config(max_retries=1), registry=default_registry(), llm=llm)
    state = controller.run(ResearchState(run_id="t-stage"))

    assert state.finished is True
    assert state.stop_reason is not None and state.stop_reason.startswith("invalid_model_output")


def test_stub_tool_no_progress_stops() -> None:
    llm = RuleBasedLLM(
        script=[
            {"action": "search_author", "arguments": {"query": "Rui Wang"}, "reason": "检索候选作者"},
            {"action": "search_author", "arguments": {"query": "Rui Wang"}, "reason": "重试检索"},
        ],
        fallback={"action": "finish", "arguments": {"reason": "fallback"}, "reason": "fallback"},
    )
    controller = Controller(config=_config(max_retries=2), registry=default_registry(), llm=llm)
    state = controller.run(ResearchState(run_id="t-noprogress"))

    assert state.finished is True
    assert state.stop_reason is not None and state.stop_reason.startswith("no_progress")


def test_registry_filters_by_stage() -> None:
    registry = default_registry()
    input_names = {item["name"] for item in registry.schemas(WorkflowStage.INPUT)}
    assert "search_author" in input_names
    assert "verify_author" not in input_names


def test_invalid_decision_exception() -> None:
    controller = Controller(
        config=_config(), registry=default_registry(), llm=RuleBasedLLM([], fallback={"action": "finish"})
    )
    with pytest.raises(InvalidDecision):
        controller._validate({"action": "finish"}, ResearchState(run_id="t-x"), step=0)
