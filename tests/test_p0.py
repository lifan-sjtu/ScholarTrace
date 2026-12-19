from types import SimpleNamespace as NS

import httpx
import pytest

from scholartrace.research.identity import verify_scholar
from scholartrace.research.live_selection import choose, leads, publications
from scholartrace.research.reflection import reflect
from scholartrace.schemas import CitationType, Sentiment
from scholartrace.storage.artifacts import RunStore


def test_active_role_only_and_correct_institution():
    items = [{"employment-summary": {"role-title": role, "organization": {"name": org}, "end-date": end}}
             for role, org, end in [("Professor", "Former", {"year": 2010}), ("Fellowship", "Wrong", None),
                                    ("Associate Professor", "Current", None)]]
    payload = {"affiliation-group": [{"summaries": items}]}
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload))) as client:
        v = verify_scholar("Example", "Other", "https://orcid.org/0000-0001-7290-0487",
                           author_id="openalex:A1", client=client)
    assert v.title_or_award == "Associate Professor"
    assert v.organization == "Current"


def test_no_mixing_people_with_shared_orcid():
    from scholartrace.research.identity import query_wikidata_awards

    payload = {"results": {"bindings": [{"person": {"value": person}, "awardLabel": {"value": "ACM Fellow"}}
                                        for person in ["Q1", "Q2"]]}}
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload))) as client:
        assert not query_wikidata_awards("0000-0001-7290-0487", client=client)[0]


@pytest.mark.parametrize("mismatch", ["", "doi", "order", "title", "profile"])
def test_byline_bridge(tmp_path, mismatch):
    work = dict(title="Original", doi="10.123/a", authors=[dict(name="A Xu"), dict(name="B Hu")])
    oa = dict(title="Original", doi=work["doi"], authorships=[
        {"author": dict(display_name=name, id=f"A{i}")} for i, name in enumerate(["A Xu", "B Hu"])])
    if mismatch == "order":
        oa["authorships"].reverse()
    elif mismatch in ("doi", "title"):
        oa[mismatch] = "other"
    ctx = NS(store=RunStore(tmp_path, "test"), openalex=NS(get_work_by_doi=lambda _: oa),
             author_summary=lambda _: {"name": "B Hu" if mismatch != "profile" else "C Xu", "h_index": 55})
    assert leads(ctx, work, 40) == ([] if mismatch else ["openalex:A1"])
    assert "author_id" not in work["authors"][1]


def test_selection_rejects_unknown_id(tmp_path):
    ctx = NS(store=RunStore(tmp_path, "test"), llm=NS(complete_json=lambda **_: dict(ids=["W2"], reason="x")))
    with pytest.raises(ValueError):
        choose(ctx, [NS(paper_id="W1", title="Title", year=2018, doi=None, authors=[], citation_count=10)], 1)


def test_live_selection_filters_wrong_author(tmp_path):
    works = [{"id": "W1", "authorships": [{"author": {"id": "A1"}}]}, {"id": "W2"}]
    ctx = NS(store=RunStore(tmp_path, "test"), openalex=NS(list_author_works=lambda *a, **k: works),
             config=NS(run=NS(time_range=NS(start_year=2016, end_year=2026))))
    assert publications(ctx, NS(author_id="openalex:A1")) == works[:1]


@pytest.mark.parametrize("page,support,expected", [
    (4, "Table 2. XYZ 22.4 33.7 45.1", CitationType.COMPARISON),
    (4, "Table 2. XYZ 99.4 33.7 45.1", CitationType.OTHER),
    (2, "Table 2. XYZ 22.4 33.7 45.1", CitationType.OTHER),
    (2, "We compare the following methods", CitationType.COMPARISON),
])
def test_recheck_needs_exact_pdf_span(tmp_path, page, support, expected):
    calls = iter([dict(action="table", query="XYZ"), dict(labels=["comparison"], polarity="neutral",
                 page=page, support=support, reason="baseline")])
    pages = [NS(page=1, text="We consider XYZ"), NS(page=2, text="We compare the following methods"),
             NS(page=4, text="Table 2. XYZ 22.4 33.7 45.1")]
    ctx = NS(store=RunStore(tmp_path, "test"), pages={"doc": pages}, llm=NS(complete_json=lambda **_: next(calls)))
    e = NS(document_id="doc", evidence_id="ev", page=1, offsets=(0, 15), quote=pages[0].text)
    result = reflect(ctx, e, "XYZ", [CitationType.METHOD_ADOPTION], Sentiment.POSITIVE, "initial")
    assert result[0] == [expected]
    assert ctx.store.exists("reflection.jsonl")


def test_bare_year_requires_unique_first_author_and_exact_title():
    from scholartrace.research.fulltext import PageText
    from scholartrace.tools.builtin import _match_reference_entry, _quote_targets_paper

    title = "Structural Models for Retrieval Tasks"
    body = PageText(1, "Context. " * 50 + "Earlier approaches (Xu et al., 2020).")
    ref = "References Dan Xu, Jo Li, and A Chen. 2020. " + title + "."
    record = _match_reference_entry([body, PageText(2, ref)], title, "Xu", 2020)
    assert record["marker"] == "author-year:2020"
    assert _quote_targets_paper(body.text, title, "Xu", 2020, record["marker"])
    assert not _quote_targets_paper("Xu et al., 2020a", title, "Xu", 2020, record["marker"])
    for bad in [ref.replace("Dan Xu", "Dan Lo"), ref + " Kai Xu, and A Li. 2020. Other."]:
        assert not _match_reference_entry([body, PageText(2, bad)], title, "Xu", 2020)


def test_initial_does_not_receive_id_or_block_exact_coauthor(tmp_path):
    work = dict(title="Translation", doi="10.123/b", authors=[dict(name="M. Chen"), dict(name="Bin Xu")])
    oa = dict(title="Translation", doi=work["doi"], authorships=[
        {"author": dict(display_name=name, id=f"A{i}")} for i, name in enumerate(["Ming Chen", "Bin Xu"])])
    ctx = NS(store=RunStore(tmp_path, "test"), openalex=NS(get_work_by_doi=lambda _: oa),
             author_summary=lambda k: {"name": "Bin Xu" if k == "openalex:A1" else "Ming Chen", "h_index": 48})
    assert leads(ctx, work, 40) == ["openalex:A1"]
    assert "partial_byline" in (ctx.store.run_dir / "identity_trace.jsonl").read_text()


def test_pdf_recovery_checks_external_identifiers(monkeypatch):
    from scholartrace.tools import builtin

    record = {"title": "Two models", "externalIds": {"DOI": "10.123/c", "ArXiv": "2410.12345"}}
    ctx = NS(works={"x": dict(title="Two models", doi="10.123/b")}, pdf_dir=None,
             semantic_scholar=NS(get_paper=lambda *a, **k: record))
    monkeypatch.setattr(builtin, "download_pdf", lambda *a, **k: ("ok", "sha"))
    assert builtin._recover_pdf(ctx, "x", "https://example.org", "f.pdf") is None
    record["externalIds"]["DOI"] = "10.123/b"
    assert builtin._recover_pdf(ctx, "x", "https://example.org", "f.pdf")[0] == "https://arxiv.org/pdf/2410.12345"


def test_unseeded_config():
    from scholartrace.config import load_config

    cfg = load_config("configs/autonomous_p0.yaml")
    assert cfg.agent.strict_llm and cfg.classification.reflect and cfg.classification.mode == "llm"
    assert not cfg.agent.candidate_snapshot and not cfg.evaluation.cache_llm_responses
    assert not cfg.run.selection.target_work_ids and not cfg.run.selection.check_citing_ids
    assert not cfg.run.selection.exclude_paper_ids and not cfg.target.notable_citers


def test_acl_fellow_requires_same_name_and_institution():
    from scholartrace.research.identity import acl_entry, parse_acl_roster

    roster = parse_acl_roster("""<h2>2025 Fellows</h2><ul><li>Jo Li
    <ul><li>Example University</li>
    <li>For contributions to translation</li></ul></li></ul>
    <h2>2016 Fellows</h2><p>Jun Xu (Example Lab)</p><ul><li>For research</li></ul>
    <p>Li Chen</p><ul><li>For research</li></ul>""")
    ctx = NS(acl_roster=roster)
    assert not acl_entry(ctx, "Jo Li", ["Other University"])
    assert not acl_entry(ctx, "Li Chen", ["Example Lab"])
    assert acl_entry(ctx, "Jo Li", ["Example University"])["title_or_award"] == "ACL Fellow 2025"
    assert acl_entry(ctx, "Jun Xu", ["Example Lab"])["title_or_award"] == "ACL Fellow 2016"
    roster["jo li"] *= 2
    assert not acl_entry(ctx, "Jo Li", ["Example University"])


@pytest.mark.parametrize("sid,name,ok", [("23", "Lin Wu", True), ("24", "Lin Wu", False), ("23", "Liu Wu", False)])
def test_s2_only_lead(tmp_path, sid, name, ok):
    from scholartrace.tools.builtin import VerifyScholarTool

    profile = dict(authorId=sid, name=name, hIndex=58, externalIds={})
    ctx = NS(store=RunStore(tmp_path, "test"), authors={}, semantic_scholar=NS(author_profile=lambda _: profile),
             config=NS(agent=NS(strict_llm=True)))
    ids = leads(ctx, dict(authors=[dict(name="Lin Wu", s2_id="23")]), 40)
    assert ids == (["s2:23"] if ok else [])
    if ok:
        state = NS(evidence=[NS(notable_author_ids=ids)])
        result = VerifyScholarTool(ctx).run(dict(author_id=ids[0], url="https://example.com"), state)
        assert result.ok and result.data["verifications"][0]["status"] == "insufficient"


def test_audit_only_reads_complete_leading_documents(monkeypatch):
    import json
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path("scripts").resolve()))
    from audit_llm import download_records

    docs = [{"paper_id": "s2:x", "document_id": "doc-0001", "sha256": "a" * 64}]
    text = json.dumps({"documents": docs, "evidence": ["x" * 1000]})
    assert download_records(dict(truncated=True, preview=text[:250])) == docs
    assert not download_records(dict(truncated=True, preview=text[:70]))
    assert not download_records(dict(truncated=True, preview="other" + text))


def test_cross_page_clause_requires_complete_local_label():
    from scholartrace.research.fulltext import Mention
    from scholartrace.tools.builtin import _page_clause

    clause = "This includes structural attention in the encoder (Xu et al., 2020)"
    page = "Start. " + clause + ", additional models"
    item = Mention("Xu", 1, page[7:] + " are discussed later.", 7, len(page)+21)
    result = _page_clause(item, page, "Xu", "author-year:2020")
    assert page[result.start:result.end] == result.quote == clause
    assert _page_clause(item, page, "Xu", "author-year:2020a") == item
    assert _page_clause(item, page[:page.index(")")], "Xu", "author-year:2020") == item


def test_openalex_namespace_is_removed_before_profile_check():
    from scholartrace.tools.context import ToolContext

    ctx = NS(authors={}, openalex=NS(get_author=lambda _: dict(id="https://openalex.org/A42",
                                                              display_name="Mei Chen", summary_stats={"h_index": 55})))
    assert ToolContext.author_summary(ctx, "openalex:A42")["h_index"] == 55
    assert ToolContext.author_summary(ctx, "openalex:A43")["name"] == ""


def test_target_exclusion_and_prior_same_byline_link(tmp_path):
    ctx = NS(store=RunStore(tmp_path, "test"), config=NS(target=NS(name="Jo Wu", openalex_id="A1")),
             author_summary=lambda k: {"name": "Jo Wu" if k.endswith("1") else "Yun Li", "h_index": 55})
    authors = [dict(name="Jo Wu", author_id="openalex:A1", s2_id="87"),
               dict(name="Yun Li", author_id="openalex:A2", s2_id="88")]
    assert leads(ctx, dict(authors=authors), 40) == ["openalex:A2"]
    assert leads(ctx, dict(authors=[dict(name="Yun Li", s2_id="88")]), 40) == ["openalex:A2"]
    assert leads(ctx, dict(authors=[dict(name="Jun Li", s2_id="88")]), 40) == []
