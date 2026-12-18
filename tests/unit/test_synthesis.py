"""Claim 合成：只挂已核验证据、无证据不下结论、编号可回查。"""

from __future__ import annotations

from scholartrace.core.state import ResearchState
from scholartrace.research.synthesis import build_claims, claim_problems, ensure_claims
from scholartrace.schemas import Claim, VerificationStatus


def _evidence(**overrides: object):
    from scholartrace.schemas import Evidence

    payload = {
        "evidence_id": "ev-0001",
        "citation_id": "cit-0001",
        "document_id": "doc-0001",
        "quote": "Following this line, we adopt their method (Wang et al., 2020).",
        "page": 3,
        "citation_types": ["method_adoption"],
        "sentiment": "positive",
        "included": True,
        "verification_status": "verified",
    }
    payload.update(overrides)
    return Evidence.model_validate(payload)


def _state(**overrides: object) -> ResearchState:
    payload = {
        "run_id": "test-run",
        "representative_papers": [
            {
                "paper_id": "openalex:W1",
                "title": "RGAT for Aspect-based Sentiment Analysis",
                "year": 2020,
                "authors": [],
            }
        ],
        "candidate_citations": [
            {
                "citation_id": "cit-0001",
                "cited_paper_id": "openalex:W1",
                "citing_paper_id": "openalex:W2",
                "source": "openalex",
            }
        ],
        "documents": [
            {
                "document_id": "doc-0001",
                "paper_id": "openalex:W2",
                "version": "oa_pdf",
                "sha256": "a" * 64,
            }
        ],
        "evidence": [_evidence()],
    }
    payload.update(overrides)
    return ResearchState.model_validate(payload)


def test_claims_only_cite_verified_evidence() -> None:
    state = _state(
        evidence=[
            _evidence(),
            _evidence(evidence_id="ev-0002", verification_status="insufficient", included=False),
        ]
    )
    claims = build_claims(state, {"openalex:W2": "A Citing Paper"})
    assert claims[0].claim_id == "claim-0001"
    assert "ev-0001" in claims[0].evidence_ids
    assert "ev-0002" not in claims[0].evidence_ids
    # 每条 claim 引用的证据都必须真实存在
    assert claim_problems(claims, state.evidence) == []


def test_paper_without_evidence_gets_no_conclusion_but_says_unknown() -> None:
    state = _state(evidence=[])
    claims = build_claims(state)
    paper_claim = next(item for item in claims if "RGAT" in item.text)
    assert paper_claim.evidence_ids == []
    assert paper_claim.verification_status is VerificationStatus.NOT_CHECKED
    assert "未发现不等于不存在" in paper_claim.text


def test_included_evidence_produces_traceable_sentence() -> None:
    state = _state()
    claims = build_claims(state, {"openalex:W2": "A Citing Paper"})
    detail = next(item for item in claims if "『" in item.text)
    assert "A Citing Paper" in detail.text
    assert "第 3 页" in detail.text
    assert detail.evidence_ids == ["ev-0001"]
    assert detail.verification_status is VerificationStatus.VERIFIED


def test_claim_problems_detects_missing_evidence() -> None:
    claim = Claim(claim_id="claim-9999", text="x", evidence_ids=["ev-9999"], verification_status="verified")
    problems = claim_problems([claim], [_evidence()])
    assert problems and "ev-9999" in problems[0]


def test_ensure_claims_keeps_model_claims() -> None:
    existing = Claim(
        claim_id="claim-0001",
        text="模型给出的结论",
        evidence_ids=["ev-0001"],
        source="model",
    )
    state = _state(claims=[existing])
    ensure_claims(state)
    assert any(item.text == "模型给出的结论" for item in state.claims)
    assert all(item.claim_id != "claim-0001" or item.text != "模型给出的结论" for item in state.claims[:1])


def test_ensure_claims_fills_when_empty() -> None:
    state = _state()
    ensure_claims(state, {"openalex:W2": "A Citing Paper"})
    assert state.claims and state.claims[0].claim_id == "claim-0001"


def test_claim_problems_rejects_unverified_and_unsupported() -> None:
    from scholartrace.research.synthesis import claim_problems
    from scholartrace.schemas import Claim, Evidence, VerificationStatus

    evidence = [
        Evidence(
            evidence_id="ev-0001",
            citation_id="cit-0001",
            quote="background",
            page=1,
            verification_status=VerificationStatus.VERIFIED,
            included=False,
        ),
        Evidence(
            evidence_id="ev-0002",
            citation_id="cit-0002",
            quote="insufficient",
            verification_status=VerificationStatus.INSUFFICIENT,
        ),
    ]
    problems = claim_problems(
        [
            Claim(claim_id="claim-0001", text="未核验", evidence_ids=["ev-0002"]),
            Claim(claim_id="claim-0002", text="没有纳入证据", evidence_ids=["ev-0001"]),
            Claim(
                claim_id="claim-0003",
                text="没有证据却 verified",
                verification_status=VerificationStatus.VERIFIED,
            ),
        ],
        evidence,
    )
    assert any("未核验" in item for item in problems)
    assert any("未纳入" in item for item in problems)
    assert any("没有证据编号" in item for item in problems)


def test_coverage_without_adoption_is_valid_but_cannot_support_impact():
    state = _state(evidence=[_evidence(included=False)])
    claims = build_claims(state)
    assert not claim_problems(claims, state.evidence)
    impact = Claim(claim_id="claim-x", text="adoption", evidence_ids=["ev-0001"])
    assert claim_problems([impact], state.evidence)
    state.evidence[0].included = True
    assert "明确正面评价 0 条" in build_claims(state)[1].text
