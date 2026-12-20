"""全文获取与引用句证据提取（WP3）。

只做两件事：把候选引用论文的 PDF 落盘（记录 sha256），再从正文里
抽出与代表作标题相关的**原文句子**。抽取句不做任何改写，供后续
分类与人工复核回查。
"""

from __future__ import annotations

import hashlib
import re
import time
import unicodedata
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path

import httpx

from ..providers.errors import ProviderError

__all__ = [
    "Mention",
    "PageText",
    "detect_section",
    "detect_section_from_pdf",
    "download_pdf",
    "extract_pages",
    "find_mentions",
    "open_access_pdf",
    "pdf_title_conflict",
    "split_sentences",
]

PDF_HEADERS = {
    "User-Agent": "ScholarTrace/0.1 (mailto:lifan@sjtu.edu.cn)",
    "Accept": "application/pdf,*/*",
}
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_SOFT_HYPHEN = "\u00ad"
_SENTINEL = "\uE000"  # 保护缩写里的句点，避免切句把 "et al." 当成句末
_ABBREVIATIONS = re.compile(
    r"(?i)\b(et al|e\.g|i\.e|fig|eq|vs|no|pp|sec|cf|dr|prof|inc|ltd|etc|vol)\.",
)
# 只有带“引用标记”的句子才算正文引用语境：作者-年份、et al. 或数字编号。
# 这样可以过滤“章节标题 / 方法段里顺带出现作者名”的伪命中。
_CITATION_CUE = re.compile(
    r"(?:"
    r"\[\s*\d+(?:\s*[,–\-]\s*\d+)*\s*\]"
    r"|\(\s*[A-Z][A-Za-z'\-]+(?:\s+et\s+al\.?)?[^()]{0,70}?\b(?:19|20)\d{2}[a-z]?\s*\)"
    r"|\bet\s+al\.?,?\s*\(?(?:19|20)\d{2}"
    r"|\b[A-Z][A-Za-z'\-]+\s+et\s+al\."
    r")"
)
_HEADING_START = re.compile(r"^\s*\d+(?:\.\d+)*\s")
_METHOD_CUE = re.compile(r"\br-?gats?\b|\bsg[- ]?net\b|syntax-guided", re.IGNORECASE)


def _sentence_slice(text: str, needle_at: int) -> tuple[int, int]:
    """把 needle 所在的整句从一段文本里切出来（保留相对偏移）。"""
    for match in re.finditer(r"[^.!?]+[.!?]?", text):
        if match.start() <= needle_at < match.end() or (
            match.end() == len(text) and needle_at >= match.start()
        ):
            return match.start(), match.end()
    return 0, len(text)


@dataclass(frozen=True)
class PageText:
    page: int
    text: str


@dataclass(frozen=True)
class Mention:
    """正文中与某篇代表作相关的一句话。"""

    needle: str
    page: int
    quote: str
    start: int
    end: int


def download_pdf(
    url: str,
    dest_dir: Path,
    *,
    filename: str | None = None,
    timeout: float = 90.0,
    max_retries: int = 2,
    client: httpx.Client | None = None,
    max_bytes: int = 50 * 1024 * 1024,
) -> tuple[Path, str]:
    """下载 PDF 并校验；返回 (路径, sha256)。网络错误按指数退避重试。"""
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = filename or (hashlib.sha256(url.encode()).hexdigest()[:16] + ".pdf")
    if not name.lower().endswith(".pdf"):
        name += ".pdf"
    path = dest_dir / name
    if client is None:
        from .pdf_reuse import reuse_pdf

        reused = reuse_pdf(url, path, max_bytes)
        if reused:
            return reused

    last_error: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            request = {"follow_redirects": True, "timeout": timeout, "headers": PDF_HEADERS}
            started = time.monotonic()
            content = bytearray()
            with (httpx.Client() if client is None else nullcontext(client)) as http:
                with http.stream("GET", url, **request) as response:
                    if response.status_code >= 400:
                        raise ProviderError(f"PDF 请求失败 {response.status_code}", status=response.status_code, url=url)
                    for chunk in response.iter_bytes():
                        if time.monotonic() - started > timeout * 2:
                            raise ProviderError("PDF 下载耗时过长", url=url)
                        if len(content) + len(chunk) > max_bytes:
                            raise ProviderError("PDF 文件过大", status=response.status_code, url=url)
                        content.extend(chunk)
                        if len(content) >= 4 and not content.startswith(b"%PDF"):
                            raise ProviderError("响应不是 PDF 文件", status=response.status_code, url=url)
            if not content.startswith(b"%PDF"):
                raise ProviderError("响应不是 PDF 文件", status=response.status_code, url=url)
            if len(content) < 20_000:
                raise ProviderError(f"PDF 文件过小（{len(content)} 字节）", url=url)

            path.write_bytes(content)
            return path, hashlib.sha256(content).hexdigest()
        except ProviderError as exc:
            last_error = exc
            if exc.status is not None and exc.status < 500:
                break
        except (httpx.HTTPError, OSError) as exc:  # 网络抖动重试
            last_error = exc
        if attempt < max_retries:
            time.sleep(1.5 * (2**attempt))
    raise ProviderError(str(last_error) or "PDF 下载失败", url=url)


def extract_pages(pdf_path: Path) -> list[PageText]:
    """用 PyMuPDF 抽取每页文本（去软连字符、合并换行、压缩空白）。"""
    import fitz  # PyMuPDF，按需导入

    pages: list[PageText] = []
    try:
        with fitz.open(str(pdf_path)) as doc:
            for index, page in enumerate(doc, start=1):
                pages.append(PageText(page=index, text=_normalise_text(page.get_text("text"))))
    except Exception as exc:  # fitz 的异常类型不稳定
        raise ProviderError(f"PDF 解析失败：{exc}", url=str(pdf_path)) from exc
    return pages


def _normalise_text(text: str) -> str:
    text = text.replace(_SOFT_HYPHEN, "")
    text = re.sub(r"-\n+", "", text)  # 行尾断词
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _protect(text: str) -> str:
    text = re.sub(r"(?<=\d)\.(?=\d)", _SENTINEL, text)
    return _ABBREVIATIONS.sub(lambda m: m.group().replace(".", _SENTINEL), text)


def split_sentences(text: str) -> list[str]:
    """按句末标点切句；保留标点，过滤空白片段（缩写 et al./e.g. 不切）。"""
    protected = _protect(text)
    return [s.replace(_SENTINEL, ".").strip() for s in _SENTENCE_SPLIT.split(protected) if s.strip()]


_REFERENCE_STYLE = re.compile(
    r"(Proceedings of|In ACL|In EMNLP|In COLING|In NAACL|In AAAI|In IJCAI|In NeurIPS|"
    r"In ICLR|In ICML|In Findings|pp\.\s*\d+|pages\s+\d+\s*[–-]\s*\d+)",
)
_AUTHOR_LIST = re.compile(r"([A-Z][\w.'-]+(?:\s+[A-Z][\w.'-]+)+,\s+){2,}")


def _looks_like_reference(text: str, start: int, end: int) -> bool:
    """启发式识别参考文献条目（标题常出现在文末参考文献里，不能当正文证据）。

    同时看句子本身和前后各约 250 字符的上下文：正文里几乎不会紧跟
    "In Proceedings of ... pages ..." 或一长串作者名。
    """
    quote = text[start:end]
    if _REFERENCE_STYLE.search(quote):
        return True
    window = text[max(0, start - 250) : min(len(text), end + 250)]
    if _REFERENCE_STYLE.search(window):
        return True
    if _AUTHOR_LIST.search(window):
        return True
    tail = text[end : end + 40]
    return bool(re.match(r"^\s*(19|20)\d{2}\s*[a-z]?\.", tail))


def citation_needles(title: str, *, first_author_surname: str | None = None, year: int | str | None = None) -> list[str]:
    """为一篇被引论文生成正文检索串：方法名、标题、短标题、第一作者+年份。"""
    needles: list[str] = []
    if title:
        needles.append(title)
        if ":" in title:
            prefix, rest = title.split(":", 1)
            needles.append(prefix.strip())
            if re.fullmatch(r"[A-Za-z]{1,8}-[A-Za-z]{2,8}", prefix.strip()):
                needles.append(prefix.strip().replace("-", ""))
            # 冒号后的副标题也可能被正文单独引用（如 SG-Net 的
            # “Syntax-Guided ...”），只加冒号前缀会漏掉这类句子。
            needles.append(rest.strip())
            head = rest.strip().split(" ")[0] if rest.strip() else ""
            if len(head) >= 4:
                needles.append(head)
        words = title.split()
        if len(words) > 8:
            needles.append(" ".join(words[:8]))
        if title.lower().startswith("relational graph attention"):
            needles.extend(["relational graph attention", "RGAT", "R-GAT"])
    if first_author_surname and year:
        needles.extend(
            [
                f"{first_author_surname} et al., {year}",
                f"{first_author_surname} et al. ({year})",
                f"{first_author_surname} et al. {year}",
            ]
        )
    seen: set[str] = set()
    unique: list[str] = []
    for needle in needles:
        key = re.sub(r"\s+", " ", needle).strip().lower()
        if key and key not in seen:
            seen.add(key)
            unique.append(needle)
    return unique


def _sentence_bounds(text: str, position: int, length: int) -> tuple[int, int]:
    """返回包含 [position, position+length) 的句子在 text 中的起止。"""
    start = max(0, position - 2_000)
    end = min(len(text), position + length + 2_000)
    window = _protect(text[start:end])
    rel = position - start

    left = 0
    for match in re.finditer(r"[.!?]\s+", window[:rel]):
        left = match.end()
    if rel == 0:
        left = 0

    right = len(window)
    for match in re.finditer(r"[.!?]\s+", window[rel:]):
        right = rel + match.end()
        break

    sentence = window[left:right].replace(_SENTINEL, ".").strip()
    if not sentence:
        sentence = window[rel : rel + length].replace(_SENTINEL, ".").strip()
    # 在窗口内重新定位去空白后的句子起点
    stripped = window[left:right]
    lead = len(stripped) - len(stripped.lstrip())
    return start + left + lead, start + left + len(stripped.rstrip())


_SECTION_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\bintroduction\b", "introduction"),
    (r"\brelated works?\b", "related_work"),
    (r"\bbackground\b", "background"),
    (r"\bpreliminar(y|ies)\b", "background"),
    (r"\bbaselines?\b", "experiments"),
    (r"\bexperiment(s|al)?\b", "experiments"),
    (r"\bresults?\b", "experiments"),
    (r"\bmethod(s|ology)?\b", "method"),
    (r"\bapproach\b", "method"),
    (r"\bmodel\b", "method"),
    (r"\bconclusion(s)?\b", "conclusion"),
    (r"\bdiscussion\b", "discussion"),
    (r"\breferences?\b", "references"),
)
_SECTION_VERB = re.compile(
    r"\b(is|are|was|were|has|have|can|could|may|might|will|would|"
    r"propose|proposes|use|uses|used|using|achieve|achieves)\b",
    re.IGNORECASE,
)
_SECTION_NUMBER = re.compile(r"^\d+(?:\.\d+)*\s+")


def detect_section(text: str, offset: int) -> str | None:
    """从引用句往前找最近的章节标题，返回统一的 section 名。

    只认短标题行（无句末标点、不含谓语动词），避免把 “Our method is ...”
    这类正文句子当成标题。找不到已知关键词时，若有编号标题则归为 method；
    否则返回 None，交给后续的主语判断兜底。
    """

    lines = text[: max(0, offset)].splitlines()[-200:]
    numbered: str | None = None
    for line in reversed(lines):
        stripped = line.strip()
        if not stripped or len(stripped) > 90 or stripped.endswith((".", ",", ";", ":")):
            continue
        if not re.match(r"^(?:\d+(?:\.\d+)*\s+)?[A-Z]", stripped):
            continue
        if _SECTION_VERB.search(stripped):
            continue
        low = stripped.lower()
        for pattern, name in _SECTION_PATTERNS:
            if re.search(pattern, low):
                return name
        if numbered is None and _SECTION_NUMBER.match(stripped):
            numbered = stripped
    return "method" if numbered else None


def detect_section_from_pdf(pdf_path: Path, page_number: int, quote: str) -> str | None:
    """用 PDF 原始分页文本（保留换行）判断引用句所在章节。

    ``extract_pages`` 会把整页压成一行，无法识别标题；这里重新读取该页
    原始文本，先定位引用句所在行，再往前找标题。找不到时返回 None。
    """

    import fitz  # PyMuPDF，按需导入

    try:
        with fitz.open(str(pdf_path)) as doc:
            raw = doc[page_number - 1].get_text("text")
    except Exception:  # noqa: BLE001 - 章节检测失败不应影响证据定位
        return None
    lines = raw.splitlines()
    norm_lines = [re.sub(r"\s+", " ", line).strip() for line in lines]
    raw_norm = " ".join(norm_lines)
    prefix = re.sub(r"\s+", " ", quote[:40]).strip()
    index = raw_norm.find(prefix)
    if index < 0:
        index = raw_norm.find(prefix[:20])
    # 把归一化文本中的位置映射回原始行号，兼容引用句跨行的情况。
    line_index = 0
    if index >= 0:
        cursor = 0
        for line_number, norm_line in enumerate(norm_lines):
            if cursor + len(norm_line) >= index:
                line_index = line_number
                break
            cursor += len(norm_line) + 1
    window = "\n".join(lines[: line_index + 1])
    return detect_section(window, len(window))


def find_mentions(
    pages: list[PageText],
    needles: list[str],
    *,
    per_needle: int = 2,
    max_quote: int = 700,
) -> list[Mention]:
    """在全文（跨页拼接）里找包含 needle 的句子（每 needle 最多 per_needle 处，跨句去重）。

    跨页拼接是为了避免句子在分页处被截断；offset 以句子起始所在页为准。
    """
    import bisect

    if not pages:
        return []
    starts: list[tuple[int, int]] = []
    offset = 0
    for page in pages:
        starts.append((offset, page.page))
        offset += len(page.text) + 1
    combined = " ".join(page.text for page in pages)
    page_offsets = [item[0] for item in starts]
    low = combined.lower()

    found: list[Mention] = []
    seen: set[str] = set()
    normalised: list[tuple[str, str]] = []
    for needle in needles:
        key = re.sub(r"\s+", " ", needle).strip().lower()
        # 方法名/模型名可能很短（SG-Net、R-GAT），不能一律按 8 字符截断；
        # citation_needles 只会加入标题、冒号前缀和作者-年份，短 needle 也是安全线索。
        if len(key) >= 4:
            normalised.append((needle, key))

    for needle, key in normalised:
        hits = 0
        cursor = 0
        while hits < per_needle:
            index = low.find(key, cursor)
            if index < 0:
                break
            start, end = _sentence_bounds(combined, index, len(key))
            # 缩到 needle 所在的那一句，避免把章节标题 + 整段方法描述一起带出来。
            segment = _protect(combined[start:end])
            clause_start, clause_end = _sentence_slice(segment, index - start)
            start, end = start + clause_start, start + clause_end
            start += len(combined[start:end]) - len(combined[start:end].lstrip())
            end = start + len(combined[start:end].rstrip())
            quote = combined[start:end]
            if _HEADING_START.match(quote):
                body = re.search(r"\b(?:We|Our|In this paper|This study)\b", quote[:90])
                if body and body.start() < index - start:
                    start += body.start()
                    quote = quote[body.start():]
            has_cue = bool(_CITATION_CUE.search(quote) or _METHOD_CUE.search(quote))
            if (
                quote
                and len(quote) <= max_quote
                and len(quote) >= 25
                and not _HEADING_START.match(quote)
                and has_cue
                and quote not in seen
                and not _looks_like_reference(combined, start, end)
            ):
                page_index = bisect.bisect_right(page_offsets, start) - 1
                page_number = starts[page_index][1]
                page_start = page_offsets[page_index]
                seen.add(quote)
                found.append(
                    Mention(
                        needle=needle,
                        page=page_number,
                        quote=quote,
                        start=start - page_start,
                        end=end - page_start,
                    )
                )
                hits += 1
            cursor = index + len(key)
    return found


def pdf_title_conflict(title: str, first_page: str) -> bool:
    """Flag major mismatches only. Shared title words allow preprint title variants."""
    def words(text: str) -> set[str]:
        text = unicodedata.normalize("NFKC", text).lower()
        return set(re.findall(r"[a-z]{4,}", re.sub(r"(?<=[a-z])-\s+(?=[a-z])", "", text)))

    expected = words(title)
    expected -= {"with", "from", "using", "into"}
    front = re.split(r"(?i)\babstract\b", first_page[:1300], maxsplit=1)[0]
    if len(expected) >= 5 and len(words(front)) >= 5 and len(expected & words(front)) < 0.75 * len(expected):
        return True
    opening = words(first_page[:1300])
    return len(expected) >= 5 and len(opening) >= 30 and len(expected & opening) * 2 < len(expected)


def open_access_pdf(work: dict) -> str | None:
    """从 OpenAlex work 记录里找开放获取 PDF 链接（oa_url / pdf_url / .pdf 落地页）。"""
    candidates: list[str] = []
    oa = (work.get("open_access") or {}).get("oa_url")
    if oa:
        candidates.append(oa)
    for location in work.get("locations") or []:
        if location.get("pdf_url"):
            candidates.append(location["pdf_url"])
        landing = location.get("landing_page_url") or ""
        if landing.lower().endswith(".pdf"):
            candidates.append(landing)
    primary = work.get("primary_location") or {}
    if primary.get("pdf_url"):
        candidates.append(primary["pdf_url"])
    for url in candidates:
        if url and url.startswith("http"):
            return url
    return None
