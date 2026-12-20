"""选篇前的低成本全文可行性预探测。

抽样检查开放全文供给、题名一致性、引用定位与署名完整度。用下载成功
比例估计正式阶段能否满足 ``min_documents_per_paper``。探测结果只作选篇依据，
不写入正式证据/文档集合。
"""

from __future__ import annotations

import hashlib
import re
from concurrent.futures import ThreadPoolExecutor

from pydantic import BaseModel, ConfigDict, Field

from ..providers import ProviderError
from .fulltext import download_pdf, extract_pages, pdf_title_conflict


class PaperFeasibility(BaseModel):
    model_config = ConfigDict(extra="ignore")

    paper_id: str
    unique_citing_papers: int = 0
    open_fulltext_candidates: int = 0
    probe_attempts: int = 0
    valid_documents: int = 0
    quality: dict = Field(default_factory=dict)
    provider_errors: list[str] = Field(default_factory=list)
    estimated_download_rate: float | None = None
    feasibility_status: str = "unknown"
    observation_ids: list[str] = Field(default_factory=list)
    reason: str = ""


def _citing_id(edge: dict) -> str:
    citing = edge.get("citingPaper") or {}
    return str(citing.get("paperId") or (citing.get("externalIds") or {}).get("DOI") or citing.get("title") or "")


def _urls(citing: dict) -> list[str]:
    urls: list[str] = []
    oa = citing.get("openAccessPdf") or {}
    if oa.get("url"):
        urls.append(str(oa["url"]))
    ids = citing.get("externalIds") or {}
    if ids.get("ACL"):
        urls.append(f"https://aclanthology.org/{ids['ACL']}.pdf")
    arxiv = str(ids.get("ArXiv") or "")
    if arxiv:
        urls.append(f"https://arxiv.org/pdf/{arxiv}")
    doi = str(ids.get("DOI") or "")
    if doi.lower().startswith("10.18653/v1/"):
        urls.append(f"https://aclanthology.org/{doi.split('/')[-1]}.pdf")
    urls = list(dict.fromkeys(url for url in urls if url.startswith("http")))
    return sorted(urls, key=lambda u: not u.startswith(("https://aclanthology.org/", "https://arxiv.org/")))


def open_citing_ids(edges: list[dict] | None) -> set[str]:
    """Return citing-paper IDs that expose at least one downloadable full-text URL."""

    result: set[str] = set()
    for edge in edges or []:
        citing = edge.get("citingPaper") or {}
        if _urls(citing):
            cid = _citing_id(edge)
            if cid:
                result.add(cid)
    return result


def inspect_body(paper, pages):
    from ..tools.builtin import _marker_mentions, _match_reference_entry
    from .fulltext import PageText, citation_needles, find_mentions

    surname = paper.authors[0].name.split()[-1] if paper.authors else None
    ref = _match_reference_entry(pages, paper.title, surname, paper.year, paper.doi)
    body = []
    for page in pages:
        part = re.split(r"(?i)\b(?:references|bibliography)\b", page.text, maxsplit=1)
        body.append(PageText(page.page, part[0]))
        if len(part) > 1:
            break
    needles = citation_needles(paper.title, first_author_surname=surname, year=paper.year)
    hits = find_mentions(body, needles)
    if ref:
        hits.extend(_marker_mentions(body, ref["marker"]))
    method = any(re.search(r"\b(?:use[ds]?|adopt\w*|extend\w*|implement\w*|follow\w*|build on|experiment\w*)\b",
                           m.quote, re.I) for m in hits)
    return dict(reference=bool(ref), body_hint=bool(hits), linked_hint=bool(ref and hits),
                method_hint=bool(ref and method))


def _probe_one(ctx, paper, citing_id, url, title):
    """单次探测只返回可行性线索，不写入正式证据。"""
    paper_id = paper.paper_id

    token = hashlib.sha256(f"{paper_id}|{citing_id}|{url}".encode()).hexdigest()[:32]
    filename = f"probe_{token}.pdf"
    try:
        path, digest = download_pdf(url, ctx.pdf_dir, filename=filename, timeout=15.0, max_retries=0)
        pages = extract_pages(path)
        if not pages:
            return False, "PDF 无可解析正文", url
        if pdf_title_conflict(title, pages[0].text):
            return False, "PDF 首页与引用论文标题严重不符", url
        if hasattr(ctx, "probe_files"):
            ctx.probe_files[url] = (path, digest)
        try:
            return True, "", inspect_body(paper, pages)
        except Exception as exc:
            return True, "", {"inspection_error": type(exc).__name__}
    except ProviderError as exc:
        return False, str(exc)[:160], url
    except Exception as exc:  # noqa: BLE001 - 单篇探测失败不影响其它引用
        return False, f"探测异常：{exc}"[:160], url


def probe_paper(ctx, paper, settings, edges: list[dict] | None = None) -> PaperFeasibility:
    """探测一篇代表作；不抛异常，失败原因写入 provider_errors。"""

    fs_settings = settings.feasibility
    if edges is None:
        edges = (getattr(ctx, "live_edges", None) or {}).get(paper.paper_id, [])
    citing_rows: list[dict] = []
    seen: set[str] = set()
    for edge in edges or []:
        citing = edge.get("citingPaper") or {}
        cid = _citing_id(edge)
        years = getattr(getattr(getattr(ctx, "config", None), "run", None), "time_range", None)
        year = citing.get("year")
        if year and (year < (paper.year or 0) or years and not years.start_year <= year <= years.end_year):
            continue
        if not cid or cid in seen:
            continue
        seen.add(cid)
        citing_rows.append(citing)
    # 先被引多的引用论文，优先作为样本。
    citing_rows.sort(key=lambda item: int(item.get("citationCount") or 0), reverse=True)
    linked = [(row, _urls(row)[0]) for row in citing_rows if _urls(row)]
    required = max(0, int(settings.min_documents_per_paper))
    limit = min(int(fs_settings.probe_per_paper), len(linked))

    errors: list[str] = []
    valid = 0
    attempts = 0
    samples = []
    if limit:
        # Interleave highly cited and recent documents, without sampling by sentiment.
        recent = sorted(linked, key=lambda t: t[0].get("year") or 0, reverse=True)
        chosen = []
        for pair in zip(linked, recent, strict=True):
            for entry in pair:
                if entry not in chosen and len(chosen) < limit:
                    chosen.append(entry)
            if len(chosen) == limit:
                break
        # 小批量下载，达到最低覆盖数就停止，避免预探测一次性抓取全部链接。
        stop = False
        index = 0
        with ThreadPoolExecutor(max_workers=min(4, limit)) as pool:
            while index < len(chosen):
                want = required - valid if required > 0 else limit
                batch_size = max(1, min(4, want, limit))
                batch = chosen[index:index + batch_size]
                index += len(batch)
                futures = [
                    pool.submit(_probe_one, ctx, paper, _citing_id({"citingPaper": row}), url,
                                str(row.get("title") or ""))
                    for row, url in batch
                ]
                for future, (row, _url) in zip(futures, batch, strict=True):
                    attempts += 1
                    ok, error, info = future.result()
                    authors = row.get("authors") or []
                    ids = {a.get("authorId") for a in authors if a.get("authorId")}
                    samples.append(dict(id=row.get("paperId"), valid=ok,
                                        citing_ids_complete=bool(authors and len(ids) == len(authors)),
                                        **(info if isinstance(info, dict) else {})))
                    if ok:
                        valid += 1
                    elif error:
                        errors.append(error)
                    if required > 0 and valid >= required:
                        stop = True
                        break
                if stop:
                    break
    estimated = round((valid + 1) / (attempts + 2), 4) if attempts else None
    if required >= 15 and fs_settings.probe_per_paper >= required and valid < required:
        status = "insufficient"
        reason = f"实测 {valid}/{attempts} 篇，未证实满足最低 {required} 篇"
    elif required == 0 or valid >= required:
        status = "feasible"
        reason = f"已探测 {valid}/{attempts} 篇有效全文，达到每篇最低 {required} 篇"
    elif (required > limit and valid >= 2 and estimated is not None
          and valid + (len(linked) - attempts) * estimated >= required):
        status = "likely"
        reason = f"样本 {valid}/{attempts}，其余 {len(linked)-attempts} 条按平滑下载率推算可达 {required}，须正式核查"
    elif (estimated is not None and estimated >= fs_settings.min_success_probability
          and valid + len(linked) - attempts >= required):
        status = "likely"
        reason = f"探测成功率 {estimated:.2f}，开放链接 {len(linked)} 条"
    elif not linked:
        status = "insufficient"
        reason = "没有带开放全文链接的引用论文"
    else:
        status = "insufficient"
        reason = f"已探测 {valid}/{attempts} 篇有效全文，低于每篇最低 {required} 篇"
    if errors and status == "feasible":
        reason = f"{reason}；部分探测失败：{errors[0]}"
    hints = {s["id"]: ("probe_method" if s.get("method_hint") else "probe_linked")
             for s in samples if s["id"] and s.get("linked_hint")}
    for edge in edges or []:
        sid = (edge.get("citingPaper") or {}).get("paperId")
        if sid and any(s["id"] == sid and s["valid"] for s in samples):
            edge["_tested_url"] = _urls(edge["citingPaper"])[0]
        if sid in hints:
            edge["_probe_hint"] = hints[sid]
    quality = {k: sum(bool(s.get(k)) for s in samples if s["valid"])
               for k in ("reference", "body_hint", "linked_hint", "method_hint", "citing_ids_complete", "inspection_error")}
    target = getattr(getattr(getattr(ctx, "config", None), "target", None), "openalex_id", None)
    quality["author_position"] = next((i for i, a in enumerate(paper.authors, 1)
                                       if a.author_id == f"openalex:{target}"), None)
    quality["original_ids_complete"] = bool(paper.authors and not paper.incomplete_byline and
                                            all(a.author_id for a in paper.authors))
    quality["samples"] = samples
    return PaperFeasibility(
        quality=quality,
        paper_id=paper.paper_id,
        unique_citing_papers=len(citing_rows),
        open_fulltext_candidates=len(linked),
        probe_attempts=attempts,
        valid_documents=valid,
        provider_errors=errors[:5],
        estimated_download_rate=estimated,
        feasibility_status=status,
        reason=reason,
    )


def probe_papers(ctx, papers, settings, *, target: int | None = None) -> tuple[list, dict[str, dict]]:
    """探测候选论文，返回 (可用论文, 统计)；目标达到后提前停止。"""

    from .citations import paper_key

    ctx.live_edges = getattr(ctx, "live_edges", {}) or {}
    ctx.probe_files = getattr(ctx, "probe_files", {})
    stats: dict[str, dict] = {}
    eligible = []
    fs = settings.feasibility
    pool = list(papers[: fs.candidate_pool_size])
    if fs.allow_pool_expansion:
        pool = list(papers)
    goal = target or 1
    retry = []
    for paper in pool:
        key = paper_key(paper)
        if not key:
            stats[paper.paper_id] = {"feasibility_status": "unknown", "reason": "缺少可用的 Semantic Scholar 标识"}
            continue
        try:
            edges = ctx.semantic_scholar.paper_citations(key, limit=min(500, settings.candidates_per_paper * 6))
        except ProviderError as exc:
            if exc.status == 429 and paper.paper_id not in retry and settings.min_documents_per_paper >= 15:
                retry.append(paper.paper_id)
                pool.append(paper)
            stats[paper.paper_id] = {"error": exc.status, "feasibility_status": "unknown",
                                     "reason": f"Semantic Scholar 检索失败：{exc.status}"}
            continue
        ctx.live_edges[paper.paper_id] = edges
        if settings.min_documents_per_paper >= 15 and len(open_citing_ids(edges)) < settings.min_documents_per_paper:
            stats[paper.paper_id] = {"feasibility_status": "insufficient", "reason": "开放链接不足最低全文要求"}
            continue
        row = probe_paper(ctx, paper, settings, edges)
        stats[paper.paper_id] = row.model_dump(mode="json")
        if getattr(ctx, "store", None) is not None:
            ctx.store.write_json("probe_progress.json", stats)
        if row.feasibility_status in {"feasible", "likely"}:
            eligible.append(paper)
            if len(eligible) >= goal:
                break
    return eligible, stats
