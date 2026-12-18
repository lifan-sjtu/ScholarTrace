import pytest

from scholartrace.config import load_config
from scholartrace.core.controller import Controller
from scholartrace.core.state import ResearchState
from scholartrace.research.citations import team_relation
from scholartrace.research.guards import GuardSwitches, apply_guards
from scholartrace.research.synthesis import team_audit
from scholartrace.schemas import Citation, CitationType, Evidence, Paper, Sentiment


@pytest.mark.parametrize(("name", "identifier", "result"), [
    ("Rui W.", "A1", "target_author"),
    ("Li Jun", "A2", "shared_author"),
    ("Wang Rui", "A3", "unknown"),
    ("Another Author", None, "unknown"),
    ("Another Author", "A4", "disjoint"),
])
def test_bylines(name, identifier, result):
    paper = Paper(paper_id="p", title="SG-Net", authors=[
        {"name": "Rui Wang", "author_id": "A1"}, {"name": "Jun Li", "author_id": "A2"},
    ])
    work = {"authors": [{"name": name, "author_id": identifier}]}
    assert team_relation(paper, work, "A1", None)[0] == result


@pytest.mark.parametrize(("quote", "expected"), [
    ("We extend SG-Net with a semantic attention module.", True),
    ("We use SG-Net as a baseline.", False),
    ("We do not use SG-Net.", False),
    ("We use BERT and outperform SG-Net.", False),
    ("We use BERT whereas SG-Net encodes syntax.", False),
    ("SG-Net uses syntactic attention.", False),
])
def test_action_object(quote, expected):
    outcome = apply_guards(quote, [CitationType.METHOD_EXTENSION], Sentiment.NEUTRAL, "model",
                           section="method", target_title="SG-Net", verified=True,
                           switches=GuardSwitches(allow_upgrade=False))
    assert outcome.adopted is expected
    assert outcome.sentiment == Sentiment.NEUTRAL


def test_audit_deduplicates_and_excludes_praise():
    state = ResearchState(run_id="demo")
    state.candidate_citations = [
        Citation(citation_id=i, citing_paper_id=i, cited_paper_id="p", source="openalex",
                 team_relation="disjoint") for i in ["a", "b"]
    ]
    state.evidence = [
        Evidence(evidence_id=str(n), citation_id=i, document_id=i, quote="quote", page=1,
                 verification_status="verified", included=True, adoption_verified=i == "a")
        for n, i in enumerate(["a", "a", "b"])
    ]
    data = team_audit(state)["disjoint"]
    assert data["verified_quotes"] == 3
    assert data["adoption_edges"] == 1
    assert data["adoption_papers"] == ["a"]


def test_strict_planning_has_no_local_action_hint():
    cfg = load_config("configs/pure_llm.yaml")
    ctrl = Controller(config=cfg, registry=None, llm=None)
    ctx = ctrl._context(ResearchState(run_id="demo"), [])
    assert "recommended_action" not in ctx and "next_step_hint" not in ctx


def test_heading_decimal_and_undashed_alias_keep_exact_text():
    from scholartrace.research.fulltext import PageText, citation_needles, find_mentions

    text = ("4.1 Attention We use SG-Net [24] in our attention layer. "
            "For SGNet[20], our method improves F1 by 2.3%, i.e., a small gain.")
    hits = find_mentions([PageText(1, text)], citation_needles("SG-Net: Syntax-Guided Reading"))
    assert any(m.quote.startswith("We use") for m in hits)
    assert any("2.3%, i.e., a small gain." in m.quote for m in hits)
    assert all(text[m.start:m.end] == m.quote for m in hits)


def test_compound_method_name_is_not_the_original_model():
    from scholartrace.tools.builtin import _quote_targets_paper

    for name in ("PD-RGAT", "RGAT+"):
        assert not _quote_targets_paper(f"We use {name} from Bai et al.", "Relational Graph Attention", "Wang", 2020)


def test_reference_needs_more_than_author_and_year():
    from scholartrace.research.fulltext import PageText
    from scholartrace.tools.builtin import _match_reference_entry

    page = PageText(1, "Body text. " * 80 + "References [1] Wang et al. Other paper. 2020. "
                    "[2] Lee et al. Other results. 2019. [3] Liu et al. Third result. 2018.")
    assert _match_reference_entry([page], "Relational Graph Attention", "Wang", 2020) is None


def test_strict_agent_masks_repeated_downloads_during_classification():
    ctrl = Controller(config=load_config("configs/pure_llm.yaml"), registry=None, llm=None)
    state = ResearchState(run_id="demo", evidence=[Evidence(evidence_id="e", citation_id="c")])
    actions = [{"name": action} for action in ["finish", "find_open_version", "classify_citation"]]
    assert ctrl._available_actions(state, actions) == [{"name": "classify_citation"}]


def test_generic_attention_phrase_is_not_attribution():
    from scholartrace.tools.builtin import _quote_targets_paper

    title = "SG-Net: Syntax-Guided Machine Reading Comprehension"
    assert not _quote_targets_paper("Visualization of syntax-guided attention.", title, "Zhang", 2020)
    assert _quote_targets_paper("We use SGNet[20] here.", title, "Zhang", 2020)


def test_only_target_praise_counts():
    outcome = apply_guards("For SGNet[20], our method improves accuracy.",
                           [CitationType.COMPARISON], Sentiment.POSITIVE, "model",
                           section="experiments", target_title="SG-Net", verified=True)
    assert outcome.sentiment == Sentiment.NEUTRAL
    assert not outcome.included
