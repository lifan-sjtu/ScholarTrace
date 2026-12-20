"""内置工具：把 TASK.md §8 的缺口—行动表接到真实数据源上。

设计：
- 工具通过 ``ToolContext`` 共享数据源、缓存与输出目录；
- 工具只返回“观察”（data），由控制器校验后合并进状态；
- 需要修改既有实体（分类、核验、撤回）时使用 data["updates"]，控制器负责
  以 patch 方式应用，工具不直接改状态；
- 没有工具上下文时退化为“不可用”，仍然产出可审计的失败结果。
"""

from __future__ import annotations

import hashlib
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from ..llm.base import LLMError
from ..providers import ProviderError
from ..providers.openalex import short_id
from ..research.author_resolution import (
    build_author,
    institution_aliases,
    matches_institution,
    name_score,
    resolve_author_by_id,
)
from ..research.citations import collect_candidate_citations, paper_key
from ..research.classify import citation_reference_count, classify_text
from ..research.fulltext import (
    Mention,
    PageText,
    citation_needles,
    detect_section_from_pdf,
    download_pdf,
    extract_pages,
    find_mentions,
    open_access_pdf,
    pdf_title_conflict,
)
from ..research.grobid import GROBID_URL, extract_references, match_target, parse_pdf
from ..research.guards import GuardSwitches, apply_guards
from ..research.identity import verify_scholar
from ..research.representatives import paper_from_openalex, select_representatives
from ..schemas import (
    Citation,
    CitationType,
    Claim,
    Document,
    Evidence,
    EvidenceGap,
    GapStatus,
    GapType,
    ParseStatus,
    ReferenceStatus,
    ScholarVerification,
    Sentiment,
    VerificationStatus,
    WorkflowStage,
)
from .base import ToolRegistry, ToolResult, ToolSpec
from .context import ToolContext

NO_CONTEXT = "not_implemented：工具未连接数据源上下文（请用 build_context 构造）"

_ALL_STAGES = tuple(WorkflowStage)


def _schema(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


def _max_seq(prefix: str, identifiers: list[str]) -> int:
    """从既有 ID 推断当前最大序号，保证新 ID 不与既有实体冲突。"""

    nums = [
        int(item[len(prefix) :])
        for item in identifiers
        if item.startswith(prefix) and item[len(prefix) :].isdigit()
    ]
    return max(nums, default=0)


def _gap(state: Any, gap_type: GapType, target_id: str, reason: str) -> dict[str, Any]:
    return EvidenceGap(
        gap_id=f"gap-{max(len(state.gaps), _max_seq('gap-', [item.gap_id for item in state.gaps])) + 1:03d}",
        target_id=target_id,
        type=gap_type,
        reason=reason,
        observation_ids=[],
        priority=1,
        status=GapStatus.EXHAUSTED,
        attempts=1,
    ).model_dump(mode="json")


def _s2_open_pdf(ctx: ToolContext, doi: str) -> str | None:
    """Semantic Scholar 的 openAccessPdf 兜底（很多 ACL 论文只有 S2 记录该链接）。"""
    try:
        record = ctx.semantic_scholar.get_paper(f"DOI:{doi}")
    except Exception:
        return None
    pdf = record.get("openAccessPdf") or {}
    return str(pdf.get("url") or "") or None


def _recover_pdf(ctx, paper_id, failed, filename):
    """Try one alternative linked to the same DOI or a normalized exact title."""
    from ..research.live_selection import norm

    work = ctx.works.get(paper_id) or {}
    doi = str(work.get("doi") or "").lower().removeprefix("https://doi.org/")
    title = norm(work.get("title"))
    alternatives = []
    if re.fullmatch(r"10\.18653/v1/[a-z0-9.-]+", doi):
        alternatives.append(f"https://aclanthology.org/{doi.split('/')[-1]}.pdf")
    if not set(alternatives) - {failed} and doi and ctx.semantic_scholar:
        try:
            s2 = ctx.semantic_scholar.get_paper("DOI:" + doi, fields="title,externalIds,openAccessPdf")
        except ProviderError:
            s2 = {}
        ids = s2.get("externalIds") or {}
        if title and norm(s2.get("title")) == title and str(ids.get("DOI")).lower() == doi:
            arxiv = str(ids.get("ArXiv") or "")
            if re.fullmatch(r"\d{4}\.\d{4,5}(?:v\d+)?", arxiv):
                alternatives.append(f"https://arxiv.org/pdf/{arxiv}")
            alternatives.append((s2.get("openAccessPdf") or {}).get("url"))
    for url in alternatives:
        if url and url.startswith("https://") and url != failed:
            return url, download_pdf(url, ctx.pdf_dir, filename=filename, timeout=20, max_retries=0)
    return None


def _s2_context_evidence(ctx: ToolContext, state: Any, citing_paper_id: str) -> list[dict[str, Any]]:
    """PDF 不可得时，用 Semantic Scholar citation contexts 补充引用语境。

    这些证据没有全文页码，只能标 ``insufficient``，不能进入正向结论；
    但能提高覆盖统计，并让分类器看到“引用论文在哪句话里提到了代表作”。
    同一篇引用论文可能同时引用多篇代表作，必须逐条引用关系处理。
    """

    s2 = getattr(ctx, "semantic_scholar", None)
    if s2 is None:
        return []
    existing = {(item.citation_id, item.quote) for item in state.evidence}
    results: list[dict[str, Any]] = []
    cites = [item for item in state.candidate_citations if item.citing_paper_id == citing_paper_id]
    work = ctx.works.get(citing_paper_id) or {}
    doi = str(work.get("doi") or "").lower()
    title = str(work.get("title") or "").lower()
    for cite in cites:
        target = next(
            (item for item in state.representative_papers if item.paper_id == cite.cited_paper_id),
            None,
        )
        if target is None:
            continue
        if target.paper_id not in ctx.s2_contexts:
            try:
                ctx.s2_contexts[target.paper_id] = s2.paper_citation_contexts(
                    paper_key(target), limit=100
                )
            except Exception:  # noqa: BLE001 - S2 限流/网络失败不应阻断主流程
                ctx.s2_contexts[target.paper_id] = []
        for entry in ctx.s2_contexts[target.paper_id]:
            citing = entry.get("citingPaper") or {}
            external = citing.get("externalIds") or {}
            citing_doi = str(external.get("DOI") or "").lower()
            citing_title = str(citing.get("title") or "").lower()
            if not (citing_doi == doi if doi and citing_doi else bool(title and title == citing_title)):
                continue
            for item in (entry.get("contextsWithIntent") or [])[:3]:
                text = str(item.get("context") or "").strip()
                if len(text) < 20 or (cite.citation_id, text) in existing:
                    continue
                ctx.evidence_seq = max(
                    ctx.evidence_seq,
                    _max_seq("ev-", [item.evidence_id for item in state.evidence] + [row["evidence_id"] for row in results]),
                )
                ctx.evidence_seq += 1
                evidence = Evidence(
                    evidence_id=f"ev-{ctx.evidence_seq:04d}",
                    citation_id=cite.citation_id,
                    document_id=None,
                    quote=text,
                    offsets=(0, len(text)),
                    verification_status=VerificationStatus.INSUFFICIENT,
                    reason=None,
                ).model_dump(mode="json")
                results.append(evidence)
                existing.add((cite.citation_id, text))
    return results

def _paper_title(paper_id: str, state: Any, ctx: ToolContext) -> tuple[str | None, list[str], int | None]:
    for paper in state.representative_papers:
        if paper.paper_id == paper_id:
            return paper.title, [author.name for author in paper.authors], paper.year
    work = ctx.works.get(paper_id)
    if work:
        authors = [
            str((item.get("author") or {}).get("display_name") or "")
            for item in work.get("authorships") or []
        ]
        authors = [name for name in authors if name]
        return str(work.get("title") or ""), authors, work.get("publication_year")
    return None, [], None


def _first_surname(authors: list[str]) -> str | None:
    if not authors:
        return None
    parts = authors[0].split()
    return parts[-1] if parts else None


def _page_of(pages: list[PageText], offset: int) -> int:
    import bisect

    starts: list[int] = []
    cursor = 0
    for page in pages:
        starts.append(cursor)
        cursor += len(page.text) + 1
    index = bisect.bisect_right(starts, offset) - 1
    return pages[max(index, 0)].page


def _is_reference_page(page: PageText | None) -> bool:
    if page is None:
        return False
    entries = 0
    for line in page.text.splitlines():
        if re.match(r"^\s*(\[\d{1,4}\]|\d{1,3}\.\s)", line):
            entries += 1
    return entries >= 5


def _looks_like_reference(snippet: str) -> bool:
    if not re.search(r"\d{3,4}\s*[-–]\s*\d{3,4}", snippet):
        return False
    return bool(re.search(r"\[\d{1,4}\]", snippet))


_EVAL_CUES = re.compile(
    r"(?i)\b(adopt|follow|use[sd]?|employ|build(?:s|ing)?\s+on|extend|improv|outperform|better|"
    r"effective|achiev|superior|state-of-the-art|based?\s+on|incorporat|leverage|enabl)\b"
)


def _page_clause(item, text, surname, marker):
    """Keep only a complete on-page citation clause when the sentence continues on the next page."""
    if item.end <= len(text) or not surname or not marker.startswith("author-year:"):
        return item
    prefix = text[item.start:]
    if not prefix or not item.quote.startswith(prefix):
        return item
    year = marker.partition(":")[2]
    label = re.search(rf"\b{re.escape(surname)}\s+et\s+al\.?,\s+{re.escape(year)}\b", prefix, re.I)
    if label:
        stop = re.search(r"\)(?=,\s+)", prefix[label.end():])
        if stop:
            clause = prefix[:label.end()+stop.end()]
            if len(clause) >= 50 and clause.count("(") == clause.count(")"):
                return Mention(item.needle, item.page, clause, item.start, item.start+len(clause))
    return item


def _quote_targets_paper(
    quote: str, title: str, surname: str, year: int | None, marker: str = ""
) -> bool:
    """短引本身必须带有“指向本代表作”的线索，避免把别处的句子当成证据。

    可接受：参考文献标记、方法名/模型名、作者-年份、或标题中至少三个完整实词。
    仅凭“translation”这类泛词命中不算。
    """

    text = quote.lower()
    # A repository link in a footer can contain a method name without a citation.
    text = re.sub(r"(?:https?://|(?:github\.)?com/)\S+", "", text)
    if not text.strip(" .0123456789"):
        return False
    if marker.startswith("author-year:"):
        local = marker.removeprefix("author-year:")
        if not surname or not year or not re.fullmatch(rf"{year}[a-z]?", local):
            return False
        # An explicit author-year label beats even an acronym in the same sentence.
        labels = re.findall(rf"\b{re.escape(surname.lower())}\s+et\s+al\.?[,\s(]+({year}[a-z]?)\b", text)
        if labels:
            return set(labels) == {local}
        marker = ""
    if marker:
        # Parameter intervals in flattened tables are not reference ranges.
        text = re.sub(r"\b(?:epochs?|batch size|max_seq_length|learning rate|range)\s*"
                      r"\[\d+\s*[–-]\s*\d+\]", "", text)
        return any(_contains_marker(g, marker) for g in re.findall(r"\[[\d,; –-]+\]", text))
    if re.search(r"(?<![-\w])r-?gats?\b(?![+-])|relational graph attention", title, re.I) and re.search(
        r"(?<![-\w])r-?gats?\b(?![+-])|relational graph attention", text
    ):
        return True
    if re.search(r"\bsg[- ]?net\b|syntax-guided", title, re.I) and re.search(r"\bsg[- ]?net\b", text):
        return True
    if re.search(r"\bsg[- ]?net\b|syntax-guided", title, re.I) and re.search(r"\bsem[- ]?bert\b", text):
        # Same first author and year, but a distinct explicitly named model.
        return False
    if surname and year:
        # A suffix such as 2020b is local to this bibliography. Without a
        # resolved marker or explicit method name it cannot identify the work.
        author_year = rf"\b{re.escape(surname.lower())}\b(?:\s+et\s+al\.?)?[,\s(]+{year}"
        if re.search(author_year + r"[a-z]\b", text):
            return False
        if re.search(author_year + r"\b", text):
            return True
    words = [
        item
        for item in re.findall(r"[a-z][a-z-]{2,}", title.lower())
        if item
        not in {
            "a", "an", "the", "for", "of", "with", "and", "or", "to", "in", "on",
            "based", "using", "via", "from", "by", "is", "are", "as", "at", "into",
        }
    ]
    return sum(1 for item in dict.fromkeys(words) if re.search(rf"\b{re.escape(item)}\b", text)) >= 3


def distinct_mentions(mentions):
    """Prefer the tighter span if a marker and a method name locate the same sentence."""
    result = []
    for item in sorted(mentions, key=lambda x: len(x.quote)):
        if not any(m.page == item.page and item.start <= m.start and item.end >= m.end for m in result):
            result.append(item)
    return sorted(result, key=lambda x: (x.page, x.start))


def _mention_rank(mention: Any, tokens: list[str]) -> tuple[int, int]:
    """给候选引用句打分：评价/采用线索优先，章节编号与过短句子降权。"""
    quote = mention.quote or ""
    score = 0
    if re.search(r"\bwe\s+(?:also\s+)?(?:use|adopt|extend|follow|implement|employ|incorporate)\b", quote, re.I):
        score += 10
    if _EVAL_CUES.search(quote):
        score += 3
    # 出现代表作专有方法名/模型名，比泛泛的“employ/use”列表更可信。
    # “relational graph attention”是方法族名称，RATSQL 等工作也会用，权重较低；
    # 句中同时出现其他模型名（如 RATSQL）时降权，避免把别的模型当成 RGAT。
    if re.search(r"(?<![-\w])r-?gats?\b(?![+-])", quote, re.I):
        score += 10
    elif re.search(r"relational graph attention", quote, re.I):
        score += 2
    if re.search(r"\bsg[- ]?net\b|syntax-guided", quote, re.I):
        score += 8
    if re.search(r"\bratsql\b|rat-\s*sql", quote, re.I):
        score -= 6
    if citation_reference_count(quote) >= 4:
        score -= 5
    english = quote.lower()
    if any(token in english for token in tokens):
        score += 2
    if re.match(r"^\s*\d+(?:\.\d+)*\s", quote):
        score -= 4
    if len(quote) < 45:
        score -= 2
    if re.search(r"(?i)^\s*(figure|table)\b", quote):
        score -= 3
    return (-score, len(quote))


def _select_mention(ctx: Any, title: str, mentions: list[Any]) -> tuple[Any, str]:
    """多个候选句时让模型挑“真正讨论目标论文”的那一句（借鉴 paper-qa 的 evidence 重排）。

    只把排好序的前 3 条交给模型，避免长上下文；模型不可用或返回非法编号时
    回退到规则排序的第一条。返回 (mention, 选择说明)。
    """

    candidates = mentions[:3]
    if len(candidates) < 2:
        return mentions[0], "rank"
    llm = getattr(ctx, "llm", None)
    if llm is None or not getattr(llm, "supports_generation", False):
        return mentions[0], "rank"
    lines = [f"目标论文：{title}", "下面是同一处引用在论文正文里的候选句（编号从 0 开始）。"]
    for index, item in enumerate(candidates):
        lines.append(f"[{index}] (p.{item.page}) {item.quote[:280]}")
    lines.extend(
        [
            "请选出一句真正在讨论、采用、扩展或评价目标论文的句子；",
            "如果句子只是在列举相关工作、或看起来是参考文献/图表标题、或无法判断，返回 -1。",
            '只输出 JSON：{"index": 整数, "reason": "不超过 40 字"}',
        ]
    )
    try:
        payload = llm.complete_json(
            system="你是引用证据筛选器，只输出合法 JSON，不推测原文没有的信息。",
            user=chr(10).join(lines),
        )
    except (LLMError, NotImplementedError, AttributeError):
        return mentions[0], "rank"
    if not isinstance(payload, dict):
        return mentions[0], "rank"
    try:
        index = int(payload.get("index"))
    except (TypeError, ValueError):
        return mentions[0], "rank"
    if not 0 <= index < len(candidates):
        return mentions[0], "rank"
    reason = str(payload.get("reason") or "").strip()
    return candidates[index], f"llm_rerank:{index}" + (f" {reason}" if reason else "")


def _reference_cutoff(pages: list[PageText]) -> tuple[int, int] | None:
    """返回参考文献区起点 (page, offset)；找不到时返回 None。"""

    # ACM front matter includes "ACM Reference Format". Bibliography headings
    # may instead appear at the very top of a late page, after a running header.
    heading = re.compile(r"\b(?:References|REFERENCES|Bibliography|BIBLIOGRAPHY|参考文献)\b")
    total = sum(len(page.text) for page in pages)
    preceding = total
    for page in reversed(pages):
        preceding -= len(page.text)
        for match in reversed(list(heading.finditer(page.text))):
            if preceding + match.start() >= total * 0.4 or (page is not pages[0] and match.start() == 0):
                return page.page, match.start()

    # 没有明确的“References”标题时，用条目密度兜底：行首 [n] 或 “n.” 的条目连续出现。
    ref_page = None
    for page in reversed(pages):
        lines = [line.strip() for line in page.text.splitlines() if line.strip()]
        entries = [line for line in lines if re.match(r"^(\[\d+\]|\d{1,3}\.\s)", line)]
        if len(entries) >= 6:
            ref_page = page
        else:
            break
    if ref_page is not None:
        return ref_page.page, 0

    # 再兜底：Bibliography 风格（无行首编号）的参考文献页常大量出现 “In Proceedings of”/“arXiv preprint”。
    ref_start = None
    for page in reversed(pages):
        markers = (
            page.text.count("In Proceedings of") + page.text.count("arXiv preprint") + page.text.count("pp. ")
        )
        if markers >= 3:
            ref_start = page.page
        else:
            break
    if ref_start is not None:
        return ref_start, 0
    return None


def _context_window(page_text: str, start: int, end: int, width: int = 300) -> tuple[str, tuple[int, int]]:
    left = max(0, start - width)
    right = min(len(page_text), end + width)
    return page_text[left:right].strip(), (left, right)


class _Tool:
    """所有真实工具的共同外壳：上下文检查 + 异常转结果。"""

    # 只有改集合/状态、不访问网络的工具可以在没有上下文时工作（如记录缺口、结束）。
    requires_context = True

    def __init__(self, context: ToolContext | None) -> None:
        self.context = context

    spec: ToolSpec

    def run(self, arguments: dict[str, Any], state: Any) -> ToolResult:
        if self.context is None and self.requires_context:
            return ToolResult(tool=self.spec.name, ok=False, error=NO_CONTEXT)
        try:
            return self._run(arguments, state)
        except Exception as exc:  # noqa: BLE001 - 统一转成可审计失败
            return ToolResult(tool=self.spec.name, ok=False, error=f"{type(exc).__name__}: {exc}")

    def _run(self, arguments: dict[str, Any], state: Any) -> ToolResult:  # pragma: no cover
        raise NotImplementedError


class SearchAuthorTool(_Tool):
    spec = ToolSpec(
        name="search_author",
        description="按姓名+机构检索候选作者（OpenAlex），返回候选与匹配依据；不直接写入状态。",
        input_schema=_schema(
            {
                "query": {"type": "string"},
                "affiliations": {"type": "array", "items": {"type": "string"}},
            },
            ["query"],
        ),
        stages=(WorkflowStage.INPUT, WorkflowStage.AUTHOR_DISAMBIGUATION),
        search=True,
    )

    def _run(self, arguments: dict[str, Any], state: Any) -> ToolResult:
        ctx = self.context
        query = str(arguments.get("query") or "").strip()
        records = ctx.openalex.search_authors(query, per_page=25)
        aliases = institution_aliases(ctx.config.target.affiliations or arguments.get("affiliations") or [])
        candidates: list[dict[str, Any]] = []
        for record in records:
            author = build_author(record)
            score = name_score(author.name, ctx.config.target)
            institution = matches_institution(author.affiliations, aliases) if aliases else False
            topics = [
                str((item.get("topic") or {}).get("display_name") or "")
                for item in (record.get("topics") or [])[:3]
            ]
            candidates.append(
                {
                    "author_id": author.author_id,
                    "name": author.name,
                    "name_score": score,
                    "institution_match": institution,
                    "orcid": author.orcid,
                    "affiliations": author.affiliations[:3],
                    "works_count": (record.get("works_count") or 0),
                    "cited_by_count": (record.get("cited_by_count") or 0),
                    "topics": [topic for topic in topics if topic],
                }
            )
        candidates.sort(key=lambda item: (item["institution_match"], item["name_score"]), reverse=True)
        data: dict[str, Any] = {"candidates": candidates[:5], "total_found": len(candidates)}
        if candidates:
            data["next_stage"] = WorkflowStage.AUTHOR_DISAMBIGUATION.value
        return ToolResult(tool=self.spec.name, ok=True, data=data)


class VerifyAuthorTool(_Tool):
    spec = ToolSpec(
        name="verify_author",
        description="用 OpenAlex 记录 + 配置中的 ORCID/机构核验作者身份，写入唯一 Author。",
        input_schema=_schema({"author_id": {"type": "string"}}, ["author_id"]),
        stages=(WorkflowStage.AUTHOR_DISAMBIGUATION,),
    )

    def _run(self, arguments: dict[str, Any], state: Any) -> ToolResult:
        ctx = self.context
        author_id = str(arguments["author_id"])
        if re.fullmatch(r"A\d+", author_id):
            author_id = "openalex:" + author_id
        if not author_id.startswith("openalex:"):
            return ToolResult(tool=self.spec.name, ok=False, error=f"暂不支持该作者 ID 前缀：{author_id}")
        resolution = resolve_author_by_id(
            author_id, ctx.config.target, openalex=ctx.openalex, orcid=ctx.orcid
        )
        author = resolution.author
        status, basis = author.identity_status, resolution.notes
        if ctx.config.agent.strict_llm and status.value != "verified":
            return ToolResult(tool=self.spec.name, ok=False, error="作者身份未核实，不能继续严格调查")
        return ToolResult(
            tool=self.spec.name,
            ok=True,
            data={
                "authors": [author.model_dump(mode="json")],
                "verification": {"status": status.value, "basis": basis},
                "next_stage": WorkflowStage.REPRESENTATIVE_SELECTION.value,
            },
        )


class SearchPublicationsTool(_Tool):
    spec = ToolSpec(
        name="search_publications",
        description="列出作者在时间区间内的发表记录（观察用，不直接写入代表作）。",
        input_schema=_schema({"author_id": {"type": "string"}}, ["author_id"]),
        stages=(WorkflowStage.REPRESENTATIVE_SELECTION,),
        search=True,
    )

    def _run(self, arguments: dict[str, Any], state: Any) -> ToolResult:
        author_id = str(arguments["author_id"])
        if re.fullmatch(r"A[0-9]+", author_id):
            author_id = "openalex:" + author_id
        works = self._load_works(author_id, state)
        summary = [
            {
                "paper_id": f"openalex:{short_id(str(work.get('id') or ''))}",
                "title": str(work.get("title") or ""),
                "year": work.get("publication_year"),
                "cited_by": work.get("cited_by_count"),
            }
            for work in sorted(works, key=lambda item: item.get("cited_by_count") or 0, reverse=True)[:10]
        ]
        return ToolResult(
            tool=self.spec.name,
            ok=True,
            data={"author_id": author_id, "total": len(works), "top_works": summary},
        )

    def _load_works(self, author_id: str, state: Any) -> list[dict[str, Any]]:
        ctx = self.context
        if author_id and author_id[0].upper() == "A" and author_id[1:].isdigit():
            author_id = f"openalex:{author_id}"
        if author_id in ctx.author_works:
            return ctx.author_works[author_id]
        author = next((item for item in state.authors if item.author_id == author_id), None)
        if author is None:
            raise ValueError(f"作者尚未核验：{author_id}")
        if ctx.config.run.selection.target_work_ids:
            works = [ctx.openalex.get_work(wid) for wid in ctx.config.run.selection.target_work_ids]
            works = [w for w in works if any(
                "openalex:" + short_id((a.get("author") or {}).get("id") or "") == author_id
                for a in w.get("authorships") or []
            )]
            ctx.author_works[author_id] = works
            return works
        if ctx.config.agent.strict_llm:
            from ..research.live_selection import publications

            works = publications(ctx, author)
        else:
            works = ctx.openalex.list_author_works(
                author_id.split(":", 1)[1],
                from_year=ctx.config.run.time_range.start_year,
                to_year=ctx.config.run.time_range.end_year,
                per_page=200,
                max_pages=10,
            )
        ctx.author_works[author_id] = works
        for work in works:
            ctx.works[f"openalex:{short_id(str(work.get('id') or ''))}"] = work
        return works


class SelectPapersTool(SearchPublicationsTool):
    spec = ToolSpec(
        name="select_papers",
        description="按公开规则（被引降序、去重、排除编者按）选出代表作并记录理由。",
        input_schema=_schema(
            {
                "author_id": {"type": "string"},
                "exclude_paper_ids": {"type": "array", "items": {"type": "string"}},
                "limit": {"type": "integer"},
            },
            ["author_id"],
        ),
        stages=(WorkflowStage.REPRESENTATIVE_SELECTION, WorkflowStage.CITATION_ANALYSIS),
    )

    def _run(self, arguments: dict[str, Any], state: Any) -> ToolResult:
        ctx = self.context
        author_id = str(arguments["author_id"])
        if re.fullmatch(r"A[0-9]+", author_id):
            author_id = "openalex:" + author_id
        works = self._load_works(author_id, state)
        exclude = [str(item) for item in (arguments.get("exclude_paper_ids") or []) if item]
        limit = int(arguments.get("limit") or ctx.config.run.selection.representative_papers)
        if ctx.config.agent.strict_llm:
            limit = ctx.config.run.selection.representative_papers
        autonomous = ctx.config.agent.strict_llm and not ctx.config.run.selection.target_work_ids
        papers = select_representatives(
            works,
            limit=max(ctx.config.run.selection.feasibility.candidate_pool_size, limit) if autonomous else limit,
            start_year=ctx.config.run.time_range.start_year,
            end_year=ctx.config.run.time_range.end_year,
            author_id=author_id,
            exclude_paper_ids=list(dict.fromkeys(exclude + ctx.config.run.selection.exclude_paper_ids)),
        )
        if autonomous:
            from ..research.live_selection import choose

            if state.representative_papers:
                raise ValueError("本轮已完成自主选篇")
            papers = choose(ctx, papers, limit)
        data: dict[str, Any] = {
            "representative_papers": [paper.model_dump(mode="json") for paper in papers],
        }
        if state.stage == WorkflowStage.REPRESENTATIVE_SELECTION:
            data["next_stage"] = WorkflowStage.CITATION_DISCOVERY.value
        else:
            # 换选/追加代表作时停留在 citation_analysis，避免阶段倒退。
            data["message"] = f"追加 {len(papers)} 篇代表作（排除 {len(exclude)} 篇低产出论文）"
        return ToolResult(tool=self.spec.name, ok=True, data=data)


class ReviseSelectionTool(SearchPublicationsTool):
    spec = ToolSpec(
        name="revise_selection",
        description=(
            "仅当某篇代表作的全文覆盖被证明不可达时，按可审计理由将其替换为"
            "同一作者的候选作品；旧代表作、引用、文档和证据只归档不删除。"
        ),
        input_schema=_schema(
            {
                "remove_paper_id": {"type": "string"},
                "replacement_paper_id": {"type": "string"},
                "reason": {"type": "string"},
                "observation_ids": {"type": "array", "items": {"type": "string"}},
            },
            ["remove_paper_id", "replacement_paper_id", "reason"],
        ),
        stages=(
            WorkflowStage.REPRESENTATIVE_SELECTION,
            WorkflowStage.FULLTEXT_ACQUISITION,
            WorkflowStage.CITATION_ANALYSIS,
        ),
        search=True,
    )

    def _run(self, arguments: dict[str, Any], state: Any) -> ToolResult:
        from ..research.coverage import analyze_coverage, normalize_id
        from ..research.feasibility import probe_papers

        ctx = self.context
        selection = ctx.config.run.selection
        settings = selection.replanning
        if not settings.enabled:
            return ToolResult(tool=self.spec.name, ok=False, error="配置未启用代表作重规划")
        if len(getattr(state, "revision_history", [])) >= settings.max_revisions:
            return ToolResult(
                tool=self.spec.name,
                ok=False,
                error=f"已达到最大代表作修订次数 {settings.max_revisions}",
            )
        remove_id = normalize_id(str(arguments["remove_paper_id"]))
        replacement_arg = str(arguments["replacement_paper_id"])
        replacement_id = normalize_id(replacement_arg)
        reason = str(arguments.get("reason") or "").strip()
        if not reason:
            return ToolResult(tool=self.spec.name, ok=False, error="替换代表作必须给出可审计理由")
        removed = next(
            (item for item in state.representative_papers if normalize_id(item.paper_id) == remove_id),
            None,
        )
        if removed is None:
            return ToolResult(tool=self.spec.name, ok=False, error=f"待移除代表作不在活跃代表集中：{remove_id}")
        report = analyze_coverage(state, ctx.config)
        if not report["deficits"].get(remove_id):
            return ToolResult(
                tool=self.spec.name,
                ok=False,
                error="只能替换存在全文覆盖缺额的代表作；不得根据证据正面/负面倾向换篇",
            )
        rejected = {normalize_id(item) for item in getattr(state, "rejected_replacements", [])}
        if replacement_id in rejected:
            return ToolResult(tool=self.spec.name, ok=False, error=f"替换对象此前已被拒绝：{replacement_id}")
        if any(normalize_id(item.paper_id) == replacement_id for item in state.representative_papers):
            return ToolResult(tool=self.spec.name, ok=False, error=f"替换对象已是活跃代表作：{replacement_id}")
        if any(
            normalize_id(item.paper_id) == replacement_id for item in getattr(state, "archived_papers", [])
        ):
            return ToolResult(tool=self.spec.name, ok=False, error=f"替换对象已被归档：{replacement_id}")

        author = state.authors[0] if state.authors else None
        if author is None:
            return ToolResult(tool=self.spec.name, ok=False, error="尚未核验目标作者")
        author_id = author.author_id
        works = self._load_works(author_id, state)
        target_key = author_id.split(":", 1)[-1]
        work = None
        for item in works:
            if f"openalex:{short_id(str(item.get('id') or ''))}" != replacement_id:
                continue
            if (item.get("publication_year") or 0) not in range(
                ctx.config.run.time_range.start_year, ctx.config.run.time_range.end_year + 1
            ):
                continue
            if not any(
                short_id(str((a.get("author") or {}).get("id") or "")) == target_key
                for a in item.get("authorships") or []
            ):
                continue
            work = item
            break
        if work is None:
            return ToolResult(
                tool=self.spec.name,
                ok=False,
                error=f"替换对象不属于目标作者、超出时间窗或不在已核验作品池：{replacement_id}",
            )
        replacement = paper_from_openalex(work, author_id=author_id)
        if not replacement.title or replacement.year is None:
            return ToolResult(tool=self.spec.name, ok=False, error="替换对象缺少标题或年份")

        eligible, stats = probe_papers(ctx, [replacement], selection, target=1)
        row = stats.get(replacement.paper_id, {})
        if not eligible:
            return ToolResult(
                tool=self.spec.name,
                ok=False,
                error=(
                    f"替换对象全文供给不可行：{row.get('feasibility_status', 'unknown')}；"
                    f"{row.get('reason') or row.get('error') or '未达到覆盖可达性门槛'}"
                ),
            )

        batch = collect_candidate_citations(
            [replacement],
            config=ctx.config,
            openalex=ctx.openalex,
            semantic_scholar=(
                ctx.semantic_scholar if "semantic_scholar" in ctx.config.run.sources else None
            ),
            per_paper_limit=selection.candidates_per_paper,
            resolved_author=author,
            live_edges=getattr(ctx, "live_edges", None),
        )
        if not batch.citations:
            return ToolResult(tool=self.spec.name, ok=False, error="替换对象没有可用引用候选")
        for item in batch.citing_works:
            ctx.works[str(item["paper_id"])] = item
        if ctx.store is not None:
            recall = ctx.store.read_json("recall.json") if ctx.store.exists("recall.json") else {}
            ctx.store.write_json("recall.json", {**recall, **batch.stats})
            existing = (
                ctx.store.read_json("citing_works.json") if ctx.store.exists("citing_works.json") else []
            )
            merged = {str(item.get("paper_id")): item for item in existing if item.get("paper_id")}
            merged.update(
                {str(item.get("paper_id")): item for item in batch.citing_works if item.get("paper_id")}
            )
            ctx.store.write_json("citing_works.json", list(merged.values()))
        citation_ids = []
        for item in batch.citations:
            citation_ids.append(item.citation_id)
        revision = {
            "remove_paper_id": removed.paper_id,
            "replacement": replacement.model_dump(mode="json"),
            "citations": [item.model_dump(mode="json") for item in batch.citations],
            "reason": reason,
            "observation_ids": [str(item) for item in arguments.get("observation_ids") or []],
        }
        return ToolResult(
            tool=self.spec.name,
            ok=True,
            data={
                "revision": revision,
                "message": (
                    f"将 {removed.paper_id} 替换为 {replacement.paper_id}："
                    f"新增候选引用 {len(citation_ids)} 条，旧代表作及其中间产物将归档"
                ),
                "coverage_before": report["deficits"],
                "feasibility": row,
                "next_stage": WorkflowStage.CITATION_ANALYSIS.value,
            },
        )


class CollectCitationsTool(_Tool):
    spec = ToolSpec(
        name="collect_citations",
        description="按配置为代表作收集后续引用，严格模式一次覆盖全部代表作，省略 paper_id。",
        input_schema=_schema(
            {"paper_id": {"type": "string"}, "limit": {"type": "integer"}},
            [],
        ),
        stages=(WorkflowStage.CITATION_DISCOVERY, WorkflowStage.CITATION_ANALYSIS),
        search=True,
    )

    def _run(self, arguments: dict[str, Any], state: Any) -> ToolResult:
        ctx = self.context
        papers = list(state.representative_papers)
        if arguments.get("paper_id") and not getattr(getattr(getattr(ctx, "config", None), "agent", None), "strict_llm", False):
            papers = [paper for paper in papers if paper.paper_id == arguments["paper_id"]]
        missing = [
            paper
            for paper in papers
            if not any(cite.cited_paper_id == paper.paper_id for cite in state.candidate_citations)
        ]
        if not missing:
            all_missing = [
                {"paper_id": paper.paper_id, "title": paper.title}
                for paper in state.representative_papers
                if not any(cite.cited_paper_id == paper.paper_id for cite in state.candidate_citations)
            ]
            return ToolResult(
                tool=self.spec.name,
                ok=True,
                data={"message": "候选引用已收集", "remaining_papers": all_missing},
            )

        # 覆盖度由配置决定：模型传更小的 limit 时不采用，避免“每篇只收 20 条”破坏抽样规则
        limit = max(
            int(arguments.get("limit") or 0),
            ctx.config.run.selection.candidates_per_paper,
        )
        batch = collect_candidate_citations(
            missing,
            config=ctx.config,
            openalex=ctx.openalex,
            semantic_scholar=ctx.semantic_scholar if "semantic_scholar" in ctx.config.run.sources else None,
            per_paper_limit=limit,
            resolved_author=state.authors[0] if state.authors else None,
            live_edges=getattr(ctx, "live_edges", None),
        )
        for work in batch.citing_works:
            ctx.works[str(work["paper_id"])] = work
        # 引用论文元数据（标题/作者/ORCID/机构）落盘，供报告、看板和身份核验回查。
        if ctx.store is not None:
            stats = ctx.store.read_json("recall.json") if ctx.store.exists("recall.json") else {}
            ctx.store.write_json("recall.json", {**stats, **batch.stats})
            existing = []
            if ctx.store.exists("citing_works.json"):
                existing = ctx.store.read_json("citing_works.json") or []
            merged_works = {str(item.get("paper_id")): item for item in existing if item.get("paper_id")}
            merged_works.update(
                {str(item.get("paper_id")): item for item in batch.citing_works if item.get("paper_id")}
            )
            ctx.store.write_json("citing_works.json", list(merged_works.values()))

        # 每次 collect 只收集“新代表作”的引用，批内 id 从 cit-0001 起；
        # 合并进既有候选时必须重新编号并跳过已存在 (cited, citing) 对，避免静默去重。
        seen_pairs = {
            (cite.cited_paper_id, cite.citing_paper_id) for cite in state.candidate_citations
        }
        seq = max(
            (
                int(cite.citation_id.split("-", 1)[1])
                for cite in state.candidate_citations
                if cite.citation_id.startswith("cit-") and cite.citation_id.split("-", 1)[1].isdigit()
            ),
            default=0,
        )
        kept: list[Citation] = []
        for item in batch.citations:
            pair = (item.cited_paper_id, item.citing_paper_id)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            seq += 1
            kept.append(item.model_copy(update={"citation_id": f"cit-{seq:04d}"}))
        batch.citations = kept

        merged = list(state.candidate_citations) + list(batch.citations)
        remaining = [
            paper
            for paper in state.representative_papers
            if not any(cite.cited_paper_id == paper.paper_id for cite in merged)
        ]
        data: dict[str, Any] = {
            "candidate_citations": [item.model_dump(mode="json") for item in batch.citations],
            "notes": batch.notes,
            "source_counts": batch.source_counts,
            "deduplicated_count": batch.deduplicated_count,
            "final_candidate_count": len(batch.citations),
            "remaining_papers": [
                {"paper_id": paper.paper_id, "title": paper.title} for paper in remaining
            ],
        }
        data["updates"] = [
            {"collection": "representative_papers", "id": p.paper_id,
             "patch": {"authors": [a.model_dump(mode="json") for a in p.authors]}}
            for p in missing if any(a.s2_id for a in p.authors)
        ]
        if not remaining:
            data["next_stage"] = WorkflowStage.FULLTEXT_ACQUISITION.value
        return ToolResult(tool=self.spec.name, ok=True, data=data)


def _download_selected(ctx, url, directory, *, filename, **kwargs):
    # The in-memory index is scoped to this invocation. The model must first select the document.
    cached = getattr(ctx, "probe_files", {}).get(url)
    if cached:
        path, expected = cached
        if path.parent.resolve() == directory.resolve() and path.is_file():
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() == expected:
                dest = directory / filename
                dest.write_bytes(data)
                return dest, expected
    return download_pdf(url, directory, filename=filename, **kwargs)


class FindOpenVersionTool(_Tool):
    spec = ToolSpec(
        name="find_open_version",
        description=(
            "查找合法开放全文（OpenAlex OA / Unpaywall / S2），可批量下载并解析 PDF，写入 Document。"
            "paper_ids 接受短编号 citation_id 列表（例如 cit-0001），默认一次最多 5 篇。"
        ),
        input_schema=_schema(
            {
                "paper_id": {"type": "string"},
                "paper_ids": {"type": "array", "items": {"type": "string"}, "maxItems": 5},
            },
            [],
        ),
        stages=(
            WorkflowStage.CITATION_DISCOVERY,
            WorkflowStage.FULLTEXT_ACQUISITION,
            WorkflowStage.CITATION_ANALYSIS,
        ),
        search=True,
    )

    def _run(self, arguments: dict[str, Any], state: Any) -> ToolResult:
        ctx = self.context
        raw = arguments.get("paper_ids")
        ids = [str(item) for item in raw] if isinstance(raw, list) and raw else []
        if not ids and arguments.get("paper_id"):
            ids = [str(arguments["paper_id"])]
        by_citation = {c.citation_id: c.citing_paper_id for c in state.candidate_citations}
        ids = list(dict.fromkeys(by_citation.get(item, item) for item in ids if item))[:5]
        if not ids:
            return ToolResult(tool=self.spec.name, ok=False, error="需要 paper_id 或 paper_ids")

        representatives = {paper.paper_id for paper in state.representative_papers}
        wrong = next((item for item in ids if item in representatives), None)
        if wrong is not None:
            citing = sorted({cite.citing_paper_id for cite in state.candidate_citations})
            example = citing[0] if citing else "openalex:W..."
            return ToolResult(
                tool=self.spec.name,
                ok=False,
                error=(
                    "find_open_version 的 paper_id 必须是候选引用里的 citing_paper_id"
                    f"（例如 {example}），不是代表作本身"
                ),
            )

        if getattr(getattr(getattr(ctx, "config", None), "agent", None), "strict_llm", False):
            selection = ctx.config.run.selection
            cap = min(selection.fulltext_checks_per_paper, selection.fulltext_per_paper_cap)
            downloaded = {doc.paper_id for doc in state.documents}
            candidates = {cite.citing_paper_id for cite in state.candidate_citations}
            if not set(ids) <= candidates:
                return ToolResult(tool=self.spec.name, ok=False, error="编号不存在，请传 citations 中的短编号，如 paper_ids=[\"cit-0001\"]")
            for pid in representatives:
                linked = {c.citing_paper_id for c in state.candidate_citations if c.cited_paper_id == pid}
                if len(linked & (downloaded | set(ids))) > cap:
                    remaining = max(0, cap - len(linked & downloaded))
                    return ToolResult(tool=self.spec.name, ok=False, error=f"{pid} 最多再下载 {remaining} 篇，请缩小批次")

        skipped: list[str] = []
        gaps: list[dict[str, Any]] = []
        s2_evidence: list[dict[str, Any]] = []
        prepared: list[tuple[str, str]] = []
        gap_seq = max(len(state.gaps), _max_seq("gap-", [gap.gap_id for gap in state.gaps]))

        def add_gap(target_id: str, reason: str) -> None:
            nonlocal gap_seq
            gap_seq += 1
            gaps.append(
                EvidenceGap(
                    gap_id=f"gap-{gap_seq:03d}",
                    target_id=target_id,
                    type=GapType.FULLTEXT_UNAVAILABLE,
                    reason=re.sub(r"https?://\S+", "[URL]", reason)[:240],
                    observation_ids=[],
                    priority=1,
                    status=GapStatus.EXHAUSTED,
                    attempts=1,
                ).model_dump(mode="json")
            )

        for paper_id in ids:
            if any(doc.paper_id == paper_id for doc in state.documents):
                skipped.append(paper_id)
                continue
            if any(
                gap.type == GapType.FULLTEXT_UNAVAILABLE and gap.target_id == paper_id
                for gap in state.gaps
            ):
                skipped.append(paper_id)
                continue

            work = ctx.works.get(paper_id)
            if work is None:
                try:
                    work = ctx.openalex.get_work(paper_id)
                except Exception:
                    work = None
                if work is not None:
                    ctx.works[paper_id] = work
            if work is None:
                add_gap(paper_id, "缺少元数据，无法查找开放全文")
                continue

            url = open_access_pdf(work)
            doi = str(work.get("doi") or "").replace("https://doi.org/", "").strip() or None
            if not url and doi:
                try:
                    url = ctx.unpaywall.lookup_pdf(doi)
                except ProviderError:
                    url = None
            if not url and doi:
                url = _s2_open_pdf(ctx, doi)
            if not url and "arxiv" in ctx.config.run.sources:
                try:
                    url = ctx.arxiv.search_pdf(str(work.get("title") or ""))
                except Exception:  # noqa: BLE001 - arXiv 失败不影响主流程
                    url = None
            if not url:
                s2_evidence.extend(_s2_context_evidence(ctx, state, paper_id))
                add_gap(paper_id, "未找到合法开放全文")
                continue
            prepared.append((paper_id, url))

        if not prepared:
            return ToolResult(
                tool=self.spec.name,
                ok=True,
                data={
                    "no_op": not (gaps or s2_evidence),
                    "message": "本批未新增全文。documents 中的论文已下载，pending_pairs 为已下载待定位的组合。",
                    "skipped": skipped,
                    "gaps": gaps,
                    "evidence": s2_evidence,
                },
            )

        documents: list[dict[str, Any]] = []
        downloaded: dict[str, tuple[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=min(3, len(prepared))) as pool:
            futures = {
                pool.submit(
                    _download_selected,
                    ctx,
                    url,
                    ctx.pdf_dir,
                    filename=f"{paper_id.replace(':', '_')}.pdf",
                    timeout=25.0, max_retries=1,
                ): (paper_id, url)
                for paper_id, url in prepared
            }
            for future in as_completed(futures):
                paper_id, url = futures[future]
                downloaded[paper_id] = (url, future)

        for paper_id, url in prepared:
            _, future = downloaded[paper_id]
            try:
                path, sha256 = future.result()
            except Exception as error:  # 下载失败不致命：记录缺口，继续下一篇
                retry = None
                if getattr(getattr(getattr(ctx, "config", None), "classification", None), "reflect", False):
                    try:
                        retry = _recover_pdf(ctx, paper_id, url, f"{paper_id.replace(':', '_')}.pdf")
                    except ProviderError:
                        retry = None
                if retry:
                    url, (path, sha256) = retry
                else:
                    s2_evidence.extend(_s2_context_evidence(ctx, state, paper_id))
                    add_gap(paper_id, f"全文下载失败：{error}")
                    continue
            ctx.document_seq = max(
                ctx.document_seq,
                _max_seq("doc-", [item.document_id for item in state.documents] + [d["document_id"] for d in documents]),
            )
            ctx.document_seq += 1
            document_id = f"doc-{ctx.document_seq:04d}"
            try:
                pages = extract_pages(path)
                parse_status = ParseStatus.PARSED if pages else ParseStatus.FAILED
            except Exception:  # 保留 Document 记录，标记解析失败
                pages = []
                parse_status = ParseStatus.FAILED
            if not pages:
                add_gap(paper_id, "PDF 无可解析正文")
                continue
            title = next((c.citing_title for c in state.candidate_citations if c.citing_paper_id == paper_id), "")
            if pdf_title_conflict(title, pages[0].text):
                add_gap(paper_id, "PDF 首页与候选题名严重不符，未计入全文覆盖")
                continue
            ctx.pages[document_id] = pages
            ctx.text[document_id] = " ".join(page.text for page in pages)
            document = Document(
                document_id=document_id,
                paper_id=paper_id,
                version="oa_pdf",
                url=url,
                sha256=sha256,
                local_path=str(path),
                parser="pymupdf",
                parse_status=parse_status,
            )
            documents.append(document.model_dump(mode="json"))

        return ToolResult(
            tool=self.spec.name,
            ok=True,
            data={
                "documents": documents,
                "evidence": s2_evidence,
                "gaps": gaps,
                "skipped": skipped,
                "next_stage": (
                    WorkflowStage.CITATION_ANALYSIS.value
                    if documents or s2_evidence
                    else None
                ),
                "message": (
                    f"处理 {len(ids)} 篇：可下载 {len(prepared)}，成功 {len(documents)}，"
                    f"缺口 {len(gaps)}，跳过 {len(skipped)}"
                ),
            },
        )


class MatchReferenceTool(_Tool):
    spec = ToolSpec(
        name="match_reference",
        description="把全文参考文献列表条目与目标论文匹配（用于数字编号引用的样式）。",
        input_schema=_schema(
            {"document_id": {"type": "string"}, "paper_id": {"type": "string"}},
            ["document_id", "paper_id"],
        ),
        stages=(WorkflowStage.CITATION_ANALYSIS,),
    )

    def _run(self, arguments: dict[str, Any], state: Any) -> ToolResult:
        ctx = self.context
        document_id = str(arguments["document_id"])
        paper_id = str(arguments["paper_id"])
        pages = self._pages(document_id, state)
        title, authors, year = _paper_title(paper_id, state, ctx)
        if not title:
            return ToolResult(tool=self.spec.name, ok=False, error=f"未知目标论文：{paper_id}")
        target = next(
            (item for item in state.representative_papers if item.paper_id == paper_id),
            None,
        )
        # 优先走 GROBID TEI：DOI/标题精确匹配正文 ref target，解决同年多篇论文消歧。
        doc = next((item for item in state.documents if item.document_id == document_id), None)
        if doc is not None and not any(
            cite.citing_paper_id == doc.paper_id and cite.cited_paper_id == paper_id
            for cite in state.candidate_citations
        ):
            # 该文档并没有引用这篇代表作（模型常把引用论文自己的 ID 当成被引论文），
            # 直接报错，不要用 reference_ambiguous 缺口把它变成“有进展”。
            return ToolResult(
                tool=self.spec.name,
                ok=False,
                error=f"候选引用集合中没有该引用关系：{doc.paper_id} 并未引用 {paper_id}",
            )
        target_paper = next(
            (item for item in state.representative_papers if item.paper_id == paper_id),
            None,
        )
        tei = ctx.grobid_tei.get(document_id)
        if tei is None and GROBID_URL and doc is not None and doc.local_path:
            tei = parse_pdf(Path(doc.local_path))
            if tei:
                ctx.grobid_tei[document_id] = tei
        if tei:
            references = extract_references(tei)
            grobid_match = match_target(
                references,
                title=title,
                doi=target_paper.doi if target_paper is not None else None,
                year=year,
            )
            if grobid_match is not None and grobid_match.get("marker"):
                marker = str(grobid_match["marker"])
                ctx.markers[(document_id, paper_id)] = marker
                return ToolResult(
                    tool=self.spec.name,
                    ok=True,
                    data={
                        "match": {
                            "marker": marker,
                            "entry": str(grobid_match.get("title") or "")[:600],
                            "page": None,
                            "score": 1000,
                            "source": "grobid",
                        }
                    },
                )

        match = _match_reference_entry(
            pages, title, _first_surname(authors), year, doi=target.doi if target else None
        )
        if match is None:
            return ToolResult(
                tool=self.spec.name,
                ok=True,
                data={
                    "match": None,
                    "gaps": [
                        _gap(state, GapType.REFERENCE_AMBIGUOUS, f"{document_id}|{paper_id}", "参考文献列表中未找到匹配条目")
                    ],
                },
            )
        ctx.markers[(document_id, paper_id)] = match["marker"]
        doc = next((item for item in state.documents if item.document_id == document_id), None)
        citing_id = doc.paper_id if doc is not None else ""
        citation = next(
            (
                cite
                for cite in state.candidate_citations
                if cite.citing_paper_id == citing_id and cite.cited_paper_id == paper_id
            ),
            None,
        )
        updates = []
        if citation is not None:
            updates.append(
                {
                    "collection": "candidate_citations",
                    "id": citation.citation_id,
                    "patch": {"reference_marker": match["marker"], "reference_status": "matched"},
                }
            )
        return ToolResult(
            tool=self.spec.name, ok=True, data={"match": match, "updates": updates}
        )

    def _pages(self, document_id: str, state: Any) -> list[PageText]:
        ctx = self.context
        if document_id not in ctx.pages:
            doc = next((item for item in state.documents if item.document_id == document_id), None)
            if doc is None or not doc.local_path:
                raise ValueError(f"找不到文档 {document_id} 的本地 PDF")
            ctx.pages[document_id] = extract_pages(__import__("pathlib").Path(doc.local_path))
        return ctx.pages[document_id]


class LocateCitationTool(MatchReferenceTool):
    spec = ToolSpec(
        name="locate_citation",
        description="在正文中定位对目标论文的引用句（标题/作者+年份针，或参考文献标记）。",
        input_schema=_schema(
            {
                "document_id": {"type": "string"},
                "paper_id": {"type": "string"},
                "reference_marker": {"type": "string"},
            },
            ["document_id"],
        ),
        stages=(WorkflowStage.CITATION_ANALYSIS,),
    )

    def _run(self, arguments: dict[str, Any], state: Any) -> ToolResult:
        ctx = self.context
        document_id = str(arguments["document_id"])
        doc = next((item for item in state.documents if item.document_id == document_id), None)
        if doc is None:
            return ToolResult(tool=self.spec.name, ok=False, error=f"未登记的文档：{document_id}")

        paper_id = str(arguments.get("paper_id") or "")
        if not paper_id:
            citation = next(
                (cite for cite in state.candidate_citations if cite.citing_paper_id == doc.paper_id), None
            )
            if citation is None:
                return ToolResult(tool=self.spec.name, ok=False, error="缺少 paper_id 且无候选引用可推断")
            paper_id = citation.cited_paper_id

        title, authors, year = _paper_title(paper_id, state, ctx)
        if not title:
            return ToolResult(tool=self.spec.name, ok=False, error=f"未知目标论文：{paper_id}")

        marker = str(
            ctx.markers.get((document_id, paper_id))
            or next(
                (
                    cite.reference_marker
                    for cite in state.candidate_citations
                    if cite.citing_paper_id == doc.paper_id and cite.cited_paper_id == paper_id
                ),
                "",
            )
            or ""
        )
        if arguments.get("reference_marker") and arguments["reference_marker"] != marker:
            return ToolResult(tool=self.spec.name, ok=False, error="引用编号尚未核实，请先 match_reference")
        pair = f"{document_id}|{paper_id}"
        if not marker and any(
            gap.type in {GapType.SEMANTIC_UNCLEAR, GapType.REFERENCE_AMBIGUOUS}
            and gap.target_id == pair
            for gap in state.gaps
        ):
            return ToolResult(
                tool=self.spec.name,
                ok=True,
                data={"no_op": True, "message": f"该文档与 {paper_id} 的引用已标记未定位，跳过重复尝试"},
            )

        pages = self._pages(document_id, state)
        if not marker:
            target = next((p for p in state.representative_papers if p.paper_id == paper_id), None)
            ref = _match_reference_entry(pages, title, _first_surname(authors), year, doi=target.doi if target else None)
            if ref:
                marker = ref["marker"]
        needle_list = citation_needles(title, first_author_surname=_first_surname(authors), year=year)
        local_year = marker.removeprefix("author-year:") if marker.startswith("author-year:") else ""
        if local_year:
            needle_list.extend(citation_needles("", first_author_surname=_first_surname(authors), year=local_year))
        mentions = find_mentions(pages, needle_list, per_needle=10)
        if local_year:
            texts = {page.page: page.text for page in pages}
            mentions = [_page_clause(m, texts[m.page], _first_surname(authors), marker) for m in mentions]
        tokens = _title_tokens(title)
        if tokens:
            # Only an exact local label can bypass the nearby title-word check.
            mentions = [
                item for item in mentions if _has_title_signal(item, pages, tokens)
                or (local_year and local_year in item.quote.lower())
            ]
        if marker and not local_year:
            mentions.extend(_marker_mentions(pages, marker))
        # 短引必须真的指向本代表作，否则丢弃（防止标题泛词/参考列表误命中）
        mentions = [
            item
            for item in mentions
            if _quote_targets_paper(item.quote, title, _first_surname(authors), year, marker)
        ]
        # 去重后按出现顺序保留
        mentions = distinct_mentions(mentions)
        # 参考文献列表里的“作者-年份”不是正文引用，必须排除。
        cutoff = _reference_cutoff(pages)
        if cutoff is not None:
            mentions = [item for item in mentions if (item.page, item.start) < cutoff]
        # Evidence stores one page. Cross-page fragments need a multi-page locator
        # before they can be presented as verified quotes.
        page_texts = {page.page: page.text for page in pages}
        mentions = [
            item for item in mentions
            if item.quote in page_texts.get(item.page, "") and not _looks_like_reference(item.quote)
        ]
        if mentions:
            # 同一引用可能有多处命中：优先选带评价/采用线索、且含标题词的那一句。
            mentions.sort(key=lambda item: _mention_rank(item, tokens))

        if not mentions:
            return ToolResult(
                tool=self.spec.name,
                ok=True,
                data={
                    "evidence": [],
                    "gaps": [
                        _gap(
                            state,
                            GapType.SEMANTIC_UNCLEAR,
                            pair,
                            f"正文中未定位到引用句（{title[:40]}）",
                        )
                    ],
                },
            )

        citation_id = next(
            (
                cite.citation_id
                for cite in state.candidate_citations
                if cite.citing_paper_id == doc.paper_id and cite.cited_paper_id == paper_id
            ),
            None,
        )
        if citation_id is None:
            return ToolResult(tool=self.spec.name, ok=False, error="候选引用集合中没有该引用关系")

        existing = next(
            (
                item
                for item in state.evidence
                if item.document_id == document_id and item.citation_id == citation_id
            ),
            None,
        )
        if existing is not None:
            return ToolResult(
                tool=self.spec.name,
                ok=True,
                data={
                    "no_op": True,
                    "evidence": [existing],
                    "message": f"该引用已有证据 {existing.evidence_id}，未重复定位",
                },
            )

        primary, selection = _select_mention(ctx, title, mentions)
        # 同一文档可能多处讨论目标论文：保留最多 3 处不同句子，
        # 避免只取到一句背景列举而漏掉方法采用/评价句。
        ordered = [primary] + [item for item in mentions if item is not primary]
        selected_mentions = ordered[:3]
        notable_ids = _notable_author_ids(
            ctx,
            ctx.works.get(doc.paper_id),
            ctx.config.run.selection.notable_h_index,
        )
        ctx.evidence_seq = max(
            ctx.evidence_seq, _max_seq("ev-", [item.evidence_id for item in state.evidence])
        )
        evidence_items: list[Evidence] = []
        for mention in selected_mentions:
            page_text = next((page.text for page in pages if page.page == mention.page), "")
            context, _ = _context_window(page_text, mention.start, mention.end)
            section = detect_section_from_pdf(Path(doc.local_path), mention.page, mention.quote)
            ctx.evidence_seq += 1
            evidence_items.append(
                Evidence(
                    evidence_id=f"ev-{ctx.evidence_seq:04d}",
                    citation_id=citation_id,
                    document_id=document_id,
                    quote=mention.quote,
                    context=context,
                    page=mention.page,
                    offsets=(mention.start, mention.end),
                    section=section,
                    verification_status=VerificationStatus.VERIFIED,
                    notable_author_ids=notable_ids,
                )
            )
        updates = [
            {
                "collection": "candidate_citations",
                "id": citation_id,
                "patch": {
                    "reference_marker": marker or None,
                    "reference_status": ReferenceStatus.MATCHED.value,
                },
            }
        ]
        gap = next(
            (
                gap
                for gap in state.gaps
                if gap.target_id == pair and gap.status == GapStatus.OPEN
            ),
            None,
        )
        if gap is not None:
            updates.append({"collection": "gaps", "id": gap.gap_id, "patch": {"status": "resolved"}})
        return ToolResult(
            tool=self.spec.name,
            ok=True,
            data={
                "evidence": [item.model_dump(mode="json") for item in evidence_items],
                "updates": updates,
                "selection": {"primary": selection, "count": len(evidence_items)},
            },
        )


class ExpandContextTool(_Tool):
    spec = ToolSpec(
        name="expand_context",
        description="语义不足时扩展证据上下文窗口（不改变短引与位置）。",
        input_schema=_schema({"evidence_id": {"type": "string"}, "width": {"type": "integer"}}, ["evidence_id"]),
        stages=(WorkflowStage.CITATION_ANALYSIS,),
    )

    def _run(self, arguments: dict[str, Any], state: Any) -> ToolResult:
        evidence = next(
            (item for item in state.evidence if item.evidence_id == arguments["evidence_id"]), None
        )
        if evidence is None:
            return ToolResult(tool=self.spec.name, ok=False, error=f"未知证据：{arguments['evidence_id']}")
        if not evidence.offsets or not evidence.document_id:
            return ToolResult(tool=self.spec.name, ok=False, error="证据缺少位置信息，无法扩展")
        width = int(arguments.get("width") or 600)
        pages = self._pages(evidence.document_id, state)
        page_text = next((page.text for page in pages if page.page == evidence.page), "")
        left = max(0, evidence.offsets[0] - width)
        right = min(len(page_text), evidence.offsets[1] + width)
        return ToolResult(
            tool=self.spec.name,
            ok=True,
            data={
                "updates": [
                    {
                        "collection": "evidence",
                        "id": evidence.evidence_id,
                        "patch": {"context": page_text[left:right].strip()},
                    }
                ]
            },
        )

    def _pages(self, document_id: str, state: Any) -> list[PageText]:
        return MatchReferenceTool._pages(self, document_id, state)


def _notable_author_ids(ctx: Any, work: dict[str, Any] | None, threshold: int) -> list[str]:
    """按 h-index 找出引用论文中的高影响力作者候选。

    只负责“找出值得核验的人”，不直接认定为知名学者；最终头衔由
    verify_scholar 从官方页面/ORCID 读取。失败的作者查询直接跳过。
    """

    if work and getattr(getattr(getattr(ctx, "config", None), "agent", None), "strict_llm", False):
        from ..research.live_selection import leads

        if getattr(ctx.config.classification, "reflect", False):
            from ..research.identity import load_acl_roster

            load_acl_roster(ctx)
        return leads(ctx, work, threshold)

    ids: list[str] = []
    for author in list((work or {}).get("authors") or [])[:8]:
        author_id = str(author.get("author_id") or "")
        if not author_id:
            continue
        summary = ctx.author_summary(author_id)
        if int(summary.get("h_index") or 0) >= threshold:
            ids.append(author_id)
    return list(dict.fromkeys(ids))


def _classify(
    quote: str,
    context: Any,
    *,
    target_title: str = "",
    target_cue: str = "",
    section: str | None = None,
    allow_rule_fallback: bool = True,
) -> tuple[list[CitationType], Sentiment, str]:
    """兼容旧接口：见 :func:`scholartrace.research.classify.classify_text`。"""

    return classify_text(
        quote,
        getattr(context, "llm", None),
        target_title=target_title,
        target_cue=target_cue,
        section=section,
        allow_rule_fallback=allow_rule_fallback,
    )


def resolved_implementation_marker(pages, paper, quote):
    """Resolve a single procedural citation using the PDF, independent of the model's rationale."""
    if not pages or not paper or not paper.authors or not paper.year:
        return None
    extension = re.fullmatch(r"This is an extension of (\[\d+\]) (?:for|to|in) [\w -]{4,100}\.", quote, re.I)
    if extension:
        contexts = [p.text[:p.text.index(quote)] for p in pages if quote in p.text]
        if len(contexts) != 1 or not re.search(
            r"\bwe (?:propose|develop|introduce|design|present|construct) "
            r"[^.!?;\[\]]{5,180}\b(?:method|model|algorithm|strategy|framework|approach|procedure)"
            r"[^.!?;\[\]]{0,130}\.\s*$", contexts[0], re.I
        ):
            return None
    elif not re.search(r"\b(?:we|our|following)\b", quote, re.I):
        from ..research.attribution import aliases

        if not aliases(quote):
            return None
    surname = _first_surname([paper.authors[0].name])
    ref = _match_reference_entry(pages, paper.title, surname, paper.year, paper.doi)
    if ref and surname and ref["marker"].startswith("author-year:"):
        label = ref["marker"].split(":")[1]
        matches = re.findall(r"\b[\w-]+\s+et\s+al\.?[,\s(]+(?:19|20)\d\d[a-z]?\b", quote, re.I)
        if len(matches) == 1 and re.fullmatch(rf"{re.escape(surname)}\s+et\s+al\.?[,\s(]+{label}", matches[0], re.I):
            from ..research.attribution import metric_chain

            if metric_chain(pages, quote, matches[0]):
                return "metric:" + matches[0]
            return matches[0]
        return None
    if not ref or not surname or not re.fullmatch(r"\[\d+\]", ref["marker"]):
        return None
    entry = ref["entry"]
    title_words = re.findall(r"\w+", paper.title)
    if len(title_words) < 4 or not re.search(r"[\W_]*".join(map(re.escape, title_words)), entry, re.I):
        return None
    if not re.search(rf"\b{re.escape(surname)}\b", entry, re.I) or str(paper.year) not in entry:
        return None
    if ref["marker"] in quote:
        from ..research.attribution import following_action

        if following_action(pages, quote, surname, ref["marker"]):
            return "following:" + ref["marker"]
    if extension:
        if ref["marker"] != extension[1]:
            return None
        return "extension:" + ref["marker"]
    return ref["marker"]


class ClassifyCitationTool(_Tool):
    requires_context = False

    spec = ToolSpec(
        name="classify_citation",
        description="基于原文判断引用用途与评价倾向（规则分类，可被 LLM 复核）。",
        input_schema=_schema({"evidence_id": {"type": "string"}}, ["evidence_id"]),
        stages=(WorkflowStage.CITATION_ANALYSIS, WorkflowStage.SYNTHESIS),
    )

    def _run(self, arguments: dict[str, Any], state: Any) -> ToolResult:
        evidence = next((item for item in state.evidence if item.evidence_id == arguments["evidence_id"]), None)
        if evidence is None:
            return ToolResult(tool=self.spec.name, ok=False, error=f"未知证据：{arguments['evidence_id']}")
        if evidence.reason:
            return ToolResult(
                tool=self.spec.name,
                ok=True,
                data={
                    "no_op": True,
                    "evidence": [evidence],
                    "message": f"{evidence.evidence_id} 已分类（{evidence.reason[:60]}），未重复处理",
                },
            )
        quote = evidence.quote or evidence.context or ""
        classification = getattr(getattr(self.context, "config", None), "classification", None)
        mode = getattr(classification, "mode", "hybrid")
        use_guards = getattr(classification, "use_guards", True)
        use_context = getattr(classification, "use_context", True)
        expand_context = bool(getattr(classification, "expand_context", False))
        # 模型看“本句 + 上下文”，避免短句缺少主语而误判；守卫仍只针对本句。
        context_text = evidence.context or ""
        context_expanded = False
        if use_context and expand_context and not context_text and evidence.offsets and evidence.document_id:
            # C4 消融：允许从同一冻结全文补查上下文（与 expand_context 工具同窗口），
            # 只补上下文，不改短引与位置。
            pages = self._pages(evidence.document_id, state)
            page_text = next((page.text for page in pages if page.page == evidence.page), "")
            left = max(0, evidence.offsets[0] - 600)
            right = min(len(page_text), evidence.offsets[1] + 600)
            context_text = page_text[left:right].strip()
            context_expanded = bool(context_text)
        model_text = quote if not use_context or not context_text else quote + "\n[上下文] " + context_text
        target_title = ""
        target_cue = ""
        paper = None
        for cite in state.candidate_citations:
            if cite.citation_id != evidence.citation_id:
                continue
            paper = next(
                (item for item in state.representative_papers if item.paper_id == cite.cited_paper_id),
                None,
            )
            if paper is not None:
                target_title = f"《{paper.title}》（{paper.year or '年份未知'}）"
                surname = paper.authors[0].name.split()[-1:] if paper.authors else [""]
                target_cue = f"{surname[0]} et al., {paper.year or ''}".strip()
            break
        classify_context = self.context if mode != "rule" else SimpleNamespace(llm=None)
        # 规则回退只看证据句本身，避免上下文中其他论文的负面词污染当前引用。
        rule_fallback = mode == "rule" or not getattr(getattr(self.context, "llm", None), "supports_generation", False)
        types, sentiment, reason = _classify(
            quote if rule_fallback else model_text,
            classify_context,
            target_title=target_title,
            target_cue=target_cue,
            section=evidence.section,
            # llm = 纯模型（失败不回退）；hybrid = 模型优先、失败回退规则（默认）。
            allow_rule_fallback=mode != "llm",
        )
        if not types and getattr(getattr(getattr(self.context, "config", None), "agent", None), "strict_llm", False):
            return ToolResult(tool=self.spec.name, ok=False, error=reason)
        links = {}
        resolved = resolved_implementation_marker(
            getattr(self.context, "pages", {}).get(evidence.document_id), paper, quote
        ) if mode == "llm" else None
        if (mode == "llm" and getattr(classification, "reflect", False)
                and evidence.verification_status is VerificationStatus.VERIFIED and evidence.offsets):
            from ..research.reflection import reflect

            types, sentiment, reason = reflect(self.context, evidence, target_title, types, sentiment, reason,
                                               marker=resolved, links=links,
                                               pdf_path=next((d.local_path for d in state.documents
                                                              if d.document_id == evidence.document_id), None))
        outcome = apply_guards(
            quote,
            types,
            sentiment,
            reason,
            section=evidence.section,
            target_title=target_title,
            verified=evidence.verification_status is VerificationStatus.VERIFIED,
            resolved_marker=resolved,
            bound_alias=links.get("alias"),
            switches=GuardSwitches(
                positive=use_guards,
                allow_upgrade=mode != "llm",
                subject=use_guards,
                other=use_guards,
            ),
        )
        types, sentiment = outcome.types, outcome.sentiment
        evaluation_kind = outcome.evaluation_kind
        included = outcome.included
        reason = outcome.reason
        return ToolResult(
            tool=self.spec.name,
            ok=True,
            data={
                "context_expanded": context_expanded,
                "guards_triggered": outcome.triggered,
                "adopted": outcome.adopted,
                "updates": [
                    {
                        "collection": "evidence",
                        "id": evidence.evidence_id,
                        "patch": {
                            "citation_types": [item.value for item in types],
                            "sentiment": sentiment.value,
                            "evaluation_kind": evaluation_kind if sentiment is Sentiment.POSITIVE else None,
                            "included": included,
                            "adoption_verified": outcome.adopted and included,
                            "reason": f"{reason}（{'纳入实质性正向影响' if included else '不计入正向结论'}）",
                        },
                    }
                ]
            },
        )


class ReviewDocumentTool(_Tool):
    """One agent-selected document pair, separate model calls for each quotation."""

    spec = ToolSpec(
        name="review_document",
        description="选择待处理的 document_id，按该文档的引用关系定位并逐句调用 LLM 分类。只传 document_id。",
        input_schema=_schema({"document_id": {"type": "string"}}, ["document_id"]),
        stages=(WorkflowStage.CITATION_ANALYSIS,),
    )

    def _run(self, arguments, state):
        if not self.context.config.agent.strict_llm:
            return ToolResult(tool=self.spec.name, ok=False, error="仅严格模式使用")
        pair = next((item for item in state.pending_pairs() if item["document_id"] == arguments["document_id"]), None)
        if not pair:
            return ToolResult(tool=self.spec.name, ok=False, error="请选择 pending_pairs 中仍待处理的 document_id")
        result = LocateCitationTool(self.context).run(
            {"document_id": pair["document_id"], "paper_id": pair["cited_paper_id"]}, state
        )
        result.tool = self.spec.name
        if not result.ok or result.data.get("no_op") or not result.data.get("evidence"):
            return result
        items = [Evidence.model_validate(row) for row in result.data["evidence"]]
        local = state.model_copy(update={"evidence": [*state.evidence, *items]})
        classifier = ClassifyCitationTool(self.context)
        for item in items:
            classified = classifier.run({"evidence_id": item.evidence_id}, local)
            if classified.ok:
                result.data["updates"].extend(classified.data["updates"])
            else:
                result.data.setdefault("pending_errors", []).append(item.evidence_id)
        return result


class VerifyScholarTool(_Tool):
    spec = ToolSpec(
        name="verify_scholar",
        description="核验引用者头衔/奖项/机构归属（优先用官方个人页；没有则退回 ORCID 公开档案）。",
        input_schema=_schema(
            {"author_id": {"type": "string"}, "url": {"type": "string"}, "organization": {"type": "string"}},
            ["author_id"],
        ),
        stages=(
            WorkflowStage.CITATION_ANALYSIS,
            WorkflowStage.SCHOLAR_VERIFICATION,
            WorkflowStage.SYNTHESIS,
        ),
        search=True,
    )

    def _run(self, arguments: dict[str, Any], state: Any) -> ToolResult:
        ctx = self.context
        author_id = str(arguments["author_id"])
        if re.fullmatch(r"s2:\d+", author_id):
            profile = ctx.authors.get(author_id)
            if not profile or not any(author_id in e.notable_author_ids for e in state.evidence):
                raise ValueError("缺少已绑定的 Semantic Scholar 作者档案")
            author = SimpleNamespace(author_id=author_id, name=profile["name"], orcid=profile["orcid"],
                                     affiliations=profile["institutions"])
        elif re.fullmatch(r"openalex:A\d+", author_id):
            record = ctx.openalex.get_author(author_id.split(":", 1)[1])
            author = build_author(record)
        else:
            return ToolResult(tool=self.spec.name, ok=False, error=f"暂不支持该作者 ID：{author_id}")
        organization = str(arguments.get("organization") or (author.affiliations[0] if author.affiliations else ""))
        url = str(arguments.get("url") or "").strip()
        if getattr(getattr(getattr(ctx, "config", None), "agent", None), "strict_llm", False):
            if author.author_id != author_id or not any(author_id in e.notable_author_ids for e in state.evidence):
                raise ValueError("未绑定正文引用作者")
            from ..research.identity import acl_entry

            award = acl_entry(ctx, author.name, author.affiliations) if hasattr(ctx, "acl_roster") else None
            if award:
                verification = ScholarVerification(author_id=author_id, **award)
                return ToolResult(tool=self.spec.name, ok=True,
                                  data={"verifications": [verification.model_dump(mode="json")]})
            url = ""
            organization = ""
        if not url and author.orcid:
            # 没有官方主页时退回 ORCID 公开档案（仍属官方来源）
            url = f"https://orcid.org/{author.orcid}"
        if not url:
            # 没有官方来源也要落一条 insufficient 记录，避免 Agent 反复重试同一作者。
            verification = ScholarVerification(
                author_id=author_id,
                organization=organization or None,
                status=VerificationStatus.INSUFFICIENT,
            )
            return ToolResult(
                tool=self.spec.name,
                ok=True,
                data={
                    "verifications": [verification.model_dump(mode="json")],
                    "message": f"{author.name} 没有可核验的官方页面或 ORCID，记为 insufficient",
                },
            )
        verification = verify_scholar(
            author.name,
            organization,
            url,
            author_id=author_id,
            use_wikidata=True,
            timeout=10,
        )
        return ToolResult(
            tool=self.spec.name,
            ok=True,
            data={"verifications": [verification.model_dump(mode="json")]},
        )


class ReviseClaimTool(_Tool):
    requires_context = False

    spec = ToolSpec(
        name="revise_claim",
        description="按证据强度收紧或拆分结论（patch 既有 Claim）。",
        input_schema=_schema(
            {
                "claim_id": {"type": "string"},
                "text": {"type": "string"},
                "evidence_ids": {"type": "array", "items": {"type": "string"}},
                "verification_status": {"type": "string"},
            },
            ["claim_id"],
        ),
        stages=(WorkflowStage.SYNTHESIS,),
    )

    def _run(self, arguments: dict[str, Any], state: Any) -> ToolResult:
        claim = next((item for item in state.claims if item.claim_id == arguments["claim_id"]), None)
        if claim is None:
            return ToolResult(tool=self.spec.name, ok=False, error=f"未知结论：{arguments['claim_id']}")
        patch: dict[str, Any] = {}
        if arguments.get("text"):
            patch["text"] = str(arguments["text"])
        if arguments.get("evidence_ids") is not None:
            patch["evidence_ids"] = [str(item) for item in arguments["evidence_ids"]]
        if arguments.get("verification_status"):
            patch["verification_status"] = str(arguments["verification_status"])
        return ToolResult(
            tool=self.spec.name,
            ok=True,
            data={"updates": [{"collection": "claims", "id": claim.claim_id, "patch": patch}]},
        )


class AddClaimTool(_Tool):
    spec = ToolSpec(
        name="add_claim",
        description="用已核验证据登记一条调研结论；证据缺失或未核验时只能是 not_checked/insufficient。",
        input_schema=_schema(
            {
                "text": {"type": "string"},
                "evidence_ids": {"type": "array", "items": {"type": "string"}},
                "verification_status": {"type": "string"},
            },
            ["text", "evidence_ids"],
        ),
        stages=(WorkflowStage.SYNTHESIS, WorkflowStage.REPORTING),
    )

    def _run(self, arguments: dict[str, Any], state: Any) -> ToolResult:
        text = str(arguments.get("text") or "").strip()
        if not text:
            return ToolResult(tool=self.spec.name, ok=False, error="结论文本不能为空")
        evidence_ids = [str(item) for item in arguments.get("evidence_ids") or []]
        known = {item.evidence_id for item in state.evidence}
        unknown = [item for item in evidence_ids if item not in known]
        if unknown:
            return ToolResult(tool=self.spec.name, ok=False, error=f"未知证据：{', '.join(unknown[:5])}")
        status = str(arguments.get("verification_status") or "not_checked")
        seq = _max_seq("claim", [item.claim_id for item in state.claims])
        claim = Claim(
            claim_id=f"claim-{seq:04d}",
            text=text,
            evidence_ids=evidence_ids,
            verification_status=status,
            source="model",
        )
        return ToolResult(
            tool=self.spec.name, ok=True, data={"claims": [claim.model_dump(mode="json")]}
        )


class RejectEvidenceTool(_Tool):
    requires_context = False

    spec = ToolSpec(
        name="reject_evidence",
        description="剔除不满足核验要求的证据并记录原因（保留原始记录）。",
        input_schema=_schema({"evidence_id": {"type": "string"}, "reason": {"type": "string"}}, ["evidence_id", "reason"]),
        stages=(WorkflowStage.SYNTHESIS, WorkflowStage.CITATION_ANALYSIS),
    )

    def _run(self, arguments: dict[str, Any], state: Any) -> ToolResult:
        evidence = next((item for item in state.evidence if item.evidence_id == arguments["evidence_id"]), None)
        if evidence is None:
            return ToolResult(tool=self.spec.name, ok=False, error=f"未知证据：{arguments['evidence_id']}")
        reason = str(arguments["reason"])
        return ToolResult(
            tool=self.spec.name,
            ok=True,
            data={
                "updates": [
                    {
                        "collection": "evidence",
                        "id": evidence.evidence_id,
                        "patch": {"included": False, "reason": f"已剔除：{reason}"},
                    }
                ]
            },
        )


class MarkUnknownTool(_Tool):
    requires_context = False

    """记录证据缺口并置为耗尽；这是“不猜测”的唯一出口。"""

    spec = ToolSpec(
        name="mark_unknown",
        description="证据无法取得或无法核验时，记录未知缺口并结束该分支；禁止用推测填充。",
        input_schema=_schema(
            {
                "target_id": {"type": "string"},
                "reason": {"type": "string"},
                "gap_type": {"type": "string", "enum": [item.value for item in GapType]},
            },
            ["target_id", "reason"],
        ),
        stages=_ALL_STAGES,
    )

    def _run(self, arguments: dict[str, Any], state: Any) -> ToolResult:
        gap_type = GapType(str(arguments.get("gap_type") or GapType.OTHER.value))
        return ToolResult(
            tool=self.spec.name,
            ok=True,
            data={
                "gaps": [_gap(state, gap_type, str(arguments["target_id"]), str(arguments.get("reason") or ""))],
                "message": str(arguments.get("reason") or ""),
            },
        )


class FinishTool(_Tool):
    requires_context = False

    spec = ToolSpec(
        name="finish",
        description="调查充分或预算耗尽时结束运行，并给出停止原因。",
        input_schema=_schema({"reason": {"type": "string"}}, ["reason"]),
        stages=_ALL_STAGES,
    )

    def _run(self, arguments: dict[str, Any], state: Any) -> ToolResult:
        return ToolResult(
            tool="finish",
            ok=True,
            data={"finished": True, "reason": str(arguments["reason"])},
        )


# ---- 参考文献匹配与数字标记定位 -----------------------------------------


def _match_reference_entry(
    pages: list[PageText],
    title: str,
    surname: str | None,
    year: int | None,
    doi: str | None = None,
) -> dict[str, Any] | None:
    if not pages:
        return None
    text = " ".join(page.text for page in pages)
    offsets: list[int] = []
    cursor = 0
    for page in pages:
        offsets.append(cursor)
        cursor += len(page.text) + 1

    heading = None
    for match in re.finditer(r"(?i)\b(references|bibliography|参考文献)\b", text):
        if match.start() > len(text) * 0.4:
            heading = match
    if heading is None:
        return None
    tail = text[heading.end() :]
    if surname and year and len(re.findall(r"\w+", title)) >= 4:
        # A suffix belongs only to this bibliography. Require an adjacent full
        # title and surname within the same author list, never just a year hit.
        pattern = r"[\W_]*".join(map(re.escape, re.findall(r"\w+", title)))
        labels = list(re.finditer(rf"\[{re.escape(surname)} et al\.,?\s+({year}[a-z]?)\]", tail, re.I))
        for label in labels:
            entry = tail[label.end():label.end()+650].split("[")[0]
            if (sum(x[1] == label[1] for x in labels) == 1
                    and re.search(rf"\b{re.escape(surname)}\b", entry[:80], re.I)
                    and re.search(pattern + r"\b", entry, re.I)):
                return {"marker": "author-year:" + label[1].lower(), "entry": entry,
                        "page": _page_of(pages, heading.end()+label.start()), "score": 100}
        matches = list(re.finditer(rf"\b({year}[a-z])\b[.,:\s]+{pattern}\b", tail, re.I))
        if len(matches) == 1:
            match = matches[0]
            authors = re.split(r"\b(?:19|20)\d{2}[a-z]?\b", tail[max(0, match.start()-350):match.start()])[-1]
            authors = re.split(r"(?<!\b[A-Z])\.\s+(?=[A-Z])", authors.strip().rstrip("."))[-1]
            if re.search(rf"\b{re.escape(surname)}\b", authors, re.I):
                return {"marker": "author-year:" + match[1].lower(), "entry": match[0],
                        "page": _page_of(pages, heading.end() + match.start()), "score": 100}
    # Bare years need an unambiguous first author, exact title and a matching in-text citation.
    if (surname and year and len(re.findall(r"\w+", title)) >= 4
            and not re.match(r"\s*(?:\[\d+\]|\d{1,3}\.)\s+[A-Z]", tail)
            and re.search(rf"\b{re.escape(surname)}\s+et\s+al\.?[,\s(]+{year}\b", text[:heading.start()], re.I)):
        first = rf"(?:^\s*|[.?!]\s+)(?:[\w’'-]+\s+){{0,3}}{re.escape(surname)}(?=,|\s+and|\.)"
        records = list(re.finditer(first + rf"(?:(?!\b(?:19|20)\d\d\b).){{0,280}}?\.\s+{year}\.\s+", tail))
        if len(records) == 1 and re.match(pattern + r"\b", tail[records[0].end():], re.I):
            index = records[0].start()
            return {"marker": f"author-year:{year}", "entry": tail[index:records[0].end()+len(title)],
                    "page": _page_of(pages, heading.end()+index), "score": 100}
    entries = _parse_reference_entries(tail)
    if not entries:
        return None

    title_tokens = {token for token in re.findall(r"[a-z0-9]{4,}", title.lower()) if token not in _STOPWORDS}
    best: tuple[float, dict[str, Any]] | None = None
    tied = False
    for entry in entries:
        raw = entry["raw"]
        low = raw.lower()
        score = sum(1 for token in title_tokens if token in low)
        # DOI 是最强的消歧线索：同一作者同年多篇论文标题不同，DOI 不会混。
        entry_dois = re.findall(r"10\.\d{4,9}/[^\s,;\]\)]+", low)
        if doi and entry_dois:
            if not any(item.rstrip(".") == doi.lower().rstrip(".") for item in entry_dois):
                continue
            score += 1000
        elif not title_tokens or score < min(2, len(title_tokens)):
            # A surname and a year alone cannot identify the cited work.
            continue
        if surname and surname.lower() in low:
            score += 2
        if year and str(year) in raw:
            score += 1
        if best is None or score > best[0]:
            best = (score, entry)
            tied = False
        elif score == best[0]:
            tied = True
    if best is None or best[0] < 3 or tied:
        return None
    entry = best[1]
    absolute = heading.end() + entry["offset"]
    return {
        "marker": entry["marker"],
        "entry": entry["raw"][:600],
        "page": _page_of(pages, absolute),
        "score": best[0],
    }


_STOPWORDS = {"with", "from", "that", "this", "using", "based", "into", "over", "under", "between", "study"}


def _parse_reference_entries(tail: str) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    brackets = list(re.finditer(r"\[(\d{1,4})\]", tail))
    if len(brackets) >= 5:
        for index, match in enumerate(brackets):
            end = brackets[index + 1].start() if index + 1 < len(brackets) else len(tail)
            entries.append(
                {
                    "marker": f"[{match.group(1)}]",
                    "offset": match.start(),
                    "raw": " ".join(tail[match.end() : end].split())[:400],
                }
            )
        return entries
    # PDFs often flatten a numbered bibliography into one line. Only
    # accept inline numbers in a consecutive sequence, not page counts.
    lines = list(re.finditer(r"(?m)^\s*(\d{1,3})\.\s+", tail))
    sequence = []
    for match in re.finditer(r"(?<!\S)(\d{1,3})\.\s+(?=[A-ZÀ-ÖØ-Þ])", tail):
        if int(match[1]) == len(sequence) + 1:
            sequence.append(match)
    if len(sequence) >= 3 and len(sequence) > len(lines):
        lines = sequence
    elif len(lines) == 1 and len(tail) > 600:
        return []
    for index, match in enumerate(lines):
        end = lines[index + 1].start() if index + 1 < len(lines) else len(tail)
        entries.append(
            {
                "marker": f"{match.group(1)}.",
                "offset": match.start(),
                "raw": " ".join(tail[match.end() : end].split())[:400],
            }
        )
    return entries


_STOPWORDS = {
    "with", "from", "into", "over", "that", "this", "these", "those", "based", "using",
    "toward", "towards", "for", "and", "the", "a", "an", "of", "in", "on", "via",
    "under", "their", "its", "our",
}


def _title_tokens(title: str) -> list[str]:
    return [t.lower() for t in re.findall(r"[A-Za-z][A-Za-z\-]{3,}", title) if t.lower() not in _STOPWORDS]


def _has_title_signal(mention: Any, pages: list[PageText], tokens: list[str]) -> bool:
    """引用短句或邻近正文必须出现目标论文的标题词，用于排除“同姓同年”的参考文献命中。"""

    page = next((item for item in pages if item.page == mention.page), None)
    window = ""
    if page is not None:
        window = page.text[max(0, mention.start - 350) : mention.end + 350]
    text = (mention.quote + " " + window).lower()
    return any(token in text or token.replace("-", "") in text for token in tokens) or bool(
        re.search(r"(?<![-\w])r-?gats?\b(?![+-])", mention.quote, re.I)
        and {"relational", "attention"}.issubset(tokens)
    )


def _contains_marker(group: str, marker: str) -> bool:
    digits = marker.strip("[](). ")
    if not digits.isdigit():
        return False
    for part in re.split("[,;]", group.strip("[]")):
        bounds = re.fullmatch(r"\s*(\d+)(?:\s*[-–]\s*(\d+))?\s*", part)
        if bounds and int(bounds[1]) <= int(digits) <= int(bounds[2] or bounds[1]):
            return True
    return False


def _marker_mentions(pages: list[PageText], marker: str) -> list[Any]:
    if not pages or not marker:
        return []
    import bisect

    starts: list[int] = []
    cursor = 0
    for page in pages:
        starts.append(cursor)
        cursor += len(page.text) + 1
    combined = " ".join(page.text for page in pages)
    spans = [m.span() for m in re.finditer(r"\[[\d,; –-]+\]", combined) if _contains_marker(m.group(), marker)]
    found: list[Any] = []
    for match_start, match_end in spans:
        start, end = _sentence_bounds_for(combined, match_start, match_end)
        quote = combined[start:end].strip()
        if len(quote) < 15:
            continue
        page_index = bisect.bisect_right(starts, start) - 1
        page_start = starts[max(page_index, 0)]
        found.append(
            type(
                "Mention",
                (),
                {
                    "needle": marker,
                    "page": pages[max(page_index, 0)].page,
                    "quote": quote,
                    "start": start - page_start,
                    "end": end - page_start,
                },
            )()
        )
    return found


def _sentence_bounds_for(text: str, start: int, end: int) -> tuple[int, int]:
    # Protect author abbreviations without changing page offsets.
    text = re.sub(r"(?i)\bet al\.(?=\s*\[)", lambda m: m[0][:-1] + "·", text)
    left = max(text.rfind(". ", 0, start), text.rfind("? ", 0, start), text.rfind("! ", 0, start))
    left = 0 if left < 0 else left + 2
    right_candidates = [
        text.find(". ", end),
        text.find("? ", end),
        text.find("! ", end),
    ]
    right_candidates = [pos for pos in right_candidates if pos >= 0]
    right = (min(right_candidates) + 1) if right_candidates else min(len(text), end + 300)
    # Long tables may precede a marker without sentence punctuation.
    left = max(left, end - 400)
    return left, min(right, left + 700)


def default_registry(context: ToolContext | None = None) -> ToolRegistry:
    """注册全部工具；阶段限制按 TASK.md §4 的固定阶段划分。"""

    strict = getattr(getattr(getattr(context, "config", None), "agent", None), "strict_llm", False)
    tools = [
        SearchAuthorTool(context),
        VerifyAuthorTool(context),
        SearchPublicationsTool(context),
        SelectPapersTool(context),
        ReviseSelectionTool(context),
        CollectCitationsTool(context),
        FindOpenVersionTool(context),
        MatchReferenceTool(context),
        LocateCitationTool(context),
        ExpandContextTool(context),
        ClassifyCitationTool(context),
        *([ReviewDocumentTool(context)] if strict else []),
        VerifyScholarTool(context),
        ReviseClaimTool(context),
        AddClaimTool(context),
        RejectEvidenceTool(context),
        MarkUnknownTool(context),
        FinishTool(context),
    ]
    return ToolRegistry(tools)
