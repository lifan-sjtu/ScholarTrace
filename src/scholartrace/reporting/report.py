"""中文 HTML 报告渲染。

原则（TASK.md §9）：
- 报告只依据 verification_status == verified 的证据；
- 结论必须带证据编号，证据必须带短引与原文位置；
- 未核验/未知项在“缺口”一节如实列出，不进入结论。
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..config import SelectionRules
from ..core.state import ResearchState
from ..research.coverage import analyze_coverage
from ..research.synthesis import build_claims as _build_claims  # noqa: F401
from ..research.synthesis import team_audit
from ..schemas import Claim, CoverageSummary, VerificationStatus

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"


def render_report(
    state: ResearchState,
    *,
    generated_at: str | None = None,
    scope: dict | None = None,
    documents_by_id: dict | None = None,
    citations_by_id: dict | None = None,
    citing_titles: dict[str, str] | None = None,
) -> str:
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATE_DIR)),
        autoescape=select_autoescape(["html", "xml", "j2"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    template = env.get_template("report.html.j2")

    verified = [item for item in state.evidence if item.verification_status.value == "verified"]
    citation_types = Counter(ctype.value for item in verified for ctype in item.citation_types)
    sentiments = Counter(item.sentiment.value for item in verified)

    return template.render(
        state=state,
        verified=verified,
        team_rows=team_audit(state).values(),
        citation_types=citation_types.most_common(),
        sentiments=sentiments.most_common(),
        generated_at=generated_at or datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S%z"),
        scope=scope or {},
        documents_by_id=documents_by_id or {},
        citations_by_id=citations_by_id or {},
        citing_titles=citing_titles or {},
    )


def stop_reason_summary(state: ResearchState, model_reason: str | None = None) -> str:
    """用真实覆盖率生成停止理由，避免模型把“1 篇代表作”说成“调查充分”。"""

    cited = {
        cite.cited_paper_id
        for cite in state.candidate_citations
        if any(item.citation_id == cite.citation_id and item.verification_status is VerificationStatus.VERIFIED
               for item in state.evidence)
    }
    verified = sum(
        1 for item in state.evidence if item.verification_status is VerificationStatus.VERIFIED
    )
    parts = [
        f"papers_with_evidence={len(cited)}/{len(state.representative_papers)}",
        f"evidence={len(state.evidence)}",
        f"verified={verified}",
        f"documents={len(state.documents)}",
        f"verifications={len(state.verifications)}",
    ]
    if model_reason and model_reason != "report_generated":
        parts.append(f"model_reason={model_reason}")
    return "; ".join(parts)


def build_coverage(state: ResearchState, selection: SelectionRules | None = None) -> CoverageSummary:
    """覆盖率指标：全部是真实计数，分母为 0 时留空。"""

    coverage = analyze_coverage(state, selection or SelectionRules())
    candidates = len(state.candidate_citations)
    papers = {cite.citing_paper_id for cite in state.candidate_citations}
    documents = len({doc.paper_id for doc in state.documents})
    evidence = len(state.evidence)
    verified = sum(1 for item in state.evidence if item.verification_status is VerificationStatus.VERIFIED)
    positive = sum(1 for item in state.evidence if item.included)
    claims = len(state.claims)
    supported = sum(1 for claim in state.claims if claim.evidence_ids)
    cited_ids = {
        cite.cited_paper_id
        for cite in state.candidate_citations
        if any(item.citation_id == cite.citation_id and item.verification_status is VerificationStatus.VERIFIED
               for item in state.evidence)
    }
    return CoverageSummary(
        metrics={
            "candidate_citations": float(candidates),
            "documents_downloaded": float(documents),
            "evidence_total": float(evidence),
            "evidence_verified": float(verified),
            "positive_evidence": float(positive),
            "claims_total": float(claims),
            "claims_supported": float(supported),
            "papers_with_evidence": float(len(cited_ids)),
            "unique_citing_papers": float(len(papers)),
            "fulltext_coverage": round(documents / len(papers), 4) if papers else None,
            "evidence_per_document": round(verified / documents, 4) if documents else None,
            "positive_share": round(positive / evidence, 4) if evidence else None,
            "claim_evidence_ratio": round(supported / claims, 4) if claims else None,
            "paper_coverage": round(len(cited_ids) / len(state.representative_papers), 4)
            if state.representative_papers
            else None,
            "valid_documents": float(coverage["totals"]["valid_documents"]),
            "coverage_deficit": float(coverage["totals"]["deficit"]),
            "coverage_remaining_candidates": float(coverage["totals"]["remaining_candidates"]),
            "coverage_target_documents": float(coverage["totals"]["target_documents"]),
            "coverage_achievable_documents": float(coverage["totals"]["achievable_documents"]),
        },
        notes=(
            "计数来自本次运行产物；分母为 0 的指标留空，不以 0 代替未知（TASK.md §12）。"
            "claims_supported 指至少挂了一条证据编号的结论数。"
            f"coverage_status={coverage['status']}；"
            "valid_documents 只统计解析成功的文档；"
            "documents_downloaded 含解析失败文档；positive_evidence 实际为被纳入正向结论的证据数。"
        ),
    )


def build_claims(state: ResearchState, citing_titles: dict[str, str] | None = None) -> list[Claim]:
    """兼容入口：Claim 合成逻辑在 research/synthesis.py（报告只读已核验证据）。"""

    return _build_claims(state, citing_titles)
