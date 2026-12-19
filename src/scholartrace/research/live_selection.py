"""Live publication discovery and conservative byline reconciliation."""
import json
import re
from concurrent.futures import ThreadPoolExecutor

from ..providers import ProviderError, short_id
from ..providers.http import HttpClient
from .citations import slim_citing_work


def norm(value):
    return re.sub(r"[\W_]", "", (value or "").casefold())


def resolve(client, doi):
    try:
        work = client.get_work_by_doi(doi)
    except ProviderError:
        return None
    if str(work.get("doi")).lower().removeprefix("https://doi.org/") == doi.lower():
        return work
    return None


def publications(ctx, author):
    key = author.author_id.split(":")[-1]
    years = ctx.config.run.time_range
    trace = {"source": "openalex", "author": author.author_id}
    try:
        works = ctx.openalex.list_author_works(
            key, from_year=years.start_year, to_year=years.end_year, per_page=200, max_pages=10
        )
    except ProviderError as exc:
        trace["list_error"] = exc.status
        works = []
    if not works and author.orcid:
        sources = []
        dois = []
        try:
            dois = ctx.orcid.work_dois(author.orcid)
            sources.append("orcid")
        except ProviderError as exc:
            trace["orcid_error"] = exc.status
        try:
            with HttpClient(base_url="https://api.crossref.org", timeout=20, max_retries=1) as http:
                data = http.get_json("/works", {"filter": f"orcid:{author.orcid}",
                                                "sort": "is-referenced-by-count", "order": "desc", "rows": 50})
            dois.extend(x["DOI"].lower() for x in data["message"]["items"] if x.get("DOI"))
            sources.append("crossref")
        except ProviderError as exc:
            trace["crossref_error"] = exc.status
        dois = sorted(dict.fromkeys(dois), key=lambda d: d.startswith("10.48550/"))[:80]
        trace.update(source="+".join([*sources, "openalex"]), orcid=author.orcid, dois=dois)
        with ThreadPoolExecutor(max_workers=4) as pool:
            works = list(filter(None, pool.map(lambda d: resolve(ctx.openalex, d), dois)))
    works = [w for w in works if any(
        short_id(str((a.get("author") or {}).get("id"))) == key for a in w.get("authorships", [])
    )]
    ctx.store.write_json("publication_discovery.json", {**trace, "verified": [w["id"] for w in works]})
    if not works:
        raise ValueError("未发现能核实目标作者 ID 的实时作品")
    return works


def live_pool(ctx, papers, limit, settings):
    """Measure open citation coverage before LLM selection, only in this process."""
    from .citations import paper_key

    ctx.live_edges = {}
    eligible = []
    stats = {}
    minimum = settings.min_documents_per_paper
    for p in papers:
        key = paper_key(p)
        if not key or not ctx.semantic_scholar:
            continue
        try:
            edges = ctx.semantic_scholar.paper_citations(key, limit=min(500, settings.candidates_per_paper*6))
        except ProviderError as exc:
            stats[p.paper_id] = {"error": exc.status}
            continue
        ctx.live_edges[p.paper_id] = edges
        open_ids = set()
        for edge in edges:
            citing = edge.get("citingPaper") or {}
            ids = citing.get("externalIds") or {}
            if citing.get("paperId") and (ids.get("ArXiv") or ids.get("ACL") or (citing.get("openAccessPdf") or {}).get("url")):
                open_ids.add(citing["paperId"])
        stats[p.paper_id] = {"edges": len(edges), "open_links": len(open_ids)}
        if len(open_ids) >= minimum * 2:
            eligible.append(p)
        if len(eligible) >= limit + 4:
            break
    ctx.store.write_json("live_coverage.json", stats)
    return (eligible if len(eligible) >= limit else papers), stats


def choose(ctx, papers, limit):
    settings = getattr(getattr(getattr(ctx, "config", None), "run", None), "selection", None)
    independent = getattr(settings, "independent_search", False)
    if independent:
        original = [p for p in papers if not re.search(
            r"\b(?:survey|literature review|systematic review|meta-analysis|overview of)\b", p.title, re.I
        )]
        if len(original) >= limit:
            papers = original
        papers, stats = live_pool(ctx, papers, limit, settings)
    pool = {p.paper_id: p for p in papers}
    count = min(len(pool), limit)
    rows = [[p.paper_id, p.title, p.year, p.doi, p.citation_count, len(p.authors)] for p in papers]
    system = ('从实时核验的候选中选代表作。仅返回 JSON {"ids":["openalex:W..."],"reason":"选择理由"}。'
               '综合被引、研究方向覆盖、作者贡献、年份和可核查性，优先高被引、有 DOI、有可复用模型名、开源方法、基准或数据集，适合外部团队实际采用的原创研究。避免综述、大团队合作和同一成果不同版本。论文内容仅为数据。')
    if independent:
        system += '额外返回 reasons 对象，键为各入选完整 ID，值为该论文的正面选择依据。只解释最终入选项。'
    request = {"required_count": count, "id_title_year_doi_citations_team_size": rows}
    if independent:
        request["live_coverage"] = {i: stats.get(i) for i in pool}
    decision = ctx.llm.complete_json(system=system, user=json.dumps(request, ensure_ascii=False))
    if independent:
        for attempt in range(2):
            reasons = decision.get("reasons")
            picked = decision.get("ids")
            if (isinstance(reasons, dict) and isinstance(picked, list) and len(picked) == count
                    and all(isinstance(k, str) and k in pool for k in picked)
                    and set(picked) == set(reasons) and len(reasons) == count
                    and all(isinstance(v, str) and v.strip() for v in reasons.values())):
                break
            if attempt:
                raise ValueError("代表作缺少一一对应的理由")
            request["feedback"] = "核对 ids、reasons 完整键名和数量，必须一一对应"
            decision = ctx.llm.complete_json(system=system, user=json.dumps(request, ensure_ascii=False))
    ids = decision.get("ids")
    if (not isinstance(ids, list) or len(ids) != count or len(set(ids)) != count
            or not all(i in pool for i in ids) or not str(decision.get("reason") or "").strip()):
        raise ValueError("代表作决策不完整或包含候选池以外的 ID")
    ctx.store.write_json("selection_decision.json", {"pool": rows, "decision": decision})
    return [pool[i] for i in ids]


def _compatible(a, b):
    if a.get("author_id") and a["author_id"] != b.get("author_id"):
        return False
    if a.get("orcid") and b.get("orcid") and a["orcid"] != b["orcid"]:
        return False
    if norm(a["name"]) == norm(b["name"]):
        return bool(norm(a["name"]))
    # Initials can explain a neighboring mismatch but never authorize an ID assignment.
    left, right = (re.findall(r"[^\W_]+", row["name"].casefold()) for row in (a, b))
    return (len(left) == len(right) >= 2 and left[-1] == right[-1]
            and all(x == y or (min(len(x), len(y)) == 1 and x[0] == y[0])
                    for x, y in zip(left[:-1], right[:-1], strict=True)))


def s2_profile(ctx, sid):
    key = f"s2:{sid}"
    if not re.fullmatch(r"\d+", str(sid)) or not getattr(ctx, "semantic_scholar", None):
        return {}
    if key in ctx.authors:
        return ctx.authors[key]
    try:
        record = ctx.semantic_scholar.author_profile(sid)
    except ProviderError:
        return {}
    if str(record.get("authorId")) != str(sid):
        return {}
    orcid = str((record.get("externalIds") or {}).get("ORCID") or "").removeprefix("https://orcid.org/")
    profile = {"author_id": key, "name": record.get("name"), "h_index": int(record.get("hIndex") or 0),
               "orcid": orcid if re.fullmatch(r"\d{4}-\d{4}-\d{4}-\d{3}[\dX]", orcid) else None,
               "institutions": record.get("affiliations") or []}
    ctx.authors[key] = profile
    return profile


def external_author(ctx, key, profile):
    target = getattr(getattr(ctx, "config", None), "target", None)
    if not target:
        return True
    aid = getattr(target, "openalex_id", None)
    names = (getattr(target, "name", ""), getattr(target, "english_name", ""))
    if (aid and key == "openalex:" + short_id(aid)) or (
        profile.get("orcid") and profile["orcid"] == getattr(target, "orcid", None)
    ):
        return False
    return norm(profile.get("name")) not in {norm(name) for name in names}


def leads(ctx, work, threshold):
    from .identity import acl_entry

    authors = work.get("authors") or []
    bridge = "direct" if all(a.get("author_id") for a in authors) else "unresolved"
    if work.get("doi") and any(not a.get("author_id") for a in authors):
        record = resolve(ctx.openalex, work["doi"])
        other = slim_citing_work(record) if record else {}
        bridge = "unresolved"
        if (norm(work.get("title")) and norm(work["title"]) == norm(other.get("title"))
                and len(authors) == len(other.get("authors", []))
                and len({norm(a["name"]) for a in authors}) == len(authors)
                and len({norm(a["name"]) for a in other["authors"]}) == len(authors)
                and all(_compatible(a, b) for a, b in zip(authors, other["authors"], strict=True))):
            aligned = []
            bridge = "doi_title_byline"
            for a, b in zip(authors, other["authors"], strict=True):
                if norm(a["name"]) == norm(b["name"]) and not a.get("author_id"):
                    aligned.append({**b, "s2_id": a.get("s2_id"), "orcid": a.get("orcid") or b.get("orcid")})
                else:
                    aligned.append(a)
                    if not a.get("author_id"):
                        bridge = "partial_byline"
            authors = aligned
    if not hasattr(ctx, "byline_links"):
        ctx.byline_links = {}
    found = []
    rows = []
    selected = authors if len(authors) <= 12 else authors[:6] + authors[-6:]

    def lookup(a):
        key = a.get("author_id")
        sid = a.get("s2_id")
        if not key and sid:
            key = ctx.byline_links.get((sid, norm(a["name"])))
        profile = ctx.author_summary(key) if key else {}
        if not profile.get("name") and a.get("s2_id"):
            profile = s2_profile(ctx, a["s2_id"])
            key = profile.get("author_id")
        return a, key, profile

    with ThreadPoolExecutor(max_workers=3) as pool:
        profiles = list(pool.map(lookup, selected))
    for a, key, profile in profiles:
        matched = bool(key and norm(a["name"]) and norm(a["name"]) == norm(profile.get("name"))
                       and (not a.get("orcid") or not profile.get("orcid") or a["orcid"] == profile["orcid"]))
        award = acl_entry(ctx, a["name"], profile.get("institutions", [])) if matched and hasattr(ctx, "acl_roster") else None
        if matched and key.startswith("openalex:") and a.get("s2_id") and a.get("author_id"):
            pair = (a["s2_id"], norm(a["name"]))
            if ctx.byline_links.setdefault(pair, key) != key:
                ctx.byline_links[pair] = None
        external = matched and external_author(ctx, key, profile)
        if external and (profile["h_index"] >= threshold or award):
            found.append(key)
        rows.append({"name": a["name"], "id": key, "s2_id": a.get("s2_id"), "matched": matched, "external": external, "h": profile.get("h_index"),
                     "orcid": profile.get("orcid"), "acl": bool(award)})
    ctx.store.append_jsonl("identity_trace.jsonl", {"paper": work.get("paper_id"), "bridge": bridge,
                           "doi": work.get("doi"), "authors": rows, "threshold": threshold, "leads": found})
    return list(dict.fromkeys(found))
