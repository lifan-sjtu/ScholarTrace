"""Semantic Scholar 数据源客户端（可选增强源）。

无 key 时共享限流池，429 很常见；HttpClient 已带退避重试，
调用方仍应限制频率（例如每篇代表作只取一次引用列表）。
文档：https://api.semanticscholar.org/graph/v1
"""

from __future__ import annotations

from typing import Any

from .http import HttpClient

S2_BASE = "https://api.semanticscholar.org/graph/v1"


class SemanticScholarClient:
    def __init__(self, http: HttpClient | None = None, *, api_key: str | None = None,
                 timeout: float = 30, max_retries: int = 3) -> None:
        headers = {"x-api-key": api_key} if api_key else None
        self._http = http or HttpClient(base_url=S2_BASE, headers=headers, timeout=timeout, max_retries=max_retries)

    def close(self) -> None:
        self._http.close()

    def author_profile(self, author_id: str) -> dict[str, Any]:
        return self._http.get_json(f"/author/{author_id}", {"fields": "name,externalIds,hIndex,affiliations"})

    def search_authors(self, query: str, *, limit: int = 50) -> list[dict[str, Any]]:
        data = self._http.get_json(
            "/author/search",
            {"query": query, "limit": limit, "fields": "name,affiliations,paperCount,citationCount,externalIds"},
        )
        return list(data.get("data") or [])

    def paper_authors(self, paper_id: str) -> list[dict[str, Any]]:
        result = self._http.get_json(f"/paper/{paper_id}/authors", {"fields": "name"})
        return [] if result.get("next") else list(result.get("data") or [])

    def author_papers(self, author_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
        data = self._http.get_json(
            f"/author/{author_id}/papers",
            {"limit": limit, "fields": "paperId,title,year,citationCount,externalIds,venue"},
        )
        return list(data.get("data") or [])

    def get_paper(self, paper_id: str, *, fields: str = "openAccessPdf,externalIds") -> dict[str, Any]:
        """按 DOI:xxx 或 S2 paperId 取单篇元数据（含 openAccessPdf）。"""
        return dict(self._http.get_json(f"/paper/{paper_id}", {"fields": fields}) or {})

    def paper_citation_contexts(
        self,
        paper_id: str,
        *,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """引用句 + 引用意图（不需要 PDF）。

        S2 的 `contextsWithIntent` 返回 `{context, intents}`，intents 取值
        methodology / background / result；适合在全文不可得时补充“引用语境”，
        但它不是全文核验，证据应标 insufficient 而不是 verified。
        """

        data = self._http.get_json(
            f"/paper/{paper_id}/citations",
            {
                "limit": limit,
                "fields": (
                    "citingPaper.paperId,citingPaper.title,citingPaper.externalIds,"
                    "contextsWithIntent,intents,isInfluential"
                ),
            },
        )
        return list(data.get("data") or [])

    def paper_citations(
        self,
        paper_id: str,
        *,
        limit: int = 100,
        fields: str = "paperId,title,year,citationCount,externalIds,authors,openAccessPdf",
    ) -> list[dict[str, Any]]:
        """引用某论文的后续论文；contexts 是该论文里引用目标论文的上下文句子。"""
        data = self._http.get_json(f"/paper/{paper_id}/citations", {"limit": limit, "fields": fields})
        return list(data.get("data") or [])
