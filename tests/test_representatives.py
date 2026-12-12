"""代表作选择测试：时间窗过滤、同题去重、按被引排序。"""

from __future__ import annotations

from scholartrace.research.representatives import paper_from_openalex, select_representatives


def work(
    work_id: str,
    title: str,
    year: int | None,
    cites: int,
    *,
    work_type: str = "article",
    doi: str | None = None,
) -> dict:
    return {
        "id": f"https://openalex.org/{work_id}",
        "title": title,
        "publication_year": year,
        "cited_by_count": cites,
        "type": work_type,
        "doi": doi,
        "authorships": [{"author": {"id": "https://openalex.org/A1", "display_name": "Rui Wang"}}],
        "primary_location": {"landing_page_url": f"https://example.org/{work_id}"},
    }


def test_paper_from_openalex_normalises_fields() -> None:
    paper = paper_from_openalex(work("W1", "Deep Learning for X", 2020, 100, doi="https://doi.org/10.1000/abc"), author_id="openalex:A1")
    assert paper.paper_id == "openalex:W1"
    assert paper.doi == "10.1000/abc"
    assert paper.citation_count == 100
    assert paper.authors[0].author_id == "openalex:A1"
    assert paper.external_ids["openalex"] == ["W1"]


def test_select_representatives_filters_and_dedupes() -> None:
    works = [
        work("W1", "Deep Learning for X", 2020, 100),
        work("W2", "deep learning for x!", 2021, 50),  # 同题不同写法，应被去重
        work("W3", "Old Paper", 2001, 500),  # 早于时间窗
        work("W4", "Editorial Note", 2022, 900, work_type="paratext"),  # 非研究论文
        work("W5", "Recent Work", 2023, 120),
        work("W6", "", 2024, 300),  # 无标题
    ]
    picked = select_representatives(works, limit=3, start_year=2015, end_year=2026)
    assert [paper.paper_id for paper in picked] == ["openalex:W5", "openalex:W1"]
