"""受控词表：对应 TASK.md §7 数据契约。

约定：枚举值即落盘字符串，不得在代码里另造同义词；新增取值需同步修改
TASK.md 与 docs/schemas。
"""

from enum import StrEnum


class IdentityStatus(StrEnum):
    """作者/学者身份核验状态（Author.identity_status, ScholarVerification.status）。"""

    VERIFIED = "verified"
    AMBIGUOUS = "ambiguous"
    UNKNOWN = "unknown"


class ReferenceStatus(StrEnum):
    """全文中的参考文献条目与目标论文的匹配状态（Citation.reference_status）。"""

    MATCHED = "matched"
    AMBIGUOUS = "ambiguous"
    UNMATCHED = "unmatched"
    UNKNOWN = "unknown"


class ParseStatus(StrEnum):
    """文档解析状态（Document.parse_status）。"""

    PENDING = "pending"
    PARSED = "parsed"
    FAILED = "failed"


class CitationType(StrEnum):
    """引用用途，可多标签（Evidence.citation_types）。"""

    BACKGROUND = "background"
    THEORY = "theory"
    METHOD_ADOPTION = "method_adoption"
    DATASET_REUSE = "dataset_reuse"
    CODE_REUSE = "code_reuse"
    METHOD_EXTENSION = "method_extension"
    COMPARISON = "comparison"
    OTHER = "other"


class Sentiment(StrEnum):
    """引用者对被引论文的评价倾向（Evidence.sentiment）。"""

    POSITIVE = "positive"
    NEGATIVE = "negative"
    NEUTRAL = "neutral"
    MIXED = "mixed"
    UNKNOWN = "unknown"


class VerificationStatus(StrEnum):
    """证据/结论核查状态。

    - verified：已对照原文短引并留存位置
    - insufficient：有材料但不足以支撑结论
    - fulltext_missing：未取得全文
    - parse_failed：全文解析失败
    - not_checked：尚未核查
    """

    VERIFIED = "verified"
    INSUFFICIENT = "insufficient"
    FULLTEXT_MISSING = "fulltext_missing"
    PARSE_FAILED = "parse_failed"
    NOT_CHECKED = "not_checked"


class GapType(StrEnum):
    """证据缺口类型（EvidenceGap.type）。"""

    AUTHOR_AMBIGUITY = "author_ambiguity"
    COVERAGE_INSUFFICIENT = "coverage_insufficient"
    FULLTEXT_UNAVAILABLE = "fulltext_unavailable"
    REFERENCE_AMBIGUOUS = "reference_ambiguous"
    SEMANTIC_UNCLEAR = "semantic_unclear"
    SCHOLAR_UNVERIFIED = "scholar_unverified"
    CLAIM_UNSUPPORTED = "claim_unsupported"
    OTHER = "other"


class GapStatus(StrEnum):
    """缺口处理状态（EvidenceGap.status）。"""

    OPEN = "open"
    RESOLVED = "resolved"
    EXHAUSTED = "exhausted"


class WorkflowStage(StrEnum):
    """固定阶段；控制器按阶段限制可用工具。"""

    INPUT = "input"
    AUTHOR_DISAMBIGUATION = "author_disambiguation"
    REPRESENTATIVE_SELECTION = "representative_selection"
    CITATION_DISCOVERY = "citation_discovery"
    FULLTEXT_ACQUISITION = "fulltext_acquisition"
    CITATION_ANALYSIS = "citation_analysis"
    SCHOLAR_VERIFICATION = "scholar_verification"
    SYNTHESIS = "synthesis"
    REPORTING = "reporting"
    DONE = "done"


class ActionName(StrEnum):
    """TASK.md §8 缺口—行动表规定的合法工具名。"""

    VERIFY_AUTHOR = "verify_author"
    SEARCH_AUTHOR = "search_author"
    SEARCH_PUBLICATIONS = "search_publications"
    SELECT_PAPERS = "select_papers"
    REVISE_SELECTION = "revise_selection"
    COLLECT_CITATIONS = "collect_citations"
    FIND_OPEN_VERSION = "find_open_version"
    MATCH_REFERENCE = "match_reference"
    REVIEW_DOCUMENT = "review_document"
    LOCATE_CITATION = "locate_citation"
    EXPAND_CONTEXT = "expand_context"
    CLASSIFY_CITATION = "classify_citation"
    VERIFY_SCHOLAR = "verify_scholar"
    ADD_CLAIM = "add_claim"
    REVISE_CLAIM = "revise_claim"
    REJECT_EVIDENCE = "reject_evidence"
    MARK_UNKNOWN = "mark_unknown"
    FINISH = "finish"
