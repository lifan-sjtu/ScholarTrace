"""providers 层测试：重试/退避、不可重试状态码、OpenAlex 游标分页。"""

from __future__ import annotations

import httpx
import pytest

from scholartrace.providers import HttpClient, OpenAlexClient, ProviderError


def make_client(handler, **kwargs) -> HttpClient:
    kwargs.setdefault("sleep", lambda _seconds: None)
    return HttpClient(transport=httpx.MockTransport(handler), **kwargs)


def test_retry_on_429_then_success() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if len(calls) < 3:
            return httpx.Response(429, text="rate limited")
        return httpx.Response(200, json={"ok": True})

    client = make_client(handler, base_url="https://api.example.org")
    assert client.get_json("/x") == {"ok": True}
    assert len(calls) == 3


def test_non_retryable_status_fails_immediately() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(404, text="not found")

    with pytest.raises(ProviderError) as excinfo:
        make_client(handler, base_url="https://api.example.org").get_json("/missing")
    assert excinfo.value.status == 404
    assert len(calls) == 1


def test_retries_exhausted_raises() -> None:
    attempts: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        return httpx.Response(503, text="unavailable")

    with pytest.raises(ProviderError):
        make_client(handler, base_url="https://api.example.org", max_retries=2).get_json("/x")
    assert len(attempts) == 3  # 1 次 + 2 次重试


def test_on_request_counts_every_attempt() -> None:
    counter = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={})

    make_client(
        handler,
        base_url="https://api.example.org",
        on_request=lambda: counter.__setitem__("n", counter["n"] + 1),
    ).get_json("/x")
    assert counter["n"] == 1


def test_openalex_works_follow_cursor() -> None:
    cursors: list[str | None] = []

    def work(work_id: str) -> dict:
        return {
            "id": f"https://openalex.org/{work_id}",
            "title": f"Paper {work_id}",
            "publication_year": 2020,
            "cited_by_count": 1,
            "authorships": [],
            "primary_location": {},
            "type": "article",
        }

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/works"
        cursor = request.url.params.get("cursor")
        cursors.append(cursor)
        if cursor == "*":
            return httpx.Response(200, json={"meta": {"next_cursor": "c2"}, "results": [work("W1")]})
        return httpx.Response(200, json={"meta": {"next_cursor": None}, "results": [work("W2")]})

    client = OpenAlexClient(make_client(handler, base_url="https://api.openalex.org"))
    works = client.list_author_works("A1", from_year=2015, to_year=2026)
    assert [w["id"] for w in works] == ["https://openalex.org/W1", "https://openalex.org/W2"]
    assert cursors == ["*", "c2"]
