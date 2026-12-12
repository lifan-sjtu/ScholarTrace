"""报告构建测试：结论只引用已核验证据，覆盖率为真实计数。"""

from __future__ import annotations

from scholartrace.core.state import ResearchState
from scholartrace.reporting.report import build_claims, build_coverage, render_report
from scholartrace.schemas import (
    Author,
    Citation,
    Evidence,
    Paper,
    Sentiment,
    VerificationStatus,
)
from scholartrace.schemas.enums import CitationType, IdentityStatus, ReferenceStatus, WorkflowStage


def _state() -> ResearchState:
    return ResearchState(
        run_id="test-run",
        stage=WorkflowStage.REPORTING,
        authors=[Author(author_id="openalex:A1", name="Rui Wang", identity_status=IdentityStatus.VERIFIED)],
        representative_papers=[Paper(paper_id="openalex:W1", title="Test Paper", year=2020)],
        candidate_citations=[
            Citation(
                citation_id="cit-0001",
                cited_paper_id="openalex:W1",
                citing_paper_id="openalex:W2",
                source="openalex",
                reference_status=ReferenceStatus.MATCHED,
            )
        ],
        evidence=[
            Evidence(
                evidence_id="ev-0001",
                citation_id="cit-0001",
                document_id="doc-0001",
                quote="Following this line, a few works extend the model.",
                page=3,
                citation_types=[CitationType.METHOD_EXTENSION],
                sentiment=Sentiment.POSITIVE,
                verification_status=VerificationStatus.VERIFIED,
                included=True,
            )
        ],
        claims=[],
    )


def test_build_claims_links_traceable_evidence() -> None:
    state = _state()
    claims = build_claims(state, {"openalex:W2": "Citing Paper"})
    assert claims[0].claim_id == "claim-0001"
    assert "候选引用 1 条" in claims[0].text
    assert any("《Citing Paper》" in claim.text for claim in claims)
    assert all(claim.evidence_ids for claim in claims if claim.claim_id != "claim-0001")
    assert claims[0].evidence_ids == ["ev-0001"]


def test_build_coverage_uses_counts_without_inventing() -> None:
    coverage = build_coverage(_state())
    assert coverage.metrics["candidate_citations"] == 1.0
    assert coverage.metrics["documents_downloaded"] == 0.0
    assert coverage.metrics["fulltext_coverage"] == 0.0  # 有候选但未获取全文：真实的 0
    assert coverage.metrics["positive_share"] == 1.0


def test_render_report_contains_claims_and_evidence() -> None:
    state = _state()
    state.claims = build_claims(state, {"openalex:W2": "Citing Paper"})
    html = render_report(state)
    assert "ScholarTrace 调研报告" in html
    assert "Following this line" in html
    assert "claim-0002" in html


def test_stop_reason_summary_reports_real_coverage() -> None:
    from scholartrace.core.state import ResearchState
    from scholartrace.reporting.report import stop_reason_summary

    state = ResearchState.model_validate(
        {
            "run_id": "t-stop",
            "representative_papers": [
                {"paper_id": "openalex:W1", "title": "Paper 1"},
                {"paper_id": "openalex:W2", "title": "Paper 2"},
            ],
            "candidate_citations": [
                {
                    "citation_id": "cit-0001",
                    "cited_paper_id": "openalex:W1",
                    "citing_paper_id": "openalex:C1",
                    "source": "openalex",
                }
            ],
            "evidence": [
                {
                    "evidence_id": "ev-0001",
                    "citation_id": "cit-0001",
                    "quote": "We adopt RGAT.",
                    "page": 1,
                    "verification_status": "verified",
                }
            ],
        }
    )
    reason = stop_reason_summary(state, "调查充分")
    assert "papers_with_evidence=1/2" in reason
    assert "evidence=1" in reason
    assert "model_reason=调查充分" in reason
