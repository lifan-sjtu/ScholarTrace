"""Unpaywall 客户端：用 DOI 找开放获取 PDF（AAAI 等出版社的免责回退）。"""

from __future__ import annotations

import os
from typing import Any

from .errors import ProviderError
from .http import HttpClient

__all__ = ["UNPAYWALL_BASE", "UnpaywallClient"]

UNPAYWALL_BASE = "https://api.unpaywall.org/v2"
DEFAULT_EMAIL = os.environ.get("UNPAYWALL_EMAIL", "lifan@sjtu.edu.cn")


class UnpaywallClient:
    def __init__(self, http: HttpClient | None = None, *, email: str | None = None) -> None:
        self._http = http or HttpClient(base_url=UNPAYWALL_BASE)
        self._email = email or DEFAULT_EMAIL

    def close(self) -> None:
        self._http.close()

    def lookup_pdf(self, doi: str) -> str | None:
        """返回该 DOI 最优先的开放 PDF 链接；没有则 None。"""
        doi = doi.strip()
        if doi.lower().startswith("https://doi.org/"):
            doi = doi[len("https://doi.org/") :]
        try:
            data: dict[str, Any] = self._http.get_json(f"/{doi}", {"email": self._email})
        except ProviderError as exc:
            if exc.status == 404:
                return None
            raise

        best = data.get("best_oa_location") or {}
        locations = [best] + list(data.get("oa_locations") or [])

        def usable(url: Any) -> bool:
            return isinstance(url, str) and url.startswith("http")

        # 优先真正的 PDF 直链，其次 .pdf 结尾，最后才退回落地页
        for location in locations:
            if usable(location.get("url_for_pdf")):
                return location["url_for_pdf"]
        for location in locations:
            url = location.get("url_for_pdf") or location.get("url")
            if usable(url) and ".pdf" in url.lower():
                return url
        for location in locations:
            if usable(location.get("url")):
                return location["url"]
        return None
