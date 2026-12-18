"""Claim：报告中一条可追溯结论。"""

from pydantic import Field

from .base import NonEmptyStr, SchemaBase
from .enums import VerificationStatus


class Claim(SchemaBase):
    claim_id: NonEmptyStr
    text: NonEmptyStr
    evidence_ids: list[str] = Field(default_factory=list)
    verification_status: VerificationStatus = VerificationStatus.NOT_CHECKED
    # auto=确定性统计生成；model=Agent add_claim；human=人工复核录入
    source: str = "auto"
    is_coverage_summary: bool = False
