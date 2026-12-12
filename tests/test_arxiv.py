"""arXiv 标题检索与 PDF 提取测试（不访问网络）。"""

from __future__ import annotations

import httpx

from scholartrace.providers.arxiv import ArxivClient

XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>http://arxiv.org/abs/2001.01234v1</id>
    <title>Relational Graph Attention Network for Aspect-based Sentiment Analysis</title>
    <link rel="related" title="pdf" type="application/pdf" href="https://arxiv.org/pdf/2001.01234"/>
  </entry>
</feed>"""


def test_arxiv_search_pdf(monkeypatch) -> None:
    def fake_get(*args: object, **kwargs: object) -> httpx.Response:
        return httpx.Response(200, text=XML)

    monkeypatch.setattr(httpx, "get", fake_get)
    client = ArxivClient()
    url = client.search_pdf("Relational Graph Attention Network for Aspect-based Sentiment Analysis")
    assert url == "https://arxiv.org/pdf/2001.01234"


def test_arxiv_rejects_low_title_overlap(monkeypatch) -> None:
    def fake_get(*args: object, **kwargs: object) -> httpx.Response:
        return httpx.Response(200, text=XML)

    monkeypatch.setattr(httpx, "get", fake_get)
    client = ArxivClient()
    assert client.search_pdf("A Completely Different Paper About Translation") is None
