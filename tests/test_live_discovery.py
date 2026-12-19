from types import SimpleNamespace

import httpx
import pytest

from scholartrace.config import load_config
from scholartrace.providers import ProviderError
from scholartrace.providers.http import HttpClient
from scholartrace.research.citations import align_authors, collect_candidate_citations, paper_key, team_relation
from scholartrace.schemas import Paper
from scholartrace.tools.builtin import default_registry


def target():
    return Paper(paper_id="openalex:W1", title="Relational Graph Attention Network for Aspect-based Sentiment Analysis",
                 doi="10.18653/v1/2020.acl-main.295", external_ids={"openalex": ["W1"]},
                 authors=[{"name": "Kai Wang"}, {"name": "Rui Wang", "author_id": "openalex:A5100431149"}])


def test_same_namespace_required_for_missing_ids():
    p = target()
    work = {"authors": [{"name": "Li Xin", "author_id": "openalex:A2"}]}
    assert team_relation(p, work, p.authors[1].author_id, None)[0] == "unknown"
    p.authors[0].s2_id, p.authors[1].s2_id = "1", "2"
    assert team_relation(p, work, p.authors[1].author_id, None)[0] == "unknown"
    work["authors"][0]["s2_id"] = "3"
    assert team_relation(p, work, p.authors[1].author_id, None)[0] == "disjoint"
    work["authors"][0]["s2_id"] = "2"
    assert team_relation(p, work, p.authors[1].author_id, None)[0] == "target_author"
    work["authors"][0]["s2_id"] = "1"
    assert team_relation(p, work, p.authors[1].author_id, None) == ("shared_author", ["s2:1"])


def test_require_complete_ordered_author_list():
    right = [{"name": "Wei-Zhou Shen", "authorId": "1"}, {"name": "Kai Wang", "authorId": "2"}]
    names = ["Weizhou Shen", "Kai Wang"]
    assert align_authors(names, right) == ["1", "2"]
    assert not align_authors(names[::-1], right)
    assert not align_authors(names, right[:1])
    assert not align_authors(["Kai Wang"] * 2, [right[1]] * 2)
    assert not align_authors(names, [right[0], {"name": "Kai Wang"}])


def test_limit_still_collects_other_graphs(monkeypatch):
    cfg = load_config("configs/pure_llm.yaml")
    cfg.run.selection.check_citing_ids = []
    p = target()

    class OA:
        def list_citing_works(self, *args, **kwargs):
            raise ProviderError("budget exhausted", status=429)

    class S2:
        def paper_authors(self, key):
            return [{"name": "Kai Wang", "authorId": "1"}, {"name": "Rui Wang", "authorId": "2"}]

        def paper_citations(self, key, **kwargs):
            assert key == "ACL:2020.acl-main.295"
            return [{"citingPaper": {"paperId": "p", "title": "Graph attention study",
                    "year": 2024, "authors": [{"name": "Xin Li", "authorId": "3"}],
                    "externalIds": {"ArXiv": "2401.01234"}}}]

    monkeypatch.setattr("scholartrace.research.citations.citation_links", lambda doi: (0, {}))
    batch = collect_candidate_citations([p], config=cfg, openalex=OA(), semantic_scholar=S2())
    assert batch.stats[p.paper_id]["openalex_status"] == "HTTP 429"
    assert batch.citations[0].team_relation == "disjoint"
    assert batch.citing_works[0]["primary_location"]["pdf_url"].endswith("2401.01234")
    assert batch.citing_works[0]["authors"][0]["author_id"] is None
    p.doi = "10.1234/example"
    p.external_ids["arxiv"] = ["1908.05147"]
    assert paper_key(p) == "ARXIV:1908.05147"


def test_no_retries_for_exhausted_daily_budget():
    seen = []

    def respond(req):
        seen.append(req)
        return httpx.Response(429, json={"message": "Insufficient budget"})

    with HttpClient(transport=httpx.MockTransport(respond), sleep=lambda _: None) as http:
        with pytest.raises(ProviderError) as info:
            http.get_json("https://example.org/works")
    assert info.value.status == 429 and len(seen) == 1


def test_document_review_only_available_to_strict_agent():
    ctx = SimpleNamespace(config=load_config("configs/pure_llm.yaml"))
    assert "review_document" in default_registry(ctx).names()
    ctx.config.agent.strict_llm = False
    assert "review_document" not in default_registry(ctx).names()


def test_explicit_recheck_needs_confirmed_edge_and_dedup_by_arxiv():
    cfg = load_config("configs/pure_llm.yaml")
    cfg.run.sources = ["openalex", "semantic_scholar", "arxiv"]
    cfg.run.selection.check_citing_ids = ["W2", "W3"]

    class OA:
        def get_work(self, wid):
            return {"id": wid, "title": "Graph models", "publication_year": 2023,
                    "referenced_works": ["https://openalex.org/W1"] if wid == "W2" else [],
                    "primary_location": {"pdf_url": "https://arxiv.org/pdf/2301.01234v2.pdf"}}

        def list_citing_works(self, *args, **kwargs):
            return []

    class S2:
        def paper_citations(self, key, **kwargs):
            return [{"citingPaper": {"paperId": "hash", "title": "Graph models", "year": 2022,
                                     "externalIds": {"ArXiv": "2301.01234"}}}]

    batch = collect_candidate_citations([target()], config=cfg, openalex=OA(), semantic_scholar=S2())
    assert [c.citing_paper_id for c in batch.citations] == ["openalex:W2"]
    assert batch.stats["openalex:W1"]["checked_ids"] == ["W2"]
    assert batch.stats["openalex:W1"]["cross"] == 1


def test_short_id_maps_only_to_known_candidates():
    from scholartrace.core.state import ResearchState
    from scholartrace.schemas import Citation
    from scholartrace.tools.builtin import FindOpenVersionTool

    cfg = load_config("configs/pure_llm.yaml")
    ctx = SimpleNamespace(config=cfg, works={"s2:hash": {}}, semantic_scholar=None)
    cfg.run.sources = ["openalex"]
    state = ResearchState(run_id="test", candidate_citations=[
        Citation(citation_id="cit-0001", cited_paper_id="p", citing_paper_id="s2:hash", source="semantic_scholar")
    ])
    tool = FindOpenVersionTool(ctx)
    assert not tool.run({"paper_ids": ["cit-1234"]}, state).ok
    result = tool.run({"paper_ids": ["cit-0001"]}, state)
    assert result.ok and result.data["gaps"][0]["target_id"] == "s2:hash"


def test_numeric_marker_supersedes_same_acronym():
    from scholartrace.tools.builtin import _quote_targets_paper

    title = "Relational Graph Attention Network for Aspect-based Sentiment Analysis"
    assert not _quote_targets_paper("We use RGAT [32].", title, "Wang", 2020, "[28]")
    assert not _quote_targets_paper("We use RGAT.", title, "Wang", 2020, "[28]")
    assert _quote_targets_paper("We use RGAT [27–29].", title, "Wang", 2020, "[28]")


def test_overlapping_marker_and_method_yield_one_excerpt():
    from scholartrace.tools.builtin import distinct_mentions

    short = SimpleNamespace(page=1, start=14, end=42, quote="We use SG-Net [24].")
    long = SimpleNamespace(page=1, start=0, end=42, quote="4.1 Attention " + short.quote)
    other = SimpleNamespace(page=2, start=0, end=42, quote=long.quote)
    assert distinct_mentions([long, short, other]) == [short, other]


def test_review_document_binds_the_pending_edge_and_calls_model(monkeypatch):
    from scholartrace.core.state import ResearchState
    from scholartrace.schemas import Citation, Document, Evidence
    from scholartrace.tools.base import ToolResult
    from scholartrace.tools.builtin import LocateCitationTool, ReviewDocumentTool

    paper = target()
    state = ResearchState(run_id="trial", representative_papers=[paper],
                          documents=[Document(document_id="doc-0001", paper_id="s2:longhash")],
                          candidate_citations=[Citation(citation_id="c", cited_paper_id=paper.paper_id,
                                                        citing_paper_id="s2:longhash", source="semantic_scholar")])
    seen = []

    def locate(self, args, state):
        assert args == {"paper_id": paper.paper_id, "document_id": "doc-0001"}
        evidence = Evidence(evidence_id="e", citation_id="c", document_id="doc-0001", page=2,
                            section="method", quote="We extended R-GAT for our task.", verification_status="verified")
        return ToolResult(tool="locate_citation", ok=True, data={"evidence": [evidence], "updates": []})

    def classify(**kwargs):
        seen.append(kwargs["user"])
        return {"citation_types": ["method_extension"], "sentiment": "neutral", "reason": "We extended R-GAT"}

    monkeypatch.setattr(LocateCitationTool, "_run", locate)
    ctx = SimpleNamespace(config=load_config("configs/pure_llm.yaml"),
                          llm=SimpleNamespace(supports_generation=True, complete_json=classify))
    tool = ReviewDocumentTool(ctx)
    result = tool.run({"document_id": "doc-0001"}, state)
    assert result.ok and len(seen) == 1
    assert result.data["updates"][0]["patch"]["adoption_verified"]
    assert not tool.run({"document_id": "doc-9999"}, state).ok
    assert not state.evidence


def test_s2_author_overlap_never_lost_to_openalex():
    p = target()
    p.authors[0].s2_id, p.authors[1].s2_id = "1", "2"
    work = {"authors": [{"name": "R. Wang", "author_id": "openalex:A8", "s2_id": "2"}]}
    assert team_relation(p, work, p.authors[1].author_id, None)[0] == "target_author"
    work["authors"][0].update(name="Wang Rui", s2_id="3")
    assert team_relation(p, work, p.authors[1].author_id, None)[0] == "unknown"


def test_rejected_finish_never_completes_state():
    from scholartrace.core.controller import Controller
    from scholartrace.core.state import ResearchState
    from scholartrace.schemas import WorkflowStage

    registry = default_registry()
    ctrl = Controller(config=load_config("configs/pure_llm.yaml"), registry=registry, llm=None)
    state = ResearchState(run_id="test", stage=WorkflowStage.CITATION_ANALYSIS)
    raw = {"action": "finish", "arguments": {"reason": "done", "expected_result": "report"}}
    decision = ctrl._validate(raw, state, 1)
    assert decision.expected_result == "report" and decision.arguments == {"reason": "done"}
    rejected = registry.execute("finish", raw["arguments"], state)
    assert not rejected.ok
    assert not ctrl._apply(state, decision, rejected)
    assert not state.finished
