"""Program-level fulltext/evidence coverage accounting.

This module is the single source of truth for "how much coverage do we still
need, and can it still be reached?".  Controller decisions, strict finish
checks, report metrics and offline audits must all use the same calculations.

The rules are intentionally conservative:

* only ``parsed`` documents count as fulltext coverage;
* a document is counted once per (representative paper, citing paper) pair;
* the global minimum counts unique citing papers, so one citing paper shared
  by several representative papers is not counted several times;
* citations already exhausted (FULLTEXT_UNAVAILABLE + EXHAUSTED) are known
  unreachable and must not keep a run in an infinite loop, but they also do
  not count as coverage;
* the configured minimum remains the acceptance target even when supply is
  short; infeasibility is reported as a deficit/``unreachable`` instead of
  silently lowering the bar.
"""

from __future__ import annotations

from typing import Any

from ..schemas import GapStatus, GapType, ParseStatus, VerificationStatus

FULLTEXT_EXHAUSTED = (GapType.FULLTEXT_UNAVAILABLE, GapStatus.EXHAUSTED)


def normalize_id(value: str | None) -> str:
    """Normalize provider identifiers for comparisons, never for display."""

    text = str(value or "").strip()
    if not text:
        return ""
    text = text.replace("https://openalex.org/", "").replace("http://openalex.org/", "")
    if text.startswith("openalex:"):
        return "openalex:" + text.split(":", 1)[1]
    if text.startswith("s2:"):
        return "s2:" + text.split(":", 1)[1]
    if text.startswith("W") and text[1:].isdigit():
        return "openalex:" + text
    return text.casefold()


def _selection(config_or_selection: Any) -> Any:
    if hasattr(config_or_selection, "run"):
        return config_or_selection.run.selection
    return config_or_selection


def _is_parsed(document: Any) -> bool:
    status = getattr(document, "parse_status", None)
    return status == ParseStatus.PARSED or status == ParseStatus.PARSED.value or status == "parsed"


def _exhausted_targets(gaps: list[Any]) -> set[str]:
    return {
        normalize_id(gap.target_id)
        for gap in gaps
        if gap.type == FULLTEXT_EXHAUSTED[0]
        and gap.status == FULLTEXT_EXHAUSTED[1]
        and gap.target_id
    }


def _canonical_citers(citations: list[Any]) -> dict[str, str]:
    """Union citing ids whose normalized title is identical (cross-provider dupes)."""

    parent: dict[str, str] = {}

    def find(item: str) -> str:
        parent.setdefault(item, item)
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    by_title: dict[str, str] = {}
    for cite in citations:
        cid = normalize_id(cite.citing_paper_id)
        if not cid:
            continue
        find(cid)
        title = " ".join(str(getattr(cite, "citing_title", "") or "").casefold().split())
        if len(title) >= 12:
            if title in by_title:
                union(by_title[title], cid)
            else:
                by_title[title] = cid
    return {cid: find(cid) for cid in parent}


def analyze_coverage(state: Any, config_or_selection: Any) -> dict[str, Any]:
    """Return per-paper and global coverage, deficits and remaining supply."""

    selection = _selection(config_or_selection)
    canonical = _canonical_citers(list(getattr(state, "candidate_citations", [])))
    exhausted = _exhausted_targets(list(getattr(state, "gaps", [])))

    parsed_docs = [doc for doc in getattr(state, "documents", []) if _is_parsed(doc)]
    valid_doc_ids = {canonical.get(normalize_id(doc.paper_id), normalize_id(doc.paper_id)) for doc in parsed_docs}
    all_doc_ids = {canonical.get(normalize_id(doc.paper_id), normalize_id(doc.paper_id))
                   for doc in getattr(state, "documents", [])}

    linked_by_paper: dict[str, set[str]] = {}
    title_by_id: dict[str, str] = {}
    for cite in getattr(state, "candidate_citations", []):
        citing = canonical.get(normalize_id(cite.citing_paper_id), normalize_id(cite.citing_paper_id))
        cited = normalize_id(cite.cited_paper_id)
        if not citing or not cited:
            continue
        linked_by_paper.setdefault(cited, set()).add(citing)
        if getattr(cite, "citing_title", ""):
            title_by_id[citing] = cite.citing_title

    # A title alias can collapse duplicate counts, but cannot create an unseen
    # target/document pair. Only the exact citing ID went through pending_pairs.
    parsed_ids = {normalize_id(doc.paper_id) for doc in parsed_docs}
    direct = {}
    for cite in getattr(state, "candidate_citations", []):
        cid = normalize_id(cite.citing_paper_id)
        if cid in parsed_ids:
            direct.setdefault(normalize_id(cite.cited_paper_id), set()).add(canonical.get(cid, cid))

    per_paper: dict[str, dict[str, Any]] = {}
    deficits: dict[str, int] = {}
    for paper in getattr(state, "representative_papers", []):
        pid = normalize_id(paper.paper_id)
        linked = linked_by_paper.get(pid, set())
        covered = linked & direct.get(pid, set())
        attemptable = linked - exhausted
        achievable = len(attemptable)
        # 覆盖门槛是严格验收要求，不因候选供给不足或下载失败而自动降低；
        # 达不到时报告剩余候选并判为不可达，而不是用较低的目标冒充达标。
        target = selection.min_documents_per_paper
        deficit = max(0, target - len(covered))
        remaining = attemptable - all_doc_ids
        if deficit:
            deficits[paper.paper_id] = deficit
        verified = [
            ev for ev in getattr(state, "evidence", [])
            if ev.verification_status == VerificationStatus.VERIFIED
            and ev.document_id
            and any(
                canonical.get(normalize_id(cite.citing_paper_id), normalize_id(cite.citing_paper_id)) in covered
                and normalize_id(cite.cited_paper_id) == pid
                for cite in getattr(state, "candidate_citations", [])
                if cite.citation_id == ev.citation_id
            )
        ]
        per_paper[paper.paper_id] = {
            "paper_id": paper.paper_id,
            "title": getattr(paper, "title", ""),
            "linked_citing": len(linked),
            "valid_documents": len(covered),
            "covered_citing_papers": len(covered),
            "target": target,
            "achievable": achievable,
            "deficit": deficit,
            "remaining_candidates": len(remaining),
            "exhausted": len(linked & exhausted),
            "verified_evidence": len(verified),
            "status": "met" if deficit == 0 else ("reachable" if remaining else "unreachable"),
        }

    global_attemptable: set[str] = set()
    for linked in linked_by_paper.values():
        global_attemptable |= linked
    # Exhausted citations are known unreachable and must not contribute to
    # either the achievable target or the covered count.
    global_available = global_attemptable - exhausted
    global_valid = global_available & valid_doc_ids
    global_all_docs = global_available & all_doc_ids
    global_target = selection.min_documents
    global_deficit = max(0, global_target - len(global_valid))
    global_remaining = global_available - global_all_docs
    if global_deficit:
        deficits["total"] = global_deficit

    evidence = list(getattr(state, "evidence", []))
    verified_evidence = [ev for ev in evidence if ev.verification_status == VerificationStatus.VERIFIED]
    positioned = [ev for ev in evidence if ev.verification_status == VerificationStatus.VERIFIED and ev.document_id]
    positive = [ev for ev in evidence if ev.included]
    if global_deficit or deficits:
        status = "reachable" if (global_remaining or any(p["remaining_candidates"] for p in per_paper.values())) else "unreachable"
    else:
        status = "met"

    totals = {
        "representative_papers": len(per_paper),
        "candidate_citations": len(getattr(state, "candidate_citations", [])),
        "unique_citing_papers": len(global_attemptable | global_valid | global_all_docs),
        "documents_downloaded": len(all_doc_ids),
        "valid_documents": len(valid_doc_ids),
        "target_documents": selection.min_documents,
        "achievable_documents": len(global_available),
        "deficit": global_deficit,
        "remaining_candidates": len(global_remaining),
        "evidence_total": len(evidence),
        "evidence_verified": len(verified_evidence),
        "evidence_positioned": len(positioned),
        "evidence_included": len(positive),
        "papers_with_valid_documents": sum(1 for p in per_paper.values() if p["valid_documents"]),
        "papers_with_verified_evidence": sum(1 for p in per_paper.values() if p["verified_evidence"]),
    }
    return {
        "status": status,
        "deficits": deficits,
        "per_paper": per_paper,
        "totals": totals,
        "constraints": {
            "min_documents": selection.min_documents,
            "min_documents_per_paper": selection.min_documents_per_paper,
        },
    }


def coverage_deficits(state: Any, config_or_selection: Any) -> dict[str, int]:
    return analyze_coverage(state, config_or_selection)["deficits"]


def coverage_met(state: Any, config_or_selection: Any) -> bool:
    return not coverage_deficits(state, config_or_selection)
