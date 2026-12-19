"""工具运行上下文：在工具与数据源/本地缓存之间共享状态。

为什么需要：工具不再是占位函数，而是真的访问 OpenAlex/Unpaywall、下载并解析
PDF。为了避免同一论文被重复下载或同一作品被重复检索，上下文缓存“作者作品、
作品元数据、文档分页文本”等中间结果；控制器只看到工具返回的观察。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..config import Config
from ..providers.arxiv import ArxivClient
from ..providers.openalex import OpenAlexClient, short_id
from ..providers.orcid import OrcidClient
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
        self.arxiv = ArxivClient()
        self.orcid = OrcidClient()
        self.pdf_dir = pdf_dir or Path("data/pdfs")
        # 可选：接模型后 classify_citation 用 LLM 判定用途/倾向（失败回退规则）。
        self.llm = llm

        # 缓存：作者作品列表、作品元数据（键为 openalex:Wxxx 或 DOI）、解析文本
        self.author_works: dict[str, list[dict[str, Any]]] = {}
        self.works: dict[str, dict[str, Any]] = {}
        self.pages: dict[str, list[Any]] = {}
        self.text: dict[str, str] = {}
        self.markers: dict[tuple[str, str], str] = {}
        self.authors: dict[str, dict[str, Any]] = {}
        # 按目标代表作缓存 S2 citation contexts（PDF 不可得时的补充语境）。
        self.s2_contexts: dict[str, list[dict[str, Any]]] = {}
        # GROBID TEI 缓存：同一文档只解析一次。
        self.grobid_tei: dict[str, str] = {}
        self.evidence_seq = 0
        # 恢复运行/分段执行时，把已落盘的引用论文元数据重新装回内存，
        # 否则新定位的证据拿不到作者信息，无法触发身份核验。
        if store is not None and store.exists("citing_works.json"):
            try:
                for work in store.read_json("citing_works.json") or []:
                    if isinstance(work, dict) and work.get("paper_id"):
                        self.works[str(work["paper_id"])] = work
            except Exception:  # noqa: BLE001 - 元数据损坏不应阻断主流程
                pass
        self.document_seq = 0
        self.requests = 0

    def author_summary(self, author_id: str) -> dict[str, Any]:
        """作者影响力摘要（h-index、ORCID、机构），按作者 ID 缓存。

        仅用于筛选“知名学者候选”；是否算知名学者必须再由 verify_scholar
        从官方页面/ORCID 雇佣记录核验头衔，不能只凭 h-index 下结论。
        """

        key = short_id(str(author_id)).removeprefix("openalex:")
        if key in self.authors:
            return self.authors[key]
        try:
            record = self.openalex.get_author(key)
        except Exception:  # noqa: BLE001 - 候选筛选失败不应中断定位流程
            record = {}
        if short_id(str(record.get("id") or "")) != key:
            record = {}
        stats = record.get("summary_stats") or {}
        orcid = record.get("orcid")
        if orcid:
            orcid = str(orcid).replace("https://orcid.org/", "").replace("http://orcid.org/", "").strip() or None
        summary = {
            "author_id": f"openalex:{key}",
            "name": str(record.get("display_name") or "").strip(),
            "h_index": int(stats.get("h_index") or 0),
            "works_count": int(record.get("works_count") or 0),
            "orcid": orcid,
            "institutions": [
                str(item.get("display_name") or "").strip()
                for item in (record.get("last_known_institutions") or [])
                if item.get("display_name")
            ],
        }
        self.authors[key] = summary
        return summary

    def close(self) -> None:
        for client in (self.openalex, self.semantic_scholar, self.unpaywall, self.orcid):
            if client is not None:
                client.close()
