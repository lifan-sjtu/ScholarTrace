"""主控循环测试：规则模型驱动，验证校验、合并、预算与停止原因。"""

from __future__ import annotations

from collections import Counter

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
    assert state.stop_reason is not None
    # 连续失败后控制器会用确定性建议回退推进（日志标 system），而不是直接中止；
    # 回退本身也走不通时才会以 no_progress 结束。
    assert any(item.decision_source == "system" for item in state.decisions) or state.stop_reason.startswith(
        "no_progress"
    )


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


def test_relevant_citations_balances_representative_papers() -> None:
    citations = [
        {
            "citation_id": f"cit-{index:04d}",
            "cited_paper_id": "openalex:W1" if index < 50 else "openalex:W2",
            "citing_paper_id": f"openalex:C{index}",
            "source": "openalex",
        }
        for index in range(100)
    ]
    state = ResearchState.model_validate(
        {"run_id": "t-relevant", "candidate_citations": citations}
    )
    selected = Controller._relevant_citations(state)
    counts = Counter(item.cited_paper_id for item in selected)
    assert counts["openalex:W1"] == 15
    assert counts["openalex:W2"] == 15


def test_pending_pairs_skip_exhausted_locate_gaps() -> None:
    state = ResearchState.model_validate(
        {
            "run_id": "t-pending",
            "documents": [
                {
                    "document_id": "doc-0001",
                    "paper_id": "openalex:C1",
                    "version": "oa_pdf",
                    "url": "https://example.org/a.pdf",
                    "sha256": "0" * 64,
                    "parser": "pymupdf",
                    "parse_status": "parsed",
                }
            ],
            "candidate_citations": [
                {
                    "citation_id": "cit-0001",
                    "cited_paper_id": "openalex:W1",
                    "citing_paper_id": "openalex:C1",
                    "source": "openalex",
                }
            ],
            "gaps": [
                {
                    "gap_id": "gap-0001",
                    "target_id": "doc-0001|openalex:W1",
                    "type": "semantic_unclear",
                    "status": "exhausted",
                    "priority": 1,
                    "attempts": 1,
                }
            ],
        }
    )
    assert state.pending_pairs() == []


def test_finish_blocked_when_coverage_insufficient() -> None:
    state = ResearchState.model_validate(
        {
            "run_id": "t-finish-block",
            "stage": "citation_analysis",
            "representative_papers": [
                {"paper_id": "openalex:W1", "title": "Paper 1"},
                {"paper_id": "openalex:W2", "title": "Paper 2"},
            ],
            "candidate_citations": [
                {"citation_id": "c1", "cited_paper_id": "openalex:W1", "citing_paper_id": "openalex:C1", "source": "openalex"},
                {"citation_id": "c2", "cited_paper_id": "openalex:W2", "citing_paper_id": "openalex:C2", "source": "openalex"},
            ],
        }
    )
    controller = Controller(
        config=_config(), registry=default_registry(), llm=RuleBasedLLM([], fallback={"action": "finish"})
    )
    # 还有没尝试过全文的候选引用，且文档数不足：不能结束。
    assert controller._finish_blocked(state) is True


def test_finish_allowed_when_candidates_exhausted() -> None:
    from scholartrace.core.controller import Controller
    from scholartrace.llm.client import RuleBasedLLM

    state = ResearchState.model_validate(
        {
            "run_id": "t-finish-exhausted",
            "stage": "citation_analysis",
            "representative_papers": [{"paper_id": "openalex:W1", "title": "Paper 1"}],
            "candidate_citations": [
                {"citation_id": "c1", "cited_paper_id": "openalex:W1", "citing_paper_id": "openalex:C1", "source": "openalex"},
            ],
            "gaps": [
                {"gap_id": "gap-001", "target_id": "openalex:C1", "type": "fulltext_unavailable", "status": "exhausted"},
            ],
        }
    )
    controller = Controller(
        config=_config(), registry=default_registry(), llm=RuleBasedLLM([], fallback={"action": "finish"})
    )
    # 候选都已标记全文不可得：没有可继续的动作，允许结束而不是死循环。
    assert controller._finish_blocked(state) is False


def test_blocked_finish_does_not_mark_state_finished() -> None:
    from scholartrace.core.controller import Controller
    from scholartrace.schemas import Decision
    from scholartrace.tools.base import ToolResult

    state = ResearchState.model_validate(
        {
            "run_id": "t-blocked-finish",
            "stage": "citation_analysis",
            "representative_papers": [
                {"paper_id": "openalex:W1", "title": "Paper 1"},
                {"paper_id": "openalex:W2", "title": "Paper 2"},
            ],
            "candidate_citations": [
                {"citation_id": "c1", "cited_paper_id": "openalex:W1", "citing_paper_id": "openalex:C9", "source": "openalex"},
            ],
            "documents": [
                {
                    "document_id": f"doc-{index:04d}",
                    "paper_id": f"openalex:C{index}",
                    "version": "oa_pdf",
                    "url": "https://example.org/a.pdf",
                    "sha256": "0" * 64,
                    "parser": "pymupdf",
                    "parse_status": "parsed",
                }
                for index in range(5)
            ],
        }
    )
    controller = Controller(
        config=_config(), registry=default_registry(), llm=RuleBasedLLM([], fallback={"action": "finish"})
    )
    decision = Decision(
        decision_id="d0000",
        step=0,
        stage=state.stage,
        action="finish",
        arguments={"reason": "提前结束"},
        reason="提前结束",
    )
    result = ToolResult(tool="finish", ok=True, data={"finished": True, "reason": "提前结束"})
    controller._apply(state, decision, result)
    assert state.finished is False
    assert controller._last_observation["data"]["no_op"] is True


def test_decision_records_source_and_alternatives() -> None:
    controller = Controller(
        config=_config(), registry=default_registry(), llm=RuleBasedLLM([], fallback={"action": "finish"})
    )
    controller.decision_source = "rule"
    decision = controller._validate(
        {
            "action": "finish",
            "arguments": {"reason": "测试"},
            "reason": "规则决策",
            "alternatives": ["locate_citation", "classify_citation"],
        },
        ResearchState.model_validate({"run_id": "t-source", "stage": "input"}),
        step=0,
    )
    assert decision.decision_source == "rule"
    assert decision.alternatives == ["locate_citation", "classify_citation"]


def test_decision_records_observation_and_alternatives() -> None:
    """决策日志必须能回查：上一条观察、当时可选动作、决策来源。"""

    llm = RuleBasedLLM(
        script=[
            {"action": "mark_unknown", "arguments": {"target_id": "ev-1", "reason": "无全文", "gap_type": "fulltext_unavailable"}, "reason": "r1"},
            {"action": "finish", "arguments": {"reason": "done"}, "reason": "r2"},
        ],
        fallback={"action": "finish", "arguments": {"reason": "fallback"}, "reason": "fallback"},
    )
    controller = Controller(config=_config(), registry=default_registry(), llm=llm)
    controller.decision_source = "rule"
    state = controller.run(ResearchState(run_id="t-obs"))
    first, second = state.decisions[0], state.decisions[1]
    assert first.observation_ids == []
    assert second.observation_ids == [first.result_id]
    assert second.decision_source == "rule"
    # 脚本决策没有给出候选时，记录当时阶段可选的其他动作。
    assert "finish" in first.alternatives or first.alternatives
    assert "mark_unknown" not in first.alternatives

def test_trim_observation_makes_pydantic_json_safe() -> None:
    from scholartrace.core.controller import _trim_observation
    from scholartrace.schemas import Evidence

    evidence = Evidence.model_validate(
        {"evidence_id": "ev-0001", "citation_id": "c1", "quote": "q", "page": 1, "verification_status": "verified"}
    )
    data = _trim_observation({"evidence": [evidence]})
    import json

    assert json.dumps(data)  # 不再抛 TypeError
    assert data["evidence"][0]["evidence_id"] == "ev-0001"


def test_rule_planner_does_not_revisit_first_paper_after_thirteenth_quote():
    from scholartrace.llm.policy import HeuristicPolicy

    config = _config()
    planner = HeuristicPolicy(config)
    controller = Controller(config=config, registry=default_registry(), llm=planner)
    controller.decision_source = "rule"
    state = ResearchState.model_validate({
        "run_id": "long", "stage": "citation_analysis",
        "representative_papers": [{"paper_id": "target", "title": "Target"}],
        "candidate_citations": [
            {"citation_id": f"c{i}", "citing_paper_id": f"w{i}", "cited_paper_id": "target",
             "source": "openalex"} for i in range(17)],
        "documents": [{"document_id": f"d{i}", "paper_id": f"w{i}", "parse_status": "parsed"}
                      for i in range(14)],
        "evidence": [{"evidence_id": f"e{i}", "citation_id": f"c{i}", "document_id": f"d{i}",
                      "reason": "classified"} for i in range(13)],
    })
    decision = planner.decide(controller._context(state), [{"name": "locate_citation"}])
    assert decision["arguments"]["document_id"] == "d13"
    controller.decision_source = "llm"
    context = controller._context(state, [{"name": "locate_citation"}])
    assert context["recommended_action"]["arguments"]["document_id"] == "d13"


def test_empty_research_cannot_be_completed(tmp_path):
    from datetime import datetime

    from scholartrace.cli import _write_outputs
    from scholartrace.schemas import RunManifest
    from scholartrace.storage.artifacts import RunStore

    store = RunStore(tmp_path, "empty")
    manifest = RunManifest(run_id="empty", created_at=datetime.now(), mode="full", status="completed")
    _write_outputs(store, ResearchState(run_id="empty"), manifest)
    assert store.read_json("run_manifest.json")["status"] == "failed"
