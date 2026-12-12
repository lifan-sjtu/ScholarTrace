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

AUTHOR_FIELDS = "id,display_name,orcid,works_count,last_known_institutions,summary_stats,topics"
WORK_FIELDS = "id,doi,title,publication_year,cited_by_count,authorships,primary_location,type"


def short_id(value: str) -> str:
    """把 https://openalex.org/A123 或 A123 统一成 A123。"""
    return value.rstrip("/").rsplit("/", 1)[-1]


class OpenAlexClient:
    def __init__(self, http: HttpClient | None = None, *, mailto: str | None = None) -> None:
        self._http = http or HttpClient(base_url=OPENALEX_BASE)
        self._mailto = mailto or DEFAULT_MAILTO

    def close(self) -> None:
        self._http.close()

    def _params(self, **kwargs: Any) -> dict[str, Any]:
        params = dict(kwargs)
        if self._mailto:
            params["mailto"] = self._mailto
        return params

    # ---- 作者 -----------------------------------------------------------

    def search_authors(self, query: str, *, per_page: int = 50) -> list[dict[str, Any]]:
        data = self._http.get_json(
            "/authors",
            self._params(search=query, **{"per-page": per_page}, select=AUTHOR_FIELDS),
        )
        return list(data.get("results") or [])

    def get_author(self, author_id: str) -> dict[str, Any]:
        return self._http.get_json(f"/authors/{short_id(author_id)}", self._params(select=AUTHOR_FIELDS))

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

        cursor = "*"
        works: list[dict[str, Any]] = []
        for _ in range(max_pages):
            data = self._http.get_json(
                "/works",
                self._params(
                    filter=",".join(filters),
                    **{"per-page": per_page},
                    cursor=cursor,
                    select=WORK_FIELDS,
                ),
            )
            page = list(data.get("results") or [])
            works.extend(page)
            cursor = (data.get("meta") or {}).get("next_cursor")
            if not cursor or not page:
                break
        return works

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

        cursor = "*"
        works: list[dict[str, Any]] = []
        for _ in range(max_pages):
            data = self._http.get_json(
                "/works",
                self._params(
                    filter=",".join(filters),
                    **{"per-page": per_page},
                    cursor=cursor,
                    select=WORK_FIELDS,
                    sort=sort,
                ),
            )
            page = list(data.get("results") or [])
            works.extend(page)
            cursor = (data.get("meta") or {}).get("next_cursor")
            if not cursor or not page:
                break
        return works
