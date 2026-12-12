"""引用用途与倾向的规则分类（无模型 / 无 API Key 时的保守回退）。

规则词表改写自 SciCite 随附的 Jurgens (2018) 引用框架词表
（https://github.com/allenai/scicite，Apache-2.0，见 `scicite/resources/lexicons.py`），
并做了面向“代表作被后续论文如何引用”这一任务的裁剪：

- CONTINUE / USE 类（adopt、follow、build on、base on、leverage…）→ method_adoption
- CHANGE 类（extend、modify、improve、augment、generalize…）→ method_extension
- COMPARISON 类（compare、baseline、outperform、against…）→ comparison
- dataset / corpus / benchmark → dataset_reuse；code / implementation / github → code_reuse
- theory / framework / formalism → theory
- survey / trend / related work → background

倾向判定单独看否定词、转折词与正向评价词；**只给字面线索，拿不准时保持
background / neutral**。reason 里逐条列出命中的词，保证人工可回查。

接入 LLM 后由模型覆盖本模块输出（`classify_citation` 工具优先调模型），
本模块保留为对照评测与离线基线。
"""

from __future__ import annotations

import re

from ..schemas import CitationType, Sentiment

__all__ = [
    "adoption_supported",
    "agent_role",
    "descriptive_citer",
    "adoption_verb_present",
    "ambiguous_attribution",
    "citation_reference_count",
    "classify_quote",
    "positive_supported",
]

# 词表按“具体 → 宽泛”排序；同一句命中多类时全部保留（用途可以叠加）。
_CUES: list[tuple[CitationType, tuple[str, ...]]] = [
    (
        CitationType.CODE_REUSE,
        (r"\bcode\b", r"implementation", r"open[- ]source", r"github", r"toolkit", r"released"),
    ),
    (
        CitationType.DATASET_REUSE,
        (r"\bdataset", r"\bcorpus\b", r"\bbenchmark", r"test set", r"training data", r"annotation"),
    ),
    (
        CitationType.COMPARISON,
        (
            r"compar",
            r"\bbaseline",
            r"outperform",
            r"\bversus\b",
            r"\bagainst\b",
            r"competitive",
            r"superior to",
        ),
    ),
    (
        CitationType.METHOD_EXTENSION,
        (
            r"\bextend",
            r"\bextension",
            r"\bimprov",
            r"\baugment",
            r"\benhanc",
            r"\bgeneraliz",
            r"\badapt",
            r"\bmodif",
            r"\bcombin",
            r"go beyond",
            r"\badvance",
            r"further develop",
            r"\brefine",
        ),
    ),
    (
        CitationType.METHOD_ADOPTION,
        (
            r"\badopt",
            r"\bemploy",
            r"\bapply",
            r"\buse[ds]?\b",
            r"based on",
            r"\bfollow",
            r"build on",
            r"built on",
            r"\bleverag",
            r"\butiliz",
            r"incorporat",
            r"rely on",
            r"\bborrow",
            r"\binherit",
        ),
    ),
    (
        CitationType.THEORY,
        (r"theoretical", r"formalism", r"\bhypothes", r"\bprinciple", r"framework"),
    ),
    (
        CitationType.BACKGROUND,
        (
            r"\bsurvey",
            r"\breview\b",
            r"recent (trend|work|studies|advance)",
            r"line of work",
            r"related work",
            r"prior work",
            r"existing (method|work|approach)",
            r"has been studied",
            r"\boverview\b",
            r"is an important",
        ),
    ),
]

# 强背景信号：出现时即使夹带 adoption/extension 动词，也更可能是“综述式提及”。
_STRONG_BACKGROUND = (
    r"recent (trend|work|studies|advance)",
    r"line of work",
    r"related work",
    r"prior work",
    r"there (is|are) (a )?(recent|growing|large) (trend|number)",
    r"has (attracted|drawn) (increasing|much) attention",
)

_NEGATIVE = (
    r"\bfail",
    r"\bcannot\b",
    r"\bcan't\b",
    r"\bnot able",
    r"\bdoes not\b",
    r"\bdo not\b",
    r"\bworse\b",
    r"\bweak",
    r"\blimited\b",
    r"\bpoor",
    r"\black of\b",
    r"\black\b",
    r"\berror",
    r"\bincorrect",
    r"\bstruggl",
    r"\bsuffer",
    r"\bproblem",
    r"\bdrawback",
    r"\bneglect",
    r"\bignore",
    r"\boverlook",
    r"\bdegrad",
    r"\bunderperform",
)
_MIXED = (
    r"\bhowever\b",
    r"\balthough\b",
    r"\bwhile\b",
    r"\bbut\b",
    r"\bnevertheless\b",
    r"\bnonetheless\b",
)
_POSITIVE = (
    r"outstanding",
    r"excellent",
    r"effective",
    r"\bstrong\b",
    r"successful",
    r"promising",
    r"\bimprov",
    r"\bbetter\b",
    r"superior",
    r"state[- ]of[- ]the[- ]art",
    r"\bsota\b",
    r"\bgain",
    r"\bbenefit",
    r"well[- ]suited",
    r"\brobust\b",
)


def _hits(text: str, patterns: tuple[str, ...]) -> list[str]:
    """返回命中的词表项（按首次出现位置排序，去重）。"""
    found: list[tuple[int, str]] = []
    seen: set[str] = set()
    for pattern in patterns:
        match = re.search(pattern, text)
        if match and pattern not in seen:
            seen.add(pattern)
            found.append((match.start(), pattern))
    return [pattern for _, pattern in sorted(found)]


def classify_quote(quote: str) -> tuple[list[CitationType], Sentiment, str]:
    """返回 (引用用途列表, 倾向, 判定理由)。"""
    text = quote.lower()
    if not text.strip():
        return [CitationType.OTHER], Sentiment.UNKNOWN, "空句子，无法分类"

    strong_background = bool(_hits(text, _STRONG_BACKGROUND))
    types: list[CitationType] = []
    cues: list[str] = []
    for citation_type, patterns in _CUES:
        hits = _hits(text, patterns)
        if not hits:
            continue
        if strong_background and citation_type in {
            CitationType.METHOD_ADOPTION,
            CitationType.METHOD_EXTENSION,
            CitationType.THEORY,
        }:
            # 强背景句里的动词通常描述领域进展，不表示采用了被引方法。
            continue
        types.append(citation_type)
        cues.extend(hits)
    if not types:
        types = [CitationType.OTHER]
        cues.append("无明显线索")

    negative = _hits(text, _NEGATIVE)
    mixed = _hits(text, _MIXED)
    positive = _hits(text, _POSITIVE)
    if negative:
        sentiment = Sentiment.NEGATIVE
    elif mixed:
        sentiment = Sentiment.MIXED
    elif positive:
        sentiment = Sentiment.POSITIVE
    else:
        sentiment = Sentiment.NEUTRAL

    reason = (
        f"规则分类（SciCite/Jurgens 词表）：用途线索 {sorted(set(cues))}；"
        f"倾向线索 {sorted(set(negative + mixed + positive)) or ['无']}"
    )
    return types, sentiment, reason

# --- 证据精度守卫（引用句层面的保守判定） ---------------------------------
#
# 课程要求“背景提及≠正面评价”“并列引用多时用途可能不确定”。规则：
# 1) 正向评价词必须出现在本代表作线索（RGAT / SG-Net / Wang et al. 2020 /
#    relational graph attention）附近，否则降为 neutral；
# 2) 一句话里并列 >= 4 篇文献、又没有本代表作专有线索时，无法确认评价指向，
#    记为 neutral 且不纳入正向结论。

_TARGET_CUE = re.compile(
    r"rgat|r-gat|sg-net|relational graph attention|"
    r"wang\s+et\s+al\.,?\s*2020[a-e]?|wang\s+and\s+(?:qian|zhang)",
    re.IGNORECASE,
)
_EVALUATIVE = re.compile("|".join(_POSITIVE), re.IGNORECASE)
_BRACKET_CITES = re.compile(r"\[([0-9][0-9,\s\-–]{1,})\]")
_PAREN_CITES = re.compile(r"\(([^()]*?(?:19|20)\d{2}[a-z]?[^()]*)\)")


def citation_reference_count(quote: str) -> int:
    """统计一句话里并列引用的文献条数（数字编号与作者-年份两种样式）。"""

    count = 0
    for match in _BRACKET_CITES.finditer(quote):
        parts = [part for part in re.split(r"[,\s]+", match.group(1)) if part]
        count += len(parts)
    for match in _PAREN_CITES.finditer(quote):
        count += len(re.findall(r"(?:19|20)\d{2}[a-z]?", match.group(1)))
    return count


def ambiguous_attribution(quote: str, threshold: int = 4) -> bool:
    """并列引用 >= threshold 时评价指向不可确认；3 条且无专有线索也保守处理。"""

    count = citation_reference_count(quote)
    if count >= threshold:
        return True
    return count >= 3 and not _TARGET_CUE.search(quote)


def positive_supported(quote: str, window: int = 120) -> bool:
    """正向评价词是否出现在本代表作线索附近（同句、window 字符内）。"""

    if re.search(r"\bratsql\b|rat-\s*sql", quote, re.I) and not re.search(
        r"\brgats?\b|r-gat", quote, re.I
    ):
        return False
    cue = _TARGET_CUE.search(quote)
    if cue is None:
        return False
    return any(abs(match.start() - cue.start()) <= window for match in _EVALUATIVE.finditer(quote))


_METHOD_CUE = re.compile(
    r"\brgats?\b|r-gat|\bsg-net\b|relational graph attention|syntax-guided",
    re.IGNORECASE,
)
_TITLE_STOP = {
    "a", "an", "the", "for", "of", "with", "and", "or", "to", "in", "on",
    "based", "using", "via", "from", "by", "is", "are", "as", "at", "into",
}


def adoption_supported(quote: str, target_title: str = "") -> bool:
    """句中是否出现足以确认“采用对象就是本代表作”的专有线索。

    仅出现 “Wang et al., 2020” 不足以确认：同一作者同年可能有多篇论文，
    引用编号也可能指向别的工作。要求出现方法名/模型名，或标题中至少两个
    实词；否则不把该句计入“方法采用/扩展”。
    """

    text = quote.lower()
    has_rgat = bool(re.search(r"\brgats?\b|r-gat", text))
    # RATSQL 等工作也会使用 relational graph attention，句中出现其他模型名
    # 且没有 RGAT 专有名时，不能算作对本代表作的采用。
    if re.search(r"\bratsql\b|rat-\s*sql", text) and not has_rgat:
        return False
    if _METHOD_CUE.search(text):
        return True
    if not target_title:
        return False
    words = [
        item
        for item in re.findall(r"[a-z][a-z-]{2,}", target_title.lower())
        if item not in _TITLE_STOP
    ]
    hits = sum(1 for item in dict.fromkeys(words) if item in text)
    # 仅靠标题词回退时要求更多实词，避免“aspect/sentiment”这类泛词
    # 把一句背景列举误判成方法采用。
    return hits >= 4


_ADOPTION_VERB = re.compile(
    r"\b(use[ds]?|adopt|appl(y|ied)|employ|follow|based on|build on|built on|"
    r"leverage|incorporat\w*|utiliz\w*|extend\w*|improv\w*|augment\w*|"
    r"enhanc\w*|modif\w*|combin\w*)\b",
    re.IGNORECASE,
)


def adoption_verb_present(quote: str) -> bool:
    """句中是否有“采用/应用/扩展”类动词；仅描述方法（proposes）不算采用。"""

    return bool(_ADOPTION_VERB.search(quote))


_CITER_ROLE = re.compile(
    r"\b(we|our|this paper|this work|this study|our model|our method|"
    r"our approach|the proposed (?:model|method|approach))\b",
    re.IGNORECASE,
)
_TARGET_ROLE_START = re.compile(
    r"^\s*(?:\d+\)\s*)?(?:r-gat|rgat|sg-net|"
    r"the authors? of\s+(?:sg-net|r-gat|rgat)|wang et al\.?)\b",
    re.IGNORECASE,
)


def agent_role(quote: str) -> str:
    """判断引用句的动作主体是谁。

    - citer：引用论文自身（we/our/this paper/our model）；
    - target：代表作作者或方法本身（R-GAT proposes... / The authors of SG-Net used...）；
    - generic：没有明确主语（... are applied to encode each node）。
    """

    if _CITER_ROLE.search(quote):
        return "citer"
    if _TARGET_ROLE_START.match(quote):
        return "target"
    return "generic"


_DESCRIPTIVE_CITER = re.compile(
    r"\b(?:we|this paper|this survey|this subsection)\b[^.]{0,50}"
    r"\b(?:introduce|introduces|review|reviews|describe|describes|discuss|discusses|"
    r"summarize|summarizes|present|presents)\b",
    re.IGNORECASE,
)


def descriptive_citer(quote: str) -> bool:
    """引用论文只是在“介绍/综述/描述”代表作，而不是采用它。"""

    return bool(_DESCRIPTIVE_CITER.search(quote))
