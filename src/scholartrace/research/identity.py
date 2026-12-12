"""学者身份/头衔核验（WP5）：从官方页面提取可回查的原文摘录。

不猜头衔：只把页面中真实出现的职称/荣誉字样连同上下文存为
source_excerpt，并把官方 URL 与核验时间一起写进记录。
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

import httpx

from ..providers.errors import ProviderError
from ..schemas import ScholarVerification, VerificationStatus

__all__ = ["TITLE_PATTERNS", "fetch_page_text", "query_wikidata_awards", "verify_scholar"]

TITLE_PATTERNS = re.compile(
    r"(Chair Professor|Associate Professor|Assistant Professor|Professor|"
    r"Research Scientist|Senior Member|IEEE Fellow|ACM Fellow|Fellow|"
    r"长江学者|杰青|院士|副教授|教授|研究员|副研究员|博士生导师|博导|系主任|院长)",
    re.IGNORECASE,
)
DEFAULT_HEADERS = {"User-Agent": "ScholarTrace/0.1 (mailto:lifan@sjtu.edu.cn)"}


def fetch_page_text(url: str, *, client: httpx.Client | None = None, timeout: float = 40.0) -> str:
    """抓取并清洗官方页面文本（去脚本/样式，压空白）。"""
    try:
        if client is None:
            response = httpx.get(url, timeout=timeout, follow_redirects=True, headers=DEFAULT_HEADERS)
        else:
            response = client.get(url, headers=DEFAULT_HEADERS)
    except httpx.HTTPError as exc:
        raise ProviderError(f"页面获取失败：{exc}", url=url) from exc
    if response.status_code >= 400:
        raise ProviderError(f"页面请求失败 {response.status_code}", status=response.status_code, url=url)
    return html_to_text(response.text)


def html_to_text(html: str) -> str:
    try:
        import lxml.html

        document = lxml.html.fromstring(html)
        for bad in document.xpath("//script|//style|//nav|//footer"):
            bad.drop_tree()
        text = document.text_content()
    except Exception:  # 非标准 HTML 时退回正则
        text = re.sub(r"<[^>]+>", " ", html)
    return re.sub(r"\s+", " ", text).strip()


def _orcid_id(url: str) -> str | None:
    match = re.search(r"orcid\.org/(\d{4}-\d{4}-\d{4}-\d{3}[\dX])", url, re.IGNORECASE)
    return match.group(1) if match else None


def _orcid_employments(
    orcid: str, *, client: httpx.Client | None = None, timeout: float = 40.0
) -> tuple[str, str | None]:
    """读取 ORCID 公开雇佣记录，返回 (可回查文本, 机构名)。

    ORCID 是作者自行维护的官方档案，role-title 可直接作为头衔原文；
    读不到时返回空串，由调用方记 insufficient，不猜测。
    """

    url = f"https://pub.orcid.org/v3.0/{orcid}/employments"
    try:
        if client is None:
            response = httpx.get(url, timeout=timeout, headers={"Accept": "application/json"})
        else:
            response = client.get(url, headers={"Accept": "application/json"})
    except httpx.HTTPError:
        return "", None
    if response.status_code >= 400:
        return "", None
    try:
        payload = response.json()
    except ValueError:
        return "", None

    entries: list[str] = []
    organization: str | None = None
    for group in payload.get("affiliation-group") or []:
        for summary in group.get("summaries") or []:
            item = summary.get("employment-summary") or {}
            role = str(item.get("role-title") or "").strip()
            org = str((item.get("organization") or {}).get("name") or "").strip()
            if org and organization is None:
                organization = org
            if role or org:
                entries.append(", ".join(part for part in (role, org) if part))
    return "; ".join(dict.fromkeys(entries)), organization


_WIKIDATA_SPARQL = """SELECT ?person ?personLabel ?award ?awardLabel ?member ?memberLabel ?employer ?employerLabel WHERE {
  ?person wdt:P496 "%s" .
  OPTIONAL { ?person wdt:P166 ?award. }
  OPTIONAL { ?person wdt:P463 ?member. }
  OPTIONAL { ?person wdt:P108 ?employer. }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }
} LIMIT 50"""


def query_wikidata_awards(
    orcid: str, *, client: httpx.Client | None = None, timeout: float = 40.0
) -> tuple[list[str], list[str], str | None, str | None]:
    """按 ORCID 查询 Wikidata 的奖项、学会会员与雇主。

    Wikidata 的 P166（award received）能覆盖 IEEE/ACM Fellow、院士、学会奖项等，
    比 ORCID 的 role-title 更接近“知名学者”的判定；查不到时返回空列表。
    """

    query = _WIKIDATA_SPARQL % orcid
    try:
        if client is None:
            response = httpx.get(
                "https://query.wikidata.org/sparql",
                params={"query": query, "format": "json"},
                headers={"User-Agent": "ScholarTrace/0.1"},
                timeout=timeout,
            )
        else:
            response = client.get(
                "https://query.wikidata.org/sparql",
                params={"query": query, "format": "json"},
                headers={"User-Agent": "ScholarTrace/0.1"},
            )
    except httpx.HTTPError:
        return [], [], None, None
    if response.status_code >= 400:
        return [], [], None, None
    try:
        payload = response.json()
    except ValueError:
        return [], [], None, None

    awards: list[str] = []
    memberships: list[str] = []
    employer: str | None = None
    entity: str | None = None
    for row in (payload.get("results") or {}).get("bindings") or []:
        if "person" in row and entity is None:
            entity = row["person"].get("value")
        if "awardLabel" in row:
            awards.append(row["awardLabel"].get("value"))
        if "memberLabel" in row:
            memberships.append(row["memberLabel"].get("value"))
        if "employerLabel" in row and employer is None:
            employer = row["employerLabel"].get("value")
    return list(dict.fromkeys(awards)), list(dict.fromkeys(memberships)), employer, entity


def verify_scholar(
    name: str,
    organization: str | None,
    url: str,
    *,
    author_id: str,
    client: httpx.Client | None = None,
    timeout: float = 40.0,
    use_wikidata: bool = False,
    wikidata_client: httpx.Client | None = None,
) -> ScholarVerification:
    """从官方页面提取职称/荣誉原文；找不到明确头衔就记 insufficient，不臆造。

    支持 ORCID 链接：直接读取公开雇佣记录（role-title + organization），
    比抓 HTML 更结构化；非 ORCID 链接仍按网页正文提取。
    """

    orcid = _orcid_id(url)
    if orcid and use_wikidata:
        awards, memberships, employer, entity = query_wikidata_awards(
            orcid, client=wikidata_client, timeout=timeout
        )
        if awards:
            # 奖项/ Fellow 身份比 ORCID 的 role-title 更能证明“知名学者”。
            return ScholarVerification(
                author_id=author_id,
                title_or_award="; ".join(awards),
                organization=employer or organization,
                official_url=entity or url,
                source_excerpt="Wikidata: "
                + "; ".join(dict.fromkeys(awards + memberships)),
                checked_at=datetime.now(timezone.utc),
                status=VerificationStatus.VERIFIED,
            )
    if orcid:
        text, orcid_organization = _orcid_employments(orcid, client=client, timeout=timeout)
        # ORCID 摘录里的机构与头衔来自同一条雇佣记录，优先保持一致；
        # OpenAlex 的 last_known_institution 可能是另一段经历。
        organization = orcid_organization or organization
    else:
        text = fetch_page_text(url, client=client, timeout=timeout)
    match = TITLE_PATTERNS.search(text)
    checked_at = datetime.now(timezone.utc)
    if match is None:
        return ScholarVerification(
            author_id=author_id,
            organization=organization,
            official_url=url,
            checked_at=checked_at,
            status=VerificationStatus.INSUFFICIENT,
            title_or_award=None,
        )
    start = max(0, match.start() - 160)
    end = min(len(text), match.end() + 200)
    excerpt = text[start:end].strip()
    return ScholarVerification(
        author_id=author_id,
        title_or_award=match.group(0),
        organization=organization,
        official_url=url,
        source_excerpt=excerpt,
        checked_at=checked_at,
        status=VerificationStatus.VERIFIED,
    )
