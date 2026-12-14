"""pipeline 状态恢复测试。"""

from __future__ import annotations

from scholartrace.core.state import ResearchState
from scholartrace.pipeline import _infer_stage, load_state
from scholartrace.schemas import WorkflowStage
from scholartrace.storage.artifacts import RunStore


def test_infer_stage_returns_to_fulltext_when_only_one_document() -> None:
    state = ResearchState.model_validate(
        {
            "run_id": "t-infer",
            "authors": [{"author_id": "openalex:A1", "name": "Rui Wang"}],
            "representative_papers": [{"paper_id": "openalex:W1", "title": "Paper 1"}],
            "documents": [
                {
                    "document_id": "doc-0001",
                    "paper_id": "openalex:C1",
                    "version": "oa_pdf",
                    "url": "https://example.org/a.pdf",
                    "sha256": "0" * 64,
                    "parser": "pymupdf",
                    "parse_status": "parsed",
                }
            ],
            "candidate_citations": [
                {
                    "citation_id": f"cit-{i:04d}",
                    "cited_paper_id": "openalex:W1",
                    "citing_paper_id": f"openalex:C{i}",
                    "source": "openalex",
                }
                for i in range(20)
            ],
        }
    )
    assert _infer_stage(state) is WorkflowStage.FULLTEXT_ACQUISITION


def test_load_state_preserves_previous_stop_reason(tmp_path) -> None:
    store = RunStore(tmp_path, "run-x")
    store.write_json("authors.json", [{"author_id": "openalex:A1", "name": "Rui Wang"}])
    store.write_json(
        "run_manifest.json",
        {"run_id": "run-x", "created_at": "2026-12-14T00:00:00Z", "mode": "full", "stop_reason": "stagnation"},
    )
    state = load_state(store)
    assert state is not None
    assert state.previous_stop_reason == "stagnation"
    assert state.finished is False
    assert state.stop_reason is None
