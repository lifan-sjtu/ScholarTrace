"""WP1 编排：作者消歧 → 代表作选择。"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..config import Config
from ..providers import HttpClient, OpenAlexClient, OrcidClient
from ..providers.openalex import OPENALEX_BASE
from ..providers.orcid import ORCID_BASE
from ..schemas import Author, Paper
from .author_resolution import Candidate, resolve_author, resolve_author_by_id
from .representatives import select_representatives


class DiscoveryError(RuntimeError):
    """无法完成作者/代表作发现（例如作者记录缺少 OpenAlex ID）。"""


@dataclass
class DiscoveryReport:
    author: Author
    candidates: list[Candidate] = field(default_factory=list)
    papers: list[Paper] = field(default_factory=list)
    requests: int = 0
    notes: list[str] = field(default_factory=list)


def discover_target(
    config: Config,
    *,
    limit: int | None = None,
    author_id: str | None = None,
    openalex: OpenAlexClient | None = None,
    orcid: OrcidClient | None = None,
) -> DiscoveryReport:
    counter = {"requests": 0}

    def count_request() -> None:
        counter["requests"] += 1

    own_openalex = openalex is None
    own_orcid = orcid is None
    if openalex is None:
        openalex = OpenAlexClient(HttpClient(base_url=OPENALEX_BASE, on_request=count_request))
    if orcid is None:
        orcid = OrcidClient(HttpClient(base_url=ORCID_BASE, on_request=count_request))

    try:
        if author_id:
            resolution = resolve_author_by_id(author_id, config.target, openalex=openalex, orcid=orcid)
        else:
            resolution = resolve_author(config.target, openalex=openalex, orcid=orcid)
        author = resolution.author
        notes = list(resolution.notes)

        openalex_ids = author.external_ids.get("openalex") or []
        if not openalex_ids:
            raise DiscoveryError(f"作者 {author.author_id} 缺少 OpenAlex ID，无法拉取论文列表")

        works = openalex.list_author_works(
            openalex_ids[0],
            from_year=config.run.time_range.start_year,
            to_year=config.run.time_range.end_year,
        )
        limit = limit or config.run.selection.representative_papers
        papers = select_representatives(
            works,
            limit=limit,
            start_year=config.run.time_range.start_year,
            end_year=config.run.time_range.end_year,
            author_id=author.author_id,
            exclude_paper_ids=config.run.selection.exclude_paper_ids,
        )
        notes.append(f"候选作品 {len(works)} 篇，按被引排序选出 {len(papers)} 篇代表作")
    finally:
        if own_openalex:
            openalex.close()
        if own_orcid:
            orcid.close()

    return DiscoveryReport(
        author=author,
        candidates=resolution.candidates,
        papers=papers,
        requests=counter["requests"],
        notes=notes,
    )
