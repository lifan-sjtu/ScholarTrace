"""受控代表作重规划：归档、覆盖依据、循环防护与修订上限。"""

from __future__ import annotations

import pytest

from scholartrace.config import load_config
from scholartrace.core.controller import Controller
from scholartrace.core.state import ResearchState
from scholartrace.research.replanning import apply_revision
from scholartrace.schemas import Citation, Claim, Document, Evidence, EvidenceGap, Paper, WorkflowStage
from scholartrace.tools.builtin import default_registry


def _paper(paper_id: str) -> Paper:
    return Paper(paper_id=paper_id, title=f"Representative {paper_id}", year=2020)


def _revision(remove: str, replacement: str, citing: str) -> dict:
    return {
        "remove_paper_id": remove,
        "replacement": _paper(replacement).model_dump(mode="json"),
        "citations": [
            Citation(
                citation_id="cit-9999",
                cited_paper_id=replacement,
                citing_paper_id=citing,
                source="semantic_scholar",
            ).model_dump(mode="json")
        ],
        "reason": "原文的引用全文供给不足，替换为同一作者且可行供给更高的作品",
        "observation_ids": ["obs-0001"],
    }


def _state() -> ResearchState:
    p1 = _paper("openalex:W1")
    state = ResearchState(
        run_id="replan-test",
        stage=WorkflowStage.CITATION_ANALYSIS,
        representative_papers=[p1],
        candidate_citations=[
            Citation(
                citation_id="cit-0001",
                cited_paper_id="openalex:W1",
                citing_paper_id="s2:1",
                source="semantic_scholar",
            )
        ],
        documents=[Document(document_id="doc-0001", paper_id="s2:1", parse_status="pending")],
        evidence=[
            Evidence(
                evidence_id="ev-0001",
                citation_id="cit-0001",
                document_id="doc-0001",
                quote="Following Wang et al. (2020), we adopt the method.",
                page=1,
                verification_status="verified",
            )
        ],
        gaps=[
            EvidenceGap(
                gap_id="gap-0001",
                type="fulltext_unavailable",
                status="exhausted",
                target_id="openalex:W1",
                reason="no fulltext",
            )
        ],
        claims=[
            Claim(claim_id="claim-0001", text="old", evidence_ids=["ev-0001"], source="auto"),
            Claim(claim_id="claim-0002", text="keep", evidence_ids=[], source="auto"),
            Claim(claim_id="claim-0003", text="manual", evidence_ids=["ev-0001"], source="human"),
        ],
    )
    return state


def test_apply_revision_archives_old_work_and_records_history():
    cfg = load_config("configs/autonomous_p0.yaml")
    state = _state()
    summary = apply_revision(state, _revision("openalex:W1", "openalex:W2", "s2:2"), cfg)

    assert summary["removed_paper_id"] == "openalex:W1"
    assert summary["replacement_paper_id"] == "openalex:W2"
    assert [p.paper_id for p in state.representative_papers] == ["openalex:W2"]
    assert [p.paper_id for p in state.archived_papers] == ["openalex:W1"]
    assert [c.citation_id for c in state.archived_citations] == ["cit-0001"]
    assert [(c.cited_paper_id, c.citing_paper_id) for c in state.candidate_citations] == [
        ("openalex:W2", "s2:2")
    ]
    # 归档引用已占用 cit-0001，新增引用不能复用同一编号。
    assert state.candidate_citations[0].citation_id == "cit-0002"
    assert [d.document_id for d in state.archived_documents] == ["doc-0001"]
    assert not state.documents
    assert [e.evidence_id for e in state.archived_evidence] == ["ev-0001"]
    assert not state.evidence
    assert not state.gaps
    assert "openalex:W1" in state.rejected_replacements
    # 仅删除引用了被归档证据的自动结论，保留其它自动/人工结论。
    assert [c.claim_id for c in state.claims] == ["claim-0002", "claim-0003"]
    assert len(state.revision_history) == 1
    assert state.revision_history[0]["added_citations"] == 1


def test_revision_cannot_cycle_back_to_archived_paper():
    cfg = load_config("configs/autonomous_p0.yaml")
    state = _state()
    apply_revision(state, _revision("openalex:W1", "openalex:W2", "s2:2"), cfg)
    with pytest.raises(ValueError, match="归档|拒绝"):
        apply_revision(state, _revision("openalex:W2", "openalex:W1", "s2:3"), cfg)
    assert [p.paper_id for p in state.representative_papers] == ["openalex:W2"]


def test_revision_limit_is_enforced():
    cfg = load_config("configs/autonomous_p0.yaml")
    cfg.run.selection.replanning.max_revisions = 0
    state = _state()
    with pytest.raises(ValueError, match="最大"):
        apply_revision(state, _revision("openalex:W1", "openalex:W2", "s2:2"), cfg)
    assert not state.revision_history


def test_revise_action_only_available_with_deficit_and_budget():
    cfg = load_config("configs/autonomous_p0.yaml")
    ctrl = Controller(config=cfg, registry=default_registry(), llm=None)
    state = _state()
    actions = [{"name": "revise_selection"}]
    assert ctrl._available_actions(state, actions) == actions

    # 这篇代表作已有足够引用覆盖后，不允许再借“重规划”换篇。
    for i in range(cfg.run.selection.min_documents_per_paper):
        state.candidate_citations.append(
            Citation(
                citation_id=f"cit-1{i:03d}",
                cited_paper_id="openalex:W1",
                citing_paper_id=f"s2:10{i}",
                source="semantic_scholar",
            )
        )
        state.documents.append(
            Document(document_id=f"doc-1{i:03d}", paper_id=f"s2:10{i}", parse_status="parsed")
        )
    assert all(key == "total" for key in ctrl._coverage_deficits(state))
    assert ctrl._available_actions(state, actions) == []

    cfg2 = load_config("configs/autonomous_p0.yaml")
    cfg2.run.selection.replanning.max_revisions = 0
    ctrl2 = Controller(config=cfg2, registry=default_registry(), llm=None)
    assert ctrl2._available_actions(_state(), actions) == []
