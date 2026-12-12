"""规则分类测试：用途标签与倾向判定（词表来自 SciCite/Jurgens）。"""

from __future__ import annotations

from scholartrace.research.classify import classify_quote
from scholartrace.schemas import CitationType, Sentiment


def test_extension_with_positive_language() -> None:
    types, sentiment, reason = classify_quote(
        "Following this line, a few works extend the GCN and GAT models by means of a "
        "syntactical dependency tree and develop several outstanding models (Wang et al., 2020)."
    )
    assert CitationType.METHOD_EXTENSION in types
    assert sentiment is Sentiment.POSITIVE
    assert "extend" in reason


def test_background_neutral() -> None:
    types, sentiment, _ = classify_quote(
        "To this end, there is a recent trend of incorporating extra knowledge to pre-trained "
        "language models (Zhang et al. 2020b)."
    )
    assert CitationType.BACKGROUND in types
    # “recent trend”是强背景信号，句中的 incorporating 不应被当成采用。
    assert CitationType.METHOD_ADOPTION not in types
    assert sentiment is Sentiment.NEUTRAL


def test_comparison_baseline() -> None:
    types, _, _ = classify_quote("We compare against the baseline of Wang et al. (2020) on three datasets.")
    assert CitationType.COMPARISON in types


def test_adoption_active_voice() -> None:
    types, sentiment, reason = classify_quote(
        "We adopt the relational graph attention network of Wang et al. (2020) as our encoder."
    )
    assert CitationType.METHOD_ADOPTION in types
    assert sentiment is Sentiment.NEUTRAL
    assert "adopt" in reason


def test_negative_sentiment_from_limitation() -> None:
    types, sentiment, reason = classify_quote(
        "However, Wang et al. (2020) fails to handle long documents and performs worse on the test set."
    )
    assert sentiment is Sentiment.NEGATIVE
    assert "fail" in reason


def test_dataset_and_code_reuse_are_distinct() -> None:
    types, _, _ = classify_quote(
        "Experiments use the dataset released by Wang et al. (2020); we reuse their open-source implementation."
    )
    assert CitationType.DATASET_REUSE in types
    assert CitationType.CODE_REUSE in types


def test_theory_framework() -> None:
    types, _, _ = classify_quote(
        "Our formalism builds on the theoretical framework proposed by Wang et al. (2020)."
    )
    assert CitationType.THEORY in types


def test_empty_quote_is_unknown() -> None:
    types, sentiment, reason = classify_quote("   ")
    assert types == [CitationType.OTHER]
    assert sentiment is Sentiment.UNKNOWN
    assert reason


def test_ambiguous_group_citation_is_flagged() -> None:
    from scholartrace.research.classify import ambiguous_attribution, citation_reference_count

    quote = (
        "Following this line, a few works extend the GCN and GAT models by means of a syntactical "
        "dependency tree and develop several outstanding models (Zhang et al., 2019; Sun et al., "
        "2019b; Huang and Carley, 2019; Wang et al., 2020; Tang et al., 2020)."
    )
    assert citation_reference_count(quote) >= 4
    assert ambiguous_attribution(quote)


def test_positive_must_be_near_target_cue() -> None:
    from scholartrace.research.classify import positive_supported

    assert positive_supported("RGAT achieves excellent performance on three benchmarks.")
    # 评价对象是 AMR，不是本代表作 → 不能算正面评价
    assert not positive_supported(
        "AMR is a powerful auxiliary representation (Song et al., 2018; Damonte et al., 2017)."
    )


def test_positive_evaluation_distinguishes_kinds() -> None:
    from scholartrace.research.classify import positive_evaluation

    assert positive_evaluation("RGAT achieves excellent performance on three benchmarks.")[1] == "citer_evaluative"
    assert positive_evaluation("RGAT outperforms all baselines.")[1] == "comparison_positive"
    assert positive_evaluation("The authors of SG-Net achieved state-of-the-art results.")[1] == "reported_result"


def test_positive_evaluation_rejects_negation_and_comparison_object() -> None:
    from scholartrace.research.classify import positive_evaluation

    assert not positive_evaluation("RGAT is not effective for this task.")[0]
    assert not positive_evaluation("Compared with RGAT, our method is better.")[0]
    assert not positive_evaluation("X outperforms RGAT on all datasets.")[0]
    assert not positive_evaluation("RGAT is outperformed by X.")[0]


def test_positive_evaluation_does_notattribute_praise_to_far_citation() -> None:
    from scholartrace.research.classify import positive_evaluation

    quote = (
        "AMR is a powerful auxiliary representation "
        "(Song et al., 2018; Damonte et al., 2019; Wang et al., 2020d)."
    )
    assert not positive_evaluation(quote)[0]
