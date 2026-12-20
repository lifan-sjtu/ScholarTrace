from types import SimpleNamespace as NS

import pymupdf
import pytest

from scholartrace.research.attribution import aliases, binding, extra_spans, table_rows
from scholartrace.research.fulltext import PageText
from scholartrace.research.guards import GuardSwitches, apply_guards
from scholartrace.schemas import CitationType, Sentiment

ANCHOR = "The Dual Path Encoder (DPE) [12] represents both inputs."
ACTION = "We incorporate DPE into our decoder."


def test_alias_requires_action_and_exact_anchor():
    pages = [PageText(1, ANCHOR), PageText(4, ACTION)]
    names = aliases(ANCHOR)
    assert names == ["DPE"]
    hits = extra_spans(pages, NS(page=1, offsets=(0, len(ANCHOR))), names)
    assert hits[0]["kind"] == "alias_action" and hits[0]["page"] == 4
    assert binding(pages, ANCHOR, "[12]", ACTION, 4) == "DPE"
    assert not binding(pages, ANCHOR, "[13]", ACTION, 4)
    assert not binding(pages, ANCHOR, "[12]", ACTION, 3)
    assert not binding(pages + [PageText(5, "DPE [17]")], ANCHOR, "[12]", ACTION, 4)
    assert not aliases("We use NMT [4] with BERT [5].")
    outcome = apply_guards(ANCHOR, [CitationType.METHOD_ADOPTION], Sentiment.NEUTRAL, "",
                           section="related_work", verified=True, switches=GuardSwitches(allow_upgrade=False),
                           resolved_marker="[12]", bound_alias="DPE")
    assert outcome.adopted and outcome.included


@pytest.mark.parametrize("action", ["We use DPE as a baseline.", "We do not use DPE.",
                                    "They adopt DPE.", "We extend DPE+.", "We compare DPE with X.",
                                    "We use DPE [14].", "We use DPE scores instead of the model."])
def test_false_links(action):
    assert not binding([PageText(1, ANCHOR), PageText(2, action)], ANCHOR, "[12]", action, 2)


def test_visual_rows_preserve_coordinates(tmp_path):
    dest = tmp_path / "table.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page()
        for x, y, text in [(60, 80, "Method"), (160, 80, "BLEU"), (240, 80, "F1"),
                           (60, 100, "DPE"), (240, 100, "81.5"), (160, 100, "33.7")]:
            page.insert_text((x, y), text)
        doc.save(dest)
    rows = table_rows(dest, {1})
    assert rows[1]["cells"] == [[60, "DPE"], [160, "33.7"], [240, "81.5"]]
    assert not table_rows(None, {1})


def test_balanced_floor_then_signal_priority():
    from scholartrace.core.controller import Controller

    papers = [{"paper_id": "A", "document_count": 14}, {"paper_id": "B", "document_count": 0}]
    rows = [dict(cited_paper_id=k, team_relation="disjoint", retrieval_signal="action" if k == "A" else "")
            for k in "AAAAABBB"]
    order = Controller._reading_order(rows, papers, 15)
    assert [r["cited_paper_id"] for r in order] == list("BABB")
    for p in papers:
        p["document_count"] = 15
    assert Controller._reading_order(rows[::-1], papers, 15)[0]["cited_paper_id"] == "A"


def test_following_anchor_stays_with_action_and_is_target_specific():
    from scholartrace.research.attribution import following_action
    from scholartrace.tools.builtin import _marker_mentions

    sentence = "Following Chen et al. [13], we adopt a dual encoder based on the Transformer [15]."
    pages = [PageText(1, "Previous study. " + sentence + " Next sentence.")]
    assert _marker_mentions(pages, "[13]")[0].quote == sentence
    assert following_action(pages, sentence, "Chen", "[13]")
    assert following_action(pages, sentence[sentence.index("[13]"):], "Chen", "[13]")
    assert not following_action(pages, sentence, "Chen", "[15]")
    assert not following_action(pages, sentence, "Wang", "[13]")
    outcome = apply_guards(sentence, [CitationType.METHOD_ADOPTION], Sentiment.NEUTRAL, "",
                           section=None, verified=True, switches=GuardSwitches(allow_upgrade=False),
                           resolved_marker="following:[13]")
    assert outcome.included and outcome.adopted


@pytest.mark.parametrize("clause", ["we adopt a baseline encoder.", "we compare an encoder.",
                                    "they use an encoder.", "we use the training dataset.",
                                    "we do not use this module.", "we use the same optimizer."])
def test_following_does_not_turn_comparison_into_adoption(clause):
    from scholartrace.research.attribution import following_action

    text = "Following Zhou et al. [4], " + clause
    assert not following_action([PageText(2, text)], text, "Zhou", "[4]")


def test_metric_chain_needs_local_definition_table_and_correct_suffix():
    from scholartrace.research.attribution import metric_chain

    marker = "Lee et al. (2020b"
    quote = "We compute the cosine similarity using the approach proposed by Lee et al. (2020b)."
    definition = "CS denotes our cosine similarity variant."
    row = "CS 11.0 22.0 33.0 Table 2: Results."

    def link(text, label=marker):
        return metric_chain([PageText(1, quote), PageText(6, text)], quote, label)

    assert link(row + " " + definition)["code"] == "CS"
    assert not link(row + " " + definition, "Lee et al. (2020a")
    assert not link(row)
    assert not link(definition)
    assert not link(row + " CS denotes our baseline cosine similarity variant.")
    assert not link(row + " CS denotes our validation set. We use cosine similarity.")


def test_nine_unseeded_targets_with_real_reading_floor(tmp_path):
    from scholartrace.config import load_config
    from scholartrace.reporting.workbench import configure

    data = dict(profile="autonomous", papers=9, minimum=15, cap=20, candidates=120,
                start=2015, end=2026, calls=2600)
    for cfg in (configure(data, tmp_path), load_config("configs/autonomous_p0.yaml")):
        sel = cfg.run.selection
        assert sel.representative_papers == 9
        assert (sel.min_documents_per_paper, sel.fulltext_per_paper_cap) == (15, 20)
        assert sel.min_documents == 135
        assert not sel.target_work_ids and not sel.check_citing_ids and not cfg.agent.candidate_snapshot


def test_cited_scoring_step_requires_explicit_single_binding():
    quote = ("We used ﬁve words from candidates sorted on the basis of term-frequency inverse "
             "document frequency (TF-IDF) scores (Chen et al., 2020b) in each constraint.")

    def check(text, marker="Chen et al., 2020b", verified=True, section="experiments"):
        return apply_guards(text, [CitationType.METHOD_ADOPTION], Sentiment.NEUTRAL, "",
                            section=section, verified=verified, resolved_marker=marker,
                            switches=GuardSwitches(allow_upgrade=False))

    result = check(quote)
    assert result.included and result.adopted and not result.strong_positive
    assert not check(quote, "Chen et al., 2020a").included
    assert not check(quote, verified=False).included
    assert not check(quote, section="related_work").included
    for changed in ("They used", "We never used", "We used baseline", "We used [14]"):
        assert not check(quote.replace("We used", changed)).included
    assert not check(quote.replace("2020b", "2020b; Lee, 2018")).included
