"""GROBID TEI 客户端：把参考文献与正文引用标记对应起来。

GROBID 的 TEI 中：
- 参考文献是 `<biblStruct xml:id="...">`，含标题/DOI/年份；
- 正文引用是 `<ref type="bibr" target="#..." n="12">`；
- 坐标可通过 `teiCoordinates` 参数获得。

本模块只做“解析 + 匹配”，不依赖 Docker；服务地址由 GROBID_URL 指定
（默认 http://localhost:8070）。服务不可达时调用方应回退到正则解析。
"""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import httpx

GROBID_URL = os.getenv("GROBID_URL", "").rstrip("/")
_XML_ID = "{http://www.w3.org/XML/1998/namespace}id"


def parse_pdf(pdf_path: Path, *, url: str | None = None, timeout: float = 120.0) -> str | None:
    """调用 GROBID `/api/processFulltextDocument`，返回 TEI XML；失败返回 None。"""

    base = (url or GROBID_URL).rstrip("/")
    if not base:
        return None
    try:
        with pdf_path.open("rb") as handle:
            response = httpx.post(
                f"{base}/api/processFulltextDocument",
                files={"input": (pdf_path.name, handle, "application/pdf")},
                data={"teiCoordinates": "0", "includeRawCitations": "1"},
                timeout=timeout,
            )
    except httpx.HTTPError:
        return None
    if response.status_code >= 400:
        return None
    return response.text


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _text(element: ET.Element | None) -> str:
    if element is None:
        return ""
    return " ".join("".join(element.itertext()).split())


def _child(element: ET.Element, name: str) -> ET.Element | None:
    for item in element:
        if _local(item.tag) == name:
            return item
    return None


def _descendants(element: ET.Element, name: str) -> list[ET.Element]:
    return [item for item in element.iter() if _local(item.tag) == name]


def extract_references(tei: str) -> list[dict[str, Any]]:
    """从 TEI 提取参考文献条目，并建立 target-id → 正文 marker 的映射。"""

    try:
        root = ET.fromstring(tei)
    except ET.ParseError:
        return []
    marker_by_target: dict[str, str] = {}
    for ref in _descendants(root, "ref"):
        if ref.get("type") != "bibr":
            continue
        target = (ref.get("target") or "").lstrip("#")
        marker = (ref.get("n") or "").strip()
        if target and marker:
            marker_by_target.setdefault(target, marker)

    references: list[dict[str, Any]] = []
    for bibl in _descendants(root, "biblStruct"):
        target = (bibl.get(_XML_ID) or "").strip()
        titles = [_text(item) for item in _descendants(bibl, "title")]
        title = next((item for item in titles if item), "")
        doi = ""
        for idno in _descendants(bibl, "idno"):
            if (idno.get("type") or "").lower() == "doi":
                doi = _text(idno)
                break
        year = ""
        for date in _descendants(bibl, "date"):
            match = re.search(r"(18|19|20)\d{2}", date.get("when") or _text(date))
            if match:
                year = match.group(0)
                break
        authors: list[str] = []
        for author in _descendants(bibl, "author"):
            surname = _text(_child(author, "surname"))
            forename = _text(_child(author, "forename"))
            name = " ".join(part for part in (forename, surname) if part)
            if name:
                authors.append(name)
        references.append(
            {
                "target": target,
                "marker": marker_by_target.get(target) or (bibl.get("n") or ""),
                "title": title,
                "doi": doi.replace("https://doi.org/", "").strip(),
                "year": year,
                "authors": authors,
            }
        )
    return references


def match_target(
    references: list[dict[str, Any]],
    *,
    title: str,
    doi: str | None = None,
    year: int | None = None,
) -> dict[str, Any] | None:
    """按 DOI → 标题 → 年份匹配目标论文，返回对应的参考文献条目。"""

    if not references:
        return None
    if doi:
        for item in references:
            if item["doi"].lower() == str(doi).lower().replace("https://doi.org/", ""):
                return item
    wanted = {
        token
        for token in re.findall(r"[a-z0-9]{4,}", title.lower())
        if token not in {"with", "from", "that", "this", "using", "based", "into", "over", "under", "between", "study"}
    }
    best: tuple[int, dict[str, Any]] | None = None
    for item in references:
        text = item["title"].lower()
        score = sum(1 for token in wanted if token in text)
        if year and item["year"] == str(year):
            score += 1
        if best is None or score > best[0]:
            best = (score, item)
    if best is None or best[0] < 3:
        return None
    return best[1]
