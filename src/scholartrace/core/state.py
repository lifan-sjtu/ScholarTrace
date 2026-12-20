"""运行状态 S：阶段、论文/证据集合、未解决缺口、历史与预算。

设计取舍：状态用 Pydantic 模型整份落盘（checkpoint.json），保证程序重启
后能恢复；模型只读取 summary()，不接触完整对象，避免上下文被无关细节撑爆。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..schemas import (
    Author,
    Citation,
    Claim,
    Decision,
    Document,
    Evidence,
    EvidenceGap,
    GapStatus,
    GapType,
    Paper,
    ScholarVerification,
    WorkflowStage,
)


class ResearchState(BaseModel):
    model_config = ConfigDict(extra="ignore")

    run_id: str
    stage: WorkflowStage = WorkflowStage.INPUT
    authors: list[Author] = Field(default_factory=list)
    representative_papers: list[Paper] = Field(default_factory=list)
    candidate_citations: list[Citation] = Field(default_factory=list)
    documents: list[Document] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    verifications: list[ScholarVerification] = Field(default_factory=list)
    gaps: list[EvidenceGap] = Field(default_factory=list)
    claims: list[Claim] = Field(default_factory=list)
    decisions: list[Decision] = Field(default_factory=list)
    finished: bool = False
    stop_reason: str | None = None
    # 续跑时保留上一次停止原因，避免“静默重置”。
    previous_stop_reason: str | None = None
    # 选篇修订：归档被移除的代表作及其引用/证据，永不清空历史。
    archived_papers: list[Paper] = Field(default_factory=list)
    archived_citations: list[Citation] = Field(default_factory=list)
    archived_documents: list[Document] = Field(default_factory=list)
    archived_evidence: list[Evidence] = Field(default_factory=list)
    rejected_replacements: list[str] = Field(default_factory=list)
    revision_history: list[dict[str, Any]] = Field(default_factory=list)

    def open_gaps(self) -> list[EvidenceGap]:
        return [gap for gap in self.gaps if gap.status == GapStatus.OPEN]

    def fingerprint(self) -> tuple[Any, ...]:
        """判断“本轮是否有进展”：任一集合变长或阶段变化即视为进展。"""

        return (
            self.stage,
            len(self.authors),
            len(self.representative_papers),
            len(self.candidate_citations),
            len(self.documents),
            len(self.evidence),
            len(self.verifications),
            len(self.gaps),
            len(self.claims),
        )

    def pending_pairs(self) -> list[dict[str, Any]]:
        """工作队列：文档 × 该文档实际引用到的代表作，且尚未定位到证据的组合。"""

        cited_by_doc: dict[str, set[str]] = {}
        for cite in self.candidate_citations:
            if cite.citing_paper_id:
                cited_by_doc.setdefault(cite.citing_paper_id, set()).add(cite.cited_paper_id)
        located: set[tuple[str, str]] = set()
        by_id = {cite.citation_id: cite for cite in self.candidate_citations}
        for evidence in self.evidence:
            cite = by_id.get(evidence.citation_id)
            if cite is not None:
                located.add((evidence.document_id, cite.cited_paper_id))
        titles = {paper.paper_id: paper.title for paper in self.representative_papers}
        # 已确认“无法定位”的组合不再进入待处理队列，避免模型反复重试同一文档。
        exhausted = {
            gap.target_id
            for gap in self.gaps
            if gap.status == GapStatus.EXHAUSTED
            and gap.type in {GapType.SEMANTIC_UNCLEAR, GapType.REFERENCE_AMBIGUOUS}
        }
        pairs: list[dict[str, Any]] = []
        for doc in self.documents:
            for cited in sorted(cited_by_doc.get(doc.paper_id, set())):
                if (doc.document_id, cited) in located:
                    continue
                if f"{doc.document_id}|{cited}" in exhausted:
                    continue
                pairs.append(
                    {
                        "document_id": doc.document_id,
                        "paper_id": doc.paper_id,
                        "cited_paper_id": cited,
                        "cited_title": (titles.get(cited) or "")[:60],
                    }
                )
        return pairs

    def summary(self) -> dict[str, Any]:
        """交给模型的精简状态（不含全文与完整证据列表）。"""

        return {
            "run_id": self.run_id,
            "stage": self.stage.value,
            "counts": {
                "authors": len(self.authors),
                "representative_papers": len(self.representative_papers),
                "candidate_citations": len(self.candidate_citations),
                "documents": len(self.documents),
                "evidence": len(self.evidence),
                "verifications": len(self.verifications),
                "gaps": len(self.gaps),
                "claims": len(self.claims),
            },
            "open_gaps": [gap.model_dump(mode="json") for gap in self.open_gaps()[:10]],
            "finished": self.finished,
            "stop_reason": self.stop_reason,
        }
