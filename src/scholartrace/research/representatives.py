"""代表作选择（WP1）。

规则：先按被引次数、再按年份排序；同一篇论文的不同元数据版本（标题大小写/标点差异）
只保留被引最高的那条；年份超出任务时间窗的记录直接丢弃。
"""

from __future__ import annotations

from typing import Any

from ..providers import short_id
from ..schemas import AuthorRef, Paper
from .author_resolution import normalise

# 这些类型不是“研究论文”，选代表作时跳过。
SKIP_TYPES = frozenset({"paratext", "erratum", "letter", "editorial"})


def paper_from_openalex(work: dict[str, Any], *, author_id: str | None = None) -> Paper:
    openalex_id = short_id(str(work.get("id") or ""))
    doi = work.get("doi")
    if doi:
        doi = str(doi).replace("https://doi.org/", "").replace("http://doi.org/", "").strip() or None

    authors: list[AuthorRef] = []
    for authorship in work.get("authorships") or []:
        person = authorship.get("author") or {}
        name = str(person.get("display_name") or "").strip()
        if not name:
            continue
        person_id = person.get("id")
        ref_author_id = f"openalex:{short_id(str(person_id))}" if person_id else None
        authors.append(AuthorRef(author_id=ref_author_id, name=name))

    external_ids: dict[str, list[str]] = {"openalex": [openalex_id]}
    if arxiv := (work.get("ids") or {}).get("arxiv"):
        external_ids["arxiv"] = [short_id(arxiv)]
    if doi:
        external_ids["doi"] = [doi]

    primary = work.get("primary_location") or {}
    source_urls = [url for url in (primary.get("landing_page_url"), work.get("doi")) if url]

    return Paper(
        paper_id=f"openalex:{openalex_id}",
        title=str(work.get("title") or "").strip(),
        authors=authors,
        incomplete_byline=len(authors) != len(work.get("authorships") or []),
        year=work.get("publication_year"),
        doi=doi,
        external_ids=external_ids,
        source_urls=[str(url) for url in source_urls],
        citation_count=work.get("cited_by_count"),
        metadata_source="openalex",
    )


def select_representatives(
    works: list[dict[str, Any]],
    *,
    limit: int,
    start_year: int | None = None,
    end_year: int | None = None,
    author_id: str | None = None,
    exclude_paper_ids: list[str] | None = None,
) -> list[Paper]:
    papers: list[Paper] = []
    for work in works:
        if (work.get("type") or "").lower() in SKIP_TYPES:
            continue
        if not str(work.get("title") or "").strip():
            # Paper.title 要求非空；无标题记录在建模前丢弃，避免把脏数据带进证据链。
            continue
        paper = paper_from_openalex(work, author_id=author_id)
        if not paper.title or paper.year is None:
            continue
        if start_year is not None and paper.year < start_year:
            continue
        if end_year is not None and paper.year > end_year:
            continue
        papers.append(paper)

    papers.sort(key=lambda p: (p.citation_count or 0, p.year or 0), reverse=True)

    excluded = set(exclude_paper_ids or [])
    seen: set[str] = set()
    picked: list[Paper] = []
    for paper in papers:
        if paper.paper_id in excluded:
            continue
        key = normalise(paper.title)
        if key in seen:
            continue
        seen.add(key)
        picked.append(paper)
        if len(picked) >= limit:
            break
    return picked
