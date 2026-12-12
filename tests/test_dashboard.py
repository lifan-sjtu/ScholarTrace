"""dashboard 渲染：最小产物也能生成单文件概览页。"""

from datetime import datetime, timezone

from scholartrace.reporting.dashboard import render_dashboard
from scholartrace.storage import RunStore


def test_dashboard_renders_from_artifacts(tmp_path) -> None:
    store = RunStore(tmp_path, "run-demo")
    store.write_json(
        "representative_papers.json",
        [{"paper_id": "openalex:W1", "title": "Representative", "year": 2020}],
    )
    store.write_json(
        "candidate_citations.json",
        [{"citation_id": "cit-0001", "cited_paper_id": "openalex:W1", "citing_paper_id": "openalex:W2"}],
    )
    store.write_json(
        "evidence.json",
        [
            {
                "evidence_id": "ev-0001",
                "citation_id": "cit-0001",
                "document_id": "doc-0001",
                "quote": "We follow Representative.",
                "citation_types": ["method_extension"],
                "sentiment": "positive",
                "included": True,
                "reason": "方法扩展",
                "page": 3,
            }
        ],
    )
    path = render_dashboard(store, generated_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    html = open(path, encoding="utf-8").read()
    assert "ScholarTrace 证据看板" in html
    assert "Representative" in html
    assert "ev-0001" in html
    assert "method_extension" in html
    assert "证据筛选" in html
