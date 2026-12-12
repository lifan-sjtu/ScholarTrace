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


def test_verify_scholar_reads_orcid_employments() -> None:
    payload = {
        "affiliation-group": [
            {
                "summaries": [
                    {
                        "employment-summary": {
                            "role-title": "Professor",
                            "organization": {"name": "Shanghai Jiao Tong University"},
                        }
                    }
                ]
            }
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert "/employments" in str(request.url)
        return httpx.Response(200, json=payload, request=request)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    record = verify_scholar(
        "Hai Zhao",
        None,
        "https://orcid.org/0000-0001-7290-0487",
        author_id="openalex:A1",
        client=client,
    )
    assert record.status is VerificationStatus.VERIFIED
    assert record.title_or_award == "Professor"
    assert record.organization == "Shanghai Jiao Tong University"
    assert "Professor" in (record.source_excerpt or "")


def test_verify_scholar_uses_wikidata_awards() -> None:
    payload = {
        "results": {
            "bindings": [
                {
                    "person": {"value": "https://www.wikidata.org/entity/Q29259267"},
                    "personLabel": {"value": "Dacheng Tao"},
                    "award": {"value": "https://www.wikidata.org/entity/Q111734"},
                    "awardLabel": {"value": "IEEE Fellow"},
                    "memberLabel": {"value": "Association for Computing Machinery"},
                    "employerLabel": {"value": "University of Sydney"},
                },
                {
                    "awardLabel": {"value": "ACM Fellow"},
                },
            ]
        }
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert "query.wikidata.org" in str(request.url)
        return httpx.Response(200, json=payload, request=request)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    record = verify_scholar(
        "Dacheng Tao",
        None,
        "https://orcid.org/0000-0001-7225-5449",
        author_id="openalex:A5074103823",
        use_wikidata=True,
        wikidata_client=client,
    )
    assert record.status is VerificationStatus.VERIFIED
    assert "IEEE Fellow" in (record.title_or_award or "")
    assert "ACM Fellow" in (record.title_or_award or "")
    assert record.organization == "University of Sydney"
