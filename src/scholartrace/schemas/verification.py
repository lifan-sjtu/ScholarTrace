"""ScholarVerification：引用者头衔/奖项/机构归属的核验记录。"""

from datetime import datetime

from pydantic import model_validator

from .base import NonEmptyStr, SchemaBase
from .enums import VerificationStatus


class ScholarVerification(SchemaBase):
    author_id: NonEmptyStr
    title_or_award: str | None = None
    organization: str | None = None
    official_url: str | None = None
    # 官方页面中的原文摘录，作为可回查依据。
    source_excerpt: str | None = None
    checked_at: datetime | None = None
    status: VerificationStatus = VerificationStatus.NOT_CHECKED

    @model_validator(mode="after")
    def _verified_needs_source(self) -> "ScholarVerification":
        if self.status == VerificationStatus.VERIFIED and not self.source_excerpt:
            raise ValueError("verified 核验必须提供 source_excerpt（官方来源原文摘录）")
        return self
