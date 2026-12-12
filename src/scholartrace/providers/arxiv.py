"""arXiv API 客户端：按标题查预印本 PDF。

arXiv API 返回 Atom XML；这里只取标题最接近的条目，避免把同名预印本
当成目标论文。找不到时返回 None，不影响主流程。
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any

import httpx

ARXIV_API = "https://export.arxiv.org/api/query"
_ATOM = "{http://www.w3.org/2005/Atom}"


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


class ArxivClient:
    def search_pdf(self, title: str, *, max_results: int = 5, timeout: float = 30.0) -> str | None:
        query = f'ti:"{title}"'
        try:
            response = httpx.get(
                ARXIV_API,
                params={"search_query": query, "start": 0, "max_results": max_results},
                timeout=timeout,
                headers={"User-Agent": "ScholarTrace/0.1"},
            )
        except httpx.HTTPError:
            return None
        if response.status_code >= 400:
            return None
        try:
            root = ET.fromstring(response.text)
        except ET.ParseError:
            return None
        wanted = _norm(title)
        best: tuple[float, str] | None = None
        for entry in root.findall(f"{_ATOM}entry"):
            entry_title = _norm(" ".join(entry.findtext(f"{_ATOM}title", default="").split()))
            if not entry_title:
                continue
            overlap = len(set(wanted.split()) & set(entry_title.split()))
            score = overlap / max(1, len(set(wanted.split())))
            pdf = ""
            for link in entry.findall(f"{_ATOM}link"):
                if (link.get("title") or "").lower() == "pdf" or (link.get("type") or "").lower() == "application/pdf":
                    pdf = link.get("href") or ""
                    break
            if not pdf:
                entry_id = entry.findtext(f"{_ATOM}id", default="").rsplit("/", 1)[-1]
                if entry_id:
                    pdf = f"https://arxiv.org/pdf/{entry_id}"
            if pdf and (best is None or score > best[0]):
                best = (score, pdf)
        if best is None or best[0] < 0.5:
            return None
        return best[1]
