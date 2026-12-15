"""离线规则策略：阶段推进、跳过失败项、定位回退链。"""

from __future__ import annotations

from scholartrace.config import Config
from scholartrace.llm.policy import HeuristicPolicy

ACTIONS = [
    {"name": name}
    for name in (
        "search_author",
        "verify_author",
        "select_papers",
        "collect_citations",
        "find_open_version",
        "match_reference",
        "locate_citation",
        "classify_citation",
        "finish",
    )
]


def _config(**target: object) -> Config:
    payload: dict[str, object] = {
        "run": {
            "mode": "baseline",
            "selection": {"representative_papers": 1, "candidates_per_paper": 2, "fulltext_checks_per_paper": 5},
        },
        "target": target or {"name": "王瑞", "english_name": "Rui Wang", "affiliations": ["上海交通大学"]},
    }
    return Config.model_validate(payload)


def _context(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "state": {"counts": {}},
        "target": {"name": "王瑞", "english_name": "Rui Wang", "affiliations": ["上海交通大学"]},
        "authors": [],
        "papers": [],
        "documents": [],
        "citations": [],
        "evidence": [],
        "claims": [],
        "last_observation": {},
        "last_decision": {},
    }
    for field_name in ("authors", "papers", "documents", "citations", "evidence"):
        if field_name in overrides:
            counts = dict(payload["state"]["counts"])  # type: ignore[index]
            key = {"papers": "representative_papers", "citations": "candidate_citations"}.get(field_name, field_name)
            counts[key] = len(overrides[field_name])  # type: ignore[arg-type]
            payload["state"] = {"counts": counts}  # type: ignore[index]
    payload.update(overrides)
    return payload


def test_uses_configured_openalex_id() -> None:
    policy = HeuristicPolicy(_config(openalex_id="openalex:A5100431149"))
    decision = policy.decide(
        _context(target={"name": "王瑞", "english_name": "Rui Wang", "openalex_id": "openalex:A5100431149"}),
        ACTIONS,
    )
    assert decision["action"] == "verify_author"
    assert decision["arguments"] == {"author_id": "openalex:A5100431149"}


def test_searches_when_id_missing() -> None:
    policy = HeuristicPolicy(_config())
    decision = policy.decide(_context(), ACTIONS)
    assert decision["action"] == "search_author"
    assert decision["arguments"] == {"query": "Rui Wang"}


def test_picks_institution_matching_candidate() -> None:
    policy = HeuristicPolicy(_config())
    context = _context(
        last_observation={
            "tool": "search_author",
            "ok": True,
            "data": {
                "candidates": [
                    {"author_id": "openalex:A1", "name": "Rui Wang", "name_score": 100, "institution_match": False},
                    {"author_id": "openalex:A2", "name": "Rui Wang", "name_score": 100, "institution_match": True},
                ]
            },
        }
    )
    decision = policy.decide(context, ACTIONS)
    assert decision["arguments"] == {"author_id": "openalex:A2"}


def test_advances_to_papers_citations_and_documents() -> None:
    policy = HeuristicPolicy(_config())
    authors = [{"author_id": "openalex:A1"}]
    decision = policy.decide(_context(authors=authors), ACTIONS)
    assert decision["action"] == "select_papers"

    policy = HeuristicPolicy(_config())
    decision = policy.decide(_context(authors=authors, papers=[{"paper_id": "openalex:W1"}]), ACTIONS)
    assert decision["action"] == "collect_citations"

    policy = HeuristicPolicy(_config())
    decision = policy.decide(
        _context(
            authors=authors,
            papers=[{"paper_id": "openalex:W1"}],
            citations=[
                {
                    "citation_id": "cit-0001",
                    "cited_paper_id": "openalex:W1",
                    "citing_paper_id": "openalex:C1",
                    "reference_marker": None,
                }
            ],
        ),
        ACTIONS,
    )
    assert decision["action"] == "find_open_version"
    assert decision["arguments"] == {"paper_id": "openalex:C1"}


def test_skips_pdf_that_failed_last_time() -> None:
    policy = HeuristicPolicy(_config())
    context = _context(
        authors=[{"author_id": "openalex:A1"}],
        papers=[{"paper_id": "openalex:W1"}],
        citations=[
            {
                "citation_id": "cit-0001",
                "cited_paper_id": "openalex:W1",
                "citing_paper_id": "openalex:C1",
                "reference_marker": None,
            },
            {
                "citation_id": "cit-0002",
                "cited_paper_id": "openalex:W1",
                "citing_paper_id": "openalex:C2",
                "reference_marker": None,
            },
        ],
        last_decision={"action": "find_open_version", "arguments": {"paper_id": "openalex:C1"}},
        last_observation={"tool": "find_open_version", "ok": False, "data": {}},
    )
    decision = policy.decide(context, ACTIONS)
    assert decision["action"] == "find_open_version"
    assert decision["arguments"] == {"paper_id": "openalex:C2"}


def test_locates_then_matches_reference_then_uses_marker() -> None:
    base = {
        "authors": [{"author_id": "openalex:A1"}],
        "papers": [{"paper_id": "openalex:W1"}],
        "documents": [{"document_id": "doc-0001", "paper_id": "openalex:C1", "parse_status": "parsed"}],
        "citations": [
            {
                "citation_id": "cit-0001",
                "cited_paper_id": "openalex:W1",
                "citing_paper_id": "openalex:C1",
                "reference_marker": None,
            }
        ],
    }
    policy = HeuristicPolicy(_config())
    decision = policy.decide(_context(**base), ACTIONS)
    assert decision["action"] == "locate_citation"

    context = _context(
        **base,
        last_decision={"action": "locate_citation", "arguments": {"document_id": "doc-0001", "paper_id": "openalex:W1"}},
        last_observation={"tool": "locate_citation", "ok": True, "data": {"evidence": [], "gaps": []}},
    )
    policy = HeuristicPolicy(_config())
    decision = policy.decide(context, ACTIONS)
    assert decision["action"] == "match_reference"

    context = _context(
        **base,
        last_decision={"action": "match_reference", "arguments": {"document_id": "doc-0001", "paper_id": "openalex:W1"}},
        last_observation={"tool": "match_reference", "ok": True, "data": {"match": {"marker": "[12]"}}},
    )
    policy = HeuristicPolicy(_config())
    decision = policy.decide(context, ACTIONS)
    assert decision["action"] == "locate_citation"
    assert decision["arguments"]["reference_marker"] == "[12]"


def test_classifies_then_finishes() -> None:
    base = {
        "authors": [{"author_id": "openalex:A1"}],
        "papers": [{"paper_id": "openalex:W1"}],
        "citations": [
            {
                "citation_id": "cit-0001",
                "cited_paper_id": "openalex:W1",
                "citing_paper_id": "openalex:C1",
                "reference_marker": None,
            }
        ],
        "documents": [{"document_id": "doc-0001", "paper_id": "openalex:C1", "parse_status": "parsed"}],
        "evidence": [{"evidence_id": "ev-0001", "citation_id": "cit-0001", "document_id": "doc-0001", "citation_types": []}],
    }
    policy = HeuristicPolicy(_config())
    decision = policy.decide(_context(**base), ACTIONS)
    assert decision["action"] == "classify_citation"
    assert decision["arguments"] == {"evidence_id": "ev-0001"}

    policy = HeuristicPolicy(_config())
    decision = policy.decide(
        _context(**{**base, "evidence": [{"evidence_id": "ev-0001", "citation_id": "cit-0001", "citation_types": ["background"], "reason": "规则分类"}]}),
        ACTIONS,
    )
    assert decision["action"] == "finish"


def test_collect_fills_every_paper_not_just_the_first() -> None:
    policy = HeuristicPolicy(_config())
    context = _context(
        authors=[{"author_id": "openalex:A1"}],
        papers=[{"paper_id": "openalex:W1"}, {"paper_id": "openalex:W2"}],
        citations=[{"citation_id": "cit-0001", "cited_paper_id": "openalex:W1"}],
        papers_without_citations=[{"paper_id": "openalex:W2", "title": "Second"}],
    )
    decision = policy.decide(context, ACTIONS)
    assert decision["action"] == "collect_citations"
    assert decision["arguments"]["paper_id"] == "openalex:W2"


def test_fulltext_batch_balances_representative_papers() -> None:
    citations = [
        {"citation_id": f"cit-{i:04d}", "cited_paper_id": "openalex:W1", "citing_paper_id": f"openalex:C{i}"}
        for i in range(6)
    ] + [
        {"citation_id": f"cit-{i + 6:04d}", "cited_paper_id": "openalex:W2", "citing_paper_id": f"openalex:D{i}"}
        for i in range(6)
    ]
    documents = [{"document_id": "doc-0001", "paper_id": "openalex:C0"}]
    policy = HeuristicPolicy(_config())
    batch = policy._pick_fulltext_batch(citations, documents, limit=3)
    cited = {next(c["cited_paper_id"] for c in citations if c["citing_paper_id"] == pid) for pid in batch}
    assert cited == {"openalex:W1", "openalex:W2"}


def test_scholar_stage_verifies_pending_notable_authors() -> None:
    policy = HeuristicPolicy(_config())
    actions = [{"name": "verify_scholar"}, {"name": "finish"}]
    context = _context(
        stage="scholar_verification",
        evidence=[
            {
                "evidence_id": "ev-0001",
                "citation_id": "cit-0001",
                "notable_author_ids": ["openalex:A1", "openalex:A2"],
            }
        ],
        verifications=[{"author_id": "openalex:A1", "status": "verified"}],
    )
    context["state"] = {"stage": "scholar_verification", "counts": {}}
    decision = policy.decide(context, actions)
    assert decision["action"] == "verify_scholar"
    assert decision["arguments"] == {"author_id": "openalex:A2"}


def test_fulltext_batch_skips_low_yield_paper() -> None:
    citations = [
        {"citation_id": "cit-0001", "cited_paper_id": "openalex:W1", "citing_paper_id": "openalex:C1"},
        {"citation_id": "cit-0002", "cited_paper_id": "openalex:W2", "citing_paper_id": "openalex:D1"},
    ]
    documents = [{"document_id": f"doc-{i}", "paper_id": f"openalex:C{i}"} for i in range(5)]
    papers = [
        {"paper_id": "openalex:W1", "document_count": 5, "evidence_count": 0},
        {"paper_id": "openalex:W2", "document_count": 0, "evidence_count": 0},
    ]
    batch = HeuristicPolicy(_config())._pick_fulltext_batch(
        citations, documents, papers=papers, limit=2
    )
    assert batch == ["openalex:D1"]


def test_low_yield_paper_triggers_reselection() -> None:
    policy = HeuristicPolicy(_config())
    actions = [{"name": "select_papers"}, {"name": "find_open_version"}, {"name": "finish"}]
    context = _context(
        authors=[{"author_id": "openalex:A1"}],
        papers=[
            {"paper_id": "openalex:W1", "title": "Paper 1", "document_count": 5, "evidence_count": 0},
            {"paper_id": "openalex:W2", "title": "Paper 2", "document_count": 1, "evidence_count": 1},
            {"paper_id": "openalex:W3", "title": "Paper 3", "document_count": 1, "evidence_count": 0},
        ],
    )
    context["state"] = {"stage": "citation_analysis", "counts": {}}
    decision = policy.decide(context, actions)
    assert decision["action"] == "select_papers"
    assert decision["arguments"]["limit"] == 1
    assert set(decision["arguments"]["exclude_paper_ids"]) == {"openalex:W1", "openalex:W2", "openalex:W3"}


def test_fulltext_budget_counts_papers_not_evidence_rows() -> None:
    policy = HeuristicPolicy(_config())
    actions = [{"name": "locate_citation"}, {"name": "finish"}]
    evidence = [
        {"evidence_id": f"ev-{i:04d}", "citation_id": "cit-0001", "reason": "已分类"}
        for i in range(3)
    ]
    context = _context(
        papers=[{"paper_id": "openalex:W1", "title": "Paper 1", "document_count": 2, "evidence_count": 3}],
        documents=[
            {"document_id": "doc-0001", "paper_id": "openalex:C1", "parse_status": "parsed"},
            {"document_id": "doc-0002", "paper_id": "openalex:C2", "parse_status": "parsed"},
        ],
        citations=[
            {"citation_id": "cit-0001", "cited_paper_id": "openalex:W1", "citing_paper_id": "openalex:C1", "reference_marker": None},
            {"citation_id": "cit-0002", "cited_paper_id": "openalex:W1", "citing_paper_id": "openalex:C2", "reference_marker": None},
        ],
        evidence=evidence,
    )
    decision = policy.decide(context, actions)
    assert decision["action"] == "locate_citation"
    assert decision["arguments"]["document_id"] == "doc-0002"

def test_fulltext_batch_skips_papers_with_gaps_or_documents() -> None:
    """已经下载或已标记缺口的引用论文不能再被反复选进下载批次。"""

    policy = HeuristicPolicy(Config.model_validate({"run": {}, "target": {"name": "x"}}))
    citations = [
        {"citation_id": "c1", "cited_paper_id": "W1", "citing_paper_id": "C1", "source": "openalex"},
        {"citation_id": "c2", "cited_paper_id": "W1", "citing_paper_id": "C2", "source": "openalex"},
        {"citation_id": "c3", "cited_paper_id": "W1", "citing_paper_id": "C3", "source": "openalex"},
    ]
    documents = [{"document_id": "d1", "paper_id": "C1"}]
    # C2 已标记全文不可得，C1 已有全文：只剩 C3。
    batch = policy._pick_fulltext_batch(citations, documents, papers=[], limit=3, exclude={"C2"})  # noqa: SLF001
    assert batch == ["C3"]
    # 一批里 skipped/gaps 的论文也要进入跳过集合，避免下一批重复选择。
    policy._update_skip(  # noqa: SLF001
        "find_open_version",
        {"paper_ids": ["C4", "C5"]},
        {"documents": [{"document_id": "d2"}], "skipped": ["C4"], "gaps": [{"target_id": "C5"}]},
    )
    assert {"C4", "C5"} <= policy._skip_papers  # noqa: SLF001

