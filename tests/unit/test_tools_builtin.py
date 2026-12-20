"""内置工具：注册范围、分类纳入规则、证据撤回与未知缺口。"""

from __future__ import annotations

from types import SimpleNamespace

from scholartrace.core.state import ResearchState
from scholartrace.schemas import Evidence, WorkflowStage
from scholartrace.tools.builtin import default_registry


def _evidence(**overrides: object) -> Evidence:
    payload = {
        "evidence_id": "ev-0001",
        "citation_id": "cit-0001",
        "document_id": "doc-0001",
        "quote": "Following this line, we adopt their method and improve it (Wang et al., 2020).",
        "page": 3,
        "verification_status": "verified",
    }
    payload.update(overrides)
    return Evidence.model_validate(payload)


def _state(**overrides: object) -> ResearchState:
    return ResearchState.model_validate({"run_id": "test-run", **overrides})


def test_registry_exposes_stage_filtered_tools() -> None:
    registry = default_registry()
    assert len(registry.names()) == 17
    assert "revise_selection" in registry.names()
    input_tools = [item["name"] for item in registry.schemas(WorkflowStage.INPUT)]
    assert "search_author" in input_tools
    assert "verify_author" not in input_tools
    assert "finish" in registry.names()
    assert "add_claim" in registry.names()


def test_tools_without_context_report_unavailable() -> None:
    result = default_registry().execute("search_author", {"query": "Rui Wang"}, _state())
    assert result.ok is False
    assert result.error is not None and "not_implemented" in result.error


def test_classify_citation_marks_adopted_positive_as_included() -> None:
    registry = default_registry(SimpleNamespace())
    explicit = _evidence(quote="We adopt R-GAT and improve it (Wang et al., 2020).")
    result = registry.execute("classify_citation", {"evidence_id": "ev-0001"}, _state(evidence=[explicit]))
    assert result.ok
    patch = result.data["updates"][0]["patch"]
    assert patch["included"] is True
    assert "method_adoption" in patch["citation_types"]
    assert patch["sentiment"] == "positive"


def test_classify_citation_keeps_background_out_of_conclusion() -> None:
    registry = default_registry(SimpleNamespace())
    evidence = _evidence(quote="A survey of aspect-based sentiment analysis (Wang et al., 2020).")
    result = registry.execute("classify_citation", {"evidence_id": "ev-0001"}, _state(evidence=[evidence]))
    patch = result.data["updates"][0]["patch"]
    assert patch["included"] is False
    assert patch["citation_types"] == ["background"]


def test_reject_evidence_excludes_item() -> None:
    registry = default_registry(SimpleNamespace())
    result = registry.execute(
        "reject_evidence", {"evidence_id": "ev-0001", "reason": "仅背景提及"}, _state(evidence=[_evidence()])
    )
    patch = result.data["updates"][0]["patch"]
    assert patch["included"] is False
    assert "已剔除" in patch["reason"]


def test_mark_unknown_creates_exhausted_gap() -> None:
    registry = default_registry(SimpleNamespace())
    result = registry.execute(
        "mark_unknown",
        {"target_id": "openalex:C1", "reason": "PDF 解析失败", "gap_type": "fulltext_unavailable"},
        _state(),
    )
    gap = result.data["gaps"][0]
    assert gap["type"] == "fulltext_unavailable"
    assert gap["status"] == "exhausted"


def test_finish_sets_finished_flag() -> None:
    registry = default_registry(SimpleNamespace())
    result = registry.execute("finish", {"reason": "证据充分"}, _state())
    assert result.data["finished"] is True
    assert result.data["reason"] == "证据充分"


def test_marker_group_mentions() -> None:
    """数字引用常以 “[136, 68, 137, 138]” 逗号组出现，标记必须按组解析。"""

    from scholartrace.research.fulltext import PageText
    from scholartrace.tools.builtin import _marker_mentions

    pages = [
        PageText(page=1, text="Introduction. Leveraging syntax [136, 68, 137, 138, 69] improves ABSA."),
        PageText(page=2, text="References. [138] K. Wang et al., RGAT, 2020."),
    ]
    mentions = _marker_mentions(pages, "[138]")
    assert mentions, "逗号组中的标记应被识别"
    assert "[136, 68, 137, 138, 69]" in mentions[0].quote
    assert mentions[0].page == 1


class _FakeMention(SimpleNamespace):
    pass


class _FakeReranker:
    supports_generation = True

    def __init__(self, index: int) -> None:
        self.index = index
        self.calls = 0

    def complete_json(self, *, system: str, user: str) -> dict[str, object]:
        self.calls += 1
        return {"index": self.index, "reason": "讨论的是目标论文"}


def test_select_mention_uses_llm_when_available() -> None:
    from scholartrace.tools.builtin import _select_mention

    mentions = [
        _FakeMention(page=1, quote="Graph Encoder The input is a syntactic graph."),
        _FakeMention(page=2, quote="We adopt their relational graph attention network and extend it."),
    ]
    llm = _FakeReranker(index=1)
    chosen, note = _select_mention(SimpleNamespace(llm=llm), "RGAT", mentions)
    assert chosen is mentions[1]
    assert note.startswith("llm_rerank:1")
    assert llm.calls == 1


def test_select_mention_falls_back_on_invalid_choice() -> None:
    from scholartrace.tools.builtin import _select_mention

    mentions = [
        _FakeMention(page=1, quote="A short mention (Wang et al., 2020)."),
        _FakeMention(page=2, quote="Another mention (Wang et al., 2020)."),
    ]
    chosen, note = _select_mention(SimpleNamespace(llm=_FakeReranker(index=99)), "RGAT", mentions)
    assert chosen is mentions[0]
    assert note == "rank"

    chosen, note = _select_mention(SimpleNamespace(llm=None), "RGAT", mentions)
    assert chosen is mentions[0]
    assert note == "rank"


def test_find_open_version_accepts_batch_and_skips_downloaded(tmp_path) -> None:
    from scholartrace.config import Config
    from scholartrace.tools.context import ToolContext

    config = Config.model_validate(
        {"run": {}, "target": {"name": "王瑞", "english_name": "Rui Wang"}}
    )
    ctx = ToolContext(config, pdf_dir=tmp_path)
    try:
        registry = default_registry(ctx)
        state = _state(
            representative_papers=[{"paper_id": "openalex:W1", "title": "Test paper"}],
            documents=[{"document_id": "doc-0001", "paper_id": "openalex:W2"}],
        )
        result = registry.execute(
            "find_open_version", {"paper_ids": ["openalex:W2"]}, state
        )
        assert result.ok is True
        assert result.data["no_op"] is True
        assert result.data["skipped"] == ["openalex:W2"]

        missing = registry.execute("find_open_version", {}, state)
        assert missing.ok is False
        assert "paper_id" in missing.error
    finally:
        ctx.close()


def test_classify_citation_includes_adopted_neutral() -> None:
    """课程把“直接采用/扩展/复用”本身列为高价值证据，不要求同时出现评价词。"""

    registry = default_registry(SimpleNamespace())
    evidence = _evidence(
        quote="We use the relational graph attention network (Wang et al., 2020) as the graph encoder."
    )
    result = registry.execute("classify_citation", {"evidence_id": "ev-0001"}, _state(evidence=[evidence]))
    patch = result.data["updates"][0]["patch"]
    assert patch["included"] is True
    assert "method_adoption" in patch["citation_types"]
    assert patch["sentiment"] == "neutral"


def test_verify_scholar_tool_falls_back_to_orcid(monkeypatch) -> None:
    import scholartrace.tools.builtin as builtin
    from scholartrace.schemas import ScholarVerification, VerificationStatus

    captured: dict[str, object] = {}

    def fake_verify(name, organization, url, *, author_id, **kwargs):
        captured.update(name=name, organization=organization, url=url, author_id=author_id)
        return ScholarVerification(
            author_id=author_id,
            organization=organization,
            official_url=url,
            status=VerificationStatus.INSUFFICIENT,
        )

    monkeypatch.setattr(builtin, "verify_scholar", fake_verify)
    ctx = SimpleNamespace(
        openalex=SimpleNamespace(
            get_author=lambda author_id: {
                "id": "https://openalex.org/A1",
                "display_name": "Hai Zhao",
                "orcid": "https://orcid.org/0000-0001-7290-0487",
                "last_known_institutions": [{"display_name": "Shanghai Jiao Tong University"}],
            }
        )
    )
    result = default_registry(ctx).execute("verify_scholar", {"author_id": "openalex:A1"}, _state())
    assert result.ok is True
    assert captured["url"] == "https://orcid.org/0000-0001-7290-0487"
    assert captured["name"] == "Hai Zhao"


def test_classify_citation_does_not_count_method_description_as_adoption() -> None:
    """“R-GAT proposes ...”只是方法描述，不是后续研究采用了它。"""

    registry = default_registry(SimpleNamespace())
    evidence = _evidence(
        quote="R-GAT (Wang et al., 2020) proposes a dependency tree structure and encodes it."
    )
    result = registry.execute("classify_citation", {"evidence_id": "ev-0001"}, _state(evidence=[evidence]))
    patch = result.data["updates"][0]["patch"]
    assert patch["included"] is False


def test_classify_citation_rejects_generic_aspect_sentiment_list() -> None:
    """“aspect/sentiment”泛词不能把背景列举误判成方法采用。"""

    registry = default_registry(SimpleNamespace())
    evidence = _evidence(
        quote="A couple of approaches for aspect based sentiment classification (Wang et al., 2020c) incorporate knowledge."
    )
    result = registry.execute("classify_citation", {"evidence_id": "ev-0001"}, _state(evidence=[evidence]))
    patch = result.data["updates"][0]["patch"]
    assert patch["included"] is False


def test_classify_citation_rejects_generic_related_work_description() -> None:
    registry = default_registry(SimpleNamespace())
    evidence = _evidence(
        quote="Then, relational graph neural networks, such as RGAT (Wang et al. 2020b), are applied to encode each node.",
        section="related_work",
    )
    result = registry.execute("classify_citation", {"evidence_id": "ev-0001"}, _state(evidence=[evidence]))
    assert result.data["updates"][0]["patch"]["included"] is False


def test_classify_citation_keeps_method_section_dual_rgat() -> None:
    """LGESQL 的 Dual RGAT 是真正的采用，不能因为句中没有 use/adopt 动词而误杀。"""

    class _LLM:
        supports_generation = True

        def complete_json(self, *, system: str, user: str) -> dict[str, object]:
            return {
                "citation_types": ["method_adoption"],
                "sentiment": "neutral",
                "reason": "引用论文在方法章节使用两个 RGAT",
            }

    ctx = SimpleNamespace(
        config=SimpleNamespace(target=SimpleNamespace(english_name="Rui Wang")),
        llm=_LLM(),
    )
    registry = default_registry(ctx)
    evidence = _evidence(
        quote="In each layer l, two RGATs (Wang et al., 2020b) capture the structure of the original graph and line graph.",
        section="method",
    )
    state = _state(
        evidence=[evidence],
        representative_papers=[
            {
                "paper_id": "openalex:W1",
                "title": "Relational Graph Attention Network for Aspect-based Sentiment Analysis",
                "year": 2020,
            }
        ],
        candidate_citations=[
            {
                "citation_id": "cit-0001",
                "cited_paper_id": "openalex:W1",
                "citing_paper_id": "openalex:C1",
                "source": "openalex",
            }
        ],
    )
    result = registry.execute("classify_citation", {"evidence_id": "ev-0001"}, state)
    patch = result.data["updates"][0]["patch"]
    assert patch["included"] is True
    assert "method_adoption" in patch["citation_types"] or "method_extension" in patch["citation_types"]


def test_classify_citation_includes_strong_positive_evaluation() -> None:
    registry = default_registry(SimpleNamespace())
    evidence = _evidence(quote="RGAT achieves excellent performance on three benchmarks.")
    result = registry.execute("classify_citation", {"evidence_id": "ev-0001"}, _state(evidence=[evidence]))
    patch = result.data["updates"][0]["patch"]
    assert patch["sentiment"] == "positive"
    assert patch["evaluation_kind"] == "citer_evaluative"
    assert patch["included"] is True


def test_classify_citation_keeps_weak_evaluation_out_of_conclusion() -> None:
    registry = default_registry(SimpleNamespace())
    evidence = _evidence(quote="RGAT is a useful model for ABSA.")
    result = registry.execute("classify_citation", {"evidence_id": "ev-0001"}, _state(evidence=[evidence]))
    patch = result.data["updates"][0]["patch"]
    assert patch["sentiment"] == "positive"
    assert patch["evaluation_kind"] == "weak_evaluative"
    assert patch["included"] is False


def test_find_open_version_falls_back_to_s2_contexts(tmp_path) -> None:
    from scholartrace.config import Config
    from scholartrace.tools.context import ToolContext

    class _S2:
        def get_paper(self, paper_id: str, **kwargs: object) -> dict[str, object]:
            return {}

        def close(self) -> None:
            return None

        def paper_citation_contexts(self, paper_id: str, *, limit: int = 100) -> list[dict[str, object]]:
            return [
                {
                    "citingPaper": {
                        "paperId": "s2-citing",
                        "title": "A Citing Paper",
                        "externalIds": {"DOI": "10.1/citing"},
                    },
                    "contextsWithIntent": [
                        {"context": "We adopt RGAT as our graph encoder.", "intents": ["methodology"]}
                    ],
                }
            ]

    config = Config.model_validate({"run": {}, "target": {"name": "王瑞", "english_name": "Rui Wang"}})
    ctx = ToolContext(config, pdf_dir=tmp_path)
    ctx.semantic_scholar = _S2()  # type: ignore[assignment]
    ctx.unpaywall = SimpleNamespace(lookup_pdf=lambda doi: None, close=lambda: None)  # type: ignore[assignment]
    citing_id = "openalex:C1"
    ctx.works[citing_id] = {"paper_id": citing_id, "doi": "10.1/citing", "title": "A Citing Paper"}
    registry = default_registry(ctx)
    state = _state(
        representative_papers=[
            {"paper_id": "openalex:W1", "title": "RGAT", "doi": "10.1/target", "year": 2020}
        ],
        candidate_citations=[
            {
                "citation_id": "cit-0001",
                "cited_paper_id": "openalex:W1",
                "citing_paper_id": citing_id,
                "source": "openalex",
            }
        ],
    )
    try:
        result = registry.execute("find_open_version", {"paper_id": citing_id}, state)
        assert result.ok is True
        evidence = result.data["evidence"]
        assert evidence
        assert evidence[0]["quote"].startswith("We adopt RGAT")
        assert evidence[0]["verification_status"] == "insufficient"
        assert evidence[0]["document_id"] is None
    finally:
        ctx.close()


def test_match_reference_prefers_doi_then_title() -> None:
    from scholartrace.research.fulltext import PageText
    from scholartrace.tools.builtin import _match_reference_entry

    pages = [
        PageText(
            1,
            "Body text. " * 80
            + "References "
            "[1] Wang et al. Relational Graph Attention Network for Aspect-based Sentiment Analysis. "
            "doi:10.1234/rgat. 2020. "
            "[2] Wang et al. Another Paper on Syntax. 2020. "
            "[3] Smith et al. Paper C. 2019. [4] Lee et al. Paper D. 2019. [5] Kim et al. Paper E. 2019.",
        )
    ]
    title = "Relational Graph Attention Network for Aspect-based Sentiment Analysis"
    match = _match_reference_entry(pages, title, "Wang", 2020, doi="10.1234/rgat")
    assert match is not None
    assert match["marker"] == "[1]"
    assert match["score"] >= 1000


def test_match_reference_uses_title_when_doi_missing() -> None:
    from scholartrace.research.fulltext import PageText
    from scholartrace.tools.builtin import _match_reference_entry

    pages = [
        PageText(
            1,
            "Body text. " * 80
            + "References "
            "[1] Wang et al. Relational Graph Attention Network for Aspect-based Sentiment Analysis. 2020. "
            "[2] Wang et al. Another Paper on Syntax. 2020. "
            "[3] Smith et al. Paper C. 2019. [4] Lee et al. Paper D. 2019. [5] Kim et al. Paper E. 2019.",
        )
    ]
    title = "Relational Graph Attention Network for Aspect-based Sentiment Analysis"
    match = _match_reference_entry(pages, title, "Wang", 2020)
    assert match is not None
    assert match["marker"] == "[1]"


def test_find_open_version_s2_fallback_on_download_failure(tmp_path, monkeypatch) -> None:
    import scholartrace.tools.builtin as builtin_module
    from scholartrace.config import Config
    from scholartrace.tools.context import ToolContext

    class _S2:
        def get_paper(self, paper_id: str, **kwargs: object) -> dict[str, object]:
            return {}

        def close(self) -> None:
            return None

        def paper_citation_contexts(self, paper_id: str, *, limit: int = 100) -> list[dict[str, object]]:
            return [
                {
                    "citingPaper": {
                        "paperId": "s2-citing",
                        "title": "A Citing Paper",
                        "externalIds": {"DOI": "10.1/citing"},
                    },
                    "contextsWithIntent": [{"context": "We use RGAT in our encoder.", "intents": []}],
                }
            ]

    def _fail(*args: object, **kwargs: object) -> tuple[str, str]:
        raise RuntimeError("download failed")

    monkeypatch.setattr(builtin_module, "download_pdf", _fail)
    config = Config.model_validate({"run": {}, "target": {"name": "王瑞", "english_name": "Rui Wang"}})
    ctx = ToolContext(config, pdf_dir=tmp_path)
    ctx.semantic_scholar = _S2()  # type: ignore[assignment]
    ctx.unpaywall = SimpleNamespace(lookup_pdf=lambda doi: None, close=lambda: None)  # type: ignore[assignment]
    citing_id = "openalex:C1"
    ctx.works[citing_id] = {
        "paper_id": citing_id,
        "doi": "10.1/citing",
        "title": "A Citing Paper",
        "open_access": {"oa_url": "https://example.org/a.pdf"},
        "locations": [],
    }
    registry = default_registry(ctx)
    state = _state(
        representative_papers=[{"paper_id": "openalex:W1", "title": "RGAT", "doi": "10.1/target"}],
        candidate_citations=[
            {
                "citation_id": "cit-0001",
                "cited_paper_id": "openalex:W1",
                "citing_paper_id": citing_id,
                "source": "openalex",
            }
        ],
    )
    try:
        result = registry.execute("find_open_version", {"paper_id": citing_id}, state)
        assert result.ok is True
        assert result.data["evidence"][0]["quote"].startswith("We use RGAT")
    finally:
        ctx.close()


def test_classify_guards_can_be_disabled_for_ablation() -> None:
    from scholartrace.config import Config
    from scholartrace.tools.context import ToolContext

    class _LLM:
        supports_generation = True

        def complete_json(self, *, system: str, user: str) -> dict[str, object]:
            return {"citation_types": ["method_adoption"], "sentiment": "neutral", "reason": "模型判定采用"}

    config = Config.model_validate(
        {
            "run": {},
            "target": {"name": "王瑞", "english_name": "Rui Wang"},
            "classification": {"use_guards": False},
        }
    )
    ctx = ToolContext(config)
    ctx.llm = _LLM()  # type: ignore[assignment]
    registry = default_registry(ctx)
    evidence = _evidence(
        quote="R-GAT (Wang et al., 2020) proposes a dependency tree structure.",
        verification_status="verified",
    )
    state = _state(
        evidence=[evidence],
        representative_papers=[
            {"paper_id": "openalex:W1", "title": "Relational Graph Attention Network", "year": 2020}
        ],
        candidate_citations=[
            {
                "citation_id": "cit-0001",
                "cited_paper_id": "openalex:W1",
                "citing_paper_id": "openalex:C1",
                "source": "openalex",
            }
        ],
    )
    try:
        result = registry.execute("classify_citation", {"evidence_id": "ev-0001"}, state)
        assert result.data["updates"][0]["patch"]["included"] is True
    finally:
        ctx.close()


def test_classify_rule_mode_ignores_llm() -> None:
    from scholartrace.config import Config
    from scholartrace.tools.context import ToolContext

    class _LLM:
        supports_generation = True

        def complete_json(self, *, system: str, user: str) -> dict[str, object]:
            return {"citation_types": ["background"], "sentiment": "neutral", "reason": "模型判定背景"}

    config = Config.model_validate(
        {
            "run": {},
            "target": {"name": "王瑞", "english_name": "Rui Wang"},
            "classification": {"mode": "rule"},
        }
    )
    ctx = ToolContext(config)
    ctx.llm = _LLM()  # type: ignore[assignment]
    registry = default_registry(ctx)
    evidence = _evidence(
        quote="We use the relational graph attention network (Wang et al. 2020b) as the graph encoder.",
        verification_status="verified",
    )
    state = _state(
        evidence=[evidence],
        representative_papers=[{"paper_id": "openalex:W1", "title": "RGAT", "year": 2020}],
        candidate_citations=[
            {
                "citation_id": "cit-0001",
                "cited_paper_id": "openalex:W1",
                "citing_paper_id": "openalex:C1",
                "source": "openalex",
            }
        ],
    )
    try:
        result = registry.execute("classify_citation", {"evidence_id": "ev-0001"}, state)
        assert "method_adoption" in result.data["updates"][0]["patch"]["citation_types"]
    finally:
        ctx.close()


def test_unresolved_adoption_object_cannot_be_rescued_by_positive_word():
    result = default_registry(SimpleNamespace()).execute(
        "classify_citation", {"evidence_id": "ev-0001"}, _state(evidence=[_evidence()])
    )
    assert result.data["updates"][0]["patch"]["included"] is False


def test_marker_range_and_unrelated_numbers():
    from scholartrace.tools.builtin import _quote_targets_paper

    assert _quote_targets_paper("See [13].", "A title", "", None, "13.")
    assert not _quote_targets_paper("RATSQL (Wang et al., 2020a)", "A title", "Wang", 2020)
    assert _quote_targets_paper("Wang et al. (2020)", "A title", "Wang", 2020)
    assert _quote_targets_paper("See [11–14, 20].", "A title", "", None, "[13]")
    assert not _quote_targets_paper("Score 13.2 [113].", "A title", "", None, "[13]")
    assert not _quote_targets_paper("Hyper-GAT enhances performance.", "Relational Graph Attention", "", None)
