from types import SimpleNamespace as NS

import pytest

from scholartrace.config import load_config
from scholartrace.providers import OpenAlexClient, ProviderError
from scholartrace.providers.orcid import OrcidClient
from scholartrace.research.citations import hydrate_byline, intent_signal
from scholartrace.research.guards import apply_guards
from scholartrace.schemas import CitationType, Sentiment


def test_quota_keeps_pages_and_singletons_available():
    calls = []

    def get(path, params=None):
        calls.append(path)
        if path == "/works" and len(calls) == 1:
            return {"results": [{"id": "W2"}], "meta": {"count": 200, "next_cursor": "next"}}
        if path == "/works":
            raise ProviderError("quota", status=429)
        return {"id": "W3"}

    client = OpenAlexClient(NS(get_json=get))
    assert client.list_author_works("A1") == [{"id": "W2"}]
    with pytest.raises(ProviderError):
        client.list_citing_works("W2")
    assert client.get_work("W3") == {"id": "W3"}
    assert calls == ["/works", "/works", "/works/W3"]


def test_orcid_dedupes_self_dois():
    rows = [{"external-id-type": "doi", "external-id-value": v, "external-id-relationship": rel}
            for v, rel in [("10.12/Test", "self"), ("10.12/test", "self"), ("10.12/journal", "part-of")]]
    data = {"group": [{"external-ids": {"external-id": rows}}]}
    assert OrcidClient(NS(get_json=lambda _: data)).work_dois("1") == ["10.12/test"]


@pytest.mark.parametrize("wrong", ["", "title", "order", "doi", "duplicate"])
def test_doi_bridge_only_full_ordered_byline(wrong):
    original = {"doi": "10.1/abc", "title": "Topic Model",
                "_s2_authors": [{"name": "Jo Wu", "authorId": "1"}, {"name": "Lin Xu", "authorId": "2"}]}
    other = {"doi": "https://doi.org/10.1/abc", "title": "Topic Model",
             "authorships": [{"author": {"display_name": n, "id": f"A{i}"}} for i, n in enumerate(["Jo Wu", "Lin Xu"])]}
    if wrong == "order":
        other["authorships"].reverse()
    if wrong == "duplicate":
        original["_s2_authors"][1]["authorId"] = "1"
    if wrong in ("doi", "title"):
        other[wrong] = "Other"
    hydrate_byline(original, NS(get_work_by_doi=lambda _: other))
    assert bool(original.get("_bridge")) == (not wrong)
    if not wrong:
        assert original["authorships"][1]["author"]["s2_id"] == "2"


def test_intent_hint_is_not_proof():
    assert intent_signal({"contextsWithIntent": [{"context": "We extend this work."}]}) == "action"
    assert intent_signal({"intents": ["Methodology"]}) == "methodology"
    assert intent_signal({"isInfluential": True}) == "influential"
    assert not intent_signal({"intents": ["background"]})


@pytest.mark.parametrize("quote,marker,accepted", [
    ("We adopt the pooling procedure [42].", "[42]", True),
    ("We adopt the pooling procedure [41].", "[42]", False),
    ("We adopt the pooling procedure [42] as a baseline.", "[42]", False),
    ("We do not adopt the pooling procedure [42].", "[42]", False),
    ("We use the method of Li et al. (2020).", "Li et al. (2020", True),
    ("We use the method of Li et al. (2020) and Xu et al. (2017).", "Li et al. (2020", False),
    ("We adopt an encoder [42] but compare against another model.", "[42]", False),
])
def test_semantic_binding(quote, marker, accepted):
    result = apply_guards(quote, [CitationType.METHOD_ADOPTION], Sentiment.NEUTRAL, "model",
                          target_title="An Unrelated Title Without Tokens", section="method",
                          verified=True, resolved_marker=marker)
    assert result.included == accepted


def test_fresh_config():
    cfg = load_config("configs/independent.yaml")
    sel = cfg.run.selection
    assert sel.independent_search and sel.min_documents >= 32 and sel.fulltext_per_paper_cap >= 14
    assert not (sel.target_work_ids or sel.check_citing_ids or sel.exclude_paper_ids or cfg.agent.candidate_snapshot)
    assert cfg.agent.strict_llm and cfg.classification.reflect and not cfg.evaluation.cache_llm_responses


def test_acl_keys_keep_modern_ids():
    from scholartrace.research.citations import paper_key

    assert paper_key(NS(doi="10.18653/v1/p17-9999")) == "ACL:P17-9999"
    assert paper_key(NS(doi="10.18653/v1/2024.findings-acl.7")) == "ACL:2024.findings-acl.7"


def test_live_pool_counts_unique_accessible_papers(tmp_path):
    from scholartrace.research.live_selection import live_pool
    from scholartrace.storage.artifacts import RunStore

    papers = [NS(doi="10.18653/v1/" + k, paper_id=k) for k in ["p17-9999", "p17-9998"]]

    def search(key, limit):
        return [dict(citingPaper=dict(paperId=i, externalIds={"ACL": i})) for i in
                (["x", "x"] if key.endswith("9") else ["x", "y"])]

    ctx = NS(store=RunStore(tmp_path, "test"), semantic_scholar=NS(paper_citations=search))
    selected, stats = live_pool(ctx, papers, 1, NS(min_documents_per_paper=1, candidates_per_paper=100))
    assert selected == papers[1:] and stats["p17-9999"]["open_links"] == 1
    assert len(ctx.live_edges) == 2


def test_unique_abbreviations_need_verified_work_and_exact_anchors():
    from scholartrace.research.citations import confirmed_byline

    p = NS(doi="10.1/x", title="Original", incomplete_byline=False,
           authors=[NS(name=n, s2_id=None) for n in ["Anne Lo", "Bo Wu", "John Xu", "Ming Liu"]])
    m = dict(externalIds={"DOI": p.doi}, title=p.title,
             authors=[dict(authorId=str(i), name=n) for i, n in enumerate(["Anne Lo", "Bo Wu", "John M. Xu", "M. Liu"])])
    assert confirmed_byline(p, m) == ["0", "1", "2", "3"]
    assert not confirmed_byline(p, {**m, "title": "Other"})
    p.authors[0].name = "Mary Liu"
    m["authors"][0]["name"] = "Mary Liu"
    assert not confirmed_byline(p, m)


def test_ligature_mapping_preserves_numbers_and_boundaries():
    from scholartrace.research.reflection import original_span

    text = "We ﬁne-tune the ﬁlter on 41 examples"
    assert original_span(text, "fine-tune the filter on 41") == "ﬁne-tune the ﬁlter on 41"
    assert not original_span(text, "fine-tune the filter on 42")
    assert not original_span(text, "ine-tune the filter")


def test_bracketed_author_year_with_title_and_ambiguity():
    from scholartrace.research.fulltext import PageText
    from scholartrace.tools.builtin import resolved_implementation_marker

    paper = NS(title="Structural Networks for Document Retrieval", year=2021, authors=[NS(name="Joe Li")], doi=None)
    quote = "We use the bi-afﬁne attention [Li et al., 2021] for linking prediction."
    entry = "[Li et al., 2021] Joe Li and Sam Xu. " + paper.title + ". 2021."
    prefix = "Body. " * 55 + quote + " References "
    marker = resolved_implementation_marker([PageText(1, prefix + entry)], paper, quote)
    assert marker == "Li et al., 2021"
    assert not resolved_implementation_marker([PageText(1, prefix + entry + entry)], paper, quote)
    assert apply_guards(quote, [CitationType.METHOD_ADOPTION], Sentiment.NEUTRAL, "model", section="method",
                        target_title=paper.title, verified=True, resolved_marker=marker).included


@pytest.mark.parametrize("subject,valid", [("We develop", True), ("They develop", False), ("We discuss", False)])
def test_cross_sentence_extension(subject, valid):
    from scholartrace.research.fulltext import PageText
    from scholartrace.tools.builtin import resolved_implementation_marker

    paper = NS(title="Embeddings for Robust Machine Translation", year=2018, authors=[NS(name="Jo Xu")], doi=None)
    quote = "This is an extension of [8] for the multilingual setting."
    text = ("Body. " * 42 + subject + " a robust method for learning. " + quote + " References [8] Jo Xu, "
            + paper.title + ", 2018. [9] A [10] B [11] C [12] D")
    marker = resolved_implementation_marker([PageText(1, text)], paper, quote)
    assert bool(marker) == valid
    result = apply_guards(quote, [CitationType.METHOD_EXTENSION], Sentiment.NEUTRAL, "model",
                          section=None, target_title=paper.title, verified=True, resolved_marker=marker)
    assert result.included == valid


def test_selection_combination_checks_unique_global_coverage():
    from scholartrace.research.live_selection import _combination_problems

    def edges(*ids):
        return [{"citingPaper": {"paperId": i, "openAccessPdf": {"url": f"https://example.org/{i}.pdf"}}}
                for i in ids]

    papers = [NS(paper_id="openalex:W1"), NS(paper_id="openalex:W2")]
    settings = NS(min_documents_per_paper=1, min_documents=3)
    ctx = NS(live_edges={"openalex:W1": edges("x", "x"), "openalex:W2": edges("x", "y")})
    # 单篇各达标，但共享引用去重后只有 2 篇，低于全局 3 篇。
    problems = _combination_problems(ctx, papers, settings)
    assert any("去重" in p and "2" in p for p in problems)
    ctx.live_edges["openalex:W2"] = edges("y", "z")
    assert not _combination_problems(ctx, papers, settings)
