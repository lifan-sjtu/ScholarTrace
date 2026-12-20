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
from ..providers import OpenAlexClient, ProviderError, SemanticScholarClient, short_id
from ..providers.opencitations import citation_links, enrich_links
from ..schemas import Citation, Paper, ReferenceStatus

CITING_WORK_FIELDS = "id,doi,title,publication_year,cited_by_count,authorships,primary_location,type"


def slim_citing_work(work: dict[str, Any]) -> dict[str, Any]:
    raw_id = str(work.get("id") or "")
    source = str(work.get("_source") or "openalex")
    openalex_id = short_id(raw_id)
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
                "s2_id": person.get("s2_id"),
                "institutions": list(dict.fromkeys(institutions)),
            }
        )
    venue = ((work.get("primary_location") or {}).get("source") or {}).get("display_name")
    return {
        "paper_id": raw_id if source == "semantic_scholar" else f"openalex:{openalex_id}",
        "title": str(work.get("title") or "").strip(),
        "year": work.get("publication_year"),
        "doi": doi,
        "venue": venue,
        "primary_location": {"pdf_url": (work.get("primary_location") or {}).get("pdf_url")},
        "sources": work.get("_sources", [source]),
        "citation_count": work.get("cited_by_count"),
        "authors": authors,
        "incomplete_byline": work.get("_incomplete_byline", False) or len(authors) != len(work.get("authorships") or []),
    }


@dataclass
class CitationBatch:
    citations: list[Citation] = field(default_factory=list)
    citing_works: list[dict[str, Any]] = field(default_factory=list)
    per_paper: dict[str, int] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    source_counts: dict[str, int] = field(default_factory=dict)
    deduplicated_count: int = 0
    stats: dict[str, dict] = field(default_factory=dict)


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
        return sorted(works, key=lambda w: w.get("cited_by_count") or 0, reverse=True)[:limit]
    target_tokens = _title_tokens(target_title)
    used: set[str] = set()
    selected: list[dict[str, Any]] = []

    def take(items: list[dict[str, Any]], quota: int) -> None:
        if quota <= 0:
            return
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


def name_key(name):
    from .author_resolution import normalise

    return normalise(name).replace(" ", "")


def align_authors(left, right):
    """Use only complete, unambiguous, ordered bylines on the same work."""
    def canonical(n):
        parts = n.split(",")
        return name_key(" ".join(reversed(parts)) if len(parts) == 2 else n)

    keys = [canonical(n) for n in left]
    if not keys or len(set(keys)) != len(keys) or "" in keys:
        return []
    if keys != [canonical(a.get("name") or "") for a in right]:
        return []
    ids = [str(a.get("authorId") or "") for a in right]
    return ids if all(ids) and len(set(ids)) == len(ids) else []


def compatible_name(left, right):
    if name_key(left) == name_key(right):
        return bool(name_key(left))
    a, b = (re.findall(r"[^\W_]+", n.casefold()) for n in (left, right))
    if min(len(a), len(b)) < 2 or a[-1] != b[-1]:
        return False
    if len(a) != len(b):
        longer, shorter = sorted((a, b), key=len, reverse=True)
        return (len(shorter) == 2 and longer[0] == shorter[0] and len(shorter[0]) > 1
                and all(len(part) == 1 for part in longer[1:-1]))
    return all(x == y or min(len(x), len(y)) == 1 and x[0] == y[0]
               for x, y in zip(a[:-1], b[:-1], strict=True))


def confirmed_byline(paper, metadata):
    """Allow a partial name only at a unique position in an independently matched work."""
    doi = (metadata.get("externalIds") or {}).get("DOI") or ""
    if not doi or doi.casefold() != (paper.doi or "").casefold() or name_key(
            metadata.get("title") or "") != name_key(paper.title):
        return []
    rows = metadata.get("authors") or []
    if len(rows) != len(paper.authors) or len(rows) < 3 or paper.incomplete_byline:
        return []
    names = [r.get("name") or "" for r in rows]
    ids = [str(r.get("authorId") or "") for r in rows]
    if not all(ids) or len(set(ids)) != len(ids):
        return []
    exact = 0
    for i, original in enumerate(paper.authors):
        if original.s2_id and original.s2_id != ids[i]:
            return []
        if [j for j, n in enumerate(names) if compatible_name(original.name, n)] != [i]:
            return []
        exact += int(name_key(original.name) == name_key(names[i]))
    return ids if exact >= max(2, len(rows) // 2) else []


def paper_key(paper):
    if (paper.doi or "").lower().startswith("10.18653/v1/"):
        acl = paper.doi.split("/")[-1]
        return "ACL:" + (acl.upper() if re.fullmatch(r"[a-zA-Z]\d\d-\d+", acl) else acl)
    if paper.external_ids.get("arxiv"):
        return "ARXIV:" + paper.external_ids["arxiv"][0]
    return "DOI:" + paper.doi if paper.doi else (paper.external_ids.get("semantic_scholar") or [None])[0]


def attach_byline(work, authors):
    people = [(a.get("author") or {}) for a in work.get("authorships") or []]
    ids = align_authors([a.get("display_name") or "" for a in people], authors)
    for person, sid in zip(people, ids, strict=False):
        person["s2_id"] = sid


def team_relation(paper: Paper, work: dict, target_id: str | None, target_orcid: str | None):
    """Compare bylines on this edge. Missing IDs and name collisions cannot prove independence."""
    from .author_resolution import normalise

    original = {a.author_id for a in paper.authors if a.author_id}
    authors = work.get("authors") or []
    citing = {a["author_id"] for a in authors if a.get("author_id")}
    shared = sorted(original & citing)
    if target_id in citing or (target_orcid and any(short_id(a.get("orcid") or "") == short_id(target_orcid) for a in authors)):
        return "target_author", shared
    original_s2 = {a.s2_id for a in paper.authors if a.s2_id}
    citing_s2 = {a["s2_id"] for a in authors if a.get("s2_id")}
    overlap = original_s2 & citing_s2
    shared.extend(sorted("s2:" + sid for sid in overlap))
    if any(a.author_id == target_id and a.s2_id in overlap for a in paper.authors):
        return "target_author", shared
    if shared:
        return "shared_author", shared

    def key(name):
        return tuple(sorted(normalise(name).split()))

    names = {key(a.name) for a in paper.authors}
    complete_oa = len(original) == len(paper.authors) and len(citing) == len(authors)
    complete_s2 = len(original_s2) == len(paper.authors) and len(citing_s2) == len(authors)
    if (not authors or paper.incomplete_byline or target_id not in original
            or not (complete_oa or complete_s2) or len(authors) >= 100 or len(paper.authors) >= 100
            or any(key(a["name"]) in names or name_key(a["name"]) in {name_key(b.name) for b in paper.authors}
                   for a in authors)
            or any(compatible_name(a["name"], b.name) for a in authors for b in paper.authors)
            or work.get("incomplete_byline")):
        return "unknown", []
    return "disjoint", []


def intent_signal(edge):
    """Only a retrieval feature. Never supply graph labels to the PDF classifier."""
    contexts = edge.get("contextsWithIntent") or []
    actions = re.compile(r"\b(?:we|our (?:model|approach|method))\s+(?:also |further )?"
                         r"(?:adopt|use|follow|extend|implement|build on|incorporate|employ)\b", re.I)
    if any(actions.search(item.get("context") or "") for item in contexts):
        return "action"
    intents = list(edge.get("intents") or [])
    for item in contexts:
        intents.extend(item.get("intents") or [])
    if any(str(i).lower() in {"methodology", "method"} for i in intents):
        return "methodology"
    return "influential" if edge.get("isInfluential") else ""


def hydrate_byline(record, client):
    from .live_selection import norm, resolve

    doi = record.get("doi")
    if not doi:
        return
    oa = resolve(client, doi)
    if not oa or not norm(record.get("title")) or norm(oa.get("title")) != norm(record["title"]):
        return
    rows = oa.get("authorships") or []
    authors = record.get("_s2_authors") or []
    keys = [(a.get("author") or {}).get("display_name") or "" for a in rows]
    if align_authors(keys, authors):
        record["authorships"] = rows
        attach_byline(record, authors)
        record["_bridge"] = True


def collect_candidate_citations(
    papers: list[Paper],
    *,
    config: Config,
    openalex: OpenAlexClient,
    semantic_scholar: SemanticScholarClient | None = None,
    per_paper_limit: int | None = None,
    resolved_author=None,
    live_edges=None,
) -> CitationBatch:
    limit = per_paper_limit or config.run.selection.candidates_per_paper
    start_year = config.run.time_range.start_year
    end_year = config.run.time_range.end_year

    batch = CitationBatch()
    seen: set[tuple[str, str]] = set()

    selection = config.run.selection
    checks = {}
    for wid in selection.check_citing_ids:
        try:
            record = openalex.get_work(wid)
        except ProviderError:
            continue
        if short_id(record.get("id", "")) == wid:
            checks[wid] = record
    independent = getattr(selection, "independent_search", False)
    exhausted = getattr(openalex, "list_limited", False) is True
    for paper in papers:
        openalex_ids = paper.external_ids.get("openalex") or []
        if not openalex_ids:
            batch.notes.append(f"{paper.paper_id} 没有 OpenAlex ID，跳过引用检索")
            continue

        fetch_limit = limit * 3 if config.run.selection.candidate_strategy == "mixed" else limit
        oa_status = "skipped_after_429" if exhausted else "ok"
        works = []
        if not exhausted:
            try:
                works = openalex.list_citing_works(
                    openalex_ids[0], from_year=start_year, to_year=end_year,
                    per_page=min(100, max(fetch_limit, 1)),
                    max_pages=max(1, ceil(fetch_limit / min(100, max(fetch_limit, 1)))),
                )
            except ProviderError as exc:
                oa_status = f"HTTP {exc.status}"
                exhausted = exc.status == 429
        for record in checks.values():
            if openalex_ids[0] in {short_id(r) for r in record.get("referenced_works") or []}:
                works.append({**record, "_check": True})
        source_counts = {"openalex": len(works), "semantic_scholar": 0, "arxiv": 0}
        s2_works = []
        # Semantic Scholar provides a second citation graph. Merge it before
        # sampling so papers missing from OpenAlex can still be discovered.
        s2_status = "disabled"
        key = paper_key(paper)
        if semantic_scholar is not None:
            s2_status = "missing_identifier"
        if semantic_scholar is not None and key:
            try:
                s2_items = (live_edges or {}).get(paper.paper_id)
                if s2_items is None:
                    s2_items = semantic_scholar.paper_citations(key, limit=min(500, fetch_limit * 2))
                s2_status = "ok"
                source_counts["semantic_scholar"] = len(s2_items)
                for item in s2_items:
                    citing = item.get("citingPaper") if isinstance(item.get("citingPaper"), dict) else item
                    if not citing or not citing.get("paperId") or not citing.get("title"):
                        continue
                    if citing.get("year") and not max(start_year, paper.year or start_year) <= citing["year"] <= end_year:
                        continue
                    ext = citing.get("externalIds") or {}
                    url = (citing.get("openAccessPdf") or {}).get("url")
                    if ext.get("ArXiv") and "arxiv" in config.run.sources:
                        url = "https://arxiv.org/pdf/" + ext["ArXiv"]
                    elif ext.get("ACL"):
                        url = "https://aclanthology.org/" + ext["ACL"] + ".pdf"
                    s2_works.append({
                        "id": f"s2:{citing.get('paperId') or ''}",
                        "doi": ext.get("DOI"),
                        "title": citing.get("title"),
                        "publication_year": citing.get("year"),
                        "cited_by_count": citing.get("citationCount") or 0,
                        "authorships": [{"author": {"display_name": a.get("name"), "s2_id": a.get("authorId")}} for a in citing.get("authors") or []],
                        "primary_location": {"pdf_url": item.get("_tested_url") or url},
                        "_source": "semantic_scholar",
                        "_tested_url": item.get("_tested_url"),
                        "_signal": item.get("_probe_hint", "") if independent else "",
                        "_s2_authors": citing.get("authors") or [],
                    })
            except Exception as exc:  # noqa: BLE001 - optional source
                s2_status = f"HTTP {exc.status}" if getattr(exc, "status", None) else type(exc).__name__
                batch.notes.append(f"Semantic Scholar 召回失败：{type(exc).__name__}")

        signal_status = "disabled"
        if independent and s2_works and hasattr(semantic_scholar, "paper_citation_contexts"):
            try:
                edges = semantic_scholar.paper_citation_contexts(key, limit=min(500, len(s2_works)))
                signals = {str((e.get("citingPaper") or {}).get("paperId")): intent_signal(e) for e in edges}
                for row in s2_works:
                    row["_signal"] = signals.get(row["id"].removeprefix("s2:")) or row["_signal"]
                signal_status = "ok"
            except ProviderError as exc:
                signal_status = f"HTTP {exc.status}"
        oc_status, oc_raw = "disabled", 0
        if "opencitations" in config.run.sources and paper.doi:
            try:
                oc_raw, links = citation_links(paper.doi)
                # When both lists fail, use more of the independently verified
                # OpenCitations links, bounded by the per-target candidate budget.
                quota = min(120, max(30, limit)) if oa_status != "ok" and s2_status != "ok" else 30
                extra = enrich_links(links, openalex, {short_id(w["id"]) for w in works}, limit=quota)
                source_counts["opencitations"] = len(extra)
                works.extend(extra)
                oc_status = "ok"
            except ProviderError as exc:
                oc_status = f"HTTP {exc.status}"
        for work in works:
            loc = work.get("primary_location") or {}
            pdf = next((loc["pdf_url"] for loc in work.get("locations") or [] if loc.get("pdf_url")), None)
            if not loc.get("pdf_url") and pdf:
                work["primary_location"] = {**loc, "pdf_url": pdf}
        works = [w for w in works if not w.get("publication_year") or max(start_year, paper.year or start_year) <= w["publication_year"] <= end_year]
        works.extend(s2_works)
        if semantic_scholar and key and hasattr(semantic_scholar, "paper_authors"):
            try:
                ids = align_authors([a.name for a in paper.authors], semantic_scholar.paper_authors(key))
                for author, sid in zip(paper.authors, ids, strict=False):
                    author.s2_id = sid
            except ProviderError:
                pass
            if independent and paper.doi and not all(a.s2_id for a in paper.authors):
                try:
                    metadata = semantic_scholar.get_paper("DOI:" + paper.doi, fields="authors,title,externalIds")
                    ids = confirmed_byline(paper, metadata)
                    for author, sid in zip(paper.authors, ids, strict=False):
                        author.s2_id = sid
                except ProviderError:
                    pass
            for record in works:
                if record.get("_check") and record.get("doi"):
                    try:
                        doi = record["doi"].removeprefix("https://doi.org/")
                        meta = semantic_scholar.get_paper("DOI:" + doi, fields="title,authors,externalIds")
                        if name_key(meta["title"]) == name_key(record["title"]):
                            attach_byline(record, meta.get("authors") or [])
                    except (ProviderError, KeyError):
                        pass
        # Deduplicate within each citation graph first, then across graphs.
        unique = {}
        aliases = {}
        within = cross = 0
        for item in works:
            source = item.get("_source", "openalex")
            uid = item.get("id")
            if not uid:
                continue
            doi = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:)", "", (item.get("doi") or "").lower().strip())
            title = re.sub(r"[\W_]", "", (item.get("title") or "").casefold())
            authors = item.get("authorships") or []
            first = ((authors[0].get("author") or {}).get("display_name") or "") if authors else ""
            keys = [("id", uid)]
            if doi:
                keys.append(("doi", doi))
            url = (item.get("primary_location") or {}).get("pdf_url") or ""
            arxiv = re.search(r"arxiv\.org/(?:abs|pdf)/(\d{4}\.\d{4,5})", url, re.I)
            if arxiv:
                keys.append(("arxiv", arxiv[1]))
            if title and first and item.get("publication_year"):
                keys.append(("title", title, first.casefold(), item["publication_year"]))
            match = next((aliases[k] for k in keys if k in aliases), None)
            if match is None:
                match = {**item, "_sources": [source]}
                unique[uid] = match
            elif source in match["_sources"]:
                within += 1
                if item.get("_check"):
                    match["_check"] = True
            else:
                cross += 1
                match["_sources"].append(source)
                if item.get("_signal"):
                    match["_signal"] = item["_signal"]
                if item.get("_s2_authors"):
                    attach_byline(match, item["_s2_authors"])
                if item.get("_tested_url") and name_key(item.get("title") or "") == name_key(match.get("title") or ""):
                    match["_tested_url"] = item["_tested_url"]
                    match["primary_location"] = item["primary_location"]
                if not (match.get("primary_location") or {}).get("pdf_url"):
                    match["primary_location"] = item.get("primary_location") or {}
            for alias in keys:
                aliases.setdefault(alias, match)
        batch.deduplicated_count += within + cross
        batch.stats[paper.paper_id] = {
            "openalex_status": oa_status, "opencitations_status": oc_status, "opencitations_links": oc_raw,
            "s2_byline": bool(paper.authors) and all(a.s2_id for a in paper.authors),
            "s2_key": paper_key(paper), "checked_ids": [short_id(w["id"]) for w in works if w.get("_check")],
            "raw": source_counts, "s2_status": s2_status, "within": within, "cross": cross,
            "filtered": sum(source_counts.values()) - within - cross - len(unique),
            "unique": len(unique),
        }
        works = list(unique.values())
        if independent and hasattr(openalex, "get_work_by_doi"):
            from concurrent.futures import ThreadPoolExecutor

            missing = [w for w in works if w.get("_source") == "semantic_scholar" and w.get("doi")
                       and (w.get("primary_location") or {}).get("pdf_url")]
            tokens = _title_tokens(paper.title)
            missing.sort(key=lambda w, tokens=tokens: (not w.get("_signal"), -len(_title_tokens(w["title"]) & tokens)))
            with ThreadPoolExecutor(max_workers=3) as pool:
                list(pool.map(lambda w: hydrate_byline(w, openalex), missing[:24]))
        batch.stats[paper.paper_id].update(signal_status=signal_status,
                                           probe_signals=sum(str(w.get("_signal")).startswith("probe_") for w in works),
                                           signals=sum(bool(w.get("_signal")) for w in works),
                                           bridged=sum(bool(w.get("_bridge")) for w in works))
        target_id = config.target.openalex_id or getattr(resolved_author, "author_id", None)
        if target_id:
            target_id = "openalex:" + short_id(target_id.removeprefix("openalex:"))
        for work in works:
            slim = slim_citing_work(work)
            work["_team"], work["_shared"] = team_relation(
                paper, slim, target_id, config.target.orcid or getattr(resolved_author, "orcid", None)
            )
        checked = [w for w in works if w.get("_check")]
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
        if independent:
            # Carry validated versions through the mixed sample without bypassing LLM selection.
            tested = [w for w in unique.values() if w.get("_tested_url") and not w.get("_check")]
            works = tested + [w for w in works if not w.get("_tested_url")]
        works = (checked + [w for w in works if not w.get("_check")])[:limit]
        if config.run.selection.candidate_strategy == "mixed":
            # Keep all strata, prioritize accessible non-overlapping bylines for the PDF queue.
            tokens = _title_tokens(paper.title)

            def priority(w, tokens=tokens):
                title = w.get("title") or ""
                overlap = len(tokens & _title_tokens(title))
                return (
                    not w.get("_check"),
                    w["_team"] in {"shared_author", "target_author"},
                    not (w.get("primary_location") or {}).get("pdf_url"),
                    independent and not w.get("_tested_url"),
                    independent and w["_team"] != "disjoint",
                    {"action": 0, "methodology": 1, "probe_method": 1, "influential": 2,
                     "probe_linked": 3}.get(w.get("_signal"), 4),
                    not w.get("_tested_url"),
                    not re.search(r"arxiv\.org/pdf|aclanthology\.org", (w.get("primary_location") or {}).get("pdf_url") or "", re.I),
                    not re.search(r"arxiv\.org/pdf|aclanthology\.org|\.pdf($|\?)", (w.get("primary_location") or {}).get("pdf_url") or "", re.I),
                    bool(re.search(r"\b(survey|review)\b", title, re.I)),
                    not (overlap >= 3 and re.search(r"\b(?:syntax|syntactic|semantic|attention)\b", title, re.I)),
                    -(overlap + int(w["_team"] == "disjoint")),
                    w["_team"] != "disjoint",
                )

            works.sort(key=priority)
        picked = 0
        for work in works[:limit]:
            raw_id = str(work.get("id") or "")
            citing_id = f"openalex:{short_id(raw_id)}" if raw_id.startswith("https://openalex.org/") or raw_id.startswith("W") else f"s2:{raw_id.removeprefix('s2:')}"
            key = (paper.paper_id, citing_id)
            if key in seen:
                continue
            seen.add(key)
            batch.citations.append(
                Citation(
                    citation_id=f"cit-{len(batch.citations) + 1:04d}",
                    cited_paper_id=paper.paper_id,
                    citing_paper_id=citing_id,
                    source=str(work.get("_source") or "openalex"),
                    citing_title=work.get("title") or "",
                    retrieval_signal=work.get("_signal", ""),
                    team_relation=work["_team"], shared_author_ids=work["_shared"],
                    reference_status=ReferenceStatus.UNKNOWN,
                )
            )
            batch.citing_works.append(slim_citing_work(work))
            picked += 1
        batch.stats[paper.paper_id]["selected"] = picked
        batch.per_paper[paper.paper_id] = picked
        for source, count in source_counts.items():
            batch.source_counts[source] = batch.source_counts.get(source, 0) + count

    batch.notes.append(
        f"抽样规则：每篇代表作按 {config.run.selection.candidate_strategy} 策略取至多 {limit} 篇后续论文（{start_year}–{end_year}），"
        "引用用途与倾向尚未核验（reference_status=unknown）。"
    )
    batch.notes.append(
        "来源统计：" + ", ".join(f"{key}={value}" for key, value in batch.source_counts.items())
        + f"；合计去重 {batch.deduplicated_count} 条；最终候选 {len(batch.citations)} 条。"
    )
    return batch
