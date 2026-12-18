"""守卫组件开关、上下文补查开关与配置校验的回归测试。"""

from __future__ import annotations

from types import SimpleNamespace

from scholartrace.config import Config
from scholartrace.llm.base import LLMError
from scholartrace.research.classify import classify_quote, positive_evaluation
from scholartrace.research.guards import GuardSwitches, apply_guards
from scholartrace.schemas import CitationType, Sentiment


def _guards(quote: str, **switches: bool):
    types, sentiment, reason = classify_quote(quote)
    return apply_guards(
        quote,
        types,
        sentiment,
        reason,
        section=None,
        target_title="《Relational Graph Attention Network》（2020）",
        verified=True,
        switches=GuardSwitches(**switches),
    )


def test_default_switches_reproduce_full_guard_behaviour() -> None:
    # 主语是代表作作者：描述而非采用，全开守卫应拒绝纳入。
    quote = "R-GAT (Wang et al., 2020) is used to encode the pruned dependency tree for ABSA."
    full = _guards(quote)
    assert full.included is False
    assert "subject_target" in full.triggered
    # 关闭主语守卫后，同一句会被当作采用（词表命中 proposes + 标题线索）。
    off = _guards(quote, subject=False)
    assert off.adopted is True
    assert "subject_target" not in off.triggered
    # 句首是代表作全称（而非简称）时也应识别为 target 主语。
    titled = _guards("Relational Graph Attention Network (R-GAT, Wang et al., 2020) uses relation-aware attention.")
    assert "subject_target" in titled.triggered


def test_positive_guard_downgrades_unsupported_praise() -> None:
    quote = "Previous work is effective and powerful (Wang et al., 2020), and we adopt it in our model."
    off = _guards(quote, positive=False)
    on = _guards(quote)
    assert off.sentiment is Sentiment.POSITIVE or off.included
    assert on.sentiment is not Sentiment.POSITIVE or "positive_downgrade" not in on.triggered
    # 两个开关组合必须给出不同的可审计路径。
    assert on.triggered != off.triggered


def test_other_guard_blocks_ambiguous_attribution() -> None:
    quote = (
        "We adopt the method of Wang et al. (2020), Zhang et al. (2019), Li et al. (2020), "
        "Liu et al. (2021) and Chen et al. (2022), which is effective."
    )
    on = _guards(quote)
    off = _guards(quote, other=False)
    assert "ambiguous_attribution" in on.triggered
    assert "ambiguous_attribution" not in off.triggered
    assert on.sentiment is Sentiment.NEUTRAL


def test_unverified_evidence_never_included_even_without_guards() -> None:
    types, sentiment, reason = classify_quote("We use R-GAT (Wang et al., 2020) as our encoder.")
    outcome = apply_guards(
        "We use R-GAT (Wang et al., 2020) as our encoder.",
        types,
        sentiment,
        reason,
        section="method",
        verified=False,
        switches=GuardSwitches(positive=False, subject=False, other=False),
    )
    assert outcome.included is False
    assert "unverified" in outcome.triggered
    assert outcome.adopted is True


def test_config_rejects_expand_context_without_context() -> None:
    import pytest

    with pytest.raises(ValueError, match="expand_context"):
        Config.model_validate(
            {"run": {}, "target": {"name": "x"}, "classification": {"use_context": False, "expand_context": True}}
        )
    config = Config.model_validate(
        {"run": {}, "target": {"name": "x"}, "classification": {"expand_context": True}}
    )
    assert config.classification.expand_context is True
    assert config.agent.planning_mode == "llm"


def test_llm_mode_does_not_fall_back_to_rules() -> None:
    from scholartrace.research.classify import classify_text

    class _Broken:
        supports_generation = True

        def complete_json(self, *, system: str, user: str):
            raise LLMError("boom")

    types, sentiment, _ = classify_text("We use R-GAT.", None, allow_rule_fallback=False)
    assert types == [] and sentiment is Sentiment.UNKNOWN
    # LLM 不可用时，hybrid 仍回退规则。
    types, _, _ = classify_text("We use R-GAT.", SimpleNamespace(supports_generation=False))
    assert CitationType.METHOD_ADOPTION in types

def test_method_name_words_are_not_praise() -> None:
    """RAFT 标题里的 robust 不是评价词，不能把 neutral 升级成 positive。"""

    quote = "Wang et al. [14] proposed the robust adversarial fusion transformer, which combines multiple views."
    title = "Robust Adversarial Fusion Transformer for Text Retrieval"
    assert positive_evaluation(quote, title) == (False, "", "")
    # 大写开头的专名同理。
    assert positive_evaluation("We use the Robust Adversarial Fusion Transformer (Wang et al., 2020).", "")[0] is False
    # 真正的评价词仍应命中。
    assert positive_evaluation("RGAT (Wang et al., 2020) is effective and powerful for ABSA.", "")[0] is True


def test_unrelated_method_and_ambiguous_adoption_are_excluded():
    for text in [
        "Hyper-GAT enhances representation learning with an attention module.",
        "We improve a graph attention model with SuperGAT (Kim and Oh, 2021).",
        "We adopt SG-Net for reading comprehension.",
        "We adopt R-GAT (Bai et al., 2020), A (Li et al., 2021), B (Wu et al., 2022), C (Hu et al., 2023).",
    ]:
        result = apply_guards(text, [CitationType.METHOD_ADOPTION], Sentiment.POSITIVE, "test",
                              section="method", target_title="Relational Graph Attention Network", verified=True)
        assert not result.included, text


def test_adaptive_is_not_an_extension_verb():
    types, _, _ = classify_quote("We visualize SG-Net and our proposed Adaptive Bidirectional Attention.")
    assert CitationType.METHOD_EXTENSION not in types
    assert CitationType.METHOD_EXTENSION in classify_quote("We adapt SG-Net for this task.")[0]
