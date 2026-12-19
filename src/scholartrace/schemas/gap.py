"""EvidenceGap：驱动下一轮行动的未解决证据缺口。"""

from pydantic import Field

from .base import NonEmptyStr, SchemaBase
from .enums import GapStatus, GapType


class EvidenceGap(SchemaBase):
    gap_id: NonEmptyStr
    # 缺口指向的对象：citation_id / paper_id / author_id，按 type 解释。
    target_id: str | None = None
    reason: str | None = None
    type: GapType
    # 触发该缺口的观察记录 ID（如 citation_id 或 evidence_id）。
    observation_ids: list[str] = Field(default_factory=list)
    priority: int = Field(default=0, ge=0)
    status: GapStatus = GapStatus.OPEN
    attempts: int = Field(default=0, ge=0)
