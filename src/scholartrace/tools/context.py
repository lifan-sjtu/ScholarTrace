"""工具运行上下文：在工具与数据源/本地缓存之间共享状态。

为什么需要：工具不再是占位函数，而是真的访问 OpenAlex/Unpaywall、下载并解析
PDF。为了避免同一论文被重复下载或同一作品被重复检索，上下文缓存“作者作品、
作品元数据、文档分页文本”等中间结果；控制器只看到工具返回的观察。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..config import Config
from ..providers.openalex import OpenAlexClient
from ..providers.semantic_scholar import SemanticScholarClient
from ..providers.unpaywall import UnpaywallClient
from ..storage.artifacts import RunStore


class ToolContext:
    def __init__(
        self,
        config: Config,
        *,
        store: RunStore | None = None,
        openalex: OpenAlexClient | None = None,
        semantic_scholar: SemanticScholarClient | None = None,
        unpaywall: UnpaywallClient | None = None,
        pdf_dir: Path | None = None,
        llm: Any | None = None,
    ) -> None:
        self.config = config
        self.store = store
        self.openalex = openalex or OpenAlexClient()
        self.semantic_scholar = semantic_scholar
        self.unpaywall = unpaywall or UnpaywallClient()
        self.pdf_dir = pdf_dir or Path("data/pdfs")
        # 可选：接模型后 classify_citation 用 LLM 判定用途/倾向（失败回退规则）。
        self.llm = llm

        # 缓存：作者作品列表、作品元数据（键为 openalex:Wxxx 或 DOI）、解析文本
        self.author_works: dict[str, list[dict[str, Any]]] = {}
        self.works: dict[str, dict[str, Any]] = {}
        self.pages: dict[str, list[Any]] = {}
        self.text: dict[str, str] = {}
        self.markers: dict[tuple[str, str], str] = {}
        self.evidence_seq = 0
        self.document_seq = 0
        self.requests = 0

    def close(self) -> None:
        for client in (self.openalex, self.semantic_scholar, self.unpaywall):
            if client is not None:
                client.close()
