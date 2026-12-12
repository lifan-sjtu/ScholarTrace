"""候选引用收集（WP2）。

对每篇代表作取“谁引用了它”，按被引次数降序抽样（可解释的抽样规则），
同时保留引用论文的精简元数据（标题/年份/作者/DOI），供后续：
  1) 定位正文 → 抽取引用句证据；
  2) 核查引用者身份 → 判断是否有知名学者正面引用。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from math import ceil
from typing import Any

from ..config import Config
from ..providers import OpenAlexClient, short_id
from ..schemas import Citation, Paper, ReferenceStatus

CITING_WORK_FIELDS = "id,doi,title,publication_year,cited_by_count,authorships,primary_location,type"


def slim_citing_work(work: dict[str, Any]) -> dict[str, Any]:
    openalex_id = short_id(str(work.get("id") or ""))
    doi = work.get("doi")
    if doi:
        doi = str(doi).replace("https://doi.org/", "").replace("http://doi.org/", "").strip() or None
    authors: list[dict[str, str | None]] = []
    for authorship in work.get("authorships") or []:
        person = authorship.get("author") or {}
        name = str(person.get("display_name") or "").strip()
        if not name:
            continue
        person_id = person.get("id")
        orcid = person.get("orcid")
        if orcid:
            orcid = str(orcid).replace("https://orcid.org/", "").replace("http://orcid.org/", "").strip() or None
        institutions = [
            str(item.get("display_name") or "").strip()
            for item in (authorship.get("institutions") or [])
            if item.get("display_name")
        ]
        authors.append(
            {
                "name": name,
                "author_id": f"openalex:{short_id(str(person_id))}" if person_id else None,
                "orcid": orcid,
                "institutions": list(dict.fromkeys(institutions)),
            }
        )
    venue = ((work.get("primary_location") or {}).get("source") or {}).get("display_name")
    return {
        "paper_id": f"openalex:{openalex_id}",
        "title": str(work.get("title") or "").strip(),
        "year": work.get("publication_year"),
        "doi": doi,
        "venue": venue,
        "citation_count": work.get("cited_by_count"),
        "authors": authors,
    }


@dataclass
class CitationBatch:
    citations: list[Citation] = field(default_factory=list)
    citing_works: list[dict[str, Any]] = field(default_factory=list)
    per_paper: dict[str, int] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def collect_candidate_citations(
    papers: list[Paper],
    *,
    config: Config,
    openalex: OpenAlexClient,
    per_paper_limit: int | None = None,
) -> CitationBatch:
    limit = per_paper_limit or config.run.selection.candidates_per_paper
    start_year = config.run.time_range.start_year
    end_year = config.run.time_range.end_year
    per_page = min(100, max(limit, 1))
    max_pages = max(1, ceil(limit / per_page))

    batch = CitationBatch()
    seen: set[tuple[str, str]] = set()

    for paper in papers:
        openalex_ids = paper.external_ids.get("openalex") or []
        if not openalex_ids:
            batch.notes.append(f"{paper.paper_id} 没有 OpenAlex ID，跳过引用检索")
            continue

        works = openalex.list_citing_works(
            openalex_ids[0],
            from_year=start_year,
            to_year=end_year,
            per_page=per_page,
            max_pages=max_pages,
        )
        picked = 0
        for work in works[:limit]:
            citing_id = f"openalex:{short_id(str(work.get('id') or ''))}"
            key = (paper.paper_id, citing_id)
            if key in seen:
                continue
            seen.add(key)
            batch.citations.append(
                Citation(
                    citation_id=f"cit-{len(batch.citations) + 1:04d}",
                    cited_paper_id=paper.paper_id,
                    citing_paper_id=citing_id,
                    source="openalex",
                    reference_status=ReferenceStatus.UNKNOWN,
                )
            )
            batch.citing_works.append(slim_citing_work(work))
            picked += 1
        batch.per_paper[paper.paper_id] = picked

    batch.notes.append(
        f"抽样规则：每篇代表作取被引次数最高的至多 {limit} 篇后续论文（{start_year}–{end_year}），"
        "引用用途与倾向尚未核验（reference_status=unknown）。"
    )
    return batch
