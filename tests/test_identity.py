"""身份核验测试：从官方页面摘录职称原文，找不到时不臆造。"""

from __future__ import annotations

import httpx

from scholartrace.research.identity import verify_scholar
from scholartrace.schemas import VerificationStatus

PAGE = """
<html><body>
<h1>Hai Zhao</h1>
<p>Hai Zhao is a Professor at the Department of Computer Science and
Engineering, Shanghai Jiao Tong University.</p>
</body></html>
"""


def _client(html: str) -> httpx.Client:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=html, request=request))
    return httpx.Client(transport=transport)


def test_verify_scholar_extracts_title_and_excerpt() -> None:
    record = verify_scholar(
        "Hai Zhao",
        "Shanghai Jiao Tong University",
        "https://example.org/zhaohai",
        author_id="openalex:A1",
        client=_client(PAGE),
    )
    assert record.status is VerificationStatus.VERIFIED
    assert record.title_or_award == "Professor"
    assert "Shanghai Jiao Tong University" in (record.source_excerpt or "")
    assert record.official_url == "https://example.org/zhaohai"


def test_verify_scholar_without_title_is_insufficient() -> None:
    record = verify_scholar(
        "Somebody",
        None,
        "https://example.org/none",
        author_id="openalex:A2",
        client=_client("<html><body><p>Papers and publications.</p></body></html>"),
    )
    assert record.status is VerificationStatus.INSUFFICIENT
    assert record.source_excerpt is None
