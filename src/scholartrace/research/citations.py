"""候选引用收集（WP2）。

对每篇代表作取“谁引用了它”，按被引次数降序抽样（可解释的抽样规则），
同时保留引用论文的精简元数据（标题/年份/作者/DOI），供后续：
  1) 定位正文 → 抽取引用句证据；
  2) 核查引用者身份 → 判断是否有知名学者正面引用。
"""

from __future__ import annotations

import random
import re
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


_STOPWORDS = {
    "a", "an", "the", "of", "for", "with", "from", "into", "over", "under",
    "between", "and", "or", "to", "in", "on", "via", "based", "using", "our",
    "this", "that", "these", "those", "is", "are", "was", "were", "be", "been",
}


def _title_tokens(title: str) -> set[str]:
    return {item for item in re.findall(r"[a-z0-9]{3,}", (title or "").lower()) if item not in _STOPWORDS}


def _select_citation_works(
    works: list[dict[str, Any]],
    *,
    limit: int,
    strategy: str,
    relevance_quota: int,
    cited_quota: int,
    recent_quota: int,
    random_quota: int,
    target_title: str = "",
) -> list[dict[str, Any]]:
    """按策略选择候选引用；mixed 会先取相关性，再取高被引/近期/随机。"""

    if strategy != "mixed":
        return works[:limit]
    target_tokens = _title_tokens(target_title)
    used: set[str] = set()
    selected: list[dict[str, Any]] = []

    def take(items: list[dict[str, Any]], quota: int) -> None:
        start_count = len(selected)
        for item in items:
            key = str(item.get("id") or item.get("paper_id") or id(item))
            if key in used or len(selected) >= limit:
                continue
            used.add(key)
            selected.append(item)
            if len(selected) - start_count >= quota:
                break

    # 相关性：标题词重叠
    def relevance(item: dict[str, Any]) -> int:
        return len(_title_tokens(str(item.get("title") or "")) & target_tokens)

    remaining = [item for item in works if str(item.get("id") or id(item)) not in used]
    take(sorted(remaining, key=relevance, reverse=True), relevance_quota)
    remaining = [item for item in works if str(item.get("id") or id(item)) not in used]
    take(sorted(remaining, key=lambda x: x.get("cited_by_count") or 0, reverse=True), cited_quota)
    remaining = [item for item in works if str(item.get("id") or id(item)) not in used]
    take(sorted(remaining, key=lambda x: x.get("publication_year") or 0, reverse=True), recent_quota)
    remaining = [item for item in works if str(item.get("id") or id(item)) not in used]
    random.Random(42).shuffle(remaining)
    take(remaining, random_quota)
    remaining = [item for item in works if str(item.get("id") or id(item)) not in used]
    take(sorted(remaining, key=lambda x: x.get("cited_by_count") or 0, reverse=True), limit)
    return selected[:limit]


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

    batch = CitationBatch()
    seen: set[tuple[str, str]] = set()

    for paper in papers:
        openalex_ids = paper.external_ids.get("openalex") or []
        if not openalex_ids:
            batch.notes.append(f"{paper.paper_id} 没有 OpenAlex ID，跳过引用检索")
            continue

        fetch_limit = limit * 3 if config.run.selection.candidate_strategy == "mixed" else limit
        works = openalex.list_citing_works(
            openalex_ids[0],
            from_year=start_year,
            to_year=end_year,
            per_page=min(100, max(fetch_limit, 1)),
            max_pages=max(1, ceil(fetch_limit / min(100, max(fetch_limit, 1)))),
        )
        works = _select_citation_works(
            works,
            limit=limit,
            strategy=config.run.selection.candidate_strategy,
            relevance_quota=config.run.selection.candidate_relevance,
            cited_quota=config.run.selection.candidate_cited,
            recent_quota=config.run.selection.candidate_recent,
            random_quota=config.run.selection.candidate_random,
            target_title=paper.title,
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
