"""OpenAlex 数据源客户端。

只用免费接口（无 key 也能用，带上 mailto 进入 polite pool）。
文档：https://docs.openalex.org
"""

from __future__ import annotations

import os
from typing import Any

from .http import HttpClient

OPENALEX_BASE = "https://api.openalex.org"
# polite pool 需要邮箱参数；可用环境变量覆盖，避免把个人邮箱写进代码分支
DEFAULT_MAILTO = os.environ.get("OPENALEX_MAILTO") or os.environ.get("UNPAYWALL_EMAIL") or "contact@example.com"
# 2026-12 起 OpenAlex 匿名访问不能用 cursor 翻页（第 2 页起返回 401）；
# 没配 key 时自动退回 page=N 翻页，保证基线/消融运行不依赖 key。
OPENALEX_API_KEY = os.environ.get("OPENALEX_API_KEY") or ""

AUTHOR_FIELDS = "id,display_name,orcid,works_count,last_known_institutions,summary_stats,topics"
WORK_FIELDS = "id,doi,title,publication_year,cited_by_count,authorships,primary_location,type"


def short_id(value: str) -> str:
    """把 https://openalex.org/A123 或 A123 统一成 A123。"""
    return value.rstrip("/").rsplit("/", 1)[-1]


class OpenAlexClient:
    def __init__(self, http: HttpClient | None = None, *, mailto: str | None = None) -> None:
        self._http = http or HttpClient(base_url=OPENALEX_BASE)
        self.list_limited = False
        self._mailto = mailto or DEFAULT_MAILTO
        self._key = os.getenv("OPENALEX_API_KEY") or OPENALEX_API_KEY

    def close(self) -> None:
        self._http.close()

    def _params(self, **kwargs: Any) -> dict[str, Any]:
        params = dict(kwargs)
        if self._mailto:
            params["mailto"] = self._mailto
        if self._key:
            params["api_key"] = self._key
        return params

    def _list_works(self, filters: list[str], *, per_page: int, max_pages: int, sort: str | None = None) -> list[dict[str, Any]]:
        """按页拉取 /works：有 key 用 cursor，没有 key 用 page 翻页。"""

        from .errors import ProviderError

        if self.list_limited:
            raise ProviderError("OpenAlex list quota exhausted", status=429)
        fields = WORK_FIELDS
        if any(f.startswith("author.id:") for f in filters):
            fields += ",abstract_inverted_index"
        works: list[dict[str, Any]] = []
        cursor = "*"
        for index in range(max_pages):
            paging: dict[str, Any] = (
                {"cursor": cursor} if self._key else {"page": index + 1}
            )
            extra: dict[str, Any] = {"sort": sort} if sort else {}
            try:
                data = self._http.get_json("/works", self._params(
                    filter=",".join(filters), **{"per-page": per_page}, **paging, **extra, select=fields,
                ))
            except ProviderError as exc:
                self.list_limited = exc.status == 429
                if works and self.list_limited:
                    break
                raise
            page = list(data.get("results") or [])
            works.extend(page)
            cursor = (data.get("meta") or {}).get("next_cursor")
            total = (data.get("meta") or {}).get("count")
            if not page or (self._key and not cursor) or (isinstance(total, int) and len(works) >= total):
                break
        return works

    # ---- 作者 -----------------------------------------------------------

    def search_authors(self, query: str, *, per_page: int = 50) -> list[dict[str, Any]]:
        data = self._http.get_json(
            "/authors",
            self._params(search=query, **{"per-page": per_page}, select=AUTHOR_FIELDS),
        )
        return list(data.get("results") or [])

    def get_author(self, author_id: str) -> dict[str, Any]:
        return self._http.get_json(f"/authors/{short_id(author_id)}", self._params(select=AUTHOR_FIELDS))

    def get_work_by_doi(self, doi: str) -> dict[str, Any]:
        from urllib.parse import quote

        return self._http.get_json("/works/https://doi.org/" + quote(doi, safe="/"), self._params())

    def get_work(self, work_id: str) -> dict[str, Any]:
        """单篇论文元数据（含 open_access / locations，用于找开放 PDF）。"""
        return self._http.get_json(f"/works/{short_id(work_id)}")

    def find_author_by_orcid(self, orcid: str) -> list[dict[str, Any]]:
        data = self._http.get_json(
            "/authors",
            self._params(filter=f"orcid:{orcid}", select=AUTHOR_FIELDS),
        )
        return list(data.get("results") or [])

    # ---- 论文 -----------------------------------------------------------

    def list_author_works(
        self,
        author_id: str,
        *,
        from_year: int | None = None,
        to_year: int | None = None,
        per_page: int = 200,
        max_pages: int = 20,
    ) -> list[dict[str, Any]]:
        filters = [f"author.id:{short_id(author_id)}"]
        if from_year is not None:
            filters.append(f"from_publication_date:{from_year}-01-01")
        if to_year is not None:
            filters.append(f"to_publication_date:{to_year}-12-31")

        return self._list_works(filters, per_page=per_page, max_pages=max_pages)

    def list_citing_works(
        self,
        work_id: str,
        *,
        from_year: int | None = None,
        to_year: int | None = None,
        per_page: int = 100,
        max_pages: int = 5,
        sort: str = "cited_by_count:desc",
    ) -> list[dict[str, Any]]:
        """返回引用 work_id 的后续论文（cites: 过滤），默认按被引降序。"""
        filters = [f"cites:{short_id(work_id)}"]
        if from_year is not None:
            filters.append(f"from_publication_date:{from_year}-01-01")
        if to_year is not None:
            filters.append(f"to_publication_date:{to_year}-12-31")

        return self._list_works(filters, per_page=per_page, max_pages=max_pages, sort=sort)
