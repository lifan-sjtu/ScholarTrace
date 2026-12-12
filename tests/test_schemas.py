"""数据契约的边界测试：未知值、非法枚举、必填字段。"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from scholartrace.schemas import (
    Author,
    BudgetSnapshot,
    Citation,
    CitationType,
    Claim,
    Decision,
    Document,
    Evidence,
    EvidenceGap,
    Paper,
    VerificationStatus,
    WorkflowStage,
)


def test_author_orcid_validation() -> None:
    author = Author(author_id="a1", name="王瑞", orcid="0000-0002-1825-0097")
    assert author.orcid == "0000-0002-1825-0097"
    with pytest.raises(ValidationError):
        Author(author_id="a1", name="王瑞", orcid="1234")


def test_paper_year_and_doi_normalization() -> None:
    paper = Paper(paper_id="p1", title="Demo", year=2020, doi="https://doi.org/10.1000/xyz")
    assert paper.doi == "10.1000/xyz"
    with pytest.raises(ValidationError):
        Paper(paper_id="p1", title="Demo", year=1700)


def test_evidence_verified_requires_quote_and_location() -> None:
    evidence = Evidence(
        evidence_id="e1",
        citation_id="c1",
        document_id="d1",
        quote="we follow the pipeline of",
        page=3,
        verification_status=VerificationStatus.VERIFIED,
    )
    assert evidence.verification_status is VerificationStatus.VERIFIED

    with pytest.raises(ValidationError):
        Evidence(
            evidence_id="e1",
            citation_id="c1",
            document_id="d1",
            quote="without location",
            verification_status=VerificationStatus.VERIFIED,
        )


def test_document_sha256_format() -> None:
    digest = "a" * 64
    document = Document(document_id="d1", paper_id="p1", url="https://example.org/x.pdf", sha256=digest)
    assert document.sha256 == digest
    with pytest.raises(ValidationError):
        Document(document_id="d1", paper_id="p1", url="https://example.org/x.pdf", sha256="abc")


def test_decision_roundtrip() -> None:
    decision = Decision(
        decision_id="d0001",
        step=0,
        stage=WorkflowStage.CITATION_ANALYSIS,
        action="locate_citation",
        arguments={"document_id": "d1"},
        reason="需要定位正文引用",
        budget_before=BudgetSnapshot(steps=0),
        budget_after=BudgetSnapshot(steps=1, llm_calls=1),
    )
    payload = decision.model_dump(mode="json")
    assert Decision.model_validate(payload).arguments == {"document_id": "d1"}


def test_claim_defaults_to_not_checked() -> None:
    claim = Claim(claim_id="cl1", text="有 3 篇后续工作采用该方法", evidence_ids=["e1", "e2"])
    assert claim.verification_status is VerificationStatus.NOT_CHECKED
    # 空证据的结论允许存在，但默认状态必须是“未核查”，禁止默认标成 verified。
    empty = Claim(claim_id="cl2", text="暂无法确认")
    assert empty.evidence_ids == []
    assert empty.verification_status is VerificationStatus.NOT_CHECKED


def test_citation_unknown_allowed_but_not_verified() -> None:
    citation = Citation(citation_id="c1", cited_paper_id="p1", citing_paper_id="p2", source="openalex")
    assert citation.reference_status.value == "unknown"
    assert citation.reference_marker is None
    assert CitationType.OTHER.value == "other"
