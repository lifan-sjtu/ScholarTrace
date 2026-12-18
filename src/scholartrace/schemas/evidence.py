"""Evidence：对某条引用关系核验后的正文证据。

TASK.md §7 的硬约束：
- 无正文记录的 quote/page 允许为空，但不得标记为 verified；
- 引用用途（多标签）、评价倾向、核查状态三者独立；
- included 只表示是否纳入正向结论，不代表是否取得全文。
"""

from pydantic import Field, field_validator, model_validator

from .base import NonEmptyStr, SchemaBase
from .enums import CitationType, Sentiment, VerificationStatus


class Evidence(SchemaBase):
    evidence_id: NonEmptyStr
    citation_id: NonEmptyStr
    document_id: str | None = None
    # 原文短引；允许为空（表示只有元数据、尚无正文）。
    quote: str | None = None
    # 引用句所在段落/邻近文本，用于人工复核语义边界。
    context: str | None = None
    page: int | None = Field(default=None, ge=1)
    section: str | None = None
    # 在解析文本中的 [start, end) 偏移，便于回查。
    offsets: tuple[int, int] | None = None
    citation_types: list[CitationType] = Field(default_factory=list)
    sentiment: Sentiment = Sentiment.UNKNOWN
    # 正面评价的细分：citer_evaluative / comparison_positive / reported_result。
    evaluation_kind: str | None = None
    verification_status: VerificationStatus = VerificationStatus.NOT_CHECKED
    notable_author_ids: list[str] = Field(default_factory=list)
    included: bool = False
    adoption_verified: bool = False
    reason: str | None = None

    @field_validator("offsets")
    @classmethod
    def _validate_offsets(cls, value: tuple[int, int] | None) -> tuple[int, int] | None:
        if value is None:
            return None
        start, end = value
        if start < 0 or end < 0 or start >= end:
            raise ValueError(f"offsets 应为非负且 start < end：{value}")
        return value

    @field_validator("citation_types")
    @classmethod
    def _dedupe_types(cls, values: list[CitationType]) -> list[CitationType]:
        ordered: list[CitationType] = []
        for item in values:
            if item not in ordered:
                ordered.append(item)
        return ordered

    @model_validator(mode="after")
    def _verified_needs_quote_and_position(self) -> "Evidence":
        if self.verification_status == VerificationStatus.VERIFIED:
            if not self.quote:
                raise ValueError("verified 证据必须包含 quote（原文短引）")
            if self.page is None and self.offsets is None:
                raise ValueError("verified 证据必须给出 page 或 offsets")
        return self
