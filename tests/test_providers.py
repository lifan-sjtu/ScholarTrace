"""providers 层测试：重试/退避、不可重试状态码、OpenAlex 游标分页。"""

from __future__ import annotations

import httpx
import pytest

import scholartrace.providers.openalex as openalex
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


def test_openalex_works_follow_cursor(monkeypatch) -> None:
    """有 key 用 cursor 翻页；没有 key 用 page 翻页（匿名 cursor 第 2 页会 401）。"""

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
        assert "api_key" in request.url.params
        cursor = request.url.params.get("cursor")
        if cursor == "*":
            return httpx.Response(200, json={"meta": {"next_cursor": "c2"}, "results": [work("W1")]})
        return httpx.Response(200, json={"meta": {"next_cursor": None}, "results": [work("W2")]})

    monkeypatch.setattr(openalex, "OPENALEX_API_KEY", "test-key")
    client = OpenAlexClient(make_client(handler, base_url="https://api.openalex.org"))
    works = client.list_author_works("A1", from_year=2015, to_year=2026)
    assert [w["id"] for w in works] == ["https://openalex.org/W1", "https://openalex.org/W2"]


def test_openalex_works_use_page_number_without_key(monkeypatch) -> None:
    pages: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert "cursor" not in request.url.params
        assert "api_key" not in request.url.params
        page = request.url.params.get("page")
        pages.append(page)
        results = [{"id": "https://openalex.org/W1"}] if page == "1" else []
        return httpx.Response(200, json={"meta": {}, "results": results})

    monkeypatch.setattr(openalex, "OPENALEX_API_KEY", "")
    client = OpenAlexClient(make_client(handler, base_url="https://api.openalex.org"))
    works = client.list_citing_works("W9", max_pages=3)
    assert [w["id"] for w in works] == ["https://openalex.org/W1"]
    assert pages == ["1", "2"]
