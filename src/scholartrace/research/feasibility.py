"""选篇前的低成本全文可行性预探测。

只做两件事：统计一篇候选代表作在 Semantic Scholar 引用边中带开放全文链接的
引用论文数；对其中少量引用论文真正下载、解析并做首页标题冲突检查，用成功
比例估计正式阶段能否满足 ``min_documents_per_paper``。探测结果只作选篇依据，
不写入正式证据/文档集合。
"""

from __future__ import annotations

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
    provider_errors: list[str] = Field(default_factory=list)
    estimated_download_rate: float | None = None
    feasibility_status: str = "unknown"
    observation_ids: list[str] = Field(default_factory=list)
    reason: str = ""


def _citing_id(edge: dict) -> str:
    citing = edge.get("citingPaper") or {}
    return str(citing.get("paperId") or citing.get("externalIds", {}).get("DOI") or citing.get("title") or "")


def _urls(citing: dict) -> list[str]:
    urls: list[str] = []
    oa = citing.get("openAccessPdf") or {}
    if oa.get("url"):
        urls.append(str(oa["url"]))
    ids = citing.get("externalIds") or {}
    arxiv = str(ids.get("ArXiv") or "")
    if arxiv:
        urls.append(f"https://arxiv.org/pdf/{arxiv}")
    doi = str(ids.get("DOI") or "")
    if doi.lower().startswith("10.18653/v1/"):
        urls.append(f"https://aclanthology.org/{doi.split('/')[-1]}.pdf")
    return list(dict.fromkeys(url for url in urls if url.startswith("http")))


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


def _probe_one(ctx, paper_id: str, citing_id: str, url: str, title: str) -> tuple[bool, str, str]:
    """下载并解析一篇探测引用；返回 (有效, 错误, 命中 URL)。"""

    filename = f"probe_{paper_id.replace(':', '_')[:48]}_{citing_id.replace(':', '_')[:32]}.pdf"
    try:
        path, _ = download_pdf(url, ctx.pdf_dir, filename=filename, timeout=15.0, max_retries=0)
        pages = extract_pages(path)
        if not pages:
            return False, "PDF 无可解析正文", url
        if pdf_title_conflict(title, pages[0].text):
            return False, "PDF 首页与引用论文标题严重不符", url
        return True, "", url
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
    if limit:
        chosen = linked[:limit]
        with ThreadPoolExecutor(max_workers=min(4, limit)) as pool:
            futures = [
                pool.submit(_probe_one, ctx, paper.paper_id, _citing_id({"citingPaper": row}), url,
                            str(row.get("title") or ""))
                for row, url in chosen
            ]
            for future in futures:
                attempts += 1
                ok, error, _ = future.result()
                if ok:
                    valid += 1
                elif error:
                    errors.append(error)
    estimated = round((valid + 1) / (attempts + 2), 4) if attempts else None
    if required == 0 or valid >= required:
        status = "feasible"
        reason = f"已探测 {valid}/{attempts} 篇有效全文，达到每篇最低 {required} 篇"
    elif estimated is not None and estimated >= fs_settings.min_success_probability and len(linked) >= required:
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
    return PaperFeasibility(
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
    stats: dict[str, dict] = {}
    eligible = []
    fs = settings.feasibility
    pool = list(papers[: fs.candidate_pool_size])
    if fs.allow_pool_expansion:
        pool = list(papers)
    goal = target or 1
    for paper in pool:
        key = paper_key(paper)
        if not key:
            stats[paper.paper_id] = {"feasibility_status": "unknown", "reason": "缺少可用的 Semantic Scholar 标识"}
            continue
        try:
            edges = ctx.semantic_scholar.paper_citations(key, limit=min(500, settings.candidates_per_paper * 6))
        except ProviderError as exc:
            stats[paper.paper_id] = {"error": exc.status, "feasibility_status": "unknown",
                                     "reason": f"Semantic Scholar 检索失败：{exc.status}"}
            continue
        ctx.live_edges[paper.paper_id] = edges
        row = probe_paper(ctx, paper, settings, edges)
        stats[paper.paper_id] = row.model_dump(mode="json")
        if row.feasibility_status in {"feasible", "likely"}:
            eligible.append(paper)
            if len(eligible) >= goal:
                break
    return eligible, stats
