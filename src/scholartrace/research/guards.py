"""分类守卫的可切换实现，供消融实验（C1/C3、R0–R6）复用。

守卫分三组，彼此独立开关：

- ``positive``：正面评价守卫。评价词必须指向代表作且未被否定/降格；
- ``subject``：动作主语判断。主语是代表作自身、引用论文只在综述、或位于
  相关工作/实验章节时，不能记为“引用论文采用了代表作”；
- ``other``：其他守卫。并列引用过多时无法确认指向、缺少代表作专有线索、
  句子缺少采用动词。

关闭守卫时仍保留 JSON schema、证据来源、verified 等结构性校验——它们不属于
语义守卫，不参与消融。``apply_guards`` 是纯函数，默认全开时与历史行为一致。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from ..schemas import CitationType, Sentiment
from .classify import (
    adoption_supported,
    adoption_verb_present,
    agent_role,
    ambiguous_attribution,
    descriptive_citer,
    positive_evaluation_detail,
)

__all__ = ["GuardOutcome", "GuardSwitches", "apply_guards"]

_BLOCK_NAMES = {
    "contrast_after_cue": "评价词后有转折/否定",
    "negated": "评价词被否定",
    "misattributed": "评价词指向其他对象/整组方法",
}

_ADOPTION_TYPES = {
    CitationType.METHOD_ADOPTION,
    CitationType.METHOD_EXTENSION,
    CitationType.DATASET_REUSE,
    CitationType.CODE_REUSE,
}


@dataclass(frozen=True)
class GuardSwitches:
    positive: bool = True
    subject: bool = True
    other: bool = True
    allow_upgrade: bool = True


@dataclass
class GuardOutcome:
    types: list[CitationType]
    sentiment: Sentiment
    adopted: bool
    included: bool
    strong_positive: bool
    evaluation_kind: str | None
    evaluation_cue: str
    triggered: list[str] = field(default_factory=list)
    reason: str = ""


def _implementation_clause(text: str, target_title: str) -> bool:
    """A locally attributed implementation step can survive a missing PDF heading."""
    if not adoption_supported(text, target_title):
        return False
    if re.search(r"\b(?:prior|previous|related|other|baseline|survey|earlier|not|never|without|"
                 r"could|might|would|instead|rather|unlike|compared|they|their)\b", text, re.I):
        return False
    # Require an explicit local citation and a concrete operation, not a generic capability.
    method = r"(?<![-\w])(?:r-?gat|sg-?net)\b(?![+-])"
    cite = r"(?:\[\d+\]|\(\w+ et al\.,? \d{4}[a-z]?\))"
    obj = rf"{method}\)?\s*{cite}"
    layer = (rf"\bin (?:each|our) [\w-]+ (?:layer|module|block),?\s+[\w -]{{1,65}} "
             rf"(?:are|is) (?:produced|computed|obtained) (?:through|via|using) [\w ( -]{{0,65}}{obj}")
    # Some PDFs omit the second 'e' in 'applied'. Only accept it in this narrow syntax.
    step = (rf"^\s*after (?:constructing|building|encoding|extracting) [\w -]{{1,60}}, "
            rf"[\w ( -]{{0,65}}{obj} is (?:applie?d|used|employed) to \w+")
    return bool(re.search(layer, text, re.I) or re.search(step, text, re.I))


def _direct_reference(quote: str, marker: str | None) -> bool:
    if not marker or marker not in quote or re.search(
        r"\b(?:not|without|never|baseline|survey|compare\w*|instead|unlike|rather|previously|except|but|however)\b",
        quote, re.I
    ):
        return False
    if re.findall(r"\[[\d,; –-]+\]", quote) != ([marker] if marker.startswith("[") else []):
        return False
    if len(re.findall(r"\b(?:19|20)\d\d[a-z]?\b", quote, re.I)) != int(not marker.startswith("[")):
        return False
    return bool(re.search(
        rf"\bwe (?:also |further )?(?:use|adopt|extend|implement|follow|employ|incorporate) "
        rf"(?:[\w -]{{1,75}} )?[\[(]?{re.escape(marker)}[\])]?(?=[,.; ]|$)", quote, re.I
    ))


def _scored_selection(quote: str, marker: str | None) -> bool:
    """Bind only a cited scoring step, never ownership of the scoring algorithm."""
    if not marker or not re.fullmatch(r"[\w-]+ et al\.,? (?:19|20)\d\d[a-z]?", marker):
        return False
    if re.search(r"\b(?:not|no|never|without|instead|baseline\w*|compar\w*|rather|except|only|"
                 r"unlike|but|however|previous\w*|survey|failed|or|and)\b", quote, re.I):
        return False
    return bool(re.fullmatch(
        r"We (?:use[d]?|select(?:ed)?|retain(?:ed)?) [\w -]{2,75} "
        r"(?:sorted|ranked|filtered) (?:by|according to|on the basis of) "
        r"[\w -]{2,80} \([A-Z][A-Z0-9-]{1,15}\) scores? "
        rf"\({re.escape(marker)}\)(?: (?:in|for|per) [\w -]{{1,35}})?\.?", quote
    ))


def _procedural_reference(quote: str, marker: str | None) -> bool:
    if not marker or re.findall(r"\[[\d,; –-]+\]", quote) != [marker]:
        return False
    if re.search(r"\b(?:not|never|without|baseline|compare\w*|instead|rather|unlike|survey|review)\b", quote, re.I):
        return False
    return bool(re.search(
        rf"\bwe (?:obtain|construct|build|derive|compute|generate|encode) [\w -]{{5,100}} "
        rf"following {re.escape(marker)}\s*[.;]?\s*$", quote, re.I
    ))


def apply_guards(
    quote: str,
    types: list[CitationType],
    sentiment: Sentiment,
    reason: str,
    *,
    section: str | None,
    target_title: str = "",
    verified: bool,
    switches: GuardSwitches | None = None,
    resolved_marker: str | None = None,
    bound_alias: str | None = None,
) -> GuardOutcome:
    """按开关组合应用守卫，返回纳入结论及触发记录。"""

    # Normalise PDF ligatures for matching only. Preserve the original excerpt for audit.
    quote = unicodedata.normalize("NFKC", quote)
    switches = switches or GuardSwitches()
    triggered: list[str] = []
    parts: list[str] = [reason]

    def note(message: str, tag: str) -> None:
        parts.append(message)
        triggered.append(tag)

    # 1) 正面评价守卫。原则：守卫只在“有证据表明正面评价不指向代表作”时改写模型判断；
    #    规则词表没找到评价词不等于模型错了，不能据此降级。
    positive, evaluation_kind, evaluation_cue, blocked = positive_evaluation_detail(quote, target_title)
    if not switches.positive:
        evaluation_kind = evaluation_kind if positive else None
    elif sentiment is Sentiment.POSITIVE and blocked:
        sentiment = Sentiment.NEUTRAL
        evaluation_kind = None
        note(f"正面评价被拦截（{_BLOCK_NAMES.get(blocked, blocked)}：{evaluation_cue}），降为 neutral", "positive_downgrade")
    elif sentiment is Sentiment.POSITIVE and not positive:
        # 模型判定正面、规则没有可审计的评价词：保留模型判断，但不作为“强正面”纳入。
        note("模型判定正面，规则未找到可审计评价词（保留标签，不单独纳入）", "positive_model_only")
    elif switches.allow_upgrade and positive and sentiment in {Sentiment.NEUTRAL, Sentiment.UNKNOWN}:
        # 规则发现明确评价词但模型给了 neutral/unknown：以可审计的词表证据为准。
        # 模型给 negative/mixed 时不升级，避免把批评句改成正面。
        sentiment = Sentiment.POSITIVE
        note(f"检测到明确正面评价（{evaluation_kind}：{evaluation_cue}）", "positive_upgrade")
    elif positive:
        note(f"正面评价类型：{evaluation_kind}（{evaluation_cue}）", "positive_annotated")

    # 2) 其他守卫。
    ambiguous = switches.other and ambiguous_attribution(quote)
    if ambiguous:
        sentiment = Sentiment.NEUTRAL
        note("句中并列引用过多，无法确认评价指向本代表作，不纳入正向结论", "ambiguous_attribution")

    adopted = not ambiguous and any(item in _ADOPTION_TYPES for item in types)
    procedural = verified and section in {None, "method"} and _procedural_reference(quote, resolved_marker)
    procedural = procedural or (verified and section in {None, "method", "experiments"}
                                and _direct_reference(quote, resolved_marker))
    extension = (verified and CitationType.METHOD_EXTENSION in types and section in {None, "method", "introduction"}
                 and (resolved_marker or "").startswith("extension:")
                 and re.findall(r"\[[\d,; –-]+\]", quote) == [resolved_marker.removeprefix("extension:")])
    if extension:
        procedural = True
        note("相邻句确认作者提出方法，扩展编号与原文参考文献题名、作者及年份一致", "extension_bound")
    bound = bool(verified and resolved_marker and bound_alias and bound_alias in quote and adopted
                 and (CitationType.METHOD_ADOPTION in types or CitationType.METHOD_EXTENSION in types))
    following = bool(verified and adopted and (resolved_marker or "").startswith("following:")
                     and resolved_marker.split(":", 1)[1] in quote
                     and section not in {"related_work", "background"}
                     and (CitationType.METHOD_ADOPTION in types or CitationType.METHOD_EXTENSION in types))
    metric = bool(verified and adopted and (resolved_marker or "").startswith("metric:")
                  and resolved_marker.split(":", 1)[1] in quote and CitationType.METHOD_ADOPTION in types
                  and section not in {"related_work", "background"})
    scoring = bool(verified and adopted and section in {"method", "experiments"}
                   and CitationType.METHOD_ADOPTION in types and _scored_selection(quote, resolved_marker))
    if scoring:
        procedural = True
        note("作者在选取样本时明确引用评分依据，仅确认选取步骤，不能推断评分算法的原创性或整体采用", "selection_bound")
    if metric:
        procedural = True
        note("方法引用、作者实验缩写定义与表格数值行一致，仅确认测量步骤的采用", "metric_bound")
    if following:
        procedural = True
        note("正文 Following 明确绑定目标作者及编号，后续作者说明具体采用或修改动作", "following_bound")
    if bound:
        procedural = True
        note(f"参考文献和正文别名 {bound_alias} 与作者操作句一致", "alias_bound")
    supported = adoption_supported(quote, target_title) or procedural
    if switches.other and adopted and not supported:
        # 只有 “Wang et al., 2020” 这类泛指线索时，不能确认采用对象；
        # 保留分类供人工复核，但不再按“方法采用”纳入。
        adopted = False
        note("句中缺少代表作专有线索，不能确认采用对象", "adoption_unsupported")
    implementation = adopted and (scoring or metric or following or bound or extension or (not section and _implementation_clause(quote, target_title)))
    if switches.other and adopted and not adoption_verb_present(quote) and section != "method" and not implementation:
        # “X proposes ...”只是方法描述，不等于后续研究采用了它。
        # 方法章节中的 “two RGATs capture ...” 这类句子允许没有 use/adopt 动词，
        # 但仍要过下面的主语判断。
        adopted = False
        note("句子仅描述方法，未出现采用/应用/扩展动词", "no_adoption_verb")

    if switches.other and adopted and adoption_verb_present(quote) and not procedural:
        clauses = re.split(
            r";|[.!?]\s+(?=[A-Z])|\b(?i:whereas|while|unlike|but|compared (?:to|with)|"
            r"in contrast to|outperform\w*|over (?:the )?(?:baseline )?|against)\b", quote
        )
        if not any(
            adoption_supported(part, target_title) and adoption_verb_present(part)
            and not re.search(r"\b(?:not|never|without|instead of|rather than)\b.{0,55}"
                              r"\b(?:use|using|adopt|extend|apply|employ|build)\w*", part, re.I)
            and not re.search(r"\bas (?:a |the )?(?:baseline|comparison)\b", part, re.I)
            and not re.search(r"\b(?:not|never|without|instead of|rather than)\b.{0,55}\bfollow\w*", part, re.I)
            and not re.search(r"\b(?:the following|following (?:the )?(?:models|baselines|methods))\b", part, re.I)
            for part in clauses
        ):
            adopted = False
            note("采用动作与代表作不在同一分句，或仅作比较、否定采用", "object_mismatch")

    # 3) 动作主语判断。
    role = agent_role(quote, target_title)
    if bound or following or metric or scoring:
        role = "citer"
    if switches.subject and adopted and role == "target":
        adopted = False
        note("句子主语是代表作作者/方法本身，属于描述而非引用论文采用", "subject_target")
    elif switches.subject and adopted and role == "citer" and descriptive_citer(quote):
        adopted = False
        note("引用论文只是在介绍/综述代表作，不是采用", "subject_descriptive_citer")
    elif switches.subject and adopted and role == "generic" and not implementation:
        if section in {"related_work", "introduction", "background"}:
            adopted = False
            note(f"位于 {section} 章节，不能确认引用论文采用", "subject_generic_section")
        elif section == "experiments":
            adopted = False
            note("位于实验/baseline 章节，不能确认引用论文采用", "subject_generic_section")
        elif section != "method":
            adopted = False
            note("缺少方法章节证据，不能确认引用论文采用", "subject_generic_section")

    strong_positive = (
        positive and evaluation_kind != "weak_evaluative" if switches.positive else sentiment is Sentiment.POSITIVE
    )
    included = (adopted and sentiment is not Sentiment.NEGATIVE) or (
        sentiment is Sentiment.POSITIVE and strong_positive
    )
    if switches.other and included and not (adoption_supported(quote, target_title) or (procedural and adopted)):
        included = False
        note("评价对象缺乏代表作专有线索", "evaluation_unsupported")
    if included and not verified:
        # S2 citation context 等非全文证据只能作为线索，不能进入结论。
        included = False
        note("非全文核验，不纳入结论", "unverified")

    if sentiment is not Sentiment.POSITIVE:
        evaluation_kind = None
    return GuardOutcome(
        types=types,
        sentiment=sentiment,
        adopted=adopted,
        included=included,
        strong_positive=strong_positive,
        evaluation_kind=evaluation_kind,
        evaluation_cue=evaluation_cue,
        triggered=triggered,
        reason="；".join(parts),
    )

