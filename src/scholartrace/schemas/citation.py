"""Citation：后续论文 -> 目标代表作的一条引用关系。"""


from typing import Literal

from pydantic import Field

from .base import NonEmptyStr, SchemaBase
from .enums import ReferenceStatus


class Citation(SchemaBase):
    citation_id: NonEmptyStr
    cited_paper_id: NonEmptyStr
    citing_paper_id: NonEmptyStr
    # 该引用关系的来源，例如 openalex / semantic_scholar / local_fulltext。
    source: NonEmptyStr
    citing_title: str = ""
    retrieval_signal: str = ""
    team_relation: Literal["target_author", "shared_author", "unknown", "disjoint"] = "unknown"
    shared_author_ids: list[str] = Field(default_factory=list)
    # 全文中的引用标记（如 "[12]"），仅当已定位正文时填写。
    reference_marker: str | None = None
    reference_status: ReferenceStatus = ReferenceStatus.UNKNOWN
