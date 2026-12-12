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
        "doi": "https://doi.org/10.1000/x",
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
