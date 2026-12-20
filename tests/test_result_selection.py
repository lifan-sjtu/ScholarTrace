from types import SimpleNamespace as NS

from scholartrace.config import load_config
from scholartrace.research.citations import align_authors
from scholartrace.research.feasibility import _citing_id, _urls, inspect_body
from scholartrace.research.fulltext import PageText, pdf_title_conflict
from scholartrace.research.live_selection import ownership


def test_affiliation_is_target_specific_and_time_bound():
    cfg = load_config("configs/autonomous_p0.yaml")
    assert cfg.run.selection.independent_search
    target = {"author": {"id": "A1"}, "raw_affiliation_strings": ["Alibaba Group"]}
    other = {"author": {"id": "A2"}, "raw_affiliation_strings": ["NICT"]}
    work = {"publication_year": 2020, "authorships": [target, other]}

    def status():
        return ownership(work, "A1", cfg.target.career)["status"]

    assert status() == "conflict"
    target["raw_affiliation_strings"] = ["NICT, Japan"]
    assert status() == "matched"
    work["publication_year"] = 2023
    assert status() == "conflict"
    target["raw_affiliation_strings"] = []
    assert status() == "missing"
    target["raw_affiliation_strings"] = ["Shanghai Jiao Tong University, China"]
    assert status() == "matched"
    work["authorships"].append(target)
    assert status() == "ambiguous"


def test_version_title_not_abstract():
    title = "End-to-End Aspect Based Sentiment Analysis Using Graph Attention Network"
    page = "Aspect and Opinion Term Extraction Using Graph Attention Network\nABSTRACT\n" + title
    assert pdf_title_conflict(title, page)
    assert not pdf_title_conflict(title, title + "\nAbstract\nOther content")


def test_byline_order_and_missing_ids():
    rows = [{"name": "Jiang Bian", "authorId": "1"}, {"name": "Li Wu", "authorId": "2"}]
    assert align_authors(["Bian, Jiang", "Li Wu"], rows) == ["1", "2"]
    assert not align_authors(["Li Wu", "Jiang Bian"], rows)
    assert not align_authors(["Jiang Bian", "Bian, Jiang"], rows)
    assert not align_authors(["Jiang Bian", "Li Wu"], [rows[0], {"name": "Li Wu"}])


def test_probe_handles_partial_metadata():
    assert _citing_id({"citingPaper": {"externalIds": None, "title": "A"}}) == "A"
    assert _urls({"externalIds": {"ACL": "D17-1234"}}) == ["https://aclanthology.org/D17-1234.pdf"]


def test_reference_alone_does_not_count_as_body():
    paper = NS(title="Robust Neural Alignment for Translation", year=2019,
               authors=[NS(name="Alice Wong")], doi=None)
    refs = "References\n[1] Alice Wong. 2019. Robust Neural Alignment for Translation. " + " ".join(
        f"[{i}] Other paper." for i in range(2, 8))
    intro = "Our experiments cover several language pairs. " * 6
    only = inspect_body(paper, [PageText(1, intro + refs)])
    assert only["reference"] and not only["linked_hint"]
    hit = inspect_body(paper, [PageText(1, intro + "We adopt the alignment algorithm [1].\n" + refs)])
    assert hit["linked_hint"] and hit["method_hint"]


def test_quality_gate_preserves_choice_and_retries_missing_method(monkeypatch):
    from scholartrace.research import live_selection as live

    papers = [NS(paper_id=i, title="New model", year=2020, doi="test", citation_count=3, authors=[])
              for i in "abcd"]
    stats = {i: {"quality": {"linked_hint": int(i != "d"), "method_hint": int(i == "c")}} for i in "abcd"}
    assert live.evidence_pool(papers, stats, 2) == papers[:3]
    assert live.evidence_pool(papers, stats, 3) == papers
    monkeypatch.setattr(live, "live_pool", lambda *args: (papers, stats))
    monkeypatch.setattr(live, "_combination_problems", lambda *args: [])
    attempts = iter(["ab", "ac"])

    def complete_json(**kwargs):
        ids = list(next(attempts))
        return dict(ids=ids, reason="coverage", reasons=dict.fromkeys(ids, "ok"))

    ctx = NS(semantic_scholar=True, config=load_config("configs/autonomous_p0.yaml"),
             llm=NS(complete_json=complete_json))
    assert live.choose(ctx, papers, 2) == [papers[0], papers[2]]


def test_same_run_probe_fallback_on_rate_limit(monkeypatch):
    from scholartrace.providers import ProviderError
    from scholartrace.research import feasibility
    from scholartrace.research.citations import collect_candidate_citations

    cfg = load_config("configs/autonomous_p0.yaml")
    cfg.run.sources = ["semantic_scholar"]
    paper = NS(paper_id="openalex:W1", title="Alignment", year=2020, doi="10.1234/topic",
               external_ids={"openalex": ["W1"]}, authors=[], incomplete_byline=False)
    edge = {"citingPaper": {"title": "Alignment work", "paperId": "sid", "year": 2022,
                            "externalIds": {"ACL": "P22-1234"}}}
    monkeypatch.setattr(feasibility, "_probe_one", lambda *args: (True, "", dict(linked_hint=True)))
    feasibility.probe_paper(NS(config=cfg), paper, cfg.run.selection, [edge])

    def limited(*args, **kwargs):
        raise ProviderError("quota", status=429)

    batch = collect_candidate_citations([paper], config=cfg, openalex=NS(list_limited=True),
                                        semantic_scholar=NS(paper_citation_contexts=limited),
                                        live_edges={paper.paper_id: [edge]})
    assert batch.stats[paper.paper_id]["signal_status"] == "HTTP 429"
    assert batch.citations[0].retrieval_signal == "probe_linked"
    assert batch.citations[0].team_relation == "unknown"


def test_only_reuse_in_memory_same_run_pdf(tmp_path, monkeypatch):
    import hashlib

    from scholartrace.tools import builtin

    url = "https://example.org/a.pdf"
    source = tmp_path / "probe_1.pdf"
    source.write_bytes(b"original")
    digest = hashlib.sha256(b"original").hexdigest()
    ctx = NS(probe_files={url: (source, digest)})
    monkeypatch.setattr(builtin, "download_pdf", lambda *a, **kw: "network")
    dest, sha = builtin._download_selected(ctx, url, tmp_path, filename="selected.pdf")
    assert sha == digest and dest.read_bytes() == b"original"
    assert builtin._download_selected(NS(), url, tmp_path, filename="fresh.pdf") == "network"
    assert builtin._download_selected(ctx, url, tmp_path / "other", filename="other.pdf") == "network"
    source.write_bytes(b"changed")
    assert builtin._download_selected(ctx, url, tmp_path, filename="changed.pdf") == "network"


def test_shared_document_cannot_overflow_another_group():
    from scholartrace.core.controller import Controller

    edges = [NS(cited_paper_id=p, citing_paper_id=c, citation_id=str(i))
             for i, (p, c) in enumerate([("A", "read"), ("A", "shared"), ("B", "shared"), ("B", "next")])]
    state = NS(candidate_citations=edges, pending_pairs=lambda: [], gaps=[], evidence=[],
               documents=[NS(document_id="d", paper_id="read")])
    assert Controller._relevant_citations(state, only_new=True, cap=1) == [edges[-1]]
    papers = [{"paper_id": k, "remaining_downloads": 1} for k in "AB"]
    rows = [vars(e) for e in edges[1:]]
    assert Controller._shared_slots(rows, state, papers) == rows[:1]


def test_review_detection_without_title_or_id_allowlist():
    from scholartrace.research.live_selection import review_signal

    def signal(text):
        index = {t: [i] for i, t in enumerate(text.split())}
        return review_signal({"abstract_inverted_index": index})

    assert signal("In this survey we compare models") == "abstract"
    assert signal("This survey paper analyzes methods") == "abstract"
    assert signal("We compare with a previous survey") == "no_signal"
    assert review_signal({}) == "unknown"


def test_title_alias_deduplicates_but_never_invents_coverage():
    from scholartrace.research.coverage import analyze_coverage

    edges = [NS(cited_paper_id=k, citing_paper_id=i, citing_title="Neural Machine Translation: A Review")
             for k, i in [("A", "openalex:W1"), ("B", "s2:2")]]
    state = NS(candidate_citations=edges, representative_papers=[NS(paper_id=k, title=k) for k in "AB"],
               documents=[NS(paper_id="openalex:W1", parse_status="parsed")])
    result = analyze_coverage(state, NS(min_documents=1, min_documents_per_paper=1))
    assert result["totals"]["valid_documents"] == 1
    assert result["deficits"] == {"B": 1}


def test_probe_stops_once_minimum_documents_reached(monkeypatch):
    from scholartrace.research import feasibility

    calls = []

    def fake_probe(ctx, paper, citing_id, url, title):
        calls.append(citing_id)
        return True, "", {"linked_hint": True}

    monkeypatch.setattr(feasibility, "_probe_one", fake_probe)
    paper = NS(paper_id="openalex:W2", title="Topic", year=2020, doi="", authors=[],
               incomplete_byline=False)
    edges = [
        {"citingPaper": {"paperId": f"sid-{i}", "title": f"Work {i}", "year": 2022,
                         "externalIds": {"ACL": f"P22-{i:04d}"}}}
        for i in range(20)
    ]
    ctx = NS(config=NS(target=None, run=NS(time_range=None)))
    opts = NS(min_documents_per_paper=1, feasibility=NS(probe_per_paper=40, min_success_probability=0.8))
    row = feasibility.probe_paper(ctx, paper, opts, edges)
    assert row.feasibility_status == "feasible"
    assert row.valid_documents >= 1
    assert row.probe_attempts <= 4
    assert len(calls) == row.probe_attempts
