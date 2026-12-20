"""受控的代表作重规划。

修订必须以“覆盖不可达/候选供给不足”为提高依据，而不是根据证据倾向换篇。
被移除的代表作及其引用、文档、证据和结论都只归档、不删除，便于报告区分
活跃结果与历史结果；替换对象必须是同一目标作者的作品，且已经过身份/代表
性与全文可行性核验。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from ..schemas import Citation, Paper
from .coverage import normalize_id


def _citation_seq(citations: list[Citation]) -> int:
    values = []
    for item in citations:
        if item.citation_id.startswith("cit-"):
            tail = item.citation_id.split("-", 1)[1]
            if tail.isdigit():
                values.append(int(tail))
    return max(values, default=0)


def apply_revision(state: Any, revision: dict[str, Any], config: Any) -> dict[str, Any]:
    """对状态执行一次受控替换，并返回可供观测/审计的摘要。"""

    settings = config.run.selection.replanning
    history = getattr(state, "revision_history", [])
    if len(history) >= settings.max_revisions:
        raise ValueError(f"已达到最大代表作修订次数 {settings.max_revisions}")
    remove_id = normalize_id(revision.get("remove_paper_id"))
    replacement_payload = revision.get("replacement")
    if not remove_id or not replacement_payload:
        raise ValueError("替换缺少 remove_paper_id 或 replacement")
    replacement = Paper.model_validate(replacement_payload)
    replacement_id = normalize_id(replacement.paper_id)
    if not replacement_id or replacement_id == remove_id:
        raise ValueError("替换对象不能是原代表作")
    current = list(getattr(state, "representative_papers", []))
    removed_paper = next((item for item in current if normalize_id(item.paper_id) == remove_id), None)
    if removed_paper is None:
        raise ValueError(f"待移除代表作不在当前活跃代表集中：{remove_id}")
    if any(normalize_id(item.paper_id) == replacement_id for item in current):
        raise ValueError(f"替换对象已是活跃代表作：{replacement_id}")
    if any(
        normalize_id(getattr(item, "paper_id", "")) == replacement_id
        for item in getattr(state, "archived_papers", [])
    ):
        raise ValueError(f"替换对象已被归档，不能再次选入：{replacement_id}")
    if replacement_id in {normalize_id(item) for item in getattr(state, "rejected_replacements", [])}:
        raise ValueError(f"替换对象此前已被拒绝，不能反复试探：{replacement_id}")

    removed_citations = [
        cite
        for cite in list(getattr(state, "candidate_citations", []))
        if normalize_id(cite.cited_paper_id) == remove_id
    ]
    removed_citation_ids = {cite.citation_id for cite in removed_citations}
    removed_citing_ids = {normalize_id(cite.citing_paper_id) for cite in removed_citations}
    state.archived_papers.append(removed_paper)
    state.representative_papers = [
        item for item in current if normalize_id(item.paper_id) != remove_id
    ]
    state.representative_papers.append(replacement)
    state.archived_citations.extend(removed_citations)
    state.candidate_citations = [
        cite
        for cite in state.candidate_citations
        if normalize_id(cite.cited_paper_id) != remove_id
    ]

    # 为替换代表作加入已经核验过候选池的引用，重新编号且跳过已有 (cited, citing) 对。
    seen_pairs = {
        (normalize_id(cite.cited_paper_id), normalize_id(cite.citing_paper_id))
        for cite in state.candidate_citations
    }
    seq = _citation_seq(list(state.candidate_citations) + list(getattr(state, "archived_citations", [])))
    added: list[Citation] = []
    for payload in revision.get("citations") or []:
        item = Citation.model_validate(payload)
        pair = (normalize_id(item.cited_paper_id), normalize_id(item.citing_paper_id))
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        seq += 1
        added.append(item.model_copy(update={"citation_id": f"cit-{seq:04d}"}))
    state.candidate_citations.extend(added)

    active_citing = {normalize_id(cite.citing_paper_id) for cite in state.candidate_citations}
    archived_documents = []
    kept_documents = []
    for document in getattr(state, "documents", []):
        paper_key = normalize_id(document.paper_id)
        if paper_key in removed_citing_ids and paper_key not in active_citing:
            archived_documents.append(document)
        else:
            kept_documents.append(document)
    archived_document_ids = {document.document_id for document in archived_documents}
    state.archived_documents.extend(archived_documents)
    state.documents = kept_documents

    archived_evidence = []
    kept_evidence = []
    for item in getattr(state, "evidence", []):
        if item.citation_id in removed_citation_ids or item.document_id in archived_document_ids:
            archived_evidence.append(item)
        else:
            kept_evidence.append(item)
    removed_evidence_ids = {item.evidence_id for item in archived_evidence}
    state.archived_evidence.extend(archived_evidence)
    state.evidence = kept_evidence
    if hasattr(state, "claims"):
        state.claims = [
            claim
            for claim in state.claims
            if claim.source != "auto" or not (set(claim.evidence_ids) & removed_evidence_ids)
        ]
    if hasattr(state, "gaps"):
        state.gaps = [
            gap
            for gap in state.gaps
            if not (
                gap.type.value == "fulltext_unavailable"
                and normalize_id(gap.target_id) == remove_id
            )
        ]
    if settings.preserve_rejected_papers:
        state.rejected_replacements.append(remove_id)

    summary = {
        "at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "removed_paper_id": removed_paper.paper_id,
        "replacement_paper_id": replacement.paper_id,
        "reason": str(revision.get("reason") or ""),
        "observation_ids": list(revision.get("observation_ids") or []),
        "removed_citations": len(removed_citations),
        "removed_documents": [document.document_id for document in archived_documents],
        "removed_evidence": [item.evidence_id for item in archived_evidence],
        "added_citations": len(added),
    }
    state.revision_history.append(summary)
    return summary
