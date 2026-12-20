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


def test_strict_window_advances_after_low_yield_batches():
    from scholartrace.core.controller import Controller
    from scholartrace.core.state import ResearchState
    from scholartrace.schemas import Citation, Document, EvidenceGap, WorkflowStage

    cfg = load_config("configs/pure_llm.yaml")
    ctrl = Controller(config=cfg, registry=default_registry(), llm=None)
    paper = target()
    state = ResearchState(run_id="trial", representative_papers=[paper], stage=WorkflowStage.CITATION_ANALYSIS,
                          candidate_citations=[
                              Citation(citation_id=f"c{i}", cited_paper_id=paper.paper_id,
                                       citing_paper_id=f"s2:{i}", source="semantic_scholar")
                              for i in range(31)
                          ])
    for i in range(15):
        state.documents.append(Document(document_id=f"d{i}", paper_id=f"s2:{i}", parse_status="parsed"))
        state.gaps.append(EvidenceGap(gap_id=f"g{i}", type="semantic_unclear", status="exhausted",
                                      target_id=f"d{i}|{paper.paper_id}", priority=1))
        if i in (4, 14):
            assert not state.pending_pairs()
            assert ctrl._finish_blocked(state)
            actions = [{"name": "finish"}, {"name": "find_open_version"}]
            assert ctrl._available_actions(state, actions) == actions[1:]
    state.gaps.append(EvidenceGap(gap_id="offline", type="fulltext_unavailable", status="exhausted",
                                  target_id="s2:15", priority=1))
    assert [c.citation_id for c in ctrl._relevant_citations(state, only_new=True)] == [
        f"c{i}" for i in range(16, 31)
    ]


def test_pure_llm_defaults_and_autonomy_audit(tmp_path, monkeypatch):
    from pathlib import Path

    from scholartrace.pipeline import build_context
    from scholartrace.storage.artifacts import RunStore

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from audit_llm import autonomy_checks

    cfg = load_config("configs/pure_llm.yaml")
    assert cfg.agent.strict_llm and cfg.agent.planning_mode == cfg.classification.mode == "llm"
    store = RunStore(tmp_path, "fresh")
    ctx = build_context(cfg, store)
    try:
        assert ctx.pdf_dir == store.run_dir / "pdfs"
    finally:
        ctx.close()
    doc = SimpleNamespace(document_id="d1", sha256="abc", paper_id="s2:1", local_path=ctx.pdf_dir / "one.pdf")
    plan = {"request": {"context": {"state": {"counts": {"documents": 0}}}},
            "response": {"action": "find_open_version", "arguments": {"paper_ids": ["c1"]}}}
    tool = {"tool": "find_open_version", "ok": True, "arguments": {"paper_ids": ["c1"]},
            "data": {"documents": [vars(doc).copy()]}}
    manifest = {"resumed_from": None}
    stats = {"target": {"checked_ids": []}}

    def check():
        return autonomy_checks(store.run_dir, cfg, manifest, stats, [plan],
                               {"c1": SimpleNamespace(citing_paper_id="s2:1")}, [doc], [tool])

    assert all(check().values())
    tool["ok"] = False
    assert not check()["model_selected_documents"]
    tool["ok"] = True
    stats["target"]["checked_ids"].append("W3")
    assert not check()["no_manual_selection"]
    stats["target"]["checked_ids"].clear()
    cfg.run.selection.check_citing_ids = ["W2"]
    cfg.agent.candidate_snapshot = "earlier"
    doc.local_path = tmp_path / "other.pdf"
    doc.paper_id = "s2:2"
    manifest["resumed_from"] = "earlier"
    assert not any(check().values())
    manifest["resumed_from"] = None
    plan["request"]["context"]["state"]["counts"]["documents"] = 1
    assert not check()["fresh_start"]


def test_late_numeric_method_after_acm_front_matter():
    from scholartrace.research.fulltext import PageText
    from scholartrace.tools.builtin import _marker_mentions, _reference_cutoff

    pages = [
        PageText(1, "Abstract. " * 10 + "ACM Reference Format. Earlier work [30]. Another list [28–30]."),
        PageText(2, "Table " * 160 + "We extend the model [30] to support tagging."),
        PageText(3, "Running header REFERENCES [30] K. Wang. 2020. Title."),
    ]
    assert _reference_cutoff(pages[:1]) is None
    assert _reference_cutoff(pages) == (3, len("Running header "))
    hits = _marker_mentions(pages, "[30]")
    assert any(m.page == 2 and "We extend the model [30]" in m.quote for m in hits)


def test_adoption_groups_merge_transitive_byline_overlap(monkeypatch):
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from audit_llm import byline_groups

    works = {
        "a": {"authors": [{"name": "Wei-Zhou Shen", "s2_id": "1"}]},
        "b": {"authors": [{"name": "Another Researcher", "author_id": "2"}]},
        "c": {"authors": [{"name": "Weizhou Shen"}, {"author_id": "2"}]},
        "d": {"authors": [{"name": "Mary Smith", "s2_id": "2"}]},
    }
    assert byline_groups(works, works) == [["a", "b", "c"], ["d"]]


def test_missing_heading_requires_attributed_implementation_step():
    from scholartrace.research.guards import apply_guards
    from scholartrace.schemas import CitationType, Sentiment

    def accepted(text, section=None, verified=True, label="method_adoption"):
        return apply_guards(text, [CitationType(label)], Sentiment.NEUTRAL, "", section=section,
                            target_title=target().title, verified=verified).included

    layer = "In each encoder layer, node features are computed via RGAT (Wang et al. 2020b)."
    step = "After building the graph, a relational graph attention network (R-GAT) [38] is applid to encode nodes."
    assert accepted(layer) and accepted(step)
    assert not accepted(layer, section="related_work")
    assert not accepted(layer, verified=False)
    assert not accepted(step, label="background")
    assert not accepted(step.replace(" [38]", ""))
    assert not accepted("Previous work shows: " + layer)
    assert not accepted(layer.replace("are computed", "are not computed"))
    assert not accepted("The additional parameters of the RGAT are initialized randomly.")


def test_following_method_and_same_year_other_model():
    from scholartrace.research.guards import apply_guards
    from scholartrace.schemas import CitationType, Sentiment
    from scholartrace.tools.builtin import _quote_targets_paper

    title = "SG-Net: Syntax-Guided Machine Reading Comprehension"

    def adopted(text):
        return apply_guards(text, [CitationType("method_adoption")], Sentiment.NEUTRAL, "",
                            section=None, target_title=title, verified=True).included

    assert adopted("Following SG-Net (Zhang et al. 2020), we append a self-attention layer.")
    assert not adopted("We compare the following models: SG-Net and BERT.")
    assert not adopted("We do not follow SG-Net (Zhang et al. 2020).")
    assert not _quote_targets_paper("Zhang et al., 2020 introduced SemBERT.", title, "Zhang", 2020)
    assert _quote_targets_paper("We compare SG-Net and SemBERT.", title, "Zhang", 2020)
    assert not _quote_targets_paper("com/cooelf/SG-Net 4https://github.", title, "Zhang", 2020)


def test_reject_wrong_pdf_without_rejecting_preprint_title_variations():
    from scholartrace.tools.builtin import pdf_title_conflict

    title = "Evaluating Machine Comprehension Models with Community Questions"
    body = " ".join("text" + chr(97 + i // 26) + chr(97 + i % 26) for i in range(45))
    assert pdf_title_conflict(title, "Supervised Word Sense Disambiguation with Neural Models " + body)
    assert not pdf_title_conflict(title, "Machine Comprehen- sion Models for Community Questions " + body)
    assert not pdf_title_conflict(title, "Scanned cover")


def test_bibliography_local_year_requires_unique_title_and_surname():
    from scholartrace.research.fulltext import PageText, citation_needles, find_mentions
    from scholartrace.tools.builtin import _match_reference_entry, _quote_targets_paper

    title = target().title
    body = ("Earlier studies use graph models (Wang et al., 2020a). "
            "Wang et al. (2020b) investigated continual learning. " + "Discussion. " * 30)
    ref = "Kai Wang and Rui Wang. 2020a. " + title + ". In Proceedings."
    pages = [PageText(1, body), PageText(2, "References " + ref + " S. Wang. 2020b. Other work.")]
    match = _match_reference_entry(pages, title, "Wang", 2020)
    assert match["marker"] == "author-year:2020a" and match["page"] == 2
    hits = find_mentions(pages, citation_needles("", first_author_surname="Wang", year="2020a"))
    assert hits and _quote_targets_paper(hits[0].quote, title, "Wang", 2020, match["marker"])
    for bad in ("We use R-GAT (Wang et al., 2020b).", "Wang et al. (2020) use RGAT.",
                "Wang et al. (2020a) and Wang et al. (2020b) use RGAT."):
        assert not _quote_targets_paper(bad, title, "Wang", 2020, match["marker"])
    for tail in (ref + " " + ref.replace("2020a", "2020c"), ref.replace("Wang", "Smith")):
        assert not _match_reference_entry([pages[0], PageText(2, "References " + tail)], title, "Wang", 2020)


def test_numeric_procedure_requires_exact_bibliography_and_citer():
    from scholartrace.research.fulltext import PageText
    from scholartrace.research.guards import apply_guards
    from scholartrace.schemas import CitationType, Sentiment
    from scholartrace.tools.builtin import resolved_implementation_marker

    paper = target().model_copy(update={"year": 2020})
    quote = "We construct the dependency graph following [15]."
    body = "Discussion. " * 30 + quote + " References [15] K. Wang. 2020. "
    tail = ". [16] A [17] B [18] C [19] D"
    pages = [PageText(1, body + paper.title + tail)]
    marker = resolved_implementation_marker(pages, paper, quote)
    assert marker == "[15]"
    assert not resolved_implementation_marker([PageText(1, body + "Other graph attention network" + tail)], paper, quote)

    def accepted(text, section=None, ref=marker, label="method_adoption"):
        return apply_guards(text, [CitationType(label)], Sentiment.NEUTRAL, "", section=section,
                            target_title=paper.title, verified=True, resolved_marker=ref).included

    assert accepted(quote)
    assert not accepted(quote, section="related_work")
    assert not accepted(quote, ref="[16]")
    assert not accepted(quote, label="comparison")
    assert not accepted(quote.replace("We construct", "We do not construct"))
    assert not accepted(quote.replace("We", "They"))
    assert not accepted(quote.replace("graph", "baseline graph"))
    assert not accepted(quote.replace("[15]", "[15, 16]"))


def test_total_coverage_cannot_mask_undercovered_paper():
    from scholartrace.core.controller import Controller, InvalidDecision
    from scholartrace.core.state import ResearchState
    from scholartrace.prompts import build_decision_user_prompt
    from scholartrace.schemas import Citation, Document, WorkflowStage

    cfg = load_config("configs/pure_llm.yaml")
    ctrl = Controller(config=cfg, registry=default_registry(), llm=None)
    papers = [target(), target().model_copy(update={"paper_id": "openalex:W2"})]
    state = ResearchState(run_id="trial", stage=WorkflowStage.CITATION_ANALYSIS, representative_papers=papers)
    for i in range(27):
        state.candidate_citations.append(Citation(citation_id=f"c{i}", source="semantic_scholar",
                                                  cited_paper_id=papers[int(i >= 15)].paper_id,
                                                  citing_paper_id=f"s2:{i}"))
        if i < 25:
            state.documents.append(Document(document_id=f"d{i}", paper_id=f"s2:{i}", parse_status="parsed"))
    assert ctrl._coverage_deficits(state) == {"openalex:W2": 2}
    with pytest.raises(InvalidDecision, match="W2.*2"):
        ctrl._validate({"action": "finish"}, state, 1)
    actions = [{"name": "review_document"}]
    context = ctrl._context(state, actions)
    assert not context["finish_allowed"]
    assert context["coverage_deficits"] == {"openalex:W2": 2}
    assert "禁止 finish" in build_decision_user_prompt(context, actions)
    state.documents.extend(
        Document(document_id=f"d{i}", paper_id=f"s2:{i}", parse_status="parsed") for i in (25, 26)
    )
    assert ctrl._coverage_deficits(state) == {}


def test_dual_list_throttle_expands_independent_links(monkeypatch):
    cfg = load_config("configs/pure_llm.yaml")

    def limited(*args, **kwargs):
        raise ProviderError("rate limited", status=429)

    def get_work(wid):
        return {"id": wid, "title": f"Graph model number {wid}", "publication_year": 2023}

    links = {f"W{i}": f"openalex:W{i}" for i in range(100, 150)}
    monkeypatch.setattr("scholartrace.research.citations.citation_links", lambda doi: (50, links))
    oa = SimpleNamespace(list_citing_works=limited, get_work=get_work)
    s2 = SimpleNamespace(paper_citations=limited)
    batch = collect_candidate_citations([target()], config=cfg, openalex=oa, semantic_scholar=s2)
    stats = batch.stats["openalex:W1"]
    assert stats["raw"]["opencitations"] == 50
    assert stats["s2_status"] == "HTTP 429"
    assert stats["checked_ids"] == []
    s2.paper_citations = lambda *args, **kwargs: []
    normal = collect_candidate_citations([target()], config=cfg, openalex=oa, semantic_scholar=s2)
    assert normal.stats["openalex:W1"]["raw"]["opencitations"] == 30


def test_flattened_numbered_references_and_parameter_intervals():
    from scholartrace.research.fulltext import PageText
    from scholartrace.tools.builtin import _match_reference_entry, _quote_targets_paper

    title = "SG-Net: Syntax-Guided Machine Reading Comprehension"
    tail = ("1. Other, A. A machine comprehension survey. pp. 88. "
            "2. Another, B. Reading comprehension with networks. "
            "3. Zhang, Z.; Wu, Y.; Wang, R. " + title + ". 2020. 4. Further, C. Other.")
    pages = [PageText(1, "Body. " * 100 + "References " + tail)]
    assert _match_reference_entry(pages, title, "Zhang", 2020)["marker"] == "3."
    for text in ("Batch size [8–128] 8", "MAX_SEQ_LENGTH [1–1000] 384", "Epochs [1–30] 5"):
        assert not _quote_targets_paper(text, title, "Zhang", 2020, "11.")
    assert _quote_targets_paper("Earlier work [8–12] uses attention.", title, "Zhang", 2020, "11.")


def test_short_id_may_point_to_representative_citing_paper():
    from scholartrace.core.state import ResearchState
    from scholartrace.schemas import Citation, Paper
    from scholartrace.tools.builtin import FindOpenVersionTool

    cfg = load_config("configs/pure_llm.yaml")
    ctx = SimpleNamespace(config=cfg, works={"s2:hash": {}}, semantic_scholar=None)
    cfg.run.sources = ["openalex"]
    state = ResearchState(
        run_id="test",
        representative_papers=[Paper(paper_id="s2:hash", title="Representative paper")],
        candidate_citations=[
            Citation(citation_id="cit-0001", cited_paper_id="p", citing_paper_id="s2:hash", source="semantic_scholar")
        ],
    )
    tool = FindOpenVersionTool(ctx)
    result = tool.run({"paper_ids": ["cit-0001"]}, state)
    assert result.ok, result.error
    rejected = tool.run({"paper_ids": ["s2:hash"]}, state)
    assert not rejected.ok and "不要直接传代表作" in rejected.error
