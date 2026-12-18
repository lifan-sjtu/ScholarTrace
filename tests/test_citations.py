"""候选引用收集测试：抽样上限、去重、引用 ID 与来源字段。"""

from __future__ import annotations

from scholartrace.config import DEFAULT_CONFIG_PATH, load_config
from scholartrace.research.citations import collect_candidate_citations, slim_citing_work
from scholartrace.schemas import Paper, ReferenceStatus


def paper(paper_id: str, total: int) -> Paper:
    return Paper(
        paper_id=f"openalex:{paper_id}",
        title=f"Representative {paper_id}",
        year=2020,
        external_ids={"openalex": [paper_id]},
        citation_count=total,
        metadata_source="openalex",
    )


def citing_work(work_id: str, cites: int) -> dict:
    return {
        "id": f"https://openalex.org/{work_id}",
        "title": f"Citing {work_id}",
        "publication_year": 2023,
        "cited_by_count": cites,
        "doi": "https://doi.org/10.1000/x" if work_id == "W10" else f"10.1000/{work_id}",
        "authorships": [{"author": {"id": "https://openalex.org/A9", "display_name": "Somebody"}}],
        "primary_location": {"source": {"display_name": "Venue"}},
        "type": "article",
    }


class FakeOpenAlex:
    def __init__(self, data: dict[str, list[dict]]):
        self.data = data
        self.calls: list[tuple[str, int | None, int | None]] = []

    def list_citing_works(self, work_id, *, from_year=None, to_year=None, per_page=100, max_pages=5, sort="cited_by_count:desc"):
        self.calls.append((work_id, from_year, to_year))
        return self.data.get(work_id, [])


def test_collect_citations_respects_limit_and_maps_ids() -> None:
    config = load_config(DEFAULT_CONFIG_PATH)
    fake = FakeOpenAlex({"W1": [citing_work("W10", 9), citing_work("W11", 5), citing_work("W12", 1)]})
    papers = [paper("W1", 3)]
    batch = collect_candidate_citations(papers, config=config, openalex=fake, per_paper_limit=2)

    assert len(batch.citations) == 2
    assert batch.per_paper["openalex:W1"] == 2
    first = batch.citations[0]
    assert first.citation_id == "cit-0001"
    assert first.cited_paper_id == "openalex:W1"
    assert first.citing_paper_id == "openalex:W10"
    assert first.source == "openalex"
    assert first.reference_status is ReferenceStatus.UNKNOWN
    assert batch.citing_works[0]["doi"] == "10.1000/x"
    assert batch.citing_works[0]["authors"][0]["author_id"] == "openalex:A9"
    assert fake.calls[0][1] == config.run.time_range.start_year


def test_collect_citations_dedupes_duplicate_listing() -> None:
    config = load_config(DEFAULT_CONFIG_PATH)
    fake = FakeOpenAlex({"W1": [citing_work("W10", 9), citing_work("W10", 9)]})
    batch = collect_candidate_citations([paper("W1", 1)], config=config, openalex=fake, per_paper_limit=5)
    assert len(batch.citations) == 1
    assert batch.per_paper["openalex:W1"] == 1


def test_slim_citing_work_handles_missing_fields() -> None:
    slim = slim_citing_work({"id": "https://openalex.org/W7", "title": None})
    assert slim["paper_id"] == "openalex:W7"
    assert slim["title"] == ""
    assert slim["doi"] is None
    assert slim["authors"] == []


def test_select_citation_works_mixed_quota_and_cited_default() -> None:
    from scholartrace.research.citations import _select_citation_works

    works = [
        {
            "id": f"W{i}",
            "title": "Relational Graph Attention Network for Aspect-based Sentiment Analysis" if i == 0 else f"Paper {i}",
            "cited_by_count": 100 - i,
            "publication_year": 2024 if i == 1 else 2000 + (i % 20),
        }
        for i in range(30)
    ]
    cited = _select_citation_works(
        works, limit=5, strategy="cited", relevance_quota=0, cited_quota=0, recent_quota=0, random_quota=0
    )
    assert [item["id"] for item in cited] == ["W0", "W1", "W2", "W3", "W4"]

    mixed = _select_citation_works(
        works,
        limit=10,
        strategy="mixed",
        relevance_quota=2,
        cited_quota=2,
        recent_quota=2,
        random_quota=2,
        target_title="Relational Graph Attention Network for Aspect-based Sentiment Analysis",
    )
    ids = [item["id"] for item in mixed]
    assert len(ids) == 10
    assert "W0" in ids
    assert "W1" in ids  # recent


def test_cross_source_merge_preserves_id_pdf_and_counts():
    target = paper("W1", 3).model_copy(update={"doi": "10.1234/target"})

    class S2:
        def paper_citations(self, key, **kwargs):
            assert key == "DOI:10.1234/target"
            return [{"citingPaper": {"paperId": "s", "title": "Alternate edition", "year": 2022,
                                      "externalIds": {"DOI": "10.1000/X"}}},
                    {"citingPaper": {"paperId": "other", "title": "Other", "year": 2025,
                                     "openAccessPdf": {"url": "https://example.org/other.pdf"}}},
                    {"citingPaper": None}]

    batch = collect_candidate_citations(
        [target], config=load_config(DEFAULT_CONFIG_PATH), semantic_scholar=S2(),
        openalex=FakeOpenAlex({"W1": [citing_work("W10", 3)]}),
    )
    assert {c.citing_paper_id for c in batch.citations} == {"openalex:W10", "s2:other"}
    works = {w["paper_id"]: w for w in batch.citing_works}
    assert works["openalex:W10"]["sources"] == ["openalex", "semantic_scholar"]
    assert works["s2:other"]["primary_location"]["pdf_url"].endswith("other.pdf")
    stats = batch.stats[target.paper_id]
    assert (stats["filtered"], stats["cross"], stats["unique"], stats["selected"]) == (1, 1, 2, 2)


def test_report_title_lookup_keeps_provider_namespace(tmp_path):
    from scholartrace.cli import _citing_titles
    from scholartrace.storage.artifacts import RunStore

    store = RunStore(tmp_path, "titles")
    store.write_json("citing_works.json", [
        {"paper_id": "s2:abc", "title": "S2"},
        {"id": "https://openalex.org/W1", "title": "OA"},
    ])
    assert _citing_titles(store) == {"s2:abc": "S2", "openalex:W1": "OA"}
